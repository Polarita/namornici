# POL-57 browser regrese (navazuje na POL-45)

Používat výhradně syntetický místní runtime. Test vytváří účty, lodě a deníky.
Nesměrovat na produkci. Runner odmítne obsazené porty 13346/13347 a kontroluje
skutečný Next rewrite. JWT a SQLite vytvoří v privátním dočasném adresáři a po
ukončení odstraní; browser ukládá jen screenshoty a sanitizovaný report.

Po `npm ci` ve frontend:

```sh
node tests/offline-entries.cjs
NEXT_PUBLIC_BASE_PATH=/denik LOGBOOK_API_ORIGIN=http://127.0.0.1:13346 npm run build
EVIDENCE_DIR=/tmp/pol57-new-evidence TEST_PYTHON=/path/to/test-venv/bin/python \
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
Serverová idempotence nyní chrání stejný uložený klíč; test potvrzuje HTTP/SQL
commit, abort odpovědi a po restartu API + reloadu fronty stejné ID/count1.
Runner vyžaduje nový adresář důkazů pro každý běh. Nativní browser test není
nový Docker/start/restore/monitoring PASS. Více karet/zařízení, cold offline
a obecné exactly-once nejsou dodány. Různé klíče mohou být dva úmyslné zápisy.

Vnitřní nav má vlastní scrollWidth/clientWidth assertion a přesnou geometrii
sedmi viditelných položek. Každý cíl se skutečně aktivuje dotykem/pointerem nebo
klávesnicí ve všech šířkách. Reálné browser fetches ověřují souběh, konflikt409,
dva různé klíče, nepřihlášeného/cizího uživatele, neplatný klíč a mismatch ID.
Fronta po skutečném409 uchová data, zobrazí upozornění a neopakuje další POST.
Backend unit test vynucuje setkání dvou workerů po prázdném lookupu před
DB insertem, aby o výsledku rozhodla unikátnost databáze.

Detaily upgradu/restore a kompatibility: [entry-idempotency.md](../../docs/entry-idempotency.md).
Backend testy: z backend adresáře `python -m pytest tests -q`; volitelný
`TEST_EVIDENCE_DIR` uloží sanitizované migration.json ze syntetického testu.
