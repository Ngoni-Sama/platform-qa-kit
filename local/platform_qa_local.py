"""Platform QA Local: a read-only security and quality audit that never sends data off your machine.

It crawls a site you own, checks it for common security and quality problems, and writes
report.html and findings.json. If Ollama is running on this computer, a local open model writes
the plain-language summary; otherwise the report uses built-in explanations. Only the site being
audited and this computer's Ollama server are ever contacted.

Usage:
  python platform_qa_local.py https://your-site.example --i-own-this-site
  python platform_qa_local.py https://your-site.example --i-own-this-site --model qwen2.5:3b
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

USER_AGENT = "PlatformQA-Local/0.1 (read-only audit; run by the site owner)"
TIMEOUT_SECONDS = 15
REQUEST_GAP_SECONDS = 0.3
MAX_BODY_BYTES = 2_000_000
OLLAMA_URL = "http://localhost:11434/api/chat"
CERT_WARNING_DAYS = 21
SLOW_PAGE_SECONDS = 3.0
HEAVY_PAGE_BYTES = 1_500_000
MAX_LINK_CHECKS = 30
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}

SECURITY_HEADERS = {
    "content-security-policy": ("medium", "Add a Content-Security-Policy header. Start with "
                                "\"default-src 'self'\" and allow only the domains your pages really load from."),
    "x-content-type-options": ("low", "Add \"X-Content-Type-Options: nosniff\"."),
    "referrer-policy": ("low", "Add \"Referrer-Policy: strict-origin-when-cross-origin\"."),
    "permissions-policy": ("low", "Add a Permissions-Policy header that turns off features you "
                           "don't use, for example \"camera=(), microphone=(), geolocation=()\"."),
}

# Each probe looks for a file that should never be public. A finding needs the body to match,
# because many sites answer every path with their home page.
EXPOSED_FILES = [
    ("/.env", lambda body: any(line.count("=") == 1 and line.split("=")[0].isupper()
                               for line in body.splitlines()[:40]), "an environment file with settings and often secrets"),
    ("/.git/HEAD", lambda body: body.startswith("ref: refs/"), "the Git repository, which can expose the full source code"),
    ("/.git/config", lambda body: "[core]" in body, "the Git repository configuration"),
    ("/.DS_Store", lambda body: body.startswith("\x00\x00\x00\x01Bud1"), "a macOS folder index that lists files"),
    ("/phpinfo.php", lambda body: "PHP Version" in body and "phpinfo" in body.lower(), "the PHP configuration page"),
    ("/server-status", lambda body: "Apache Server Status" in body, "the Apache server status page"),
    ("/backup.sql", lambda body: "CREATE TABLE" in body or "INSERT INTO" in body, "a database backup"),
    ("/wp-config.php.bak", lambda body: "DB_PASSWORD" in body, "a WordPress configuration backup with the database password"),
]


class Response:
    def __init__(self, url, status, headers, body, seconds, error=None):
        self.url = url
        self.status = status
        self.headers = headers
        self.body = body
        self.seconds = seconds
        self.error = error

    def header(self, name):
        return self.headers.get(name.lower(), "")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, follow_redirects=True):
    """GET a URL. Never raises: errors come back as a Response with status 0."""
    opener = urllib.request.build_opener() if follow_redirects else urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    started = time.monotonic()
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as reply:
            body = reply.read(MAX_BODY_BYTES)
            status, final_url, raw = reply.status, reply.geturl(), reply.headers
    except urllib.error.HTTPError as error:
        body = error.read(MAX_BODY_BYTES) if error.fp else b""
        status, final_url, raw = error.code, url, error.headers
    except (urllib.error.URLError, OSError, ValueError) as error:
        return Response(url, 0, {}, "", time.monotonic() - started, error=str(error))
    headers = {}
    for key, value in raw.items():
        key = key.lower()
        headers[key] = f"{headers[key]}\n{value}" if key in headers else value
    time.sleep(REQUEST_GAP_SECONDS)
    return Response(final_url, status, headers, body.decode("utf-8", "replace"), time.monotonic() - started)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.resources, self.forms = [], [], []
        self.images_without_alt, self.inputs, self.labels_for = 0, [], set()
        self.title, self.lang, self.viewport = "", "", False
        self._in_title, self._label_depth, self._labelled_inputs = False, 0, 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = attrs.get("lang") or ""
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and (attrs.get("name") or "").lower() == "viewport":
            self.viewport = True
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag in ("script", "img", "iframe", "source", "audio", "video") and attrs.get("src"):
            self.resources.append(attrs["src"])
        elif tag == "link" and attrs.get("href") and "stylesheet" in (attrs.get("rel") or ""):
            self.resources.append(attrs["href"])
        if tag == "img" and "alt" not in attrs:
            self.images_without_alt += 1
        if tag == "form":
            self.forms.append({"action": attrs.get("action") or "", "method": (attrs.get("method") or "get").lower()})
        if tag == "label":
            self._label_depth += 1
            if attrs.get("for"):
                self.labels_for.add(attrs["for"])
        if tag in ("input", "select", "textarea"):
            kind = (attrs.get("type") or "text").lower()
            if kind not in ("hidden", "submit", "button", "reset", "image"):
                labelled = self._label_depth > 0 or bool(attrs.get("aria-label") or attrs.get("aria-labelledby"))
                self.inputs.append({"id": attrs.get("id"), "type": kind, "labelled": labelled})

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "label" and self._label_depth:
            self._label_depth -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data


class Audit:
    def __init__(self, start_url, max_pages):
        parsed = urllib.parse.urlsplit(start_url)
        self.start_url = start_url
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.host = parsed.hostname
        self.max_pages = max_pages
        self.findings = []
        self.pages = []

    def add(self, check, severity, title, detail, fix, where=""):
        key = (check, title, where)
        if not any((f["check"], f["title"], f["where"]) == key for f in self.findings):
            self.findings.append({"check": check, "severity": severity, "title": title,
                                  "detail": detail, "fix": fix, "where": where})

    def same_origin(self, url):
        return urllib.parse.urlsplit(url)._replace(path="", query="", fragment="").geturl() == self.origin

    def run(self):
        home = fetch(self.start_url)
        if home.status == 0:
            raise SystemExit(f"Could not reach {self.start_url}: {home.error}")
        self.check_transport(home)
        self.check_headers(home)
        self.check_cookies(home)
        self.check_exposed_files()
        self.check_well_known()
        self.crawl(home)
        self.findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["check"], f["where"]))
        return self

    def check_transport(self, home):
        if not home.url.startswith("https://"):
            self.add("https", "high", "The site is served without HTTPS",
                     "Passwords, CVs and personal data travel in plain text and can be read on shared Wi-Fi.",
                     "Turn on HTTPS. Free certificates are available from Let's Encrypt or your host.", home.url)
            return
        plain = fetch("http://" + self.start_url.split("://", 1)[1], follow_redirects=False)
        location = plain.header("location")
        if plain.status and not (300 <= plain.status < 400 and location.startswith("https://")):
            self.add("https", "medium", "HTTP does not redirect to HTTPS",
                     f"Visiting the http:// address returned {plain.status} instead of redirecting.",
                     "Redirect every http:// request to the https:// address with a 301.", plain.url)
        hsts = home.header("strict-transport-security")
        if not hsts:
            self.add("https", "medium", "No HSTS header",
                     "Browsers may still try plain HTTP first, which can be intercepted.",
                     "Add \"Strict-Transport-Security: max-age=31536000; includeSubDomains\".", home.url)
        self.check_certificate()

    def check_certificate(self):
        try:
            context = ssl.create_default_context()
            with socket.create_connection((self.host, 443), timeout=TIMEOUT_SECONDS) as raw:
                with context.wrap_socket(raw, server_hostname=self.host) as tls:
                    expires = dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]),
                                                        tz=dt.timezone.utc)
        except ssl.SSLCertVerificationError as error:
            self.add("https", "high", "The HTTPS certificate is not valid",
                     f"Browsers will warn visitors: {error.verify_message}.",
                     "Renew or replace the certificate so it matches the domain and is trusted.", self.host)
            return
        except (OSError, KeyError, ValueError):
            return
        days = (expires - dt.datetime.now(dt.timezone.utc)).days
        if days < CERT_WARNING_DAYS:
            self.add("https", "high" if days < 7 else "medium", f"The HTTPS certificate expires in {days} days",
                     f"It expires on {expires:%d %B %Y}. After that, browsers block the site.",
                     "Renew the certificate now, and turn on automatic renewal.", self.host)

    def check_headers(self, home):
        for name, (severity, fix) in SECURITY_HEADERS.items():
            if not home.header(name):
                self.add("headers", severity, f"Missing {name} header",
                         "This header is a cheap extra layer against common browser attacks.", fix, home.url)
        csp = home.header("content-security-policy")
        if not home.header("x-frame-options") and "frame-ancestors" not in csp:
            self.add("headers", "medium", "The site can be embedded in other sites (clickjacking)",
                     "Another site could show your pages in a hidden frame and trick users into clicking.",
                     "Add \"X-Frame-Options: DENY\" or \"Content-Security-Policy: frame-ancestors 'none'\".", home.url)
        for name in ("server", "x-powered-by", "x-aspnet-version"):
            value = home.header(name)
            if value and any(ch.isdigit() for ch in value):
                self.add("headers", "low", f"The {name} header reveals software versions",
                         f"It says \"{value}\", which tells attackers which known bugs to try.",
                         f"Remove the {name} header or hide its version number.", home.url)
        if home.header("access-control-allow-origin") == "*" and \
                home.header("access-control-allow-credentials").lower() == "true":
            self.add("headers", "high", "Cross-origin requests with credentials are allowed from anywhere",
                     "Any website could read signed-in users' data from this site.",
                     "List the exact domains allowed instead of \"*\", or turn off credentials.", home.url)

    def check_cookies(self, home):
        for cookie in filter(None, home.header("set-cookie").split("\n")):
            name = cookie.split("=", 1)[0].strip()
            flags = cookie.lower()
            missing = [flag for flag, present in (("Secure", "secure" in flags), ("HttpOnly", "httponly" in flags),
                                                  ("SameSite", "samesite" in flags)) if not present]
            if missing:
                self.add("cookies", "medium" if "HttpOnly" in missing or "Secure" in missing else "low",
                         f"Cookie \"{name}\" is missing {', '.join(missing)}",
                         "Cookies without these flags are easier to steal or misuse.",
                         "Set cookies with Secure, HttpOnly and SameSite=Lax (or Strict).", home.url)

    def check_exposed_files(self):
        fallback = fetch(f"{self.origin}/platformqa-{int(time.time())}-not-a-real-page")
        fallback_hash = hashlib.sha256(fallback.body.encode()).hexdigest() if fallback.status == 200 else None
        for path, matches, what in EXPOSED_FILES:
            response = fetch(self.origin + path, follow_redirects=False)
            if response.status != 200 or not response.body:
                continue
            if fallback_hash and hashlib.sha256(response.body.encode()).hexdigest() == fallback_hash:
                continue
            if matches(response.body):
                self.add("exposed-files", "high", f"{path} is publicly readable",
                         f"Anyone can download {what}.",
                         f"Block {path} on the web server, move it out of the public folder, and change any "
                         "secrets it contained.", self.origin + path)

    def check_well_known(self):
        if fetch(f"{self.origin}/.well-known/security.txt").status != 200:
            self.add("disclosure", "info", "No security.txt",
                     "People who find a security problem have no clear way to report it to you.",
                     "Publish /.well-known/security.txt with a contact email (see securitytxt.org).", self.origin)

    def crawl(self, home):
        queue, seen, checked_links = [home.url], {self.normalise(home.url)}, {}
        responses = {self.normalise(home.url): home}
        while queue and len(self.pages) < self.max_pages:
            url = queue.pop(0)
            response = responses.pop(self.normalise(url), None) or fetch(url)
            if response.status != 200 or "html" not in response.header("content-type"):
                continue
            print(f"  page {len(self.pages) + 1}: {response.url}", flush=True)
            parser = PageParser()
            parser.feed(response.body)
            self.pages.append({"url": response.url, "title": parser.title.strip(), "seconds": round(response.seconds, 2),
                               "bytes": len(response.body.encode())})
            self.check_page(response, parser)
            for href in parser.links:
                target = urllib.parse.urljoin(response.url, href).split("#")[0]
                if not target.startswith(("http://", "https://")) or not self.same_origin(target):
                    continue
                key = self.normalise(target)
                if key in seen:
                    continue
                seen.add(key)
                if len(seen) <= self.max_pages * 3:
                    queue.append(target)
                    checked_links[key] = response.url
        self.check_broken_links(seen, checked_links)

    def check_broken_links(self, seen, found_on):
        crawled = {self.normalise(p["url"]) for p in self.pages}
        remaining = sorted(seen - crawled)[:MAX_LINK_CHECKS]
        if remaining:
            print(f"  checking {len(remaining)} more link(s) for errors", flush=True)
        for key in remaining:
            response = fetch(key)
            if response.status >= 400 or response.status == 0:
                self.add("links", "low", f"Broken link ({response.status or 'no answer'})",
                         f"Linked from {found_on.get(key, 'the site')}.",
                         "Fix or remove the link.", key)

    def check_page(self, response, parser):
        url = response.url
        if response.seconds > SLOW_PAGE_SECONDS:
            self.add("performance", "low", f"Slow page ({response.seconds:.1f} s)",
                     "Slow pages lose visitors, especially on mobile data.",
                     "Compress images, cache static files, and check slow database queries.", url)
        if len(response.body.encode()) > HEAVY_PAGE_BYTES:
            self.add("performance", "low", "Heavy page HTML",
                     f"The HTML alone is {len(response.body.encode()) // 1024} KB, costly on mobile data.",
                     "Paginate long lists and remove inline data the page doesn't need.", url)
        if url.startswith("https://"):
            insecure = [r for r in parser.resources if r.startswith("http://")]
            if insecure:
                self.add("mixed-content", "medium", "Page loads files over plain HTTP",
                         f"{len(insecure)} file(s), for example {insecure[0]}, load without encryption on an HTTPS page.",
                         "Load every script, image and stylesheet over https://.", url)
        for form in parser.forms:
            action = urllib.parse.urljoin(url, form["action"])
            if action.startswith("http://") and url.startswith("https://"):
                self.add("forms", "high", "A form sends data over plain HTTP",
                         f"The form posts to {action}, so what users type travels unencrypted.",
                         "Point the form at an https:// address.", url)
        if any(i["type"] == "password" for i in parser.inputs) and url.startswith("http://"):
            self.add("forms", "high", "Password field on a page without HTTPS",
                     "Passwords typed here can be read by anyone on the same network.", "Serve the page over HTTPS.", url)
        unlabelled = [i for i in parser.inputs if not i["labelled"] and i["id"] not in parser.labels_for]
        if unlabelled:
            self.add("accessibility", "low", f"{len(unlabelled)} form field(s) without a label",
                     "Screen readers can't tell users what to type.",
                     "Give each field a <label for=...> or an aria-label.", url)
        if parser.images_without_alt:
            self.add("accessibility", "low", f"{parser.images_without_alt} image(s) without alt text",
                     "Screen readers skip them, and they show nothing when images fail to load.",
                     "Add alt text, or alt=\"\" for decorative images.", url)
        if not parser.lang:
            self.add("accessibility", "info", "Page language not set",
                     "Screen readers may read the page with the wrong pronunciation.",
                     "Add lang=\"en\" (or the right language) to the <html> tag.", url)
        if not parser.viewport:
            self.add("mobile", "medium", "No mobile viewport",
                     "The page will look tiny and zoomed out on phones.",
                     "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.", url)
        if not parser.title.strip():
            self.add("quality", "low", "Page has no title",
                     "Browser tabs and search results show the address instead of a name.", "Add a <title>.", url)

    @staticmethod
    def normalise(url):
        parts = urllib.parse.urlsplit(url)
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))


def summarise_with_local_model(audit, model):
    """Ask a model on this computer's Ollama server for a plain-language summary. Returns None if unavailable."""
    counts = {s: sum(f["severity"] == s for f in audit.findings) for s in SEVERITY_ORDER}
    brief = [{k: f[k] for k in ("severity", "title", "detail", "where")} for f in audit.findings[:40]]
    prompt = (
        "You are helping a small organization understand a security and quality audit of its website. "
        "Write for a non-technical owner, in plain English, in under 220 words. Start with one sentence "
        "on overall risk. Then list the three most important things to fix first and why each matters. "
        "Use only the findings given. Do not invent problems.\n\n"
        f"Site: {audit.origin}\nCounts by severity: {json.dumps(counts)}\nFindings: {json.dumps(brief)}"
    )
    payload = json.dumps({"model": model, "stream": False, "options": {"temperature": 0.2},
                          "messages": [{"role": "user", "content": prompt}]}).encode()
    request = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=300) as reply:
            return json.loads(reply.read())["message"]["content"].strip()
    except (urllib.error.URLError, OSError, KeyError, ValueError) as error:
        print(f"Local model not used ({error}). The report uses built-in explanations.", file=sys.stderr)
        return None


