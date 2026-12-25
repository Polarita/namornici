'use client';

import { useEffect, useState } from 'react';
import Navbar from '@/components/Navbar';
import { vesselsApi, weatherApi, aiApi } from '@/lib/api';
import Link from 'next/link';
import { formatWindSpeed, formatDistance, formatTemperature, formatPressure, formatCoords } from '@/lib/units';

interface WindBarbInfo {
  speed_knots: number;
  rounded_speed_knots: number;
  direction_deg: number;
  cardinal: string;
  is_calm: boolean;
  pennants: number;
  full_barbs: number;
  half_barbs: number;
  text_description: string;
  symbol: string;
  notation_code?: string;
}

interface ForecastItem {
  time: string;
  temperature: number;
  wind_speed: number;
  wind_direction: string;
  wind_direction_deg: number;
  precipitation: number;
  sea_state: string;
  wind_barb: WindBarbInfo;
  wave_height?: number | null;
  wave_period?: number | null;
  swell_wave_height?: number | null;
}

interface WeatherData {
  temperature: number;
  humidity: number;
  pressure: number;
  wind_speed: number;
  wind_direction: string;
  wind_direction_deg?: number;
  visibility: number;
  sea_state: string;
  clouds: number;
  location?: { lat: number; lng: number };
  wind_barb?: WindBarbInfo;
  windy_embed_url?: string;
  wind_gusts?: number | null;
  marine?: {
    wave_height: number | null;
    wave_direction: string | null;
    wave_direction_deg: number | null;
    wave_period: number | null;
    swell_wave_height: number | null;
    swell_wave_direction: string | null;
    swell_wave_period: number | null;
    current_speed_kn: number | null;
    current_direction: string | null;
    sea_surface_temp: number | null;
  } | null;
  pressure_trend?: {
    delta_3h_hpa: number;
    trend: string;
    label: string;
    is_storm_warning: boolean;
  } | null;
  comfort_index?: {
    score: number;
    level: string;
    label: string;
    advice: string;
  } | null;
  forecast?: ForecastItem[];
  is_fallback?: boolean;
}

interface Vessel {
  id: string;
  name: string;
}

