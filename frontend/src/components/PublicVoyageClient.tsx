'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { createMap, maplibregl } from '@/lib/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';
import { MediaItem, portalApi, PortalVoyageDetail } from '@/lib/api';
import { attachOpenWatersFallback, getMapStyle, MAP_LAYERS, MapLayerId } from '@/lib/map-styles';
import {
  buildSegmentedTrackGeoJson,
  computeSplitTrackStats,
  findActiveStoryItem,
  formatVideoDuration,
  interpolateReplayAt,
  SEGMENT_COLORS,
  SEGMENT_ICONS,
  SEGMENT_LABELS_CS,
  TrackPointLike,
} from '@/lib/track-segments';
import { formatCoords } from '@/lib/units';

const parseDateSafely = (dateStr?: string | null) => {
  if (!dateStr) return new Date();
  let formatted = dateStr.includes('T') ? dateStr : dateStr.replace(' ', 'T');
  if (!formatted.endsWith('Z') && !/[+-]\d{2}:\d{2}$/.test(formatted)) {
    formatted += 'Z';
  }
  const d = new Date(formatted);
  return Number.isNaN(d.getTime()) ? new Date() : d;
};

function extractYouTubeId(rawUrl: string): string | null {
  try {
    const u = new URL(rawUrl.trim());
    const host = u.hostname.replace(/^www\./, '').toLowerCase();
    let candidate: string | null = null;
    if (host === 'youtu.be') {
      candidate = u.pathname.replace(/^\/+/, '').split('/')[0] || null;
    } else if (host === 'youtube.com' || host === 'm.youtube.com') {
      if (u.pathname === '/watch') {
        candidate = u.searchParams.get('v');
      } else if (u.pathname.startsWith('/shorts/') || u.pathname.startsWith('/embed/') || u.pathname.startsWith('/live/')) {
        candidate = u.pathname.split('/')[2] || null;
      }
    }
    if (candidate && /^[a-zA-Z0-9_-]{11}$/.test(candidate)) {
      return candidate;
    }
  } catch {
    return null;
  }
  return null;
}

