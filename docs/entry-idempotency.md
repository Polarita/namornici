# Opakování tvorby zápisu a mobilní navigace (POL-57)

Navazuje na zdroj PR #3 `22a981e42953528945158ab7f578a05bd165cc08`, tree
`1231ccb201798cafd2bc61515bc48193c3126010`. POL-49 zůstává historická přejímka
FAIL. Tento vývoj nemění Compose, hardening, `api:8000`, DNS ani produkční služby.
Konkrétní nový SHA/tree a skutečné výsledky jsou v
[produktove-opravy / POL-57](https://paperclip.polarita.cz/POL/issues/POL-57#document-produktove-opravy).

## HTTP kontrakt

Pouze `POST /api/v1/entries/logbook/{logbook_id}` přijímá volitelný
`Idempotency-Key`: malými písmeny zapsané UUIDv4, přesně 36 znaků.
Autentizace a oprávnění cílového deníku/lodi se kontrolují před každým lookupem,
včetně opakování. ID v těle musí odpovídat cestě. Klíč není autorizace.
Scope je trojice **přihlášený uživatel + deník + klíč**. Stejný klíč jiného
oprávněného uživatele nebo deníku je jiná operace; cizí deník odmítne 403,
neexistující 404, anonymní požadavek 401. Neplatný klíč/ID/tělo vrací 422.

Normalizovaný vstup Pydantic schématu (včetně výchozích hodnot, bez duplicitního
ID deníku) má SHA256 s prefixem `entry-create-v1:`. Čas se převádí na UTC;
čas bez zóny se pro tento kontrakt vykládá jako UTC. Pole bez hodnoty a explicitní
`null` jsou shodná, pořadí JSON nerozhoduje. Čas se při retry negeneruje znovu.

- První přijetí: 201 a zápis + potvrzení klíče v jediné transakci.
- Shodný obsah/klíč: 201 a stejné ID; další zápis nevznikne.
- Změněný obsah/klíč: 409; původní zápis se nepřepíše.
- Později smazaný zápis: 410; potvrzení zůstává jako tombstone.
- Později upravený zápis: vrací se původní identita v aktuálním stavu. Klíč
  nadále porovnává původní create vstup, nikoli upravený řádek.

Databázový složený primární klíč `entry_create_receipts` rozhoduje souběh i mezi
procesy. Prohrávající transakce odstraní svůj provizorní zápis rollbackem a
načte potvrzení vítěze. API proces nepoužívá paměťovou mapu. Starší klient bez
hlavičky zůstává kompatibilní: každý POST může vytvořit nový zápis. Jeho starší
nejisté pokusy nelze zpětně deduplikovat. Potvrzení se automaticky nepromazávají.

## Online a warm-offline klient

Formulář nejprve ověří explicitní deník a loď. Před prvním online POST uloží
jednu operaci do `offline_log_entries`: stávající `{id,logbookId,payload,token}`
plus `requestKey`. Totéž dělá otevřený offline formulář. U nových operací je
`id == requestKey`; starší položky dostanou samostatné stabilní UUID před prvním
asynchronním pokusem. Historické `id` zůstává zachováno. Obsah je snapshot
formuláře včetně času, nikoli nově načtené předvolby nebo AI výsledek při retry.

Po potvrzení API se odebere pouze tato položka z čerstvě načtené fronty;
souběžně přidaná položka zůstane. Transportní chyba zachová identitu i obsah
pro retry/reload. HTTP chyba při přímém online uložení zůstává viditelnou chybou
a odebere nově připravenou položku; zejména 503 není offline úspěch.

Ve frontě 4xx včetně 409/410 uloží `blockedStatus`; další automatické pokusy tuto
položku přeskočí. Deník i mapa zobrazí upozornění na nutnou ruční kontrolu.
Položka zůstane lokálně pro řešení s uživatelem; nepřegenerovávat klíč, nemazat
frontu ani neposílat původní obsah automaticky jako nový zápis. Při 409 je nutné
porovnat zamýšlený obsah s původní operací; při 401/403 vyřešit přihlášení a
oprávnění, teprve pak výslovně obnovit pokus. Záznamy vytvořené offline mají
pořád serverovou kontrolu oprávnění až při skutečném POST.

Single-flight je omezený na jednu kartu. Server chrání stejnou logickou operaci
se stejným klíčem i po restartu; různé klíče znamenají různé úmyslné operace.
Nejde o obecnou exactly-once garanci. localStorage nemá mezi kartami transakce;
více zařízení, nové operace ve více kartách, pád před lokálním uložením,
service worker, IndexedDB ani cold-offline reload nejsou tímto dodány.
Starý token ve frontě zůstává citlivým lokálním stavem; nesdílet storage dumpy
ani payloady/tokeny/klíče skutečných uživatelů v důkazech či logu.

## Aditivní upgrade existující SQLite

Nová tabulka má sloupce `user_id`, `logbook_id`, `request_key` (složený PK),
`request_hash`, `entry_id`, `created_at`. Žádné existující sloupce/řádky se nemění.
Vazby záměrně nemají mazací cascade: smazání nesmí obnovit použitelnost klíče.
Stávající startup `Base.metadata.create_all` umí tabulku přidat. Pro explicitní
řízený upgrade existuje samostatný příkaz bez importu `app.main`, seedování či
startu integrací. Odmítne chybějící soubor a DB bez tabulky `log_entries`.

Následující je **postup pro budoucí schválenou migraci**, nikoli provedená
produkční migrace:

1. Zastavit všechny writery a konzistentně zálohovat SQLite přes backup API;
   uložit původní image/source identitu a manifest zálohy. Tajemství ponechat
   na chráněných runtime mountech. Ověřit obnovu do nového prázdného umístění.
2. Na kopii zálohy použít nový zdroj a jeho zamčené Python závislosti:
   `cd backend` a `python -m app.migrations.entry_create_receipts /absolute/path/to/copy.sqlite`.
   Stejný příkaz je opakovatelný; pouze vytvoří novou tabulku a ověří integritu.
3. Porovnat původní ID, počty a obsah starých záznamů. Ověřit složený PK,
   `PRAGMA integrity_check`, stejné HTTP opakování a 409 bez přepsání obsahu.
4. Teprve v samostatně schváleném postupu aplikovat na cílovou DB, spustit nový
   backend před novým klientem a zopakovat syntetický kontrakt. Starý backend
   hlavičku ignoruje; nový klient se starým backendem nemá tuto garanci.

Test `test_old_schema_upgrade_keeps_rows_and_constraints` vytváří staré
syntetické schéma bez nové tabulky, uloží původní zápis, provede skutečný příkaz
dvakrát a ověří totožné ID/obsah/count1 i integritu. Živá DB se k testu nečte.

Rollback aplikace může ponechat aditivní tabulku, ale stará API revize nebude
idempotenci respektovat. Před rollbackem zastavit nové klienty/fronty a writery;
nejde o bezpečné pouhé přepnutí image při běžících retry. Tabulku neodstraňovat
ani neobnovovat odděleně od zápisů. Restore musí vrátit **celý konzistentní DB
soubor včetně potvrzení/tombstones**. Po obnově nejdříve nový backend, nová HTTP
autentizace a retry známého syntetického klíče -> stejné ID/count1, poté teprve
obnovení synchronizace klientů. Obnova stavu před commitem může legitimně
odstranit i potvrzení; není to garance zachování dat novějších než záloha.

## Mobilní navigace a nezávislá reprodukce

Navbar používá sémantické `nav` s názvy Hlavní navigace / Mobilní navigace.
Mobilní řádek se zalamuje (`flex-wrap`, mezery, min. výška položky 44 px),
neskrývá obsah a nepoužívá horizontální scroll. Sedm dosavadních cílů zůstává
přímými odkazy; rozbalovací menu a nové focus/close interakce nejsou zavedeny.

[Browser runner a testy](../frontend/tests/README.md) vytvářejí vlastní účty,
SQLite, JWT i syntetické dlaždice, blokují externí browser/API síť a po sobě
uklízejí. Ve 360/390/1440×844 měří skutečně viditelnou navigaci i její položky,
aktivují všech sedm odkazů a kontrolují map zoom i formulář. Lost-response test
použije skutečné `route.fetch`, ověří 201 + HTTP + SQL commit a teprve potom
odpověď browseru přeruší. Po restartu vlastního API a reloadu fronty musí retry
vrátit stejné ID a count1. Samostatná HTTP matice zkouší souběh, konflikt,
odlišné klíče i cizí přístup. Screenshoty a sanitizovaný report patří k POL-57.
Nový Docker/start/restore/monitoring musí správce převzít samostatně; starých
314 runtime kontrol z POL-49 není novým tímto tvrzeným PASS.
