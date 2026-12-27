'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { createMap, maplibregl } from '@/lib/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';
import { portalApi, PortalProfile, PortalVoyageSummary } from '@/lib/api';
import { attachOpenWatersFallback, getMapStyle } from '@/lib/map-styles';
import { API_BASE, appPath } from '@/lib/paths';

const VOYAGE_COLORS = [
  '#22d3ee',
  '#10b981',
  '#f59e0b',
  '#a78bfa',
  '#fb7185',
  '#38bdf8',
  '#34d399',
  '#f97316',
];

function safeHttpUrl(raw?: string | null): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.toString();
    }
  } catch {
    return null;
  }
  return null;
}

function formatDateRange(start?: string | null, end?: string | null): string {
  const fmt = (d?: string | null) => {
    if (!d) return '';
    const parsed = new Date(d.includes('T') ? d : d.replace(' ', 'T'));
    if (Number.isNaN(parsed.getTime())) return '';
    return parsed.toLocaleDateString('cs-CZ', { day: 'numeric', month: 'short', year: 'numeric' });
  };
  const s = fmt(start);
  const e = fmt(end);
  if (s && e) return `${s} – ${e}`;
  return s || e || '';
}

export default function PublicProfileView({ handle }: { handle: string }) {
  const [profile, setProfile] = useState<PortalProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    portalApi
      .getProfile(handle)
      .then((data) => {
        if (!cancelled) setProfile(data);
      })
      .catch((err: any) => {
        if (!cancelled) setError(err?.message || 'Profil nebyl nalezen.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [handle]);

  // Overview MapLibre map rendering preview_coords for all public voyages
  useEffect(() => {
    if (!profile || !mapContainerRef.current) return;
    const voyagesWithCoords = profile.voyages.filter(
      (v) => Array.isArray(v.preview_coords) && v.preview_coords.length >= 2,
    );
    if (voyagesWithCoords.length === 0) return;

    const map = createMap({
      container: mapContainerRef.current,
      style: getMapStyle('openwaters'),
      center: [16.4, 43.5],
      zoom: 6,
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl(), 'top-left');

    const drawTracks = (force = false) => {
      if (!force && !map.isStyleLoaded()) return;
      const allPts: [number, number][] = [];

      voyagesWithCoords.forEach((voyage, idx) => {
        const sourceId = `profile-voyage-${idx}`;
        const layerId = `profile-voyage-line-${idx}`;
        if (map.getLayer(layerId)) map.removeLayer(layerId);
        if (map.getSource(sourceId)) map.removeSource(sourceId);

        const coords = voyage.preview_coords.filter(
          (c) => Array.isArray(c) && c.length >= 2 && Number.isFinite(c[0]) && Number.isFinite(c[1]),
        );
        if (coords.length < 2) return;

        for (const c of coords) {
          allPts.push([c[0], c[1]]);
        }

        const color = VOYAGE_COLORS[idx % VOYAGE_COLORS.length];
        map.addSource(sourceId, {
          type: 'geojson',
          data: {
            type: 'Feature',
            geometry: { type: 'LineString', coordinates: coords },
            properties: {
              title: voyage.title,
              vessel_name: voyage.vessel_name,
              slug: voyage.slug,
              sea_nm: voyage.sea_distance_nm,
            },
          },
        });
        map.addLayer({
          id: layerId,
          type: 'line',
          source: sourceId,
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: {
            'line-color': color,
            'line-width': 3.5,
            'line-opacity': 0.9,
          },
        });

        map.on('mouseenter', layerId, () => {
          map.getCanvas().style.cursor = 'pointer';
        });
        map.on('mouseleave', layerId, () => {
          map.getCanvas().style.cursor = '';
        });
        map.on('click', layerId, (ev) => {
          const popupNode = document.createElement('div');
          popupNode.className = 'text-slate-900 text-xs space-y-1 p-1';

          const titleEl = document.createElement('div');
          titleEl.className = 'font-bold text-sm';
          titleEl.textContent = voyage.title;
          popupNode.appendChild(titleEl);

          const metaEl = document.createElement('div');
          metaEl.className = 'text-slate-600';
          metaEl.textContent = `${voyage.vessel_name} · ${voyage.sea_distance_nm.toFixed(1)} NM`;
          popupNode.appendChild(metaEl);

          const linkEl = document.createElement('a');
          linkEl.href = appPath(`/@${encodeURIComponent(profile.handle)}/${encodeURIComponent(voyage.slug)}`);
          linkEl.className = 'inline-block mt-1 text-blue-600 font-semibold underline';
          linkEl.textContent = 'Otevřít cestu →';
          popupNode.appendChild(linkEl);

          new maplibregl.Popup({ closeButton: true })
            .setLngLat(ev.lngLat)
            .setDOMContent(popupNode)
            .addTo(map);
        });
      });

      if (allPts.length > 0) {
        const bounds = allPts.reduce(
          (acc, c) => acc.extend(c),
          new maplibregl.LngLatBounds(allPts[0], allPts[0]),
        );
        map.fitBounds(bounds, { padding: 48, maxZoom: 12 });
      }
    };

    let activeStyle: 'openwaters' | 'seamap' = 'openwaters';
    const detachFallback = attachOpenWatersFallback(
      map,
      () => activeStyle === 'openwaters',
      () => {
        activeStyle = 'seamap';
        map.setStyle(getMapStyle('seamap'));
        map.once('style.load', () => drawTracks(true));
      },
    );
    map.on('load', () => drawTracks(true));
    const ro = new ResizeObserver(() => map.resize());
    ro.observe(mapContainerRef.current);

    return () => {
      detachFallback();
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, [profile]);

  if (loading) {
    return (
      <div className="min-h-screen bg-[#08090a] text-slate-100 flex items-center justify-center p-6">
        <div className="text-center space-y-3">
          <div className="animate-spin w-8 h-8 border-2 border-cyan-400 border-t-transparent rounded-full mx-auto" />
          <p className="text-sm text-slate-400">Načítám profil @{handle}…</p>
        </div>
      </div>
    );
  }

  if (error || !profile) {
    return (
      <div className="min-h-screen bg-[#08090a] text-slate-100 flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-[#0f1011] border border-white/[0.08] rounded-2xl p-8 text-center space-y-4">
          <div className="text-4xl">🧭</div>
          <h1 className="text-xl font-bold text-white">Profil nenalezen</h1>
          <p className="text-sm text-slate-400">{error || `Tvůrce @${handle} nemá veřejný profil.`}</p>
          <Link
            href="/"
            className="inline-flex items-center gap-2 px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-sm font-semibold transition"
          >
            ← Zpět na portál
          </Link>
        </div>
      </div>
    );
  }

  const isTraveler = profile.traveler_mode === 'traveler';
  const links = profile.social_links || {};
  const ytHref = safeHttpUrl(links.youtube_url);
  const fbHref = safeHttpUrl(links.facebook_url);
  const igHref = safeHttpUrl(links.instagram_url);
  const webHref = safeHttpUrl(links.website_url);
  const rssHref = `${API_BASE}/portal/u/${encodeURIComponent(profile.handle)}/rss.xml`;
  const hasMapCoords = profile.voyages.some(
    (v) => Array.isArray(v.preview_coords) && v.preview_coords.length >= 2,
  );

  return (
    <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] font-sans">
      {/* Top Bar */}
      <header className="border-b border-white/[0.06] bg-[#0f1011]/90 backdrop-blur sticky top-0 z-40">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3 flex items-center justify-between gap-3">
          <Link
            href="/"
            className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs font-semibold text-slate-200 transition"
          >
            <span>⚓</span>
            <span>Logbook Portál</span>
          </Link>
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span className="font-mono text-cyan-300">@{profile.handle}</span>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-8 space-y-8">
        {/* Creator Hero Card */}
        <section className="relative overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-br from-slate-900 via-[#0f1011] to-cyan-950/30 p-6 sm:p-8 shadow-2xl">
          <div className="flex flex-col md:flex-row md:items-start justify-between gap-6">
            <div className="flex items-start gap-4 sm:gap-5">
              {profile.avatar_url ? (
                <img
                  src={profile.avatar_url}
                  alt={profile.display_name || `@${profile.handle}`}
                  className="w-20 h-20 sm:w-24 sm:h-24 rounded-2xl object-cover border border-cyan-400/40 bg-slate-950 shadow-xl shrink-0"
                />
              ) : (
                <div className="w-16 h-16 sm:w-20 sm:h-20 rounded-2xl bg-gradient-to-br from-cyan-500/30 to-blue-600/30 border border-cyan-400/30 flex items-center justify-center text-3xl sm:text-4xl shrink-0 shadow-lg">
                  {isTraveler ? '🧭' : '⛵'}
                </div>
              )}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2.5">
                  <h1 className="text-2xl sm:text-3xl font-bold text-white tracking-tight">
                    {profile.display_name || `@${profile.handle}`}
                  </h1>
                  <span
                    className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                      isTraveler
                        ? 'bg-orange-950/60 border-orange-600/40 text-orange-200'
                        : 'bg-cyan-950/60 border-cyan-600/40 text-cyan-200'
                    }`}
                  >
                    {isTraveler ? '🧭 Cestovatel' : '⛵ Kapitán'}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs sm:text-sm text-slate-400">
                  <span className="font-mono text-cyan-300">@{profile.handle}</span>
                  {profile.home_port && (
                    <span className="flex items-center gap-1">
                      <span>📍</span>
                      <span>{profile.home_port}</span>
                    </span>
                  )}
                </div>
                {profile.bio && (
                  <p className="text-sm text-slate-300 leading-relaxed max-w-2xl pt-1 whitespace-pre-wrap">
                    {profile.bio}
                  </p>
                )}
              </div>
            </div>

            {/* Social & RSS Links */}
            <div className="flex flex-wrap gap-2 md:justify-end shrink-0">
              {ytHref && (
                <a
                  href={ytHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-red-950/60 hover:bg-red-900/70 border border-red-700/40 text-red-200 text-xs font-semibold transition flex items-center gap-1.5"
                >
                  <span>▶️</span>
                  <span>YouTube</span>
                </a>
              )}
              {fbHref && (
                <a
                  href={fbHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-blue-950/60 hover:bg-blue-900/70 border border-blue-700/40 text-blue-200 text-xs font-semibold transition flex items-center gap-1.5"
                >
                  <span>📘</span>
                  <span>Facebook</span>
                </a>
              )}
              {igHref && (
                <a
                  href={igHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-pink-950/60 hover:bg-pink-900/70 border border-pink-700/40 text-pink-200 text-xs font-semibold transition flex items-center gap-1.5"
                >
                  <span>📸</span>
                  <span>Instagram</span>
                </a>
              )}
              {webHref && (
                <a
                  href={webHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 text-xs font-semibold transition flex items-center gap-1.5"
                >
                  <span>🌐</span>
                  <span>Web</span>
                </a>
              )}
              <a
                href={rssHref}
                target="_blank"
                rel="noopener noreferrer"
                className="px-3 py-1.5 rounded-lg bg-amber-950/60 hover:bg-amber-900/70 border border-amber-700/40 text-amber-200 text-xs font-semibold transition flex items-center gap-1.5"
              >
                <span>📡</span>
                <span>RSS</span>
              </a>
            </div>
          </div>
        </section>

        {/* 4 KPI Cards */}
        <section className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          <div className="rounded-xl bg-[#0f1011] border border-white/[0.06] p-4 sm:p-5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">⛵ Na moři</div>
            <div className="text-2xl sm:text-3xl font-bold text-cyan-300 font-mono mt-1">
              {Number(profile.stats.total_sea_nm || 0).toFixed(1)}
              <span className="text-sm font-normal text-slate-400 ml-1">NM</span>
            </div>
          </div>
          <div className="rounded-xl bg-[#0f1011] border border-white/[0.06] p-4 sm:p-5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">🥾 Po souši</div>
            <div className="text-2xl sm:text-3xl font-bold text-orange-300 font-mono mt-1">
              {Number(profile.stats.total_ashore_km || 0).toFixed(1)}
              <span className="text-sm font-normal text-slate-400 ml-1">km</span>
            </div>
          </div>
          <div className="rounded-xl bg-[#0f1011] border border-white/[0.06] p-4 sm:p-5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">🧭 Počet cest</div>
            <div className="text-2xl sm:text-3xl font-bold text-white font-mono mt-1">
              {profile.stats.voyages_count}
            </div>
          </div>
          <div className="rounded-xl bg-[#0f1011] border border-white/[0.06] p-4 sm:p-5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">📝 Zápisy / média</div>
            <div className="text-2xl sm:text-3xl font-bold text-emerald-300 font-mono mt-1">
              {profile.stats.entries_count}
              <span className="text-sm font-normal text-slate-400 ml-1">/ {profile.stats.media_count}</span>
            </div>
          </div>
        </section>

        {/* Overview Map */}
        {hasMapCoords && (
          <section className="rounded-2xl overflow-hidden border border-white/[0.08] bg-[#0f1011] shadow-xl">
            <div className="px-5 py-3 border-b border-white/[0.06] flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-100">🗺️ Přehledová mapa všech veřejných cest</h2>
              <span className="text-[11px] text-slate-400">OpenWaters Seamap · klikněte na trasu</span>
            </div>
            <div ref={mapContainerRef} className="w-full h-[360px] sm:h-[420px] bg-[#0c1b2e]" />
          </section>
        )}

        {/* Voyages Grid */}
        <section className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-lg font-bold text-white">Veřejné cesty a plavby</h2>
            <span className="text-xs text-slate-400 font-mono">{profile.voyages.length} cest</span>
          </div>

          {profile.voyages.length === 0 ? (
            <div className="rounded-2xl bg-[#0f1011] border border-white/[0.06] p-10 text-center space-y-2">
              <div className="text-3xl">🌊</div>
              <p className="text-sm font-medium text-slate-300">Zatím nejsou zveřejněny žádné cesty.</p>
              <p className="text-xs text-slate-500">Jakmile tvůrce nastaví deník jako veřejný, objeví se tady.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {profile.voyages.map((v: PortalVoyageSummary, idx: number) => {
                const dateLabel = formatDateRange(v.started_at, v.ended_at);
                const ytCount = Array.isArray(v.youtube_video_urls) ? v.youtube_video_urls.length : 0;
                const accent = VOYAGE_COLORS[idx % VOYAGE_COLORS.length];

                return (
                  <Link
                    key={v.id}
                    href={`/@${profile.handle}/${v.slug}`}
                    className="group rounded-2xl bg-[#0f1011] border border-white/[0.07] hover:border-cyan-500/50 p-5 flex flex-col justify-between gap-4 transition shadow-sm hover:shadow-cyan-950/30 hover:shadow-lg"
                  >
                    <div className="space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-full border border-white/10 bg-white/[0.04] text-slate-200"
                        >
                          <span
                            className="w-2 h-2 rounded-full"
                            style={{ backgroundColor: accent }}
                          />
                          {v.voyage_type === 'travel' ? '🧭 Cesta' : '⛵ Plavba'}
                        </span>
                        {dateLabel && <span className="text-[11px] text-slate-400">{dateLabel}</span>}
                      </div>

                      <div>
                        <h3 className="text-base font-bold text-white group-hover:text-cyan-300 transition line-clamp-2">
                          {v.title}
                        </h3>
                        <p className="text-xs text-slate-400 mt-0.5">{v.vessel_name}</p>
                      </div>

                      {(v.voyage_from || v.voyage_to) && (
                        <div className="text-xs text-slate-300 bg-white/[0.03] border border-white/[0.05] rounded-lg px-2.5 py-1.5 flex items-center gap-1.5 truncate">
                          <span>📍</span>
                          <span className="truncate">
                            {v.voyage_from || '—'} → {v.voyage_to || '—'}
                          </span>
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-white/[0.06] text-[11px] font-mono text-slate-300">
                      <div className="flex items-center gap-2.5">
                        <span className="text-cyan-300">⛵ {Number(v.sea_distance_nm || 0).toFixed(1)} NM</span>
                        {Number(v.ashore_distance_km || 0) > 0 && (
                          <span className="text-orange-300">🥾 {Number(v.ashore_distance_km).toFixed(1)} km</span>
                        )}
                      </div>
                      <div className="flex items-center gap-2 text-slate-400">
                        <span>📝 {v.entries_count}</span>
                        <span>📷 {v.media_count}</span>
                        {ytCount > 0 && <span className="text-red-300">▶️ {ytCount}</span>}
                      </div>
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
