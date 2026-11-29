# Platform QA Local

A free security and quality audit for your own website that **runs entirely on your computer**.
No paid AI account is needed, and no page content is sent to an AI company. The only computers it
talks to are the site you are auditing and, if you choose, an AI model running on your own machine.

It is built for small teams that can't pay for a security firm: clinics, schools, small
businesses, NGOs and the developers who build their apps.

## What it checks

| Area | Checks |
|---|---|
| HTTPS | HTTPS is on, HTTP redirects to HTTPS, HSTS, certificate validity and expiry |
| Security headers | Content-Security-Policy, clickjacking protection, nosniff, Referrer-Policy, Permissions-Policy, version leaks, risky cross-origin settings |
| Cookies | Secure, HttpOnly and SameSite flags |
| Exposed files | `.env`, `.git`, database backups, PHP info and server status pages |
| Forms | Forms or password fields that send data without encryption |
| Pages | Broken links, mixed content, slow or heavy pages, missing titles |
| Accessibility and mobile | Images without alt text, fields without labels, page language, mobile viewport |
| Disclosure | A `security.txt` so people can report problems to you |

It only reads pages. It never signs in, submits forms or changes anything, and it pauses between
requests so it doesn't overload the site.

## Run it

You need Python 3.9 or newer. Nothing else has to be installed.

```bash
python platform_qa_local.py https://your-site.example --i-own-this-site
```

Only audit sites you own or have written permission to test. That is what `--i-own-this-site`
confirms. The report is written to `platform-qa-report/report.html`, with the raw results in
`findings.json`.

Options: `--max-pages 25` sets how many pages to crawl, and `--out folder` sets where the report goes.

## Add a local AI summary (optional)

With a local model, the report opens with a plain-language summary for non-technical owners: the
overall risk and the three things to fix first.

1. Install [Ollama](https://ollama.com), which runs open models on your own computer.
2. Download a small open model. `qwen2.5:3b` (about 2 GB) runs on an ordinary laptop with 8 GB of
   memory: `ollama pull qwen2.5:3b`
3. Run the audit with `--model qwen2.5:3b`.

Only the list of findings is given to the model, and the model runs on your machine. If Ollama is
not running, the audit still finishes with built-in explanations.

## Limits

- It reads the HTML your server sends. Pages built entirely in the browser by JavaScript are only
  partly checked. The Claude-based kit in this repository covers those.
- It is a first check, not a full penetration test. It does not test logins, payments or APIs.

## Tests

```bash
python -m unittest test_platform_qa_local
```