def plain_summary(audit):
    counts = {s: sum(f["severity"] == s for f in audit.findings) for s in SEVERITY_ORDER}
    if counts["high"]:
        risk = f"There are {counts['high']} serious problem(s) to fix now."
    elif counts["medium"]:
        risk = "No serious problems were found, but some issues should be fixed soon."
    else:
        risk = "No serious problems were found."
    top = [f"{f['title']}: {f['fix']}" for f in audit.findings if f["severity"] in ("high", "medium")][:3]
    return risk + ("\n\nFix first:\n" + "\n".join(f"- {line}" for line in top) if top else "")


def render(audit, summary, model_used):
    rows = "".join(
        f"<tr><td><span class='sev {f['severity']}'>{f['severity']}</span></td><td><b>{html.escape(f['title'])}</b>"
        f"<p>{html.escape(f['detail'])}</p><p class='fix'><b>Fix:</b> {html.escape(f['fix'])}</p></td>"
        f"<td class='where'>{html.escape(f['where'])}</td></tr>"
        for f in audit.findings)
    pages = "".join(f"<li>{html.escape(p['url'])} <span class='muted'>{p['seconds']} s</span></li>" for p in audit.pages)
    counts = " · ".join(f"{sum(f['severity'] == s for f in audit.findings)} {s}" for s in SEVERITY_ORDER)
    source = f"Written by {html.escape(model_used)} running on this computer." if model_used \
        else "Built-in explanations (no local model was used)."
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Audit of {html.escape(audit.origin)}</title>
<style>
:root{{--bg:#f6f6f3;--card:#fff;--text:#1d2125;--muted:#5d646c;--line:#e2e2dd;--high:#b3261e;--medium:#8a5a00;--low:#1a56b0;--info:#5d646c}}
@media (prefers-color-scheme:dark){{:root{{--bg:#15171a;--card:#1e2125;--text:#e8e9eb;--muted:#a2a8b0;--line:#30343a;--high:#f2a097;--medium:#e0c26c;--low:#8ab4f8;--info:#a2a8b0}}}}
body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,"Segoe UI",sans-serif}}
main{{max-width:980px;margin:0 auto;padding:24px 16px 48px}}h1{{margin:0 0 4px}}
.muted,.where{{color:var(--muted);font-size:.85rem}}.where{{overflow-wrap:anywhere;max-width:260px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:16px 0}}
.summary{{white-space:pre-wrap}}table{{width:100%;border-collapse:collapse}}td{{border-top:1px solid var(--line);padding:10px 8px;vertical-align:top}}
td p{{margin:4px 0}}.fix{{color:var(--muted)}}.sev{{font-weight:700;text-transform:uppercase;font-size:.75rem}}
.high{{color:var(--high)}}.medium{{color:var(--medium)}}.low{{color:var(--low)}}.info{{color:var(--info)}}
@media (max-width:640px){{td.where{{display:none}}}}
</style></head><body><main>
<h1>Audit of {html.escape(audit.origin)}</h1>
<p class="muted">{dt.datetime.now():%d %B %Y, %H:%M} · {len(audit.pages)} page(s) checked · {counts}</p>
<div class="card"><h2>Summary</h2><p class="summary">{html.escape(summary)}</p><p class="muted">{source}</p></div>
<div class="card"><h2>Findings</h2><table>{rows or '<tr><td>No problems found.</td></tr>'}</table></div>
<div class="card"><h2>Pages checked</h2><ul>{pages}</ul>
<p class="muted">Read-only audit by Platform QA Local. No forms were submitted and no data left this computer
except requests to the audited site itself.</p></div>
</main></body></html>"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="the site to audit, for example https://example.co.zw")
    parser.add_argument("--i-own-this-site", action="store_true",
                        help="confirm you own the site or have written permission to audit it")
    parser.add_argument("--model", help="an Ollama model on this computer, for example qwen2.5:3b")
    parser.add_argument("--max-pages", type=int, default=25, help="how many pages to crawl (default 25)")
    parser.add_argument("--out", default="platform-qa-report", help="output folder (default platform-qa-report)")
    args = parser.parse_args(argv)
    if not args.i_own_this_site:
        parser.error("only audit sites you own or have written permission to test; add --i-own-this-site to confirm")
    if not args.url.startswith(("http://", "https://")):
        parser.error("the url must start with http:// or https://")

    print(f"Auditing {args.url} (read-only, up to {args.max_pages} pages)...")
    audit = Audit(args.url, args.max_pages).run()
    summary = summarise_with_local_model(audit, args.model) if args.model else None
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "findings.json").write_text(json.dumps({"site": audit.origin, "pages": audit.pages,
                                                   "findings": audit.findings}, indent=2), encoding="utf-8")
    (out / "report.html").write_text(render(audit, summary or plain_summary(audit), args.model if summary else None),
                                     encoding="utf-8")
    counts = ", ".join(f"{sum(f['severity'] == s for f in audit.findings)} {s}" for s in SEVERITY_ORDER)
    print(f"Done: {len(audit.pages)} pages, {counts}. Report: {(out / 'report.html').resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
