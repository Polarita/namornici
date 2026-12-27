'use client';

import { useEffect, useMemo, useState } from 'react';
import QRCode from 'qrcode';
import { VesselTrackerConfig } from '@/lib/api';

type PlatformId = 'android' | 'ios' | 'windows' | 'linux';
type MobileAppId = 'traccar' | 'owntracks';

interface TrackingOnboardingGuideProps {
  trackerConfig: VesselTrackerConfig;
  vesselName: string;
  revealedToken: string | null;
  onCopy: (text: string, label: string) => void;
  onRotateToken: () => void;
}

function slugifyDeviceId(name: string): string {
  const cleaned = name
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return (cleaned || 'lod').slice(0, 24);
}

function utf8ToBase64(input: string): string {
  const bytes = new TextEncoder().encode(input);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

const PLATFORMS: { id: PlatformId; label: string; icon: string }[] = [
  { id: 'android', label: 'Android', icon: '🤖' },
  { id: 'ios', label: 'iPhone', icon: '🍎' },
  { id: 'windows', label: 'Windows', icon: '🪟' },
  { id: 'linux', label: 'Linux', icon: '🐧' },
];

export default function TrackingOnboardingGuide({
  trackerConfig,
  vesselName,
  revealedToken,
  onCopy,
  onRotateToken,
}: TrackingOnboardingGuideProps) {
  const [platform, setPlatform] = useState<PlatformId>('android');
  const [mobileApp, setMobileApp] = useState<MobileAppId>('traccar');
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [qrError, setQrError] = useState<string | null>(null);

  const deviceSlug = useMemo(() => slugifyDeviceId(vesselName || 'lod'), [vesselName]);

  const owntracksConfigJson = useMemo(() => {
    if (!revealedToken) return null;
    return JSON.stringify(
      {
        _type: 'configuration',
        mode: 3,
        url: trackerConfig.owntracks_url,
        auth: true,
        username: 'logbook',
        password: revealedToken,
        deviceId: deviceSlug,
        tid: 'LB',
        monitoring: 1,
        locatorInterval: 60,
        locatorDisplacement: 50,
      },
      null,
      2,
    );
  }, [revealedToken, trackerConfig.owntracks_url, deviceSlug]);

  const qrPayload = useMemo(() => {
    if (platform !== 'android' && platform !== 'ios') return null;
    if (mobileApp === 'traccar') {
      return trackerConfig.osmand_url;
    }
    if (!owntracksConfigJson) return null;
    const encoded = utf8ToBase64(owntracksConfigJson);
    return `owntracks:///config?inline=${encodeURIComponent(encoded)}`;
  }, [platform, mobileApp, trackerConfig.osmand_url, owntracksConfigJson]);

  useEffect(() => {
    let cancelled = false;
    if (!qrPayload) {
      setQrDataUrl(null);
      setQrError(null);
      return;
    }
    QRCode.toDataURL(qrPayload, {
      width: 200,
      margin: 2,
      errorCorrectionLevel: 'M',
      color: { dark: '#0f172a', light: '#ffffff' },
    })
      .then((url) => {
        if (!cancelled) {
          setQrDataUrl(url);
          setQrError(null);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setQrDataUrl(null);
          setQrError('QR kód se nepodařilo vygenerovat.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [qrPayload]);

  const handleDownloadOtrc = () => {
    if (!owntracksConfigJson) return;
    const blob = new Blob([owntracksConfigJson], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${deviceSlug}-owntracks.otrc`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const signalkTokenDisplay = revealedToken || '<VÁŠ_TRACKING_TOKEN>';
  const signalkCurlSnippet = trackerConfig.signalk_url
    ? `curl -X POST "${trackerConfig.signalk_url}" \\
  -H "Authorization: Bearer ${signalkTokenDisplay}" \\
  -H "Content-Type: application/json" \\
  -d '{"updates":[{"values":[{"path":"navigation.position","value":{"latitude":43.5,"longitude":16.4}}]}]}'`
    : '';

  const isMobile = platform === 'android' || platform === 'ios';

  return (
    <div className="space-y-3 border-t border-slate-700 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-bold uppercase tracking-wider text-cyan-300">
          🧭 Připojit telefon / PC za 30 s
        </p>
        <span className="text-[10px] text-slate-400">
          Lokální QR · bez odesílání tokenu ven
        </span>
      </div>

      {/* 4 Platform Tabs */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5" role="tablist" aria-label="Platforma zařízení">
        {PLATFORMS.map((p) => {
          const active = platform === p.id;
          return (
            <button
              key={p.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setPlatform(p.id)}
              className={`px-2.5 py-2 rounded-lg text-xs font-semibold border transition flex items-center justify-center gap-1.5 ${
                active
                  ? 'bg-cyan-600/25 border-cyan-400/70 text-cyan-100'
                  : 'bg-slate-900/60 border-slate-700/80 text-slate-300 hover:bg-slate-900 hover:text-white'
              }`}
            >
              <span>{p.icon}</span>
              <span>{p.label}</span>
            </button>
          );
        })}
      </div>

      {/* Android & iPhone */}
      {isMobile && (
        <div className="bg-slate-900/70 border border-slate-700/80 rounded-lg p-3.5 space-y-3 text-xs">
          {/* App Selector */}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setMobileApp('traccar')}
              className={`flex-1 min-w-[140px] px-3 py-1.5 rounded-lg border text-left transition ${
                mobileApp === 'traccar'
                  ? 'bg-blue-600/25 border-blue-400 text-blue-100'
                  : 'bg-slate-950/60 border-slate-700 text-slate-300 hover:text-white'
              }`}
            >
              <div className="font-bold text-[11px]">Traccar Client (doporučeno)</div>
              <div className="text-[10px] text-slate-400">Open-source · OsmAnd + ACK</div>
            </button>
            <button
              type="button"
              onClick={() => setMobileApp('owntracks')}
              className={`flex-1 min-w-[140px] px-3 py-1.5 rounded-lg border text-left transition ${
                mobileApp === 'owntracks'
                  ? 'bg-blue-600/25 border-blue-400 text-blue-100'
                  : 'bg-slate-950/60 border-slate-700 text-slate-300 hover:text-white'
              }`}
            >
              <div className="font-bold text-[11px]">OwnTracks</div>
              <div className="text-[10px] text-slate-400">Open-source · HTTP .otrc profil</div>
            </button>
          </div>

          {/* Official store link */}
          <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2">
            <span className="text-[11px] text-slate-300">
              1. Nainstalujte zdarma {mobileApp === 'traccar' ? 'Traccar Client' : 'OwnTracks'} pro{' '}
              <strong>{platform === 'android' ? 'Android' : 'iPhone'}</strong>:
            </span>
            <a
              href={
                mobileApp === 'traccar'
                  ? platform === 'android'
                    ? 'https://play.google.com/store/apps/details?id=org.traccar.client'
                    : 'https://apps.apple.com/app/traccar-client/id843156974'
                  : platform === 'android'
                    ? 'https://play.google.com/store/apps/details?id=org.owntracks.android'
                    : 'https://apps.apple.com/app/owntracks/id692424691'
              }
              target="_blank"
              rel="noopener noreferrer"
              className="px-2.5 py-1 rounded bg-emerald-700 hover:bg-emerald-600 text-white text-[11px] font-semibold shrink-0"
            >
              {platform === 'android' ? 'Google Play ↗' : 'App Store ↗'}
            </a>
          </div>

          {/* Token gate prompt when no token is currently revealed */}
          {!revealedToken && (
            <div className="bg-amber-950/50 border border-amber-600/50 rounded-lg p-3 flex flex-wrap items-center justify-between gap-2">
              <p className="text-[11px] text-amber-200 flex-1 min-w-[200px]">
                {mobileApp === 'owntracks'
                  ? 'Pro vygenerování QR kódu a .otrc profilu s tokenem klikněte na generování / rotaci tokenu.'
                  : 'Pro okamžité vložení Device Identifier (tokenu) vygenerujte nebo rotujte token.'}
              </p>
              <button
                type="button"
                onClick={onRotateToken}
                className="px-3 py-1.5 bg-amber-600 hover:bg-amber-500 text-white rounded text-[11px] font-semibold shrink-0"
              >
                {trackerConfig.has_token ? 'Rotovat token' : 'Vygenerovat token'}
              </button>
            </div>
          )}

          {/* QR + copyable fields */}
          <div className="flex flex-col sm:flex-row gap-3 items-start">
            <div className="shrink-0 mx-auto sm:mx-0">
              {qrDataUrl ? (
                <div className="bg-white p-2 rounded-lg shadow">
                  <img
                    src={qrDataUrl}
                    alt={mobileApp === 'traccar' ? 'QR kód Server URL Traccar Client' : 'QR kód OwnTracks konfigurace'}
                    className="w-[152px] h-[152px] block"
                  />
                </div>
              ) : (
                <div className="w-[168px] h-[168px] rounded-lg border border-dashed border-slate-700 bg-slate-950/60 flex items-center justify-center p-3 text-center text-[10px] text-slate-400">
                  {qrError || 'Vygenerujte token pro zobrazení QR kódu OwnTracks.'}
                </div>
              )}
            </div>

            <div className="flex-1 min-w-0 space-y-2 w-full">
              {mobileApp === 'traccar' ? (
                <>
                  <div className="space-y-1">
                    <div className="text-[11px] text-slate-400">2. Server URL (OsmAnd endpoint):</div>
                    <div className="flex gap-1.5">
                      <code className="flex-1 min-w-0 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px] font-mono text-slate-200 break-all">
                        {trackerConfig.osmand_url}
                      </code>
                      <button
                        type="button"
                        onClick={() => onCopy(trackerConfig.osmand_url, 'Server URL')}
                        className="px-2 py-1 bg-slate-700 hover:bg-slate-600 text-white rounded text-[10px] font-semibold shrink-0"
                      >
                        Kopírovat
                      </button>
                    </div>
                  </div>
                  <div className="space-y-1">
                    <div className="text-[11px] text-slate-400">3. Device Identifier (váš token):</div>
                    <div className="flex gap-1.5">
                      <code className="flex-1 min-w-0 bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px] font-mono text-amber-200 break-all">
                        {revealedToken || (trackerConfig.has_token ? `${trackerConfig.token_prefix}… (viz výše po rotaci)` : 'Nenastaven')}
                      </code>
                      {revealedToken && (
                        <button
                          type="button"
                          onClick={() => onCopy(revealedToken, 'Device Identifier')}
                          className="px-2 py-1 bg-amber-600 hover:bg-amber-500 text-white rounded text-[10px] font-semibold shrink-0"
                        >
                          Kopírovat
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="bg-slate-950/60 border border-slate-800 rounded-lg p-2.5 text-[10px] text-slate-300 space-y-0.5">
                    <div className="font-semibold text-slate-200">Doporučené nastavení na moři:</div>
                    <div>• Interval: <span className="font-mono">60 s</span> · Vzdálenost: <span className="font-mono">50 m</span></div>
                    <div>• Offline buffering: <span className="font-mono text-emerald-300">ZAP</span> (fronta přežije i výpadek signálu a restart)</div>
                    {platform === 'android' && (
                      <div>• Foreground service: <span className="font-mono text-emerald-300">ZAP</span> (systém tracker neuspí)</div>
                    )}
                  </div>
                </>
              ) : (
                <>
                  <p className="text-[11px] text-slate-300 leading-relaxed">
                    2. Naskenujte QR kód v aplikaci OwnTracks nebo stáhněte připravený konfigurační soubor <code>.otrc</code> a otevřete ho na telefonu.
                  </p>
                  {owntracksConfigJson && (
                    <button
                      type="button"
                      onClick={handleDownloadOtrc}
                      className="w-full sm:w-auto px-3 py-1.5 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-[11px] font-semibold transition"
                    >
                      ⬇ Stáhnout .otrc profil ({deviceSlug}-owntracks.otrc)
                    </button>
                  )}
                  <div className="bg-slate-950/60 border border-slate-800 rounded-lg p-2.5 text-[10px] text-slate-300 space-y-0.5">
                    <div>• Režim: <span className="font-mono">HTTP (mode 3)</span> · Interval: <span className="font-mono">60 s / 50 m</span></div>
                    <div>• URL: <span className="font-mono break-all">{trackerConfig.owntracks_url}</span></div>
                    <div>• Uživatel: <span className="font-mono">logbook</span> · Heslo: tajný tracking token</div>
                  </div>
                  <p className="text-[10px] text-amber-300/90">
                    ⚠️ Soubor <code>.otrc</code> i QR kód obsahují tajný tracking token — nesdílejte je s cizími osobami.
                  </p>
                </>
              )}
            </div>
          </div>

          {/* Battery Optimization Checklist */}
          <div className="bg-slate-950/50 border border-slate-800 rounded-lg p-2.5 text-[11px] text-slate-300 space-y-1">
            <div className="font-semibold text-slate-100">
              {platform === 'android'
                ? '🔋 Důležité pro Android (aby systém neuspal GPS):'
                : '🔋 Důležité pro iPhone (iOS):'}
            </div>
            {platform === 'android' ? (
              <ul className="list-disc list-inside text-[10px] text-slate-400 space-y-0.5">
                <li><strong>Samsung / Xiaomi / Pixel:</strong> Nastavení → Aplikace → baterie → nastavit <em>Bez omezení (Unrestricted)</em>.</li>
                <li>Povolit oprávnění polohy na <strong>Vždy povolit</strong> + vypnout režim šetření baterie během plavby.</li>
                <li>V Traccar Client zapnout <em>Foreground service</em> (trvalá notifikace = GPS běží i při zamknuté obrazovce).</li>
              </ul>
            ) : (
              <ul className="list-disc list-inside text-[10px] text-slate-400 space-y-0.5">
                <li>Nastavení → Soukromí → Polohové služby → aplikace → nastavit <strong>Vždy</strong>.</li>
                <li>Zapnout volbu <strong>Přesná poloha</strong> (Precise Location).</li>
                <li>Nastavení → Obecné → <strong>Aktualizace na pozadí</strong> → povolit pro zvolenou aplikaci.</li>
              </ul>
            )}
          </div>
        </div>
      )}

      {/* Windows Tab */}
      {platform === 'windows' && (
        <div className="bg-slate-900/70 border border-slate-700/80 rounded-lg p-3.5 space-y-2.5 text-xs text-slate-300">
          <div className="font-bold text-slate-100">Instalace PWA a použití na Windows (PC / tablet na navigačním stolku)</div>
          <ol className="list-decimal list-inside space-y-1 text-[11px] text-slate-300">
            <li>Otevřete <code className="font-mono text-cyan-300">denik.namornici.online</code> v <strong>Microsoft Edge</strong> nebo <strong>Google Chrome</strong>.</li>
            <li>V adresním řádku klikněte na ikonu <strong>Instalovat aplikaci</strong> — deník se připne do menu Start a na plochu jako samostatné okno (funguje i offline).</li>
            <li>Pro živé vysílání polohy z notebooku/tabletu s GPS modulem použijte tlačítko <strong>Vysílat polohu</strong> přímo v panelu mapy <code className="font-mono">/map</code> (nechte okno otevřené).</li>
            <li>Po plavbě můžete hromadně nahrát soubory <strong>GPX, fotky, videa z GoPro a DJI</strong> přímo z Průzkumníka souborů.</li>
          </ol>
        </div>
      )}

      {/* Linux Tab */}
      {platform === 'linux' && (
        <div className="bg-slate-900/70 border border-slate-700/80 rounded-lg p-3.5 space-y-2.5 text-xs text-slate-300">
          <div className="font-bold text-slate-100">Linux desktop &amp; lodní Raspberry Pi (OpenPlotter / Signal K / gpsd)</div>
          <ol className="list-decimal list-inside space-y-1 text-[11px] text-slate-300">
            <li>V <strong>Chromium / Brave</strong> (příp. Firefox) nainstalujte stránku jako PWA pro rychlý offline přístup.</li>
            <li>Na palubním Linuxu (<strong>OpenPlotter, OpenCPN, Signal K, gpsd</strong>) posílejte telemetrii přímo na náš Signal K endpoint — kromě GPS přijímá i vítr, hloubku, tlak, teplotu a napětí baterií.</li>
          </ol>
          {trackerConfig.signalk_url && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] text-slate-400 font-semibold">Ukázkový testovací příkaz (Signal K Delta JSON):</span>
                <button
                  type="button"
                  onClick={() => onCopy(signalkCurlSnippet, 'Signal K curl')}
                  className="px-2 py-0.5 bg-slate-700 hover:bg-slate-600 text-white rounded text-[10px] font-semibold"
                >
                  Kopírovat
                </button>
              </div>
              <pre className="bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-[10px] font-mono text-cyan-200 overflow-x-auto whitespace-pre-wrap break-all">
                {signalkCurlSnippet}
              </pre>
            </div>
          )}
          {trackerConfig.ais_url && (
            <div className="bg-slate-950/70 border border-teal-800/50 rounded-lg p-2.5 space-y-1.5">
              <div className="font-semibold text-teal-300 text-[11px]">📡 Palubní AIS (Signal K &amp; AIS-catcher RTL-SDR)</div>
              <p className="text-[10px] text-slate-400">
                Cizí MMSI ze Signal K se automaticky ukládají do AIS radaru bez přepisování vaší polohy. Pro <strong>AIS-catcher</strong> nebo vlastní skript posílejte JSON na:
              </p>
              <div className="flex gap-1.5">
                <code className="flex-1 min-w-0 bg-slate-900 border border-slate-800 rounded px-2 py-1 text-[10px] font-mono text-teal-200 break-all">
                  {trackerConfig.ais_url}
                </code>
                <button
                  type="button"
                  onClick={() => onCopy(trackerConfig.ais_url!, 'AIS Ingest URL')}
                  className="px-2 py-1 bg-slate-700 hover:bg-slate-600 text-white rounded text-[10px] font-semibold shrink-0"
                >
                  Kopírovat
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
