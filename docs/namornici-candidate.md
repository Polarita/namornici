# Kandidát namornici.online pro Děčín ARM64

Tento výstup připravuje zdroje a izolovanou přejímku. Neprokazuje veřejný přesun,
TLS, DNS, nasazení na Děčín ani převod skutečné databáze. Produkční aktivace,
změny proxy/DNS a merge do `main` vyžadují samostatný výslovný pokyn vlastníka.

Aktuální opravy autorizace, závislostí a privacy popisuje
[namornici-security-fixes.md](namornici-security-fixes.md). Historické testy níže
jsou datované výsledky původní přípravy; aktuální browserové regrese jsou v POL-45.

## Zdroj a zachování deníku

Báze `Polarita/logbook/main`: `5b4a66bb901c1d9aed6059b021d82b26d5b5b245`.
Pracovní větev `feat/pol31-namornici`. Původní backend/frontend ani jejich historii
nenahrazujeme. Staré `docker-compose.yml` je historická vývojová konfigurace;
pro tento kandidát se **nepoužívá**. Obsahuje veřejně bindované datové porty a
vývojové hodnoty, které kandidátní kontrakt nepřebírá.

Web pochází výhradně z `Polarita/polarita` na
`61fb68a49c3044511513c8a49698f394707b7c49`, `chats/Dovolena/`, větev
`www-polarita-ux-2026-10-06`. Původ je v `web/UPSTREAM.json`, přehled assetů
v `web/asset-inventory.json`. Zdrojové monorepo bylo pouze čteno.
Převzato 15 stránek, 12 video ID, 2 místní assety, stylesheet a již publikovaný
snapshot Sophia (333 polohových bodů). Soukromá DB, uploady, `.env`, certifikáty,
klíče, `node_modules` ani nesouvisející komerční zdroje se nepřenášejí do obrazů.

Skutečný stack v této bázi je FastAPI 0.115, **synchronní** SQLAlchemy 2 se SQLite,
Next.js 15.5.28/React 18/TypeScript, MapLibre 6.4.1 a Astro 7.4.4. Používá `Logbook.is_public`,
`app/api/v1/{logbooks,entries,gps}.py`; `Voyage` ani historicky uváděné routery
`app/routers` zde nejsou. V `frontend/src` a `public` nebyla nalezena IndexedDB
fronta ani service worker. Existuje web manifest a localStorage pro přihlášení.
Implementovaná fronta používá localStorage; její warm-offline chování ověřuje POL-45.
Service worker, IndexedDB ani cold-offline reload nejsou dodané funkce.

## URL a souběh aplikací

| Původní cesta na www.polarita.cz / polarita.cz | Cíl na https://namornici.online |
|---|---|
| `/dovolena/` | `/` |
| `/mapa/` | `/mapa/` |
| `/kalendar-kontakty/` | `/kalendar-kontakty/` |
| `/recko-lefkada-2026/` | `/recko-lefkada-2026/` |
| `/karibik-2025/` | `/karibik-2025/` |
| `/recko-2024/` | `/recko-2024/` |
| `/kanarske-ostrovy-2024/` | `/kanarske-ostrovy-2024/` |
| `/kapverdy-2024/` | `/kapverdy-2024/` |
| `/thajsko-2023/` | `/thajsko-2023/` |
| `/chorvatsko-2023/` | `/chorvatsko-2023/` |
| `/karibik-2022/` | `/karibik-2022/` |
| `/chorvatsko-2021/` | `/chorvatsko-2021/` |
| `/italie-2021/` | `/italie-2021/` |
| `/recko-2020/` | `/recko-2020/` |
| `/holandsko-2019/` | `/holandsko-2019/` |

Obě varianty každé staré cesty mají konkrétní 301, query se zahazuje a odpověď nastavuje `Referrer-Policy: no-referrer`.
Strojový zdroj: `deploy/namornici/legacy-redirects.json`; návrh pravidel
`legacy-redirects.caddy` byl testován pouze v dočasném místním Caddy procesu
s vypnutým admin rozhraním. Nedošlo ke změně skutečného Caddyfile.

Živý deník používá **stejnou doménu** pod `/denik` (vstup `/denik/` Next
normalizuje 308). Next `basePath=/denik` automaticky řeší Link/router a `_next`
assety. `src/lib/paths.ts` doplňuje prefix pro fetch, upload, export, browserové
přesměrování a manifest. Sdílecí odkaz používá aktuální origin místo pevné
Tailscale IP. Manifest má relativní `start_url` a `scope`; chybějící ikony se
neinzerují. Installability a offline chování nejsou přejaté.

Budoucí doménová proxy má předat `/denik` a `/denik/*` **beze stripování prefixu**
na deník; ostatní cesty na Astro. Next přepisuje `/denik/api/*` na interní
`http://api:8000/api/*`. API nemá host port. Není nutná čtvrtá doména.
`PUBLIC_SITE_URL=https://namornici.online` se drží při buildu i běhu webu.

## Autorizace a syntetická data

- Veřejné zápisy vyžadují `Logbook.is_public is True`; soukromé vracejí 403,
  neexistující 404. Veřejný seznam byl přesunut před dynamickou UUID cestu.
