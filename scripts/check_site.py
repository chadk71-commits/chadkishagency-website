#!/usr/bin/env python3
"""
Website checks that run on every push (GitHub Actions) - no sign-in, no API keys.
Fails the check (exit 1) if anything a customer or an AI engine would see is wrong:
  - InsuranceAgency schema: name, phone, address, map pin must match scripts/site_facts.json
  - every JSON-LD block must be valid JSON
  - index.html must keep the google-site-verification tag
  - banned claims (multi-carrier, fake ratings, savings promises, the closed Hwy 153 office)
  - internal links and sitemap URLs must point to real files
  - robots.txt and sitemap.xml must exist; pages must stay small
Usage: python scripts/check_site.py [site_dir]   (default: repo root)
"""
import json, re, sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent
FACTS = json.loads((HERE / "site_facts.json").read_text(encoding="utf-8"))
errors, warnings = [], []


class Links(HTMLParser):
    def __init__(self):
        super().__init__(); self.hrefs = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for k in ("href", "src"):
            if a.get(k): self.hrefs.append(a[k])


def resolves(path):
    p = path.split("#")[0].split("?")[0].lstrip("/")
    if p == "":
        return (SITE / "index.html").exists()
    cand = [SITE / p, SITE / (p + ".html"), SITE / p / "index.html"]  # Netlify pretty URLs
    return any(c.exists() for c in cand)


def visible_text(html):
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    return re.sub(r"<[^>]+>", " ", html)


pages = sorted(SITE.glob("*.html"))
if not pages:
    sys.exit(f"No .html files found in {SITE}")

agency_found = False
for page in pages:
    html = page.read_text(encoding="utf-8", errors="replace")
    name = page.name
    kb = len(html.encode()) / 1024
    if kb > FACTS["max_page_kb"]:
        errors.append(f"{name}: page is {kb:.0f} KB (limit {FACTS['max_page_kb']} KB); AI fetchers may cut it off")

    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block)
        except json.JSONDecodeError as e:
            errors.append(f"{name}: JSON-LD is not valid JSON ({e})"); continue
        for item in (data if isinstance(data, list) else data.get("@graph", [data])):
            types = item.get("@type"); types = types if isinstance(types, list) else [types]
            if "InsuranceAgency" not in types:
                continue
            agency_found = True
            adr = item.get("address", {}); geo = item.get("geo", {})
            checks = [
                (FACTS["name_contains"] in item.get("name", ""), f"name '{item.get('name')}'"),
                (item.get("telephone") == FACTS["telephone"], f"telephone '{item.get('telephone')}'"),
                (adr.get("streetAddress") == FACTS["streetAddress"], f"streetAddress '{adr.get('streetAddress')}'"),
                (adr.get("addressLocality") == FACTS["addressLocality"], f"addressLocality '{adr.get('addressLocality')}'"),
                (adr.get("addressRegion") == FACTS["addressRegion"], f"addressRegion '{adr.get('addressRegion')}'"),
                (adr.get("postalCode") == FACTS["postalCode"], f"postalCode '{adr.get('postalCode')}'"),
                (abs(float(geo.get("latitude", 0)) - FACTS["latitude"]) < 0.001 and
                 abs(float(geo.get("longitude", 0)) - FACTS["longitude"]) < 0.001, f"map pin {geo}"),
            ]
            for ok, what in checks:
                if not ok:
                    errors.append(f"{name}: InsuranceAgency schema has wrong {what}")

    text = visible_text(html)
    for pat in FACTS["banned_phrases"]:
        m = re.search(pat, text, re.I)
        if m:
            errors.append(f"{name}: banned/compliance phrase found: '{m.group(0)}'")

    p = Links(); p.feed(html)
    for h in p.hrefs:
        if h.startswith(("http://", "https://", "mailto:", "tel:", "#", "data:", "javascript:", "sms:")):
            if h.startswith("https://chadkishagency.com/") and not resolves(h[len("https://chadkishagency.com"):]):
                errors.append(f"{name}: link to missing page {h}")
            continue
        if not resolves(h):
            errors.append(f"{name}: broken internal link/file '{h}'")

index = SITE / "index.html"
if index.exists():
    if FACTS["google_site_verification"] not in index.read_text(encoding="utf-8", errors="replace"):
        errors.append("index.html: google-site-verification tag is missing (Search Console would lose verification)")
    if not agency_found:
        errors.append("No InsuranceAgency schema found on any page")
else:
    errors.append("index.html is missing")

if not (SITE / "robots.txt").exists():
    errors.append("robots.txt is missing")
else:
    rob = (SITE / "robots.txt").read_text()
    for bot in ("OAI-SearchBot", "PerplexityBot", "Claude-SearchBot", "Googlebot"):
        if re.search(rf"User-agent:\s*{bot}\s*\n\s*Disallow:\s*/\s*$", rob, re.I | re.M):
            errors.append(f"robots.txt blocks {bot}")
sm = SITE / "sitemap.xml"
if not sm.exists():
    errors.append("sitemap.xml is missing")
else:
    for loc in re.findall(r"<loc>(.*?)</loc>", sm.read_text()):
        path = loc.replace("https://chadkishagency.com", "")
        if not resolves(path):
            errors.append(f"sitemap.xml lists a page that doesn't exist: {loc}")
    listed = {re.sub(r"\.html$", "", l.replace("https://chadkishagency.com/", "")) for l in re.findall(r"<loc>(.*?)</loc>", sm.read_text())}
    for pg in pages:
        slug = "" if pg.name == "index.html" else pg.stem
        if slug not in listed and pg.stem not in ("404",):
            warnings.append(f"{pg.name} is not in sitemap.xml")

print(f"Checked {len(pages)} pages in {SITE}")
for w in warnings:
    print("WARN ", w)
for e in errors:
    print("FAIL ", e)
print("RESULT:", "FAILED" if errors else "PASSED")
sys.exit(1 if errors else 0)
