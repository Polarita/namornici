# Jachty a plachty — namornici.online

Převzatý jachtařský web v existujícím `Polarita/logbook`. Původní aplikace deníku
zůstává v `backend/` a `frontend/`; nevzniká nový repozitář ani projekt Dovolené.

Zdroj: `Polarita/polarita`, větev `www-polarita-ux-2026-10-06`, commit
`61fb68a49c3044511513c8a49698f394707b7c49`, podstrom `chats/Dovolena/`.
`UPSTREAM.json` zachycuje SHA-256 původních souborů a cílové cesty. HTML kronik,
veřejný snapshot Sophia a oba místní assety jsou převzaté beze změny.
Nečte se skutečná DB deníku; historická GPS se nedoplňují.

Změny proti zdroji: navigace na `/denik/`, serverový výstup Astro s explicitním
prerenderem 15 stránek, `trailingSlash: ignore` pro přímé kanonické 301 obou variant
`/dovolena`, build přes `npm ci` a vlastní testy. Canonical a sitemap zachovávají
koncové lomítko bez ohledu na přijatou vstupní variantu.

```sh
cd web/astro-dovolena
npm ci --no-audit --no-fund
npm run build
cd ../..
mkdir -p .task-results
python3 web/test_astro_dovolena.py
python3 web/test_content.py
python3 web/test_http.py
python3 web/test_redirects.py
```

`asset-inventory.json` je inventář URL ze sestavených stránek, nikoli důkaz
funkčnosti externích serverů. Dva místní assety jsou v `public/assets/` a CSS
sestavuje Astro. Externí kalendář, videa, Windy a mapové podklady zůstávají
externími službami. Testy nestahují jejich obsah ani mapové dlaždice.

Úplné mapování 15 starých cest (30 variant s/bez lomítka) je v
`deploy/namornici/legacy-redirects.json`. Doprovodný soubor `.caddy` je pouze
návrh pro správce starého webu; tento projekt jej nenasazuje do `polarita.cz`.

Běhový kontrakt a omezení: [docs/namornici-candidate.md](../docs/namornici-candidate.md).