export default function PublicVoyageClient({ handle, slug }: { handle: string; slug: string }) {
  const [detail, setDetail] = useState<PortalVoyageDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [layer, setLayer] = useState<MapLayerId>('openwaters');
  const [showAshore, setShowAshore] = useState(true);
  const [lightboxMedia, setLightboxMedia] = useState<MediaItem | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);
  const [activeYouTubeId, setActiveYouTubeId] = useState<string | null>(null);

  const [replayProgress, setReplayProgress] = useState<number | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<1 | 5 | 20 | 60>(5);
  const [followCam, setFollowCam] = useState(true);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const replayMarkerRef = useRef<maplibregl.Marker | null>(null);
  const replayElRef = useRef<HTMLDivElement | null>(null);
  const mediaMarkersRef = useRef<maplibregl.Marker[]>([]);
  const lastCamPanRef = useRef<number>(0);
  const hasFittedBoundsRef = useRef(false);
  const prevLayerRef = useRef<MapLayerId>('openwaters');

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    hasFittedBoundsRef.current = false;
    portalApi
      .getVoyage(handle, slug)
      .then((data) => {
        if (!cancelled) setDetail(data);
      })
      .catch((err: any) => {
        if (!cancelled) setError(err?.message || 'Tato veřejná cesta není dostupná.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [handle, slug]);

  const track: TrackPointLike[] = detail
    ? [...(detail.gps_track || [])]
        .filter((p) => typeof p.latitude === 'number' && typeof p.longitude === 'number')
        .sort((a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime()) as TrackPointLike[]
    : [];

  const entries = detail?.entries || [];
  const media = detail?.media || [];
  const plannedRoutes = detail?.planned_routes || [];

  const drawOverlayLayers = (map: maplibregl.Map, force = false) => {
    if (!map || (!force && !map.isStyleLoaded())) return;

    // Segmented GPS track
    for (const lid of ['pv-sail', 'pv-motor', 'pv-stationary', 'pv-ashore']) {
      if (map.getLayer(lid)) map.removeLayer(lid);
    }
    if (map.getSource('pv-route')) map.removeSource('pv-route');

    if (track.length > 0) {
      const geojson = buildSegmentedTrackGeoJson(track, { showAshore });
      map.addSource('pv-route', { type: 'geojson', data: geojson as any });
      map.addLayer({
        id: 'pv-sail',
        type: 'line',
        source: 'pv-route',
        filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'sail']],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': SEGMENT_COLORS.sail, 'line-width': 4 },
      });
      map.addLayer({
        id: 'pv-motor',
        type: 'line',
        source: 'pv-route',
        filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'motor']],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': SEGMENT_COLORS.motor, 'line-width': 4 },
      });
      map.addLayer({
        id: 'pv-stationary',
        type: 'line',
        source: 'pv-route',
        filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'stationary']],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': SEGMENT_COLORS.stationary, 'line-width': 3 },
      });
      map.addLayer({
        id: 'pv-ashore',
        type: 'line',
        source: 'pv-route',
        filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'ashore']],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': SEGMENT_COLORS.ashore, 'line-width': 3, 'line-dasharray': [2, 2] },
      });
    }

    // Planned route dashed cyan overlay
    if (map.getLayer('pv-planned-line')) map.removeLayer('pv-planned-line');
    if (map.getSource('pv-planned')) map.removeSource('pv-planned');

    let plannedCoords: [number, number][] = [];
    if (plannedRoutes.length > 0) {
      const r = plannedRoutes[0];
      plannedCoords =
        r.geometry_coordinates && r.geometry_coordinates.length >= 2
          ? r.geometry_coordinates
          : (r.waypoints || []).map((w) => [w.longitude, w.latitude]);
      if (plannedCoords.length >= 2) {
        map.addSource('pv-planned', {
          type: 'geojson',
          data: {
            type: 'Feature',
            geometry: { type: 'LineString', coordinates: plannedCoords },
            properties: {},
          },
        });
        map.addLayer({
          id: 'pv-planned-line',
          type: 'line',
          source: 'pv-planned',
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: {
            'line-color': '#22d3ee',
            'line-width': 3,
            'line-dasharray': [2, 2],
            'line-opacity': 0.9,
          },
        });
      }
    }

    if (!hasFittedBoundsRef.current) {
      const allCoords: [number, number][] = [
        ...track.map((p): [number, number] => [p.longitude, p.latitude]),
        ...plannedCoords,
      ];
      if (allCoords.length > 0) {
        const bounds = allCoords.reduce(
          (acc, c) => acc.extend(c),
          new maplibregl.LngLatBounds(allCoords[0], allCoords[0]),
        );
        map.fitBounds(bounds, { padding: 50, maxZoom: 15 });
        hasFittedBoundsRef.current = true;
      }
    }
  };

  // Init MapLibre once per loaded voyage
  useEffect(() => {
    if (!detail || !mapContainerRef.current) return;
    const map = createMap({
      container: mapContainerRef.current,
      style: getMapStyle(prevLayerRef.current),
      center: [16.4, 43.5],
      zoom: 8,
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl(), 'top-left');
    const detachFallback = attachOpenWatersFallback(
      map,
      () => prevLayerRef.current === 'openwaters',
      () => setLayer('seamap'),
    );
    map.on('load', () => drawOverlayLayers(map, true));
    const ro = new ResizeObserver(() => map.resize());
    ro.observe(mapContainerRef.current);
    return () => {
      detachFallback();
      ro.disconnect();
      map.remove();
      mapRef.current = null;
      replayMarkerRef.current = null;
      replayElRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail?.logbook?.id]);

  // Redraw tracks on toggle change
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.isStyleLoaded()) return;
    drawOverlayLayers(map);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showAshore, detail?.logbook?.id]);

  // Switch map layer without destroying WebGL context
  useEffect(() => {
    const map = mapRef.current;
    if (!map || prevLayerRef.current === layer) return;
    prevLayerRef.current = layer;
    map.setStyle(getMapStyle(layer));
    const onStyleLoad = () => drawOverlayLayers(map, true);
    map.on('style.load', onStyleLoad);
    return () => {
      map.off('style.load', onStyleLoad);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layer]);

  // Media pins (safe DOM creation with textContent only — no innerHTML)
  useEffect(() => {
    const map = mapRef.current;
    mediaMarkersRef.current.forEach((m) => m.remove());
    mediaMarkersRef.current = [];
    if (!map || !detail) return;

    media.forEach((m) => {
      if (typeof m.gps_latitude !== 'number' || typeof m.gps_longitude !== 'number') return;
      const isVid = m.type === 'video';
      const el = document.createElement('button');
      el.type = 'button';
      el.className = `w-7 h-7 rounded-full border-2 ${
        isVid ? 'border-purple-400' : 'border-emerald-400'
      } bg-slate-900/90 shadow-lg flex items-center justify-center text-sm cursor-pointer hover:scale-110 transition`;
      el.textContent = isVid ? '🎬' : '📷';
      el.title = m.caption || (isVid ? 'Video z cesty' : 'Fotografie z cesty');
      el.addEventListener('click', () => setLightboxMedia(m));

      mediaMarkersRef.current.push(
        new maplibregl.Marker({ element: el }).setLngLat([m.gps_longitude, m.gps_latitude]).addTo(map),
      );
    });

    return () => {
      mediaMarkersRef.current.forEach((m) => m.remove());
      mediaMarkersRef.current = [];
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail?.logbook?.id, layer]);

  // 60fps Replay animation loop
  useEffect(() => {
    if (!replayPlaying || track.length < 2) return;
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const dtSec = Math.min(0.1, (now - lastTs) / 1000);
      lastTs = now;
      setReplayProgress((prev) => {
        const cur = prev === null ? 0 : prev;
        const next = cur + dtSec * replaySpeed;
        if (next >= track.length - 1) {
          setReplayPlaying(false);
          return track.length - 1;
        }
        return next;
      });
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [replayPlaying, replaySpeed, track.length]);

  const activeReplay = replayProgress !== null ? interpolateReplayAt(track, replayProgress) : null;
  const activeStory = activeReplay
    ? findActiveStoryItem(activeReplay.timestampMs, entries as any, media)
    : null;
  const splitStats = computeSplitTrackStats(track);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !activeReplay) {
      if (replayMarkerRef.current) {
        replayMarkerRef.current.remove();
        replayMarkerRef.current = null;
        replayElRef.current = null;
      }
      if (map && map.isStyleLoaded()) {
        if (map.getLayer('pv-replay-trail-line')) map.removeLayer('pv-replay-trail-line');
        if (map.getSource('pv-replay-trail')) map.removeSource('pv-replay-trail');
      }
      return;
    }

    if (!replayMarkerRef.current) {
      const el = document.createElement('div');
      el.className =
        'w-8 h-8 rounded-full bg-amber-500/95 border-2 border-white shadow-xl flex items-center justify-center text-sm pointer-events-none';
      replayElRef.current = el;
      replayMarkerRef.current = new maplibregl.Marker({ element: el })
        .setLngLat(activeReplay.lngLat)
        .addTo(map);
    } else {
      replayMarkerRef.current.setLngLat(activeReplay.lngLat);
    }

    if (replayElRef.current) {
      replayElRef.current.textContent = SEGMENT_ICONS[activeReplay.mode] || '⛵';
      replayElRef.current.style.backgroundColor =
        activeReplay.mode === 'ashore'
          ? SEGMENT_COLORS.ashore
          : activeReplay.mode === 'sail'
            ? SEGMENT_COLORS.sail
            : SEGMENT_COLORS.motor;
    }

    if (map.isStyleLoaded() && activeReplay.trailCoordinates.length >= 2) {
      const data: any = {
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: activeReplay.trailCoordinates },
        properties: {},
      };
      const existing = map.getSource('pv-replay-trail') as maplibregl.GeoJSONSource | undefined;
      if (existing) existing.setData(data);
      else {
        map.addSource('pv-replay-trail', { type: 'geojson', data });
        map.addLayer({
          id: 'pv-replay-trail-line',
          type: 'line',
          source: 'pv-replay-trail',
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#facc15', 'line-width': 5, 'line-opacity': 0.9 },
        });
      }
    }

    if (followCam && replayPlaying) {
      const now = performance.now();
      if (now - lastCamPanRef.current > 350) {
        lastCamPanRef.current = now;
        map.easeTo({ center: activeReplay.lngLat, duration: 300, essential: true });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [replayProgress, layer, followCam, replayPlaying]);

  const currentPageUrl =
    typeof window !== 'undefined'
      ? window.location.href
      : `https://denik.namornici.online/@${handle}/${slug}`;

  const handleCopyLink = () => {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(currentPageUrl).catch(() => {});
    }
    setCopiedUrl(true);
    setTimeout(() => setCopiedUrl(false), 2500);
  };

  const facebookShareUrl = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(currentPageUrl)}`;

  if (loading) {
    return (
      <div className="min-h-screen bg-[#08090a] text-slate-100 flex items-center justify-center p-6">
        <div className="text-center space-y-3">
          <div className="animate-spin w-8 h-8 border-2 border-cyan-400 border-t-transparent rounded-full mx-auto" />
          <p className="text-sm text-slate-400">Načítám cestu…</p>
        </div>
      </div>
    );
  }

  if (error || !detail) {
    return (
      <div className="min-h-screen bg-[#08090a] text-slate-100 flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-[#0f1011] border border-white/[0.08] rounded-2xl p-8 text-center space-y-4">
          <div className="text-4xl">🌊</div>
          <h1 className="text-xl font-bold text-white">Cesta není dostupná</h1>
          <p className="text-sm text-slate-400">{error || 'Tento deník je soukromý nebo neexistuje.'}</p>
          <Link
            href={`/@${handle}`}
            className="inline-flex items-center gap-2 px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-sm font-semibold transition"
          >
            ← Zpět na profil @{handle}
          </Link>
        </div>
      </div>
    );
  }

  const youtubeIds = (detail.logbook.youtube_video_urls || [])
    .map((u) => ({ url: u, id: extractYouTubeId(u) }))
    .filter((x): x is { url: string; id: string } => x.id !== null);

  const seaNm = Number(detail.stats?.sea_distance_nm ?? splitStats.seaDistanceNm ?? 0);
  const ashoreKm = Number(detail.stats?.ashore_distance_km ?? splitStats.ashoreDistanceKm ?? 0);

  return (
    <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] font-sans flex flex-col lg:h-screen lg:overflow-hidden">
      {/* Header */}
      <header className="bg-[#0f1011] border-b border-white/[0.06] px-4 sm:px-6 py-3 flex-shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3 min-w-0">
          <Link
            href={`/@${detail.owner.handle}`}
            className="px-2.5 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700/60 rounded-lg text-xs font-semibold transition flex items-center gap-1.5 shrink-0"
          >
            {detail.owner?.avatar_url && (
              <img
                src={detail.owner.avatar_url}
                alt={detail.owner.display_name || detail.owner.handle}
                className="w-7 h-7 rounded-lg object-cover border border-cyan-400/30 shrink-0"
              />
            )}
            <span>← @{detail.owner.handle}</span>
          </Link>
          <div className="min-w-0">
            <h1 className="text-sm sm:text-base font-bold text-white truncate flex items-center gap-2">
              <span>{detail.logbook.voyage_type === 'travel' ? '🧭' : '⛵'}</span>
              <span className="truncate">{detail.logbook.title}</span>
            </h1>
            <p className="text-[11px] text-slate-400 truncate">
              {detail.logbook.vessel_name}
              {detail.logbook.voyage_from || detail.logbook.voyage_to
                ? ` · ${detail.logbook.voyage_from || '—'} → ${detail.logbook.voyage_to || '—'}`
                : ''}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <a
            href={facebookShareUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="px-3 py-1.5 rounded-lg bg-blue-600/25 hover:bg-blue-600/40 border border-blue-500/40 text-blue-200 text-xs font-semibold transition flex items-center gap-1.5"
          >
            <span>📘</span>
            <span className="hidden sm:inline">Sdílet na Facebook</span>
            <span className="sm:hidden">Facebook</span>
          </a>
          <button
            type="button"
            onClick={handleCopyLink}
            className="px-3 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-emerald-200 text-xs font-semibold transition flex items-center gap-1.5"
          >
            <span>{copiedUrl ? '✅' : '🔗'}</span>
            <span>{copiedUrl ? 'Zkopírováno' : 'Kopírovat odkaz'}</span>
          </button>
        </div>
      </header>

      {/* Main split view */}
      <div className="flex-1 flex flex-col lg:flex-row lg:overflow-hidden relative">
        {/* Left: Map */}
        <div className="w-full lg:w-3/5 min-h-[420px] h-[55vh] lg:h-full lg:flex-1 relative bg-[#0c1b2e] border-b lg:border-b-0 lg:border-r border-white/[0.06]">
          <div ref={mapContainerRef} className="w-full h-full" />

          {/* Replay Bar */}
          {track.length > 1 && (
            <div className="absolute top-3 right-3 left-14 sm:left-auto z-10 bg-[#0f1011]/95 border border-white/[0.08] rounded-lg px-2.5 py-1.5 shadow-2xl backdrop-blur-sm flex items-center gap-2 max-w-[calc(100%-68px)] sm:w-[400px]">
              <button
                type="button"
                onClick={() => {
                  if (replayProgress === null || replayProgress >= track.length - 1) {
                    setReplayProgress(0);
                    setReplayPlaying(true);
                  } else {
                    setReplayPlaying((p) => !p);
                  }
                }}
                className="w-6 h-6 flex items-center justify-center rounded bg-[#5e6ad2] hover:bg-[#7170ff] text-white text-[10px] font-bold shrink-0"
              >
                {replayPlaying ? '⏸' : '▶'}
              </button>
              <button
                type="button"
                onClick={() => setReplaySpeed((s) => (s === 1 ? 5 : s === 5 ? 20 : s === 20 ? 60 : 1))}
                className="px-1.5 py-0.5 rounded bg-white/[0.06] text-slate-200 text-[10px] font-mono shrink-0"
              >
                {replaySpeed}×
              </button>
              <button
                type="button"
                onClick={() => setFollowCam((v) => !v)}
                className={`px-1.5 py-0.5 rounded text-[10px] shrink-0 ${
                  followCam ? 'bg-amber-600/80 text-white' : 'bg-white/[0.06] text-slate-400'
                }`}
                title="Sledovat kamerou"
              >
                🎥
              </button>
              <input
                type="range"
                min={0}
                max={track.length - 1}
                step={0.05}
                value={replayProgress ?? track.length - 1}
                onChange={(e) => {
                  setReplayPlaying(false);
                  setReplayProgress(Number(e.target.value));
                }}
                aria-label="Přehrání trasy"
                className="flex-1 min-w-[60px] accent-amber-400"
              />
              <span className="text-[10px] font-mono text-slate-300 shrink-0">
                {activeReplay
                  ? `${SEGMENT_ICONS[activeReplay.mode]} ${new Date(activeReplay.timestampMs).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' })}`
                  : parseDateSafely(track[track.length - 1]?.timestamp).toLocaleTimeString('cs-CZ', {
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
              </span>
              {replayProgress !== null && (
                <button
                  type="button"
                  onClick={() => {
                    setReplayPlaying(false);
                    setReplayProgress(null);
                  }}
                  className="text-slate-400 hover:text-white text-[10px] shrink-0"
                >
                  ✕
                </button>
              )}
            </div>
          )}

          {/* Story Overlay */}
          {activeReplay && activeStory && (
            <div className="absolute top-14 right-3 z-10 bg-[#0f1011]/95 border border-amber-500/40 rounded-lg px-3 py-2 text-[11px] max-w-[280px] shadow-2xl space-y-1">
              <div className="text-[10px] text-amber-300 font-semibold">
                {SEGMENT_ICONS[activeReplay.mode]} {SEGMENT_LABELS_CS[activeReplay.mode]}
                {activeReplay.speedKn !== null ? ` · ${activeReplay.speedKn.toFixed(1)} kn` : ''}
              </div>
              {activeStory.kind === 'media' ? (
                <button
                  type="button"
                  onClick={() => setLightboxMedia(activeStory.item as MediaItem)}
                  className="text-left text-slate-100 hover:text-white underline line-clamp-2"
                >
                  {activeStory.item.type === 'video' ? '🎬 ' : '📷 '}
                  {activeStory.item.caption || 'Médium z cesty'}
                </button>
              ) : (
                <p className="text-slate-200 line-clamp-2">{activeStory.item.notes || 'Záznam z cesty'}</p>
              )}
            </div>
          )}

          {/* Layer switcher */}
          <div className="absolute bottom-4 left-4 z-10 bg-[#0f1011]/90 border border-white/[0.08] rounded-lg p-1 flex flex-wrap gap-1 shadow-2xl backdrop-blur-sm">
            {MAP_LAYERS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setLayer(opt.id)}
                title={opt.description}
                className={`px-2.5 py-1 rounded text-[10px] font-medium transition ${
                  layer === opt.id ? 'bg-[#5e6ad2] text-white' : 'text-[#8a8f98] hover:text-white'
                }`}
              >
                {opt.shortLabel}
              </button>
            ))}
          </div>
        </div>

        {/* Right: Stats, YouTube, Timeline */}
        <div className="lg:w-2/5 lg:h-full lg:overflow-y-auto bg-[#08090a]/90 flex flex-col">
          {/* Stats & Owner Summary */}
          <div className="p-5 border-b border-white/[0.06] space-y-3 bg-[#0f1011]/60">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Link
                href={`/@${detail.owner.handle}`}
                className="flex items-center gap-2 text-xs text-slate-300 hover:text-cyan-300 transition"
              >
                <span className="w-6 h-6 rounded-full bg-cyan-950/70 border border-cyan-700/50 flex items-center justify-center text-xs">
                  {detail.owner.traveler_mode === 'traveler' ? '🧭' : '⛵'}
                </span>
                <span className="font-semibold">{detail.owner.display_name || `@${detail.owner.handle}`}</span>
                <span className="font-mono text-cyan-400">@{detail.owner.handle}</span>
              </Link>
              <span className="text-[11px] font-mono text-slate-400">
                {detail.stats?.entries_count ?? entries.length} zápisů
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span className="px-2.5 py-1 rounded-lg bg-emerald-950/50 border border-emerald-700/40 text-emerald-200 font-mono">
                ⛵ {seaNm.toFixed(1)} NM
              </span>
              {ashoreKm > 0 && (
                <button
                  type="button"
                  onClick={() => setShowAshore((v) => !v)}
                  className={`px-2.5 py-1 rounded-lg border font-mono transition ${
                    showAshore
                      ? 'bg-orange-950/50 border-orange-700/40 text-orange-200'
                      : 'bg-slate-900 border-slate-700 text-slate-400'
                  }`}
                >
                  🥾 {ashoreKm.toFixed(1)} km {showAshore ? '(zobrazeno)' : '(skryto)'}
                </button>
              )}
              {media.length > 0 && (
                <span className="px-2.5 py-1 rounded-lg bg-indigo-950/50 border border-indigo-700/40 text-indigo-200 font-mono">
                  📷 {media.length} médií
                </span>
              )}
              {plannedRoutes.length > 0 && (
                <span className="px-2.5 py-1 rounded-lg bg-cyan-950/50 border border-cyan-700/40 text-cyan-200 font-mono">
                  🧭 Plánovaná trasa
                </span>
              )}
            </div>
          </div>

          {/* YouTube Videos Panel */}
          {youtubeIds.length > 0 && (
            <div className="p-5 border-b border-white/[0.06] space-y-3 bg-[#0f1011]/30">
              <h2 className="text-xs font-semibold text-red-300 uppercase tracking-wider flex items-center gap-1.5">
                <span>▶️</span>
                <span>YouTube videa z cesty ({youtubeIds.length})</span>
              </h2>
              <div className="grid grid-cols-1 gap-3">
                {youtubeIds.map(({ id }) => {
                  const isPlaying = activeYouTubeId === id;
                  return (
                    <div key={id} className="rounded-xl overflow-hidden border border-white/[0.08] bg-black">
                      {isPlaying ? (
                        <div className="aspect-video w-full">
                          <iframe
                            src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0`}
                            title="YouTube video z cesty"
                            className="w-full h-full"
                            referrerPolicy="strict-origin-when-cross-origin"
                            loading="eager"
                            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                            allowFullScreen
                          />
                        </div>
                      ) : (
                        <div className="relative group">
                          <img
                            src={`https://img.youtube.com/vi/${id}/hqdefault.jpg`}
                            alt="Náhled YouTube videa"
                            className="w-full aspect-video object-cover opacity-90 group-hover:opacity-100 transition"
                          />
                          <button
                            type="button"
                            onClick={() => setActiveYouTubeId(id)}
                            className="absolute inset-0 flex items-center justify-center bg-black/30 group-hover:bg-black/20 transition"
                            aria-label="Přehrát YouTube video"
                          >
                            <span className="w-12 h-12 rounded-full bg-red-600/95 text-white flex items-center justify-center text-lg shadow-xl">
                              ▶
                            </span>
                          </button>
                        </div>
                      )}
                      <div className="px-3 py-1.5 bg-[#0f1011] flex items-center justify-between text-[11px]">
                        <span className="text-slate-400 font-mono truncate">{id}</span>
                        <a
                          href={`https://www.youtube.com/watch?v=${id}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-red-300 hover:text-red-200 underline shrink-0"
                        >
                          Otevřít na YouTube ↗
                        </a>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Photo & Media Gallery */}
          {media.length > 0 && (
            <div className="p-5 border-b border-white/[0.06] space-y-3 bg-[#0f1011]/20">
              <h2 className="text-xs font-semibold text-indigo-300 uppercase tracking-wider flex items-center gap-1.5">
                <span>📷</span>
                <span>Fotogalerie cesty ({media.length})</span>
              </h2>
              <div className="grid grid-cols-3 gap-2">
                {media.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setLightboxMedia(m)}
                    title={m.caption || (m.type === 'video' ? 'Video z cesty' : 'Fotografie z cesty')}
                    className="group relative aspect-square rounded-lg overflow-hidden bg-slate-900 border border-white/[0.07] hover:border-cyan-400/60 transition"
                  >
                    <img
                      src={m.thumbnail_url || m.url}
                      alt={m.caption || 'Médium z cesty'}
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-105 transition duration-200"
                    />
                    {m.type === 'video' && (
                      <span className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-purple-900/90 text-[10px] text-purple-100">
                        🎬
                      </span>
                    )}
                    {typeof m.gps_latitude === 'number' && typeof m.gps_longitude === 'number' && (
                      <span
                        className="absolute bottom-1 right-1 w-4 h-4 rounded-full bg-emerald-950/90 border border-emerald-400/60 flex items-center justify-center text-[9px]"
                        title="Má GPS polohu na mapě"
                      >
                        📍
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Chronological Entries Timeline */}
          <div className="flex-1 p-5 space-y-4">
            <h2 className="text-xs font-semibold text-[#8a8f98] uppercase tracking-wider">
              Chronologické záznamy cesty
            </h2>

            {entries.length === 0 ? (
              <div className="text-center py-12 bg-[#0f1011]/40 border border-white/[0.04] rounded-xl p-6">
                <span className="text-3xl mb-2 block">📝</span>
                <p className="text-sm font-semibold text-slate-300">Zatím žádné záznamy</p>
              </div>
            ) : (
              <div className="relative border-l border-white/[0.08] pl-5 ml-2.5 space-y-5">
                {entries.map((entry: any) => (
                  <div key={entry.id} className="relative group">
                    <span className="absolute -left-[29px] top-1.5 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-slate-900 border border-white/[0.15] group-hover:border-cyan-400 transition">
                      <span className="h-1.5 w-1.5 rounded-full bg-slate-500 group-hover:bg-cyan-400 transition" />
                    </span>

                    <div className="bg-[#0f1011] border border-white/[0.06] rounded-xl p-4 space-y-2.5 hover:border-cyan-500/30 transition">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-cyan-300 font-semibold">
                            {parseDateSafely(entry.timestamp).toLocaleTimeString('cs-CZ', {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </span>
                          {entry.category && (
                            <span className="px-1.5 py-0.5 rounded bg-white/[0.05] text-slate-300 uppercase tracking-wider">
                              {entry.category}
                            </span>
                          )}
                        </div>
                        <span className="text-slate-500">
                          {parseDateSafely(entry.timestamp).toLocaleDateString('cs-CZ')}
                        </span>
                      </div>

                      {entry.notes && (
                        <p className="text-xs text-[#d0d6e0] leading-relaxed whitespace-pre-wrap">
                          {entry.notes}
                        </p>
                      )}

                      <div className="grid grid-cols-2 gap-2 text-[10px] text-slate-400 bg-white/[0.02] border border-white/[0.04] p-2 rounded">
                        {typeof entry.latitude === 'number' && typeof entry.longitude === 'number' && (
                          <div>
                            📍 <span className="text-slate-200 font-mono">{formatCoords(entry.latitude, entry.longitude, 4)}</span>
                          </div>
                        )}
                        {typeof entry.speed === 'number' && (
                          <div>
                            🚀 <span className="text-slate-200 font-mono">{entry.speed.toFixed(1)} kn</span>
                          </div>
                        )}
                        {typeof entry.course === 'number' && (
                          <div>
                            🧭 <span className="text-slate-200 font-mono">{entry.course}°</span>
                          </div>
                        )}
                        {typeof entry.wind_speed === 'number' && (
                          <div>
                            💨 <span className="text-slate-200 font-mono">{entry.wind_speed} kn{entry.wind_direction ? ` (${entry.wind_direction}°)` : ''}</span>
                          </div>
                        )}
                        {typeof entry.pressure === 'number' && (
                          <div>
                            📊 <span className="text-slate-200 font-mono">{entry.pressure} hPa</span>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Media Lightbox */}
      {lightboxMedia && (
        <div
          className="fixed inset-0 bg-black/90 z-50 flex items-center justify-center p-4"
          onClick={() => setLightboxMedia(null)}
        >
          <div
            className="max-w-4xl max-h-[90vh] flex flex-col items-center gap-3"
            onClick={(e) => e.stopPropagation()}
          >
            {lightboxMedia.type === 'video' ? (
              <video
                src={lightboxMedia.url}
                controls
                playsInline
                className="max-h-[78vh] max-w-full rounded-xl bg-black"
              />
            ) : (
              <img
                src={lightboxMedia.url}
                alt={lightboxMedia.caption || 'Fotografie z cesty'}
                className="max-h-[78vh] w-auto rounded-xl"
              />
            )}
            <div className="flex flex-wrap items-center justify-center gap-3 text-xs text-slate-200">
              <span>{lightboxMedia.caption || ''}</span>
              {lightboxMedia.duration_s ? (
                <span className="font-mono text-purple-300">
                  {formatVideoDuration(lightboxMedia.duration_s)}
                </span>
              ) : null}
              {media.length > 1 && (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      const idx = media.findIndex((x) => x.id === lightboxMedia.id);
                      const prevIdx = idx <= 0 ? media.length - 1 : idx - 1;
                      setLightboxMedia(media[prevIdx]);
                    }}
                    className="px-3 py-1 bg-slate-800 hover:bg-slate-700 rounded-lg font-medium"
                    aria-label="Předchozí"
                  >
                    ← Předchozí
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const idx = media.findIndex((x) => x.id === lightboxMedia.id);
                      const nextIdx = idx >= media.length - 1 ? 0 : idx + 1;
                      setLightboxMedia(media[nextIdx]);
                    }}
                    className="px-3 py-1 bg-slate-800 hover:bg-slate-700 rounded-lg font-medium"
                    aria-label="Další"
                  >
                    Další →
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => setLightboxMedia(null)}
                className="px-3 py-1 bg-slate-700 hover:bg-slate-600 rounded-lg font-medium"
              >
                Zavřít
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
