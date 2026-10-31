"""Content provenance and URL/asset contract, without network downloads."""
import json
import hashlib
import re
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit
from test_astro_dovolena import EXPECTED_PATHS
ROOT=Path(__file__).resolve().parents[1]
DIST=ROOT/'web/astro-dovolena/dist/client'
upstream=json.loads((ROOT/'web/UPSTREAM.json').read_text())
# Historical pages, map code, and snapshot stay byte-for-byte identical.
for source,item in upstream['files'].items():
    if '/data/voyages/' in source or '/public/assets/' in source:
        assert hashlib.sha256((ROOT/item['target']).read_bytes()).hexdigest()==item['sha256'],source
class Assets(HTMLParser):
    def handle_starttag(self, tag, attrs):
        for key,value in attrs:
            if key in ('src','href') and value and value.startswith('/') and not value.startswith('//'):
                path=urlsplit(value).path
                if path=='/denik/':continue
                candidate=DIST/path.lstrip('/')
                assert candidate.is_file() or (candidate/'index.html').is_file(),value
for p in DIST.rglob('*.html'):Assets().feed(p.read_text())
legacy=json.loads((ROOT/'deploy/namornici/legacy-redirects.json').read_text())
assert len(legacy)==30
assert set(legacy.values())==set(EXPECTED_PATHS)
for old,target in legacy.items():
    assert old.rstrip('/')==('/dovolena' if target=='/' else target.rstrip('/'))
# No invented trace for Greece 2020; retain all 12 upstream video IDs.
assert 'data-points=' not in (DIST/'recko-2020/index.html').read_text()
meta=(ROOT/'web/astro-dovolena/src/lib/sailing-data.ts').read_text()
assert len(re.findall(r"youtubeId: '[^']+'",meta))==12
print('PASS: upstream content hashes, local assets/links, 30 legacy variants → 15 destinations, 12 video IDs, no fabricated Greece 2020 trace')
