"""Offline verification of the built Astro sailing pages (polarita-dovolena-app / namornici.online)."""
import json
from html.parser import HTMLParser
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
DIST_CLIENT = ROOT / "astro-dovolena" / "dist" / "client"
BASE = "https://namornici.online"

EXPECTED_PATHS = [
    "/",
    "/mapa/",
    "/kalendar-kontakty/",
    "/recko-lefkada-2026/",
    "/karibik-2025/",
    "/recko-2024/",
    "/kanarske-ostrovy-2024/",
    "/kapverdy-2024/",
    "/thajsko-2023/",
    "/chorvatsko-2023/",
    "/karibik-2022/",
    "/chorvatsko-2021/",
    "/italie-2021/",
    "/recko-2020/",
    "/holandsko-2019/",
]


class PageCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.lang = None
        self.h1 = 0
        self.titles = []
        self.canonicals = []
        self.descriptions = []
        self.graph = []
        self.capture = None
        self.buf = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "h1":
            self.h1 += 1
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonicals.append(a.get("href"))
        elif tag == "meta" and a.get("name") == "description":
            self.descriptions.append(a.get("content", ""))
        elif tag == "title" or (tag == "script" and a.get("type") == "application/ld+json"):
            self.capture = tag
            self.buf = ""

    def handle_data(self, data):
        if self.capture:
            self.buf += data

    def handle_endtag(self, tag):
        if tag == self.capture:
            if tag == "title":
                self.titles.append(self.buf.strip())
            else:
                obj = json.loads(self.buf)
                self.graph.extend(obj.get("@graph", []))
            self.capture = None


def main():
    assert DIST_CLIENT.exists(), f"Missing Astro build directory: {DIST_CLIENT}"
    for rel_path in EXPECTED_PATHS:
        html_file = (
            DIST_CLIENT / "index.html"
            if rel_path == "/"
            else DIST_CLIENT / rel_path.strip("/") / "index.html"
        )
        assert html_file.exists(), f"Missing page {rel_path}: {html_file}"
        text = html_file.read_text(encoding="utf-8")
        p = PageCheck()
        p.feed(text)
        expected_url = f"{BASE}{rel_path}"
        assert p.lang == "cs", (rel_path, p.lang)
        assert p.h1 == 1, (rel_path, "H1 count", p.h1)
        assert len(p.titles) == 1 and p.titles[0], rel_path
        assert len(p.descriptions) == 1 and p.descriptions[0], rel_path
        assert p.canonicals == [expected_url], (rel_path, p.canonicals, expected_url)
        types = {x.get("@type") for x in p.graph}
        assert {"WebSite", "BreadcrumbList", "WebPage"} <= types, (rel_path, types)
        assert "polarita.cz/dovolena" not in text, f"Legacy polarita.cz/dovolena link on {rel_path}"
        assert "polarita.cz/mapa" not in text, f"Legacy polarita.cz/mapa link on {rel_path}"
        if rel_path == "/recko-lefkada-2026/":
            assert "sail-logbook-title" in text, "Missing Sophia interactive logbook on Lefkada 2026"
            assert "/assets/holiday-map.js" in text, "Missing holiday-map.js script on Lefkada 2026"
        print(f"PASS namornici.online page: {expected_url}")

    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    sitemap = ET.fromstring((DIST_CLIENT / "sitemap.xml").read_text(encoding="utf-8"))
    listed = {x.text for x in sitemap.findall("s:url/s:loc", ns)}
    assert {f"{BASE}{p}" for p in EXPECTED_PATHS} <= listed, "Missing entries in namornici.online sitemap.xml"
    print(f"PASS: All {len(EXPECTED_PATHS)} namornici.online pages and sitemap verified.")


if __name__ == "__main__":
    main()
