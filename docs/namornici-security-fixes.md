# Bezpečnostní opravy kandidáta namornici.online

Tento dokument nahrazuje bezpečnostní omezení předchozího kandidáta, nikoli jeho
historické výsledky. Finální publikované SHA/tree a odkazy na důkazy jsou v dokumentu
`bezpecnostni-opravy` u [POL-34](/POL/issues/POL-34#document-bezpecnostni-opravy).
Nasazení, připojení produkčních dat, DNS/Caddy ani merge main tím nejsou schválené.

## Původ a rozsah

Ověřená hlava draft [PR #1](https://github.com/Polarita/logbook/pull/1):
`241e199c12b880cf6a9032749382b822a36f18f8`, tree
`ea30fdc79c7102bbcd5cd1379a3977b433f9f27f`. Lokální zrcadlový commit
`f481393b96c92fafe2b96a05c3676eecdfb8b85d` má stejný tree; pracovní větev
`feat/pol34-security` vychází z tohoto ověřeného stromu. Původní main
`5b4a66bb901c1d9aed6059b021d82b26d5b5b245` zůstává beze změny.
Webová provenance `web/UPSTREAM.json` a původní obsah nebyly přepsány.

## Závislosti a dopady

| Projekt | Před opravou (produkční audit) | Oprava | Po opravě |
|---|---|---|---|
| frontend | 3 critical, 1 high | Next 14.2.0 → 15.5.28, MapLibre 4.7.1 → 6.4.1, react-map-gl 7.1.9 → 8.1.3, PostCSS 8.5.32 včetně transitivního override | 0 nálezů |
| web | 1 critical, 4 high, 1 low | Astro 5.18.2 → 7.4.4, @astrojs/node 9.5.5 → 11.1.9; obnovený lock | 0 nálezů |

Přesné původní a nové verze všech transitivních balíčků jsou v obou lockfiles a
nezměněných auditních JSON přiložených k úkolu. Nejde o `audit fix --force`.
React zůstává 18.3.1; peer kontrakt Next 15.5.28 tuto verzi přijímá.

Next 14 nemá opravy všech nynějších advisories. Nejnovější relevantní oprava
[GHSA-2464-fhr4-w9xw](https://github.com/vercel/next.js/security/advisories/GHSA-2464-fhr4-w9xw)
vyžaduje Next 15.5.28 nebo 16.4.1. Opravena je i celá původní sada advisories
v auditním JSON (middleware bypass, RSC DoS, rewrites, image optimizer aj.).
V tomto kandidátu není autorizace založená na Next middleware; probíhá ve FastAPI.
To nevylučuje ostatní cesty přes self-hosted Next server a API rewrite. Neprokazujeme
skutečné zneužití původního kandidáta. Windows RCE advisory neodpovídá cílovému Linuxu.

[MapLibre GHSA-jrc7-96c5-q579](https://github.com/maplibre/maplibre-gl-js/security/advisories/GHSA-jrc7-96c5-q579)
opravuje sanitizaci atribucí map od verze 6.4.1. Aplikace používá MapLibre přímo
ve dvou mapových stránkách; `react-map-gl` je zachovaná kompatibilní závislost,
bez nynějšího importu ve zdrojích. Opraven je namespace import po odstranění
původního default exportu a odstraněny ambientní deklarace zakrývající nativní typy.

PostCSS je v Next připnuté na starou verzi. Explicitní override na 8.5.32 opravuje
[čtení souborů přes sourceMappingURL](https://github.com/postcss/postcss/security/advisories/GHSA-6g55-p6wh-862q)
i [neúplnou následnou opravu](https://github.com/postcss/postcss/security/advisories/GHSA-fxqj-rqcc-2cmp).
Zdrojové CSS je místní; žádný veřejný CSS upload/kompilátor zde nebyl zjištěn.

Doplňkový audit webu odhalil aktuální nálezy i v původním Astro 5. Opravené verze
vyžadují novější Astro a adapter; zůstává ale stejná samostatná Node aplikace,
stejné HTML šablony, 15 URL, SSR/prerender, assety a entrypoint.
[Astro AVIF RCE](https://github.com/withastro/astro/security/advisories/GHSA-26w7-cxv4-gfx2)
vyžaduje alespoň 7.2.8. Lock také opravuje XSS/SSRF, adapter DoS, Sharp a Zod nálezy.
Web nepřijímá uživatelské obrázky ani nepoužívá server islands; to je kontext
podmínek dosažitelnosti, nikoli převzetí rizika. Konkrétní verze oprav, odkazy a
rozsahy jsou v auditním JSON. `compressHTML: true` zachovává původní mezery mezi
inline elementy oproti změně defaultu v Astro 7. Nepoužíváme jeho nové funkce.

Next query `showForm` používá `useSearchParams` uvnitř Suspense; zachovává otevření
formuláře a vyhovuje typu PageProps v Next 15. `basePath=/denik`, standalone,
manifest a interní API rewrite zůstávají zachované. TypeScript target je ES2017,
jak vyžaduje nový build. Node je nativně testovaný ve verzi 22.23.4 na ARM64;
registry ověřilo, že stávající připnutý Node image index je právě tato verze a
obsahuje ARM64 manifest. Image build tím prokázán není.

Plný frontend audit včetně dev závislostí: 18 moderate, 0 high/critical.
Jde o jednu minimatch advisory GHSA-g3hv-75wg-m249 propagovanou přes ESLint strom;
produkční `--omit=dev` ji neobsahuje. Není odstraněna a není vydávána za opravenou.

## Přístupová pravidla a matice

`Logbook.is_public` umožňuje jen explicitní veřejné metadata/entries/GPS endpointy.
Dokumenty, posádka, hlídky, kuchyně, finance, AIS a geofences tím nezveřejňujeme.
JWT access se ověřuje proti aktivnímu účtu v DB; refresh a chybný token → 401.

| Cesta/operace | Anonym | Cizí účet | Posádka | Vlastník |
|---|---|---|---|---|
| veřejné metadata/entries/GPS | jen public | jen public přes public URL | jen public přes public URL | jen public přes public URL |
| soukromé i public logbook/entries/GPS/export na přihlášené cestě | 401 | 403 | ano | ano |
| vessels detail/seznam, crew seznam, watch groups seznam | 401 | 403 / filtrovaný seznam | ano | ano |
| documents seznam/upload/add-path/add-url/delete | 401 | 403 / filtrovaný seznam | ano | ano |
| documents analyze | 401 | 403 | 403 | ano; AI=false → disabled |
| watches schedule CRUD, galley CRUD, geofence CRUD/toggle/verify, AIS read/create | 401 | 403 | ano | ano |
| crew CRUD, watch groups CRUD, auto-generate | 401 | 403 | 403 | ano |
| cashbox CRUD, anchoring, weather | 401 | 403 | 403 | ano, původní pravidlo zachováno |
| dashboard | 401 | vlastní agregace | vlastní agregace | vlastní agregace |
| modules seznam | 401 | katalog | katalog | katalog |
| modules install/activate/deactivate | 401 | 403 | 403 | jen skutečná DB role admin |

Neexistující objekt vrací 404 po autentizaci. Kontrola cizího souvisejícího ID
vrací 403 i tehdy, když uživatel vlastní obě lodě: relace musí být ve stejné lodi.
Hlídka nesmí přijmout člena jiné lodi, rozpis cizí skupinu a kuchyně cizího
kuchaře/uklízeče. Kontrolují se i historické chybné vazby před serializací
vnořených objektů. Documents prověřuje obě dodaná ID i jejich shodu; legacy
nezařazené dokumenty nejsou globálně dostupné. `all` je filtrovaný seznam,
konkrétní ID už nepřibírá všechny další dokumenty vlastníka.

Vlastník může dál spravovat posádku a skupiny. Posádka může vést deník, nahrávat
dokumenty a spravovat provozní rozpisy. Nezískává administraci členství, automatické
přegenerování skupin, finance ani analýzu měnící údaje lodi. Nevzniká migrace rolí
nebo přístupových práv skutečných účtů. Sparrow je v kandidátu vypnutý a není
vystaven; jeho obecný query API nebyl přijat pro budoucí zapnutí.

Dokumentové soubory jsou omezené na namespace lodi/deníku. Folder upload zůstává,
ale absolutní cesty, traversal a ZIP symlinky jsou odmítnuty; upload má limit
25 MiB a extrakce 100 MiB / 1000 položek. Upload má vlastní UUID adresář.
`add-path` přijímá pouze existující soubor/složku uvnitř autorizovaného namespace;
žádné hledání pod /home nebo libovolné host cesty. URL se ukládá jako HTTP(S)
metadata a automaticky se nestahuje. Analýza je explicitní akcí vlastníka,
AI=false zabraňuje volání modelů i vzdálenému čtení. Při budoucím AI=true je
vzdálená URL analýza odmítnuta 409 do zajištění bezpečného fetcheru. Místní analýza
má vlastníka a kontrolovanou cestu; její skutečné modelové zpracování zde testováno není.

## Query privacy

V kandidátním Caddy souboru všech 30 variant mapuje pevně na 15 cílových URL.
Žádný query parametr není funkčně potřebný, proto se nepřenáší žádný allowlist.
Stejnou politiku má Astro `/dovolena` a `/dovolena/`. Odpovědi zároveň nastavují
`Referrer-Policy: no-referrer`. Syntetické email/token/volný text a neznámé query
nejsou v `Location`; nevzniká smyčka přes starou homepage. Komerční web ani živý
Caddy/DNS nebyly změněny.

## Ověření a meze

31. 10. 2026, ARM64, Node 22.23.4, Python 3.12; buildy Node projektů sekvenčně,
Next s jedním workerem a heap limitem 640 MiB:

- Čisté `npm ci` v obou projektech; oba nativní production buildy PASS.
- TypeScript frontend PASS, včetně nativních MapLibre typů.
- Python nový venv, runtime závislosti podle hashovaného requirements.lock.
- 39 backend pytest případů PASS; žádná skutečná DB/účty/loď. Síť/AI zakázané
  mocky, počasí má syntetický outage. Auto-generator je při boundary testu mock.
- `backend/test_wind_barb.py` PASS.
- Astro 15 stránek + canonical/metadat/sitemap, původ/assety/12 videí a zákaz
  vymyšlené řecké trasy PASS. HTTP 15 + 5 podpůrných URL, obě homepage 301 PASS.
- Redirecty: 90 lokálních HTTP požadavků na 30 cest, citlivé/unknown/žádné query
  a Referrer-Policy PASS. Místní Caddy proces byl ukončen.
- Next standalone shell/login/register/logbook/query/map/public, JS/CSS/manifest,
  normalizace 308 a API rewrite manifest PASS. `frontend/test_smoke.py` je reprodukovatelný.
- Compose config a git diff --check PASS. Config neotevírá Docker daemon.

Browser se nepodařilo spustit: Chromium na hostu postrádá libatk-1.0.so.0 a další
knihovny. Nebyla provedena globální instalace ani změna hostu. Render map,
interaktivní zoom, query formulář po hydrataci a vizuální regrese po obou major
upgradech zůstávají výslovnou podmínkou browserové přejímky. HTTP shell není
náhradou tohoto testu. Neověřená zůstává i offline funkce; zdroj obsahuje
localStorage frontu, nikoli přijatou IndexedDB synchronizaci.

Nebyl proveden Docker image build, start/restart/restore nové revize ani
cross-container API rewrite. Žádné image ID/digests nové aplikace nejsou tvrzeny.
Externí AI/počasí, reálné účty/data, DNS/TLS a veřejné přepnutí nejsou testované.
Audit nulových Node nálezů neprokazuje úplnou produkční bezpečnost; Python/OS
vulnerability audit a širší provozní hardening nejsou tímto Node auditem pokryty.

## Immutable předání správci

Správce použije přesné finální SHA/tree z dokumentu úkolu a manifest
`deploy/namornici/compose.yaml`; historické POL-31 SHA se pro nový běh nepoužije.
Kontrakt manifestu je zachovaný: ARM64, UID/GID 1000:1000, cap_drop ALL,
no-new-privileges, read-only root, 1 CPU/768 MiB, pids128, rotace logů, dvě
operátorem vybrané loopback porty; API bez host portu na interní data síti.
Persistence pouze dedikované syntetické data/uploads/storage mounty. Jediný
povinný secret je syntetický JWT přes `/run/secrets/jwt_secret`, 0400/0600,
`REQUIRE_FILE_SECRETS=true`. AI/Telegram/Sparrow vypnuté a bez integračních klíčů.

Postup v `docs/namornici-candidate.md` platí se **zdrojem nové revize**:
nový dedikovaný `/run/pol34-namornici-<SHA>`, UID1000, adresáře0700 a JWT0400;
žádná skutečná data. Ověřit kolize portů a jmen kontejnerů, sekvenčně compose
config/build api/web/denik/up pouze v oprávněném izolovaném testu. Ověřit health,
ARM64 image IDs/digests, hardening, 15 URL, `/denik` a skutečnou API proxy,
syntetický login a přístupovou matici; browser mapy i dotazový formulář,
persistence přes restart a restore vlastní syntetické DB. Po testu ukončit
jen vlastní projekt a uklidit jeho syntetické mounty podle provozního postupu.
Žádné globální prune nebo zásah do ostatních služeb.

Následná produkční karta musí mít vlastníkovu výslovnou autorizaci, konkrétní
image digests/porty/proxy zálohu a samostatné zacházení se skutečnými daty.
Rollback vrací předchozí proxy a image; data vyžadují konzistentní zálohu a
ověřenou obnovu, nikoli pouhé přepnutí na starší obraz.

## Navazující browserové opravy POL-45

Formulář po hydrataci převezme explicitní deník a loď; prázdné či neplatné ID
nepřepne na jinou plavbu. Online před uložením ověří API vazbu deník–loď,
autorizace zůstává na backendu. HTTP chyby se nezamění za úspěšný offline zápis.
Mapa má na mobilu plnou šířku, statistiky pod canvasem a vrstvy mimo zoom.
Výběr lodě a dokument se vejdou i na 360 px. Vlastní horizontální overflow
navbaru zjištěný v POL-49 řeší až POL-57 zalamováním navigace.

`offline_log_entries` zachovává localStorage kontrakt `{logbookId,payload,token}`
a přidává stabilní lokální `id`. Obě stránky používají stejný single-flight,
potvrzená položka se odstraňuje z čerstvě načtené fronty; mezitím přidaný zápis
se neztratí. Legacy položky dostanou ID před první asynchronní operací.
Po selhání zůstává původní položka i ID pro retry. Token v původním kontraktu
zůstává citlivou součástí lokálního stavu; není součástí důkazních artefaktů.

Historický POL-45 single-flight platí v jedné kartě. Novější
[POL-57](entry-idempotency.md) přidává serverové potvrzení operace a zachovaný
klíč pro ztracenou odpověď po commitu. Obecné exactly-once ani synchronizaci
nových operací mezi kartami/zařízeními netvrdí.
Warm-offline formulář a následné odeslání po online načtení deníku nejsou
service worker, IndexedDB ani cold-offline reload. Oprávnění se kontroluje
až při skutečném API požadavku i u položky vytvořené offline.

Vývojové TLS PEM byly odstraněny z aktuálního stromu a nové lokální klíče
ignoruje Git i Docker context. Historie se nepřepisovala; rotace ani
kompromitace produkčních klíčů se tím netvrdí.

Reprodukce: [browserové a queue regrese](../frontend/tests/README.md).
Konkrétní source SHA, screenshoty, výsledky a meze jsou v
[POL-45 / browser-opravy](https://paperclip.polarita.cz/POL/issues/POL-45#document-browser-opravy).
Nový kontejnerový runtime musí převzít správce samostatně; produkce není přijata.