- Přihlášené čtení deníku, entries, GPS a PDF/CSV/GPX vyžaduje vlastníka lodi
  nebo `CrewMember.user_id`. Cizí účet je odmítnut i u veřejné plavby na
  přihlášeném endpointu; veřejné čtení má vlastní výslovné cesty.
- Zápis entries a GPS ověřuje členství; cizí účet nemůže aktualizovat/mazat
  entry ani podstrčit cizí loď. `logbook_id` v těle nepřesměruje editaci.
- Zavření a vytvoření deníku pod cizí lodí je omezené na vlastníka. Deník bez
  dohledatelného vlastníka se pro soukromé čtení nepovažuje za obecně přístupný;
  nové deníky vyžadují vlastní loď. Historická data se nemigrovala.
- GPS model neobsahuje logbook ID. Veřejná cesta je nyní
  `/api/v1/gps/public/logbook/{id}`: vyžaduje začátek plavby, omezuje časové okno
  a vylučuje body překryté soukromou plavbou stejné lodi. Neurčitě datovaná
  soukromá plavba blokuje její časový rozsah. Chybějící veřejný začátek → 409.
  Stará `/gps/public/vessel/{id}` vyžaduje explicitní `logbook_id`; bez něj 422.
- Refresh JWT není přijat jako access JWT. Synteticky ověřeno přihlášení,
  obnova tokenu, soukromé exporty a healthcheck.

Test DB vzniká v `TemporaryDirectory`, připojení se nastaví před importem app.
Externí httpx volání jsou v HTTP testech zakázána mockem; AI ani počasí se
nevolá. Skutečné účty, loď ani provozní DB nebyly čteny. Testy nepokrývají úplný
objektový audit dalších routerů (documents, crew, watches, cashbox atd.).
Tyto části vyžadují širší bezpečnostní přejímku před veřejným provozem.

## Build a běhový kontrakt

Jediný kandidátní manifest: `deploy/namornici/compose.yaml`; build context kořen
repozitáře. Všechny role deklarují `platform: linux/arm64`. Base image indexy jsou
připnuté digestem v Dockerfiles a `base-images.json`; při přípravě byl v registru
ověřen ARM64 manifest. Samotné Docker buildy a běh nebyly v této fázi spuštěny.

| Role / kontejner | Dockerfile | Entrypoint | Datový/host přístup |
|---|---|---|---|
| web / `polarita-dovolena-app` | `web/Dockerfile` | `node dist/server/entry.mjs` | loopback → 3030 |
| denik / `polarita-logbook-app` | `deploy/namornici/Dockerfile.denik` | `node server.js` | loopback → 3031 |
| api / `polarita-logbook-api` | `deploy/namornici/Dockerfile.api` | `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-access-log` | pouze interní síť `data` |

Každá role: UID/GID `1000:1000`, `cap_drop ALL`, `no-new-privileges`, read-only
root, 1 CPU, 768 MiB, pids 128, rotace json-file 10m × 3, restart on-failure:3.
Datová síť je `internal: true`. SQLite je soubor `/app/data/logbook.sqlite`,
nikoli další DB server; Redis/PostGIS/MinIO nejsou pro ověřený základ potřeba.
Změna na PostgreSQL by vyžadovala samostatně ověřený driver a případně PostGIS.
Žádný socket Dockeru nebo hostitelské TPM se nemountuje.

Reprodukce: oba Node projekty používají `npm ci` a lockfile, Python
`requirements.lock` má všechny verze i SHA-256. Wheels a `node_modules` vznikají
v ARM64 build stage, nekopírují se z hostitele. Next build má 1 worker.
Sparrow je volitelný a vypnutý (původní závislost `neo4j` chybí v requirements);
Telegram je výslovně vypnutý, aby start kandidáta nic neodeslal. Kód zůstává
zachovaný; zapnutí vyžaduje vlastní přejímku. AI je vypnutá a nemá klíče.

Jediný povinný runtime secret je JWT:
`SECRET_KEY_FILE=/run/secrets/jwt_secret`, zdroj
`${LOGBOOK_RUNTIME_ROOT}/secrets/jwt_secret`, vlastník 1000:1000 a 0400/0600.
`REQUIRE_FILE_SECRETS=true` odmítne start bez platného souboru min. 32 znaků.
Skutečný backend nazývá AI klíč `GOOGLE_API_KEY`; budoucí Gemini integrace má
`GOOGLE_API_KEY_FILE` na chráněný runtime mount, nikoli `GEMINI_API_KEY` v `.env`.
V kandidátu se žádný AI klíč nepředává. Dříve verzované vývojové certifikáty byly v POL-45 odstraněny ze zdrojového
stromu. `.gitignore` i `.dockerignore` vylučují lokální TLS materiál; stará
historie nebyla přepsána. Není tím tvrzena rotace produkčních klíčů.

### Přesný minimální krok správce

