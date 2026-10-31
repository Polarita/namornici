# POL-45 browser regressions

Používat výhradně syntetický místní runtime. Test vytváří účty, lodě a deníky.
Nesměrovat na produkci. Runner odmítne obsazené porty 13346/13347 a kontroluje
skutečný Next rewrite. JWT a SQLite vytvoří v privátním dočasném adresáři a po
ukončení odstraní; browser ukládá jen screenshoty a sanitizovaný report.

Po `npm ci` ve frontend:

```sh
node tests/offline-entries.cjs
NEXT_PUBLIC_BASE_PATH=/denik LOGBOOK_API_ORIGIN=http://127.0.0.1:13346 npm run build
EVIDENCE_DIR=/tmp/pol45-evidence TEST_PYTHON=/path/to/test-venv/bin/python \
  NODE_PATH=/path/to/task-local-playwright/node_modules \
  python3 tests/run-browser-regression.py
```

Python test venv potřebuje backend requirements a Playwright musí mít svůj
Chromium. Knihovny browseru řešit task-local balíčky/`LD_LIBRARY_PATH`; žádná
globální instalace ani změna hostitelských práv. Běh zabalit do vlastního cgroup
s limitem nejvýše 2 CPU / 4 GiB, buildy sekvenčně; Next má `cpus: 1`.

Browser ověřuje 360/390/1440 px, scroll geometry, skutečný MapLibre canvas a
pointer zoom podle změny úrovně syntetických dlaždic, klávesnici, ovládání vrstev
a Windy. Vytvoří zápis online i z otevřeného formuláře offline; po obnovení
spojení načte deník online a prověří synchronizaci při dvou rychlých událostech,
selhání a retry. Nepředstírá dostupnost nových cest po offline reloadu.
Externí URL blokuje, dlaždice generuje lokálně a geolokaci simuluje. Není to
kontejnerová, veřejná, meteorologická ani produkční přejímka.

Unit test fronty navíc ověřuje přímé souběžné volání synchronizace, přidání
položky během HTTP, duplicitní lokální ID, stabilní migraci starého formátu,
selhání a zachování poškozeného localStorage. Single-flight platí v jedné kartě.
Serverová idempotence, exactly-once, více karet, crash a nejistý commit serveru
nejsou garantované. Stejný obsah se dvěma různými ID mohou být dva úmyslné zápisy.
