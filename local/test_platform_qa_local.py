"""Runs the audit against small local test sites. Usage: python -m unittest test_platform_qa_local"""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import platform_qa_local as qa

WEAK_HOME = """<html><head></head><body>
<img src="logo.png"><a href="/about">About</a><a href="/missing">Old page</a>
<a href="https://other.example/">Elsewhere</a>
<form action="/search"><input name="q"></form></body></html>"""
ABOUT = """<html lang="en"><head><title>About</title><meta name="viewport" content="width=device-width">
</head><body><label for="email">Email</label><input id="email"><img src="a.png" alt="Team"></body></html>"""


def serve(routes, fallback=None, headers=None):
    """Start a local site. routes maps a path to (status, body); fallback answers everything else."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = routes.get(self.path.split("?")[0], fallback or (404, "Not found"))
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class AuditTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(qa, "REQUEST_GAP_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def audit(self, routes, **options):
        server, url = serve(routes, **options)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return qa.Audit(url + "/", max_pages=10).run()

    def titles(self, audit):
        return [f["title"] for f in audit.findings]

    def test_weak_site_findings(self):
        audit = self.audit({"/": (200, WEAK_HOME), "/about": (200, ABOUT),
                            "/.env": (200, "DB_PASSWORD=secret\nAPI_KEY=abc\n")},
                           headers={"Set-Cookie": "session=abc; Path=/", "X-Powered-By": "PHP/7.4.3"})
        titles = self.titles(audit)
        self.assertIn("The site is served without HTTPS", titles)
        self.assertIn("/.env is publicly readable", titles)
        self.assertIn("Missing content-security-policy header", titles)
        self.assertIn("The site can be embedded in other sites (clickjacking)", titles)
        self.assertIn("The x-powered-by header reveals software versions", titles)
        self.assertIn('Cookie "session" is missing Secure, HttpOnly, SameSite', titles)
        self.assertIn("1 image(s) without alt text", titles)
        self.assertIn("1 form field(s) without a label", titles)
        self.assertIn("No mobile viewport", titles)
        self.assertIn("Broken link (404)", titles)
        self.assertEqual(audit.findings[0]["severity"], "high")
        self.assertEqual(len(audit.pages), 2)
        about = [f for f in audit.findings if f["where"].endswith("/about")]
        self.assertFalse([f for f in about if f["check"] == "accessibility"], "labelled fields and alt text pass")

    def test_external_links_are_not_crawled(self):
        audit = self.audit({"/": (200, WEAK_HOME), "/about": (200, ABOUT)})
        self.assertFalse([p for p in audit.pages if "other.example" in p["url"]])

    def test_sites_answering_every_path_cause_no_false_exposed_files(self):
        audit = self.audit({}, fallback=(200, WEAK_HOME))
        self.assertFalse([f for f in audit.findings if f["check"] == "exposed-files"])

    def test_report_escapes_site_content(self):
        audit = qa.Audit("http://127.0.0.1/", 1)
        audit.add("quality", "low", "<script>alert(1)</script>", "d", "f", "http://x/<b>")
        page = qa.render(audit, qa.plain_summary(audit), None)
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)

    def test_owner_confirmation_is_required(self):
        with self.assertRaises(SystemExit):
            qa.main(["http://127.0.0.1/"])

    def test_end_to_end_without_a_local_model(self):
        server, url = serve({"/": (200, ABOUT)})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as folder:
            qa.main([url + "/", "--i-own-this-site", "--out", folder])
            data = json.loads(Path(folder, "findings.json").read_text(encoding="utf-8"))
            report = Path(folder, "report.html").read_text(encoding="utf-8")
        self.assertEqual(len(data["pages"]), 1)
        self.assertIn("Built-in explanations", report)

    def test_missing_local_model_falls_back(self):
        audit = qa.Audit("http://127.0.0.1/", 1)
        with mock.patch.object(qa, "OLLAMA_URL", "http://127.0.0.1:9/api/chat"):
            self.assertIsNone(qa.summarise_with_local_model(audit, "qwen2.5:3b"))


if __name__ == "__main__":
    unittest.main()
