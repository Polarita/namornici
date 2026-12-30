'use client';

import { useCallback, useEffect, useState } from 'react';
import QRCode from 'qrcode';
import {
  authApi,
  HardwareTrackerItem,
  HardwareTrackerProvisionResult,
  iotApi,
} from '@/lib/api';

interface HardwareTrackersPanelProps {
  token: string | null;
  vesselId: string;
  vesselName: string;
}

function parseClaimPayload(raw: string): { imei?: string; code?: string } | null {
  const trimmed = raw.trim();
  if (!trimmed.toLowerCase().startsWith('polarita://claim')) return null;
  try {
    const u = new URL(trimmed);
    return {
      imei: u.searchParams.get('imei') || undefined,
      code: u.searchParams.get('code') || undefined,
    };
  } catch {
    return null;
  }
}

export default function HardwareTrackersPanel({
  token,
  vesselId,
  vesselName,
}: HardwareTrackersPanelProps) {
  const [trackers, setTrackers] = useState<HardwareTrackerItem[]>([]);
  const [isAdmin, setIsAdmin] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Claim form
  const [imeiInput, setImeiInput] = useState('');
  const [claimCodeInput, setClaimCodeInput] = useState('');
  const [labelInput, setLabelInput] = useState('');
  const [claiming, setClaiming] = useState(false);

  // Admin provisioning
  const [adminOpen, setAdminOpen] = useState(false);
  const [provImei, setProvImei] = useState('');
  const [provModel, setProvModel] = useState('Teltonika ATC700');
  const [provLabel, setProvLabel] = useState('');
  const [provBusy, setProvBusy] = useState(false);
  const [provResult, setProvResult] = useState<HardwareTrackerProvisionResult | null>(null);
  const [provQrUrl, setProvQrUrl] = useState<string | null>(null);

  const loadTrackers = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const me = await authApi.getMe(token).catch(() => null);
      const admin = (me?.role || '').toLowerCase() === 'admin';
      setIsAdmin(admin);
      const list = await iotApi.list(token, admin);
      setTrackers(list);
    } catch (err: any) {
      setError(err?.message || 'Nepodařilo se načíst HW trackery.');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadTrackers();
  }, [loadTrackers]);

  useEffect(() => {
    let cancelled = false;
    if (!provResult?.qr_payload) {
      setProvQrUrl(null);
      return;
    }
    QRCode.toDataURL(provResult.qr_payload, {
      width: 180,
      margin: 2,
      errorCorrectionLevel: 'M',
      color: { dark: '#0f172a', light: '#ffffff' },
    })
      .then((url) => {
        if (!cancelled) setProvQrUrl(url);
      })
      .catch(() => {
        if (!cancelled) setProvQrUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [provResult]);

  const handleImeiChange = (val: string) => {
    const parsed = parseClaimPayload(val);
    if (parsed?.imei) {
      setImeiInput(parsed.imei);
      if (parsed.code) setClaimCodeInput(parsed.code);
      return;
    }
    setImeiInput(val);
  };

  const handleClaim = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !vesselId) return;
    setClaiming(true);
    setError(null);
    setNotice(null);
    try {
      await iotApi.claim(
        {
          imei: imeiInput.trim(),
          claim_code: claimCodeInput.trim(),
          vessel_id: vesselId,
          label: labelInput.trim() || undefined,
        },
        token,
      );
      setImeiInput('');
      setClaimCodeInput('');
      setLabelInput('');
      setNotice(`Polarita Tracker úspěšně spárován s lodí ${vesselName}.`);
      await loadTrackers();
    } catch (err: any) {
      setError(err?.message || 'Spárování trackeru selhalo.');
    } finally {
      setClaiming(false);
    }
  };

  const handleProvision = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setProvBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await iotApi.provision(
        {
          imei: provImei.trim(),
          model: provModel.trim() || 'Teltonika ATC700',
          label: provLabel.trim() || undefined,
        },
        token,
      );
      setProvResult(res);
      setProvImei('');
      setProvLabel('');
      setNotice(`Tracker ${res.tracker.imei} zaregistrován. Vytiskněte QR samolepku.`);
      await loadTrackers();
    } catch (err: any) {
      setError(err?.message || 'Registrace trackeru selhala.');
    } finally {
      setProvBusy(false);
    }
  };

  const handleToggle = async (t: HardwareTrackerItem) => {
    if (!token) return;
    try {
      await iotApi.update(t.id, { is_enabled: !t.is_enabled }, token);
      await loadTrackers();
    } catch (err: any) {
      setError(err?.message || 'Změna stavu selhala.');
    }
  };

  const handleDelete = async (t: HardwareTrackerItem) => {
    if (!token || !confirm(`Opravdu odebrat HW tracker IMEI ${t.imei}?`)) return;
    try {
      await iotApi.remove(t.id, token);
      await loadTrackers();
    } catch (err: any) {
      setError(err?.message || 'Odebrání selhalo.');
    }
  };

  if (!token) return null;

  return (
    <div className="space-y-3 border-t border-slate-700 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-bold uppercase tracking-wider text-amber-300">
          🛰️ Polarita HW Trackery (Teltonika Codec 8/8E · H02 · GT06 · TCP :5027)
        </p>
        <span className="text-[10px] font-mono text-slate-400">
          Zero-Touch QR / IMEI
        </span>
      </div>

      {error && (
        <div role="alert" className="bg-red-950/70 border border-red-700/70 text-red-200 rounded-lg p-2.5 text-[11px]">
          {error}
        </div>
      )}
      {notice && (
        <div className="bg-emerald-950/70 border border-emerald-700/70 text-emerald-200 rounded-lg p-2.5 text-[11px]">
          {notice}
        </div>
      )}

      {/* Existing trackers list */}
      {loading ? (
        <p className="text-[11px] text-slate-400">Načítám HW trackery…</p>
      ) : trackers.length === 0 ? (
        <p className="text-[11px] text-slate-400 bg-slate-900/50 border border-slate-800 rounded-lg p-2.5">
          Zatím nemáte spárovaný žádný hardwarový tracker Polarita (Teltonika ATC700 / ATC774 / FMC234, SinoTrack H02 nebo Jimi/MiCODUS GT06).
        </p>
      ) : (
        <div className="space-y-2">
          {trackers.map((t) => (
            <div
              key={t.id}
              className="bg-slate-900/70 border border-slate-700/80 rounded-lg p-3 space-y-2 text-[11px]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-bold text-slate-100">
                    {t.label || t.model}{' '}
                    <span className="font-mono text-[10px] text-slate-400">IMEI {t.imei}</span>
                  </div>
                  <div className="text-[10px] text-slate-400">
                    {t.claimed ? `Loď: ${t.vessel_name || '—'}` : 'Čeká na spárování zákazníkem'}
                    {t.last_seen_at ? ` · Naposledy: ${new Date(t.last_seen_at).toLocaleString('cs-CZ')}` : ''}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleToggle(t)}
                    className={`px-2 py-0.5 rounded text-[10px] font-semibold ${
                      t.is_enabled
                        ? 'bg-emerald-900/70 border border-emerald-700/60 text-emerald-200'
                        : 'bg-slate-800 border border-slate-700 text-slate-400'
                    }`}
                  >
                    {t.is_enabled ? 'Aktivní' : 'Vypnuto'}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(t)}
                    className="px-2 py-0.5 rounded bg-red-950/70 hover:bg-red-900 border border-red-800/60 text-red-200 text-[10px]"
                  >
                    Odebrat
                  </button>
                </div>
              </div>

              {/* Telemetry pills */}
              <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                {typeof t.battery_v === 'number' && (
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-cyan-200">
                    🔋 {t.battery_v.toFixed(2)} V
                  </span>
                )}
                {typeof t.backup_battery_v === 'number' && (
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-300">
                    Záloha {t.backup_battery_v.toFixed(2)} V
                  </span>
                )}
                {t.ignition_on !== null && (
                  <span className={`px-2 py-0.5 rounded border ${t.ignition_on ? 'bg-amber-950/70 border-amber-700/60 text-amber-200' : 'bg-slate-950 border-slate-700 text-emerald-200'}`}>
                    {t.ignition_on ? '🔥 Motor ZAP' : '⛵ Plachty / Klid'}
                  </span>
                )}
                {t.bilge_alarm !== null && (
                  <span className={`px-2 py-0.5 rounded border ${t.bilge_alarm ? 'bg-red-950 border-red-600 text-red-200 font-bold' : 'bg-slate-950 border-slate-700 text-emerald-300'}`}>
                    {t.bilge_alarm ? '🚨 Bilge ALARM' : '✅ Bilge OK'}
                  </span>
                )}
                {typeof t.ble_temp_c === 'number' && (
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-sky-200">
                    🌡️ {t.ble_temp_c.toFixed(1)} °C
                  </span>
                )}
                {typeof t.ble_humidity_pct === 'number' && (
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-blue-200">
                    💧 {t.ble_humidity_pct.toFixed(0)} %
                  </span>
                )}
                {typeof t.gsm_signal === 'number' && (
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-300">
                    GSM {t.gsm_signal}/5
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Zero-Touch Claim Form */}
      <form onSubmit={handleClaim} className="bg-slate-900/60 border border-slate-800 rounded-lg p-3 space-y-2.5 text-xs">
        <div className="font-semibold text-slate-200 text-[11px]">
          Spárovat nový tracker k lodi <span className="text-cyan-300">{vesselName}</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <input
            type="text"
            value={imeiInput}
            onChange={(e) => handleImeiChange(e.target.value)}
            placeholder="IMEI (15 číslic) nebo polarita://claim?..."
            required
            className="px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-[11px] font-mono text-slate-100"
          />
          <input
            type="text"
            value={claimCodeInput}
            onChange={(e) => setClaimCodeInput(e.target.value)}
            placeholder="Claim kód (PLR-XXXX-XXXX)"
            required
            className="px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-[11px] font-mono text-slate-100"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <input
            type="text"
            value={labelInput}
            onChange={(e) => setLabelInput(e.target.value)}
            placeholder="Název (např. Podpalubí / Charter puk)"
            className="flex-1 min-w-[160px] px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-[11px] text-slate-100"
          />
          <button
            type="submit"
            disabled={claiming || !vesselId}
            className="px-3.5 py-1.5 bg-amber-600 hover:bg-amber-500 disabled:bg-slate-700 text-white rounded text-[11px] font-semibold shrink-0"
          >
            {claiming ? 'Páruji…' : 'Spárovat tracker'}
          </button>
        </div>
      </form>

      {/* Quick setup guide */}
      <details className="bg-slate-950/60 border border-slate-800 rounded-lg overflow-hidden text-[11px]">
        <summary className="px-3 py-2 cursor-pointer font-semibold text-cyan-300 hover:bg-slate-900/60 transition select-none">
          📖 Nastavení trackeru (Teltonika ATC700 / 1NCE / H02 / GT06)
        </summary>
        <div className="p-3 border-t border-slate-800 space-y-2 text-slate-300 font-mono text-[10px]">
          <div>
            <div className="font-sans font-semibold text-amber-200 mb-0.5">Teltonika ATC700 / ATC774 / FMC234 (Codec 8 Extended)</div>
            <div>Server: <span className="text-white">denik.namornici.online</span> · Port: <span className="text-white">5027</span> · Protocol: <span className="text-white">TCP</span> · 1NCE APN: <span className="text-white">iot.1nce.net</span></div>
          </div>
          <div>
            <div className="font-sans font-semibold text-emerald-200 mb-0.5">SinoTrack H02 (ST-901L / ST-905L / ST-915L)</div>
            <div>SMS: <code className="text-white bg-slate-900 px-1.5 py-0.5 rounded">8040000 denik.namornici.online 5027</code></div>
          </div>
          <div>
            <div className="font-sans font-semibold text-sky-200 mb-0.5">Jimi LL301 / MiCODUS (GT06)</div>
            <div>SMS: <code className="text-white bg-slate-900 px-1.5 py-0.5 rounded">SERVER,1,denik.namornici.online,5027,0#</code></div>
          </div>
        </div>
      </details>

      {/* Admin provisioning & printable QR sticker */}
      {isAdmin && (
        <div className="bg-slate-950/60 border border-slate-800 rounded-lg overflow-hidden">
          <button
            type="button"
            onClick={() => setAdminOpen((v) => !v)}
            className="w-full px-3 py-2 flex items-center justify-between text-[11px] font-semibold text-indigo-300 hover:bg-slate-900/60 transition"
          >
            <span>⚙️ Polarita Admin: Registrovat nový HW tracker (vygenerovat QR samolepku)</span>
            <span>{adminOpen ? '▲' : '▼'}</span>
          </button>
          {adminOpen && (
            <div className="p-3 border-t border-slate-800 space-y-3">
              <form onSubmit={handleProvision} className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
                <input
                  type="text"
                  value={provImei}
                  onChange={(e) => setProvImei(e.target.value)}
                  placeholder="IMEI (15 číslic)"
                  required
                  className="px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-[11px] font-mono text-slate-100"
                />
                <select
                  value={provModel}
                  onChange={(e) => setProvModel(e.target.value)}
                  className="px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-[11px] text-slate-100"
                >
                  <option value="Teltonika ATC700">Teltonika ATC700 (LTE Cat 1 · USB-C)</option>
                  <option value="Teltonika ATC774 Rechargeable">Teltonika ATC774 Rechargeable (IP68)</option>
                  <option value="Teltonika FMC234">Teltonika FMC234 (pevná 12V instalace)</option>
                  <option value="Teltonika FMM230">Teltonika FMM230 (LTE Cat M1)</option>
                  <option value="SinoTrack ST-901L/ST-905L (H02)">SinoTrack ST-901L/ST-905L (H02)</option>
                  <option value="Jimi LL301 / MiCODUS (GT06)">Jimi LL301 / MiCODUS (GT06)</option>
                </select>
                <button
                  type="submit"
                  disabled={provBusy}
                  className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 disabled:bg-slate-700 text-white rounded text-[11px] font-semibold"
                >
                  {provBusy ? 'Registruji…' : 'Registrovat & QR'}
                </button>
              </form>
              {provResult && (
                <div className="bg-slate-900 border border-indigo-700/60 rounded-lg p-3 flex flex-col sm:flex-row items-center gap-3">
                  {provQrUrl && (
                    <div className="bg-white p-2 rounded shadow shrink-0">
                      <img src={provQrUrl} alt="QR samolepka Polarita Tracker" className="w-[140px] h-[140px] block" />
                    </div>
                  )}
                  <div className="space-y-1 text-[11px] text-slate-200 flex-1 min-w-0">
                    <div className="font-bold text-indigo-200">{provResult.tracker.model} · IMEI {provResult.tracker.imei}</div>
                    <div>Jednorázový claim kód: <code className="font-mono text-amber-300 font-bold">{provResult.claim_code}</code></div>
                    <div className="font-mono text-[10px] text-slate-400 break-all">{provResult.qr_payload}</div>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
