'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import Navbar from '@/components/Navbar';

export default function HelpPage() {
  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  if (!mounted) {
    return <div className="min-h-screen bg-[#08090a]" />;
  }

  return (
    <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] font-sans selection:bg-[#5e6ad2]/30 selection:text-white">
      <Navbar />
      <header className="bg-[#0f1011] border-b border-white/[0.05] px-6 py-4 sticky top-0 z-50 backdrop-blur-md bg-opacity-80">
        <div className="flex items-center justify-between max-w-4xl mx-auto">
          <Link href="/" className="flex items-center gap-2.5 text-decoration-none group">
            <div className="w-6 h-6 bg-gradient-to-br from-[#5e6ad2] to-[#7170ff] rounded-md flex items-center justify-center text-xs font-semibold text-white shadow-md shadow-[#5e6ad2]/10 group-hover:scale-105 transition">⚓</div>
            <h1 className="text-sm font-semibold tracking-tight text-[#f7f8f8]">LOGBOOK</h1>
          </Link>
          <nav className="flex items-center gap-1 flex-wrap">
            <Link href="/" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">Nástěnka</Link>
            {token && (
              <>
                <Link href="/logbook" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">Deník</Link>
                <Link href="/map" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">Mapa</Link>
                <Link href="/routes" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">Plánovač tras</Link>
                <Link href="/studio" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">AI Studio</Link>
                <Link href="/settings" className="text-xs font-medium text-[#8a8f98] hover:text-[#f7f8f8] px-3 py-2 rounded-md hover:bg-white/[0.04] transition">Nastavení</Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <main className="p-6 max-w-4xl mx-auto pt-10 pb-20">
        <div className="mb-8 border-b border-white/[0.05] pb-6">
          <h2 className="text-3xl font-medium tracking-tight text-[#f7f8f8]">⚓ Uživatelský průvodce a nápověda</h2>
          <p className="text-sm text-[#8a8f98] mt-1.5">
            Jak nastavit lodní deník, plánovat plachetnicové trasy s ORC polárami, používat hloubkové mapy, GPS sledování a Njořðr AI.
          </p>
        </div>

        <div className="space-y-10">
          {/* Section 1: Accounts, security & registration */}
          <section className="bg-white/[0.01] border border-white/[0.05] rounded-xl p-6">
            <h3 className="text-lg font-semibold text-white mb-3 flex items-center gap-2">
              <span>🔐</span> Účty, bezpečnost a registrace
            </h3>
            <p className="text-sm text-[#8a8f98] leading-relaxed mb-3">
              Logbook je od základu navržený jako <strong>multi-tenantní platforma</strong> — každý kapitán má vlastní plavidla, posádky, deníky a naplánované trasy chráněné JWT autentizací a oprávněními.
            </p>
            <p className="text-sm text-[#8a8f98] leading-relaxed">
              Z bezpečnostních důvodů a ochrany AI kvóty je <strong>veřejná registrace ve výchozím stavu uzamčena</strong>. První kapitánský účet lze založit v prázdné databázi přes jednorázový bootstrap a další členy přidat pouze s platným pozvánkovým kódem (<code className="font-mono-custom text-xs bg-white/[0.05] px-1 py-0.5 rounded text-[#7170ff]">REGISTRATION_INVITE_CODE_FILE</code>).
            </p>
          </section>

          {/* Section 2: Quick start (4 steps) */}
          <section className="space-y-5">
            <h3 className="text-xl font-medium text-white">🚀 Rychlý start: 4 kroky k vyplutí</h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <Link href="/vessels" className="bg-[#0f1011] border border-white/[0.05] hover:border-[#5e6ad2]/40 rounded-lg p-5 transition block">
                <span className="text-2xl mb-3 block">1️⃣</span>
                <h4 className="text-sm font-semibold text-white mb-2">Plavidla</h4>
                <p className="text-xs text-[#8a8f98] leading-relaxed">
                  Přidejte svou loď (název, typ, rozměry a ponor) v sekci <strong>Plavidla</strong>.
                </p>
              </Link>

              <Link href="/logbook" className="bg-[#0f1011] border border-white/[0.05] hover:border-[#5e6ad2]/40 rounded-lg p-5 transition block">
                <span className="text-2xl mb-3 block">2️⃣</span>
                <h4 className="text-sm font-semibold text-white mb-2">Deník plavby</h4>
                <p className="text-xs text-[#8a8f98] leading-relaxed">
                  Založte aktivní knihu plavby s výchozím a cílovým přístavem v sekci <strong>Deník</strong>.
                </p>
              </Link>

              <Link href="/routes" className="bg-[#0f1011] border border-white/[0.05] hover:border-[#5e6ad2]/40 rounded-lg p-5 transition block">
                <span className="text-2xl mb-3 block">3️⃣</span>
                <h4 className="text-sm font-semibold text-white mb-2">Plánovač tras</h4>
                <p className="text-xs text-[#8a8f98] leading-relaxed">
                  Naplánujte trasu s vyhýbáním pevnině, ORC polárami a výběrem času vyplutí v <strong>/routes</strong>.
                </p>
              </Link>

              <Link href="/map" className="bg-[#0f1011] border border-white/[0.05] hover:border-[#5e6ad2]/40 rounded-lg p-5 transition block">
                <span className="text-2xl mb-3 block">4️⃣</span>
                <h4 className="text-sm font-semibold text-white mb-2">Živá mapa</h4>
                <p className="text-xs text-[#8a8f98] leading-relaxed">
                  Sledujte aktuální polohu, naplánovanou trasu, EXIF fotky a počasí na <strong>/map</strong>.
                </p>
              </Link>
            </div>
          </section>

          {/* Section 3: Route Planner & Weather Routing */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">🧭 Plánovač tras &amp; Plachetnicový Weather Routing (<Link href="/routes" className="text-[#7170ff] hover:underline">/routes</Link>)</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-6 space-y-4">
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Modulární plánovač využívá <strong>3 nezávislé routing motory</strong> běžící v oddělených Podman kontejnerech:
              </p>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-4">
                  <h4 className="text-sm font-semibold text-cyan-300 mb-1.5">Globální autorouter (asw)</h4>
                  <p className="text-xs text-[#8a8f98] leading-relaxed">
                    Open-source engine <strong>auto-sea-way/asw</strong> nad globálním OSM H3 grafem automaticky obchází ostrovy, pobřeží i úžiny po celém světě.
                  </p>
                </div>
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-4">
                  <h4 className="text-sm font-semibold text-emerald-300 mb-1.5">Weather Router (Tacktician)</h4>
                  <p className="text-xs text-[#8a8f98] leading-relaxed">
                    Optimalizace trasy podle předpovědi větru (Open-Meteo), databáze <strong>7 381 ORC polár</strong>, ponoru/hloubek (EMODnet/OSM 40 m mesh), penalizace za obrat (tack penalty), prahu motoru, polar pace % a Comfort Indexu.
                  </p>
                </div>
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-4">
                  <h4 className="text-sm font-semibold text-slate-200 mb-1.5">Ruční loxodroma</h4>
                  <p className="text-xs text-[#8a8f98] leading-relaxed">
                    Rychlé přímé trasování mezi waypointy s výpočtem vzdáleností (NM), kurzů (°) a ETA bez závislosti na externím motoru.
                  </p>
                </div>
              </div>
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2 pt-1">
                <li><strong>Best Departure:</strong> porovnání více oken vyplutí podle času plavby, vzdálenosti, počtu obratů a Comfort Indexu.</li>
                <li><strong>GPX 1.1 Import/Export:</strong> bezpečný přenos naplánovaných tras do chartplotterů a navigačních aplikací i zpět.</li>
                <li><strong>Njořðr AI analýza trasy:</strong> vyhodnocení větru, nárazů, vln a směru plavby po jednotlivých waypointech.</li>
              </ul>
            </div>
          </section>

          {/* Section 4: Depth charts, GPS, EXIF & Replay */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">🗺️ Hloubkové mapy, GPS body, EXIF fotky a Replay (<Link href="/map" className="text-[#7170ff] hover:underline">/map</Link>)</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Sdílené mapové styly v MapLibre GL umožňují přepínat mezi <strong>5 vrstvami</strong>:
              </p>
              <div className="flex flex-wrap gap-2 text-[11px]">
                <span className="px-2.5 py-1 rounded-full bg-cyan-950/50 border border-cyan-700/40 text-cyan-200">OpenWaters Seamap (vektorové hloubky)</span>
                <span className="px-2.5 py-1 rounded-full bg-blue-950/50 border border-blue-700/40 text-blue-200">EMODnet Bathymetry</span>
                <span className="px-2.5 py-1 rounded-full bg-indigo-950/50 border border-indigo-700/40 text-indigo-200">OpenSeaMap</span>
                <span className="px-2.5 py-1 rounded-full bg-emerald-950/50 border border-emerald-700/40 text-emerald-200">Esri Satelit</span>
                <span className="px-2.5 py-1 rounded-full bg-slate-800 border border-slate-600 text-slate-200">OpenStreetMap</span>
              </div>
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2 pt-2">
                <li><strong>Správa GPS bodů:</strong> kliknutím do mapy přidáte bod s přesnými souřadnicemi (<code className="font-mono-custom text-xs bg-white/[0.05] px-1 py-0.5 rounded text-[#7170ff]">step="any"</code>) a z panelu historie můžete body mazat.</li>
                <li><strong>Překryv plánované trasy:</strong> aktivní naplánovaná trasa z <code className="font-mono-custom text-xs bg-white/[0.05] px-1 py-0.5 rounded text-[#7170ff]">/routes</code> se zobrazuje přímo přes mapu plavby i na veřejné stránce plavby.</li>
                <li><strong>Filmový 60fps Replay &amp; segmenty Moře/Souš:</strong> plynulá animace rostoucí trasy (<code>1×–60×</code>), barevné rozlišení plachty / motor / kotva / výlet na břehu, Follow Cam a Story karta s fotkami, videi a zápisy v čase.</li>
                <li><strong>Fotky, videa, kamery &amp; drony:</strong> hromadný Drag &amp; Drop upload (<code>JPEG/PNG/WEBP</code>, <code>MP4/MOV/WEBM</code>, DJI <code>.SRT</code>), zmenšení v prohlížeči na <code>1600 px</code> se zachováním EXIF GPS, offline fronta v IndexedDB, <strong>Web Share Target</strong> (Sdílet z Galerie telefonu), extrakce <code>EXIF / ISO 6709 / DJI .SRT / GoPro GPMF</code> a automatické doplnění GPS podle času z trasy lodě (<code>time-matching</code>).</li>
                <li><strong>Exporty a sdílení:</strong> PDF deník, GPX trasa, CSV export a veřejný Live Tracking odkaz bez nutnosti přihlášení.</li>
              </ul>
            </div>
          </section>

          {/* Section 5: Live tracking & telemetry */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">📡 Živé sledování polohy a telemetrie</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Konfiguraci trackerů najdete u detailu plavidla / na mapě. Aplikace podporuje přímý ingest přes token bez nutnosti třetích stran:
              </p>
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2">
                <li><strong>OwnTracks &amp; OsmAnd:</strong> nativní mobilní aplikace pro nepřetržitý přenos GPS bodů.</li>
                <li><strong>Signal K:</strong> palubní telemetrie (vítr, hloubka, tlak, teplota, motohodiny, palivo, napětí baterie).</li>
                <li><strong>Garmin inReach KML poller:</strong> periodické načítání satelitní polohy ze sdíleného KML odkazu.</li>
                <li><strong>Polarita HW Trackery (<code>logbook-iot-gateway</code>, Teltonika Codec 8 / 8E):</strong> přímý binární TCP vstup na portu <code>:5027</code> pro vodotěsné jednotky <strong>Teltonika FMC234 / FMM230 / Digital Matter Oyster3</strong> s 10letou 1NCE SIM. Zero-Touch párování přes IMEI a jednorázový QR claim kód (<code>polarita://claim</code>); živě přenáší napětí baterií, stav motoru (<code>UNDERWAY_MOTOR</code> vs <code>SAIL</code>), alarm bilge pumpy i BLE teplotu/vlhkost.</li>
                <li><strong>SSE live stream &amp; Auto-State Machine (Voda vs. Souš):</strong> živé aktualizace na mapě i veřejném widgetu a automatické přepínání stavů <code className="font-mono-custom text-[11px] bg-white/[0.05] px-1.5 py-0.5 rounded text-[#7170ff]">MOORED</code>, <code className="font-mono-custom text-[11px] bg-white/[0.05] px-1.5 py-0.5 rounded text-[#7170ff]">ANCHORED</code>, <code className="font-mono-custom text-[11px] bg-white/[0.05] px-1.5 py-0.5 rounded text-[#7170ff]">UNDERWAY_SAIL</code>, <code className="font-mono-custom text-[11px] bg-white/[0.05] px-1.5 py-0.5 rounded text-[#7170ff]">UNDERWAY_MOTOR</code> i výletu na pevnině <code className="font-mono-custom text-[11px] bg-white/[0.05] px-1.5 py-0.5 rounded text-orange-300">ASHORE</code> (40 m hloubkový mesh + výjimka mariny; výlety po břehu se měří zvlášť v km a nezkreslují NM lodi).</li>
              </ul>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 space-y-1">
                  <div className="text-xs font-semibold text-white">🤖 Android</div>
                  <p className="text-[11px] text-[#8a8f98] leading-relaxed">
                    Doporučujeme open-source <strong>Traccar Client</strong> (OsmAnd + Foreground service + offline SQLite) nebo <strong>OwnTracks</strong> (<code>.otrc</code> profil / QR). Nastavte baterii na <em>Bez omezení</em>.
                  </p>
                </div>
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 space-y-1">
                  <div className="text-xs font-semibold text-white">🍎 iPhone (iOS)</div>
                  <p className="text-[11px] text-[#8a8f98] leading-relaxed">
                    <strong>Traccar Client</strong> nebo <strong>OwnTracks</strong> z App Store s QR kódem z <Link href="/map" className="text-[#7170ff] hover:underline">/map</Link>. Povolte polohu <em>Vždy</em>, <em>Přesná poloha</em> a <em>Aktualizace na pozadí</em>.
                  </p>
                </div>
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 space-y-1">
                  <div className="text-xs font-semibold text-white">🪟 Windows</div>
                  <p className="text-[11px] text-[#8a8f98] leading-relaxed">
                    Instalace jako PWA v Edge/Chrome (ikona na ploše, offline režim). Na navigačním stolku lze zapnout vestavěný vysílač polohy na <Link href="/map" className="text-[#7170ff] hover:underline">/map</Link> a hromadný import GPX/fotek.
                  </p>
                </div>
                <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 space-y-1">
                  <div className="text-xs font-semibold text-white">🐧 Linux / OpenPlotter</div>
                  <p className="text-[11px] text-[#8a8f98] leading-relaxed">
                    PWA v Chromium/Brave i přímé napojení lodního Raspberry Pi (<strong>OpenPlotter, OpenCPN, gpsd, Signal K</strong>) na endpoint <code>/api/v1/tracking/ingest/signalk</code>.
                  </p>
                </div>
              </div>
              <p className="text-xs text-slate-300 bg-cyan-950/30 border border-cyan-700/40 rounded p-3">
                🧭 <strong>Průvodce „Připojit telefon / PC za 30 s“</strong> s lokálně generovaným QR kódem a <code>.otrc</code> profilem najdete přímo na <Link href="/map" className="text-cyan-300 underline hover:text-cyan-200">/map</Link> → nastavení sledování lodě.
              </p>
              <p className="text-xs text-slate-400 bg-white/[0.02] border border-white/[0.06] rounded p-3">
                ℹ️ <em>Poznámka:</em> Telegram bot je v této produkční instanci záměrně vypnutý ve prospěch nativní PWA aplikace a přímých GPS/satelitních vstupů.
              </p>
            </div>
          </section>

          {/* Section 6: Local AI Njoror & Voice-to-Log */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">🤖 Njořðr AI asistent &amp; Hands-free hlasový zápis</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                AI funkce běží přes lokální host-side <strong>AI bridge</strong> s odděleným routováním modelů, ochranou kvót (rate-limit) a automatickým úklidem jednorázových konverzací:
              </p>
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2">
                <li><strong>Výchozí model (<code className="font-mono-custom text-[#7170ff]">gemini-helium-high</code>):</strong> hodinové zápisy, přechody stavů, GPS narace a hands-free hlasový přepis (audio převádí <code className="font-mono-custom text-[#7170ff]">ffmpeg</code> na 16 kHz mono WAV).</li>
                <li><strong>Komplexní model (<code className="font-mono-custom text-[#7170ff]">gemini-4-neon-high</code>):</strong> ranní Weather Briefing, večerní kronika, AI analýza naplánovaných tras a strukturovaná extrakce dokumentů.</li>
                <li><strong>Deterministický offline fallback:</strong> pokud AI bridge není dostupný, deník vygeneruje přehledný zápis z naměřených dat i bez internetu.</li>
                <li><strong>Živá diagnostika:</strong> stav AI bridge, přihlášení, <code className="font-mono-custom text-[#7170ff]">ffmpeg</code>, limitů i všech routing motorů můžete kdykoli zkontrolovat v sekci <Link href="/settings" className="text-[#7170ff] hover:underline">Nastavení (/settings)</Link>.</li>
              </ul>
            </div>
          </section>

          {/* Section 7: Public Creator Portal */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">🌍 Veřejný portál tvůrců (<code className="font-mono-custom text-sm text-[#7170ff]">/@handle</code>, RSS &amp; profily)</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2">
                <li><strong>Vlastní adresa profilu a cest:</strong> nastavte si svůj <code className="font-mono-custom text-[#7170ff]">@handle</code> v <Link href="/settings" className="text-[#7170ff] hover:underline">Nastavení</Link> a získejte přehlednou stránku <code className="font-mono-custom text-[#7170ff]">/@handle</code> i pěkné odkazy na jednotlivé plavby <code className="font-mono-custom text-[#7170ff]">/@handle/slug</code>.</li>
                <li><strong>3 úrovně viditelnosti:</strong> každá plavba může být <code className="font-mono-custom text-emerald-300">public</code> (na portálu a v RSS), <code className="font-mono-custom text-amber-300">unlisted</code> (jen s přímým odkazem) nebo <code className="font-mono-custom text-slate-300">private</code> (pouze pro vás a posádku).</li>
                <li><strong>Režim Námořník vs. Cestovatel &amp; vlastní logo/avatar:</strong> vyberte si zaměření profilu, nahrajte vlastní kapitánské logo/avatar (PNG/JPG/WEBP do 5 MB) a sdílejte odkazy na YouTube, Facebook, Instagram i web.</li>
                <li><strong>RSS 2.0 feed &amp; OpenGraph náhledy:</strong> každý veřejný profil automaticky nabízí RSS feed (<code className="font-mono-custom text-[#7170ff]">/api/v1/portal/u/handle/rss.xml</code> bez e-mailu a webhooků) a serverově generované OpenGraph náhledy pro Facebook/Messenger/WhatsApp.</li>
              </ul>
            </div>
          </section>

          {/* Section 8: Njoror AI Content Studio */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">📣 Njořðr AI Content Studio (<Link href="/studio" className="text-[#7170ff] hover:underline">/studio</Link>) &amp; MP4 Recap</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2">
                <li><strong>Návrhy pro sítě a web:</strong> automatické generování textů, titulků a hashtagů pro <strong>Facebook</strong>, <strong>Instagram</strong>, <strong>Článek</strong> i <strong>YouTube scénář</strong> z reálných zápisů a dat plavby (včetně offline deterministického fallbacku).</li>
                <li><strong>SSRF-chráněný Webhook export:</strong> hotový příspěvek lze jedním kliknutím odeslat na vlastní HTTPS webhook (Make, n8n, Discord); interní a privátní adresy (vč. Tailscale) jsou blokovány.</li>
                <li><strong>Lokální generátor MP4 Recap videa:</strong> vytvoření souhrnného MP4 videa z fotografií plavby přímo na serveru přes lokální <code className="font-mono-custom text-[#7170ff]">ffmpeg</code> ve formátu <strong>16:9</strong> (YouTube/web) nebo <strong>9:16</strong> (Reels/Shorts).</li>
              </ul>
            </div>
          </section>

          {/* Section 9: Cold-Offline PWA */}
          <section className="space-y-4">
            <h3 className="text-xl font-medium text-white">📶 Cold-Offline PWA režim</h3>
            <div className="bg-[#0f1011] border border-white/[0.05] rounded-lg p-5 space-y-3">
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Aplikace funguje jako plnohodnotná <strong>Progressive Web App (PWA)</strong> připravená na plavbu bez mobilního signálu:
              </p>
              <ul className="list-disc list-inside text-xs text-[#8a8f98] space-y-2">
                <li><strong>Service Worker (<code className="font-mono-custom text-[#7170ff]">sw.js</code>):</strong> ukládá klíčové obrazovky včetně <code className="font-mono-custom text-[#7170ff]">/routes</code> a mapových dlaždic (vč. EMODnet Bathymetry) do mezipaměti.</li>
                <li><strong>IndexedDB fronta:</strong> nové zápisy vytvořené offline se bezpečně uloží v zařízení a po obnovení spojení se automaticky odešlou na server.</li>
              </ul>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