export default function WeatherPage() {
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [selectedVesselId, setSelectedVesselId] = useState<string>('');
  const [weather, setWeather] = useState<WeatherData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [briefingText, setBriefingText] = useState<string | null>(null);
  const [briefingAt, setBriefingAt] = useState<string | null>(null);
  const [briefingLoading, setBriefingLoading] = useState(false);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  useEffect(() => {
    if (!mounted) return;
    if (!token) {
      setLoading(false);
      return;
    }
    vesselsApi.list(token)
      .then((data: any) => {
        const list = data as Vessel[];
        setVessels(list);
        if (list.length > 0) {
          setSelectedVesselId(list[0].id);
        } else {
          setLoading(false);
        }
      })
      .catch((err) => {
        console.error('Failed to load vessels:', err);
        setError('Nepodařilo se načíst lodě.');
        setLoading(false);
      });
  }, [token, mounted]);

  useEffect(() => {
    if (!mounted || !token || !selectedVesselId) return;
    setLoading(true);
    setError(null);
    weatherApi.get(selectedVesselId, token)
      .then((data: any) => {
        setWeather(data as WeatherData);
      })
      .catch((err) => {
        console.error('Failed to load weather:', err);
        setError('Nepodařilo se stáhnout data o počasí.');
      })
      .finally(() => {
        setLoading(false);
      });
    aiApi.getAutomation(selectedVesselId, token)
      .then((auto) => {
        setBriefingText(auto.last_briefing_text || null);
        setBriefingAt(auto.last_briefing_at || null);
      })
      .catch(() => {});
  }, [selectedVesselId, mounted, token]);

  const handleGenerateBriefing = async () => {
    if (!token || !selectedVesselId) return;
    setBriefingLoading(true);
    try {
      const res = await aiApi.generateBriefing(selectedVesselId, token, 'cs');
      setBriefingText(res.briefing);
      setBriefingAt(res.generated_at);
    } catch (err: any) {
      setError(err?.message || 'Nepodařilo se vygenerovat AI briefing.');
    } finally {
      setBriefingLoading(false);
    }
  };

  const getWindRotation = (dir: string) => {
    const compassMap: Record<string, number> = {
      N: 0, NNE: 22.5, NE: 45, ENE: 67.5,
      E: 90, ESE: 112.5, SE: 135, SSE: 157.5,
      S: 180, SSW: 202.5, SW: 225, WSW: 247.5,
      W: 270, WNW: 292.5, NW: 315, NNW: 337.5
    };
    if (dir in compassMap) return compassMap[dir];
    const parsed = parseFloat(dir);
    return isNaN(parsed) ? 0 : parsed;
  };

  const getWindStatusText = (speed: number) => {
    if (speed < 4) return 'Bezvětří / Slabý vánek';
    if (speed < 10) return 'Mírný vítr';
    if (speed < 17) return 'Dobrý jachtařský vítr';
    if (speed < 22) return 'Svěží vítr (Reff 1)';
    if (speed < 28) return 'Silný vítr (Reff 2)';
    return 'Bouřlivý vítr / Výchřice (⚠️ Bezpečné kotvení!)';
  };

  if (!mounted) return <div className="min-h-screen bg-slate-900" />;

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
        <Navbar />
        <main className="flex-1 flex flex-col items-center justify-center p-6 gap-4 text-center">
          <p className="text-slate-300">Pro zobrazení počasí se musíte přihlásit.</p>
          <Link href="/login" className="px-5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold transition">
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <Navbar />

      <main className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 space-y-6">
        {/* Header section */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h1 className="text-2xl font-bold text-white flex items-center gap-2">
              <span>🌤️</span> Meteo & Synoptická Předpověď
            </h1>
            <p className="text-sm text-slate-400">
              Přesné meteorologické údaje pro oblast plavby se synoptickým značení větru (WMO wind barbs).
            </p>
          </div>

          {vessels.length > 0 && (
            <div className="flex items-center space-x-2 bg-slate-900 p-2 rounded-lg border border-slate-800">
              <span className="text-sm text-slate-400 font-medium">Loď:</span>
              <select
                value={selectedVesselId}
                onChange={(e) => setSelectedVesselId(e.target.value)}
                className="bg-slate-800 border border-slate-700 text-white rounded px-3 py-1.5 text-sm focus:ring-2 focus:ring-blue-500 outline-none"
              >
                {vessels.map((v) => (
                  <option key={v.id} value={v.id}>
                    ⛵ {v.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {loading ? (
          <div className="flex justify-center items-center py-20">
            <div className="animate-spin rounded-full h-10 w-10 border-t-2 border-b-2 border-blue-500"></div>
          </div>
        ) : error ? (
          <div className="p-4 bg-red-950/60 border border-red-800 rounded-xl text-red-300">
            {error}
          </div>
        ) : weather ? (
          <div className="space-y-6">
            {weather.is_fallback && (
              <div role="alert" className="p-3 bg-amber-950/50 border border-amber-700/60 rounded-xl text-amber-200 text-xs">
                ⚠️ Živá meteorologická data (Open-Meteo) jsou dočasně nedostupná. Zobrazeny jsou pouze orientační záložní hodnoty.
              </div>
            )}
            {/* Current Weather Grid */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              {/* Wind Card with Synoptic Wind Barb */}
              <div className="md:col-span-2 bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl relative overflow-hidden">
                <div className="flex justify-between items-start mb-4">
                  <div>
                    <span className="text-xs font-semibold uppercase tracking-wider text-blue-400 bg-blue-950/80 px-2.5 py-1 rounded-md border border-blue-800/50">
                      Aktuální vítr & Synoptické značení
                    </span>
                    <h2 className="text-3xl font-extrabold text-white mt-2">
                      {formatWindSpeed(weather.wind_speed)}
                    </h2>
                    <p className="text-sm text-slate-300 mt-1">
                      Směr: <span className="font-bold text-white">{weather.wind_direction}</span> ({weather.wind_direction_deg ?? getWindRotation(weather.wind_direction)}°) — {getWindStatusText(weather.wind_speed)}
                    </p>
                  </div>

                  {/* Compass / Arrow Visual */}
                  <div className="relative w-20 h-20 bg-slate-800/80 rounded-full border border-slate-700 flex items-center justify-center shadow-inner">
                    <span className="absolute text-[10px] top-1 text-slate-400 font-bold">N</span>
                    <span className="absolute text-[10px] bottom-1 text-slate-400 font-bold">S</span>
                    <span className="absolute text-[10px] left-1 text-slate-400 font-bold">W</span>
                    <span className="absolute text-[10px] right-1 text-slate-400 font-bold">E</span>
                    <div
                      className="text-2xl transition-transform duration-500"
                      style={{ transform: `rotate(${getWindRotation(weather.wind_direction)}deg)` }}
                      title={`Vítr z ${weather.wind_direction}`}
                    >
                      ⬇️
                    </div>
                  </div>
                </div>

                {/* Synoptic Wind Barb Visual Box */}
                {weather.wind_barb && (
                  <div className="mt-4 bg-slate-950/80 border border-cyan-800/40 rounded-xl p-4 flex flex-col sm:flex-row items-center justify-between gap-4">
                    <div className="space-y-1 text-center sm:text-left">
                      <div className="text-xs font-bold text-cyan-400 uppercase">Synoptické opeření (WMO Wind Barb)</div>
                      <div className="text-sm text-slate-200">{weather.wind_barb.text_description}</div>
                    </div>
                    <div className="flex items-center space-x-3 bg-slate-900 px-4 py-2 rounded-lg border border-slate-800">
                      <span className="text-2xl text-cyan-300 font-mono tracking-widest">{weather.wind_barb.symbol}</span>
                      <span className="text-xs text-slate-400 font-mono bg-slate-800 px-2 py-1 rounded">{weather.wind_barb.notation_code}</span>
                    </div>
                  </div>
                )}
              </div>

              {/* Conditions Card */}
              <div className="bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl flex flex-col justify-between">
                <div>
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Stav moře & Atmosféra
                  </span>
                  <div className="mt-4 space-y-3">
                    <div className="flex justify-between items-center py-1.5 border-b border-slate-800 text-sm">
                      <span className="text-slate-400">Stav moře (Douglas):</span>
                      <span className="font-semibold text-white">{weather.sea_state}</span>
                    </div>
                    <div className="flex justify-between items-center py-1.5 border-b border-slate-800 text-sm">
                      <span className="text-slate-400">Teplota vzduchu:</span>
                      <span className="font-semibold text-white">{formatTemperature(weather.temperature)}</span>
                    </div>
                    <div className="flex justify-between items-center py-1.5 border-b border-slate-800 text-sm">
                      <span className="text-slate-400">Tlak vzduchu:</span>
                      <span className="font-semibold text-white">{formatPressure(weather.pressure)}</span>
                    </div>
                    <div className="flex justify-between items-center py-1.5 border-b border-slate-800 text-sm">
                      <span className="text-slate-400">Vlhkost:</span>
                      <span className="font-semibold text-white">{weather.humidity}%</span>
                    </div>
                    <div className="flex justify-between items-center py-1.5 border-b border-slate-800 text-sm">
                      <span className="text-slate-400">Oblačnost:</span>
                      <span className="font-semibold text-white">{weather.clouds}%</span>
                    </div>
                    <div className="flex justify-between items-center py-1.5 text-sm">
                      <span className="text-slate-400">Viditelnost:</span>
                      <span className="font-semibold text-white">{formatDistance(weather.visibility)}</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* Comfort Index & 3h Pressure Trend + Storm Warning */}
            {weather.pressure_trend?.is_storm_warning && (
              <div role="alert" className="p-4 bg-red-950/80 border border-red-600/80 rounded-xl text-red-100 text-sm font-semibold">
                ⚠️ {weather.pressure_trend.label} ({weather.pressure_trend.delta_3h_hpa > 0 ? '+' : ''}{weather.pressure_trend.delta_3h_hpa} hPa / 3h)
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {/* Open-Meteo Marine Card */}
              <div className="bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl space-y-3">
                <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">🌊 Stav moře (Open-Meteo Marine)</h3>
                {weather.marine ? (
                  <div className="grid grid-cols-2 gap-3 text-sm">
                    <div className="bg-slate-950/70 rounded-xl p-3 border border-slate-800">
                      <div className="text-[11px] text-slate-400">Signifikantní vlny</div>
                      <div className="text-lg font-bold text-white">{weather.marine.wave_height !== null ? `${weather.marine.wave_height} m` : '—'}</div>
                      <div className="text-[11px] text-slate-400">{weather.marine.wave_period !== null ? `Perioda ${weather.marine.wave_period} s` : ''} {weather.marine.wave_direction || ''}</div>
                    </div>
                    <div className="bg-slate-950/70 rounded-xl p-3 border border-slate-800">
                      <div className="text-[11px] text-slate-400">Swell (dmutí)</div>
                      <div className="text-lg font-bold text-white">{weather.marine.swell_wave_height !== null ? `${weather.marine.swell_wave_height} m` : '—'}</div>
                      <div className="text-[11px] text-slate-400">{weather.marine.swell_wave_period !== null ? `${weather.marine.swell_wave_period} s` : ''} {weather.marine.swell_wave_direction || ''}</div>
                    </div>
                    <div className="bg-slate-950/70 rounded-xl p-3 border border-slate-800">
                      <div className="text-[11px] text-slate-400">Mořský proud</div>
                      <div className="text-lg font-bold text-white">{weather.marine.current_speed_kn !== null ? `${weather.marine.current_speed_kn} kn` : '—'}</div>
                      <div className="text-[11px] text-slate-400">{weather.marine.current_direction || ''}</div>
                    </div>
                    <div className="bg-slate-950/70 rounded-xl p-3 border border-slate-800">
                      <div className="text-[11px] text-slate-400">Teplota vody (SST)</div>
                      <div className="text-lg font-bold text-white">{weather.marine.sea_surface_temp !== null ? `${weather.marine.sea_surface_temp} °C` : '—'}</div>
                      <div className="text-[11px] text-slate-400">{weather.wind_gusts !== null && weather.wind_gusts !== undefined ? `Nárazy ${weather.wind_gusts} kn` : ''}</div>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-400">Marine data nejsou pro tuto pozici k dispozici (např. pozice na souši nebo dočasný výpadek).</p>
                )}
              </div>

              {/* Comfort Index & Barometric Trend */}
              <div className="bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl flex flex-col justify-between gap-4">
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-amber-300 uppercase tracking-wider">🧭 Comfort Index & Tlak</h3>
                    {weather.comfort_index && (
                      <span className={`px-2.5 py-0.5 rounded-full text-xs font-bold border ${
                        weather.comfort_index.score >= 80 ? 'bg-emerald-950 border-emerald-700 text-emerald-300' :
                        weather.comfort_index.score >= 60 ? 'bg-cyan-950 border-cyan-700 text-cyan-300' :
                        weather.comfort_index.score >= 40 ? 'bg-amber-950 border-amber-700 text-amber-300' :
                        'bg-red-950 border-red-700 text-red-300'
                      }`}>
                        {weather.comfort_index.score}/100
                      </span>
                    )}
                  </div>
                  {weather.comfort_index ? (
                    <>
                      <p className="text-base font-bold text-white">{weather.comfort_index.label}</p>
                      <p className="text-xs text-slate-300">{weather.comfort_index.advice}</p>
                    </>
                  ) : (
                    <p className="text-xs text-slate-400">Comfort Index není k dispozici.</p>
                  )}
                </div>

                {weather.pressure_trend && (
                  <div className="bg-slate-950/70 rounded-xl p-3 border border-slate-800 text-xs">
                    <span className="text-slate-400">Tendence tlaku (3h): </span>
                    <span className={`font-mono font-bold ${weather.pressure_trend.is_storm_warning ? 'text-red-400' : 'text-slate-100'}`}>
                      {weather.pressure_trend.delta_3h_hpa > 0 ? '+' : ''}{weather.pressure_trend.delta_3h_hpa} hPa
                    </span>
                    <span className="text-slate-300"> — {weather.pressure_trend.label}</span>
                  </div>
                )}
              </div>
            </div>

            {/* Njoror AI Weather Briefing */}
            <div className="bg-slate-900/80 rounded-2xl p-6 border border-indigo-800/50 shadow-xl space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="text-base font-bold text-indigo-200 flex items-center gap-2">
                  <span>🤖</span> Njořðr AI Weather Briefing
                </h3>
                <button
                  type="button"
                  onClick={() => void handleGenerateBriefing()}
                  disabled={briefingLoading}
                  className="px-4 py-1.5 bg-indigo-600 hover:bg-indigo-500 disabled:bg-slate-700 text-white rounded-lg text-xs font-semibold transition"
                >
                  {briefingLoading ? 'Generuji...' : '✨ Vygenerovat čerstvý briefing'}
                </button>
              </div>
              {briefingText ? (
                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-4 space-y-2">
                  <p className="text-sm text-slate-200 leading-relaxed whitespace-pre-wrap">{briefingText}</p>
                  {briefingAt && (
                    <p className="text-[11px] text-slate-500">Aktualizováno: {new Date(briefingAt.endsWith('Z') ? briefingAt : `${briefingAt}Z`).toLocaleString('cs-CZ')}</p>
                  )}
                </div>
              ) : (
                <p className="text-xs text-slate-400">Zatím nebyl vygenerován žádný denní briefing. Klikněte na tlačítko výše pro okamžitý rozbor větru, vln a tlaku.</p>
              )}
            </div>

            {/* Hourly Forecast Timeline (24 Hours) */}
            {weather.forecast && weather.forecast.length > 0 && (
              <div className="bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl space-y-4">
                <h3 className="text-lg font-bold text-white flex items-center gap-2">
                  <span>📈</span> Hodinová Předpověď (24 Hodin)
                </h3>
                <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 lg:grid-cols-8 gap-3">
                  {weather.forecast.map((item, idx) => {
                    const timeStr = new Date(item.time).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
                    return (
                      <div
                        key={idx}
                        className="bg-slate-950/80 rounded-xl p-3 border border-slate-800 text-center flex flex-col items-center justify-between space-y-2 hover:border-blue-500/50 transition-all"
                      >
                        <span className="text-xs font-semibold text-slate-400">{timeStr}</span>
                        <span className="text-sm font-extrabold text-blue-400">{formatWindSpeed(item.wind_speed)}</span>
                        <div className="text-lg font-mono text-cyan-300" title={item.wind_barb?.text_description}>
                          {item.wind_barb?.symbol || '○'}
                        </div>
                        <span className="text-[11px] text-slate-300 font-medium">{item.wind_direction}</span>
                        <span className="text-[11px] text-slate-400">{formatTemperature(item.temperature)}</span>
                        {item.wave_height !== null && item.wave_height !== undefined && (
                          <span className="text-[10px] text-cyan-400 font-mono">🌊 {item.wave_height} m</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Windy.com Interactive Live Map & Forecast Widget */}
            <div className="bg-slate-900/80 rounded-2xl p-6 border border-slate-800 shadow-xl space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <h3 className="text-lg font-bold text-white flex items-center gap-2">
                  <span className="text-red-500">🚩</span> Windy.com — Živá Větrná Mapa a Předpovědní Model (ECMWF)
                </h3>
                <span className="text-xs text-slate-400 font-medium">
                  Souřadnice: {formatCoords(weather.location?.lat, weather.location?.lng, 4)}
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Interaktivní globální model ECMWF / ICON přímo pro aktuální pozici plavidla s částicovou animací větru a vln.
              </p>

              <div className="w-full h-[500px] rounded-xl overflow-hidden border border-slate-800 shadow-inner bg-slate-950">
                <iframe
                  title="Windy Weather Map"
                  width="100%"
                  height="100%"
                  src={weather.windy_embed_url || `https://embed.windy.com/embed.html?type=map&location=coordinates&metricRain=mm&metricTemp=%C2%B0C&metricWind=kt&zoom=9&overlay=wind&product=ecmwf&level=surface&lat=${weather.location?.lat || 38.8300}&lon=${weather.location?.lng || 20.7150}&detailLat=${weather.location?.lat || 38.8300}&detailLon=${weather.location?.lng || 20.7150}&metricGust=kt&detail=true`}
                  frameBorder="0"
                  className="w-full h-full"
                ></iframe>
              </div>
            </div>
          </div>
        ) : null}
      </main>
    </div>
  );
}