Použít finální source SHA uvedený v dokumentu `kandidat-namornici` u úkolu,
nikoli pohyblivé `main`. Ověřit tree/SHA a manifest. Správce v rámci svého
oprávněného izolovaného postupu připraví **nové syntetické** mounty data/uploads/
storage a secrets pod dedikovaným `/run/pol31-namornici-<SHA>`, UID/GID 1000:1000,
adresáře 0700, syntetický náhodný JWT soubor 0400. Žádná produkční DB či klíč.
Bind mounty mají `create_host_path: false`; chybějící provisioning se neschová.

Porty 3030/3031 byly při přípravě bez listeneru, ale nejsou rezervované ani
přidělené. Správce je před během znovu ověří (`ss -ltn`) a vybere nekolidující
loopback porty v povoleném rozsahu; respektuje souběžný provoz Paperclipu a e-shopu.
Proměnné níže jsou povinné bez výchozích portů:

```sh
export CANDIDATE_TAG=<odevzdane-source-SHA>
export LOGBOOK_RUNTIME_ROOT=/run/pol31-namornici-<odevzdane-source-SHA>
export WEB_LOOPBACK_PORT=<overeny-volny-port>
export DENIK_LOOPBACK_PORT=<jiny-overeny-volny-port>
export COMPOSE_PARALLEL_LIMIT=1

docker compose -f deploy/namornici/compose.yaml config --quiet
docker compose --progress plain -f deploy/namornici/compose.yaml build api
docker compose --progress plain -f deploy/namornici/compose.yaml build web
docker compose --progress plain -f deploy/namornici/compose.yaml build denik
docker compose -f deploy/namornici/compose.yaml up -d
```

Přejímka správce: tři healthchecks, skutečné image ID/RepoDigest a ARM64,
UID/capabilities/read-only/logging, API bez publikovaného portu, všech 15 webových
URL, assety/robots/sitemap, kanonické 301; `/denik`, login a registrace pouze
syntetického účtu, end-to-end proxy `/denik/api/v1/auth/...`, syntetická
veřejná/soukromá matice včetně GPS a exportů. Ověřit persistence přes restart a
restore syntetické DB. Potom ukončit pouze tento Compose projekt a uklidit pouze
jeho syntetické mounty/secrets dle provozního postupu; žádný globální prune,
`down -v` na cizím projektu nebo zastavování ostatních služeb.

## Historické nativní ověření původní přípravy (před POL-34)

31. 10. 2026 na Děčín ARM64, Python 3.12 v task venv, Node 24.22.1:

- Astro `npm ci` + build, 15/15 HTML canonical/metadat + sitemap PASS.
- Obsahové hashe a lokální odkazy/assety, 12 video ID a absence vymyšlené trasy
  Řecko 2020 PASS. HTTP 15 stránek + 5 podpůrných URL a obě 301 homepage PASS.
- Návrh 30 redirectů: 60 místních HTTP požadavků (s query/bez) PASS.
- Next `npm ci` + production build, TypeScript PASS; standalone HTTP smoke
  `/denik`, login, register, deník a veřejný shell, JS/CSS a manifest PASS.
  API rewrite je ověřen v build manifestu; cross-container spojení zbývá správci.
- `backend/tests`: 10 syntetických testů PASS (parametrická matice rozšiřuje
  scénáře); `test_wind_barb.py` PASS. Runtime závislosti synchronizované z
  hashovaného locku; pytest je pouze task test dependency.
- Compose `config --quiet`, Caddy adaptace a `git diff --check` PASS.

Bez browserové vizuální přejímky, skutečného Docker buildu/restartu/restore,
veřejného DNS/TLS auditu, funkčního offline testu a volání externích služeb.
Původní Sparrow/handshake skripty nebyly spuštěny: vyžadují grafovou službu a
nejsou izolovanými testy tohoto kontraktu. Nativní Node 24 není pinovaný Node 22
z Dockerfile; skutečný image build je proto nutná samostatná přejímka.

`npm audit --omit=dev` nad frontend lockem: **3 critical, 1 high** (Next,
MapLibre/react-map-gl, PostCSS). Jde o zděděné závislosti; tento kandidát je
neaktualizuje plošně. Tyto nálezy řeší novější [bezpečnostní opravy](namornici-security-fixes.md);
nejde o aktuální audit opraveného kandidáta. Report netvrdí produkční bezpečnost.

## Budoucí nasazení a rollback

Po izolované přejímce a vyřešení bezpečnostních nálezů připravit konkrétní kartu
pro vlastníka: přesné SHA a image digests, vybrané loopback porty, zálohovanou
konfiguraci proxy, rozsah jachtařských 301 a plán práce se skutečnými daty.
Až schválený krok smí měnit doménovou proxy/DNS a připojovat skutečné DB.
Starý WordPress a historický web zůstanou do té doby nedotčené.

Rollback veřejného kroku musí obnovit předchozí proxy konfiguraci a předchozí
image digest; DB změny se nesmí vracet pouhým starším obrazem. Před datovým krokem
je nutná samostatná konzistentní záloha a ověřená obnova. Tento kandidát žádnou
produkční migraci DB neprovádí. U izolovaného testu stačí ukončit jeho vlastní
Compose projekt a odstranit pouze jeho syntetická data podle schváleného postupu.
