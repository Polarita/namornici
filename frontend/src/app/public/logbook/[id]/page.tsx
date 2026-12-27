'use client';

import { useEffect, useState, useRef } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { publicApi, routesApi, MediaItem, PlannedRoute } from '@/lib/api';
import { attachOpenWatersFallback, getMapStyle, MAP_LAYERS, MapLayerId } from '@/lib/map-styles';
import { API_BASE } from '@/lib/paths';
import { formatCoords } from '@/lib/units';
import {
  buildSegmentedTrackGeoJson,
  computeSplitTrackStats,
  findActiveStoryItem,
  formatVideoDuration,
  interpolateReplayAt,
  SEGMENT_COLORS,
  SEGMENT_ICONS,
  SEGMENT_LABELS_CS,
} from '@/lib/track-segments';
import { createMap, maplibregl } from '@/lib/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';

interface GpsPoint {
  id?: number;
  latitude: number;
  longitude: number;
  speed: number | null;
  course: number | null;
  timestamp: string;
  terrain?: string | null;
  activity_mode?: string | null;
  water_depth_m?: number | null;
}

interface Logbook {
  id: string;
  vessel_id: string;
  vessel_name: string;
  title: string;
  voyage_from?: string;
  voyage_to?: string;
  status: string;
}

interface LogEntry {
  id: string;
  timestamp: string;
  latitude: number;
  longitude: number;
  course?: number | null;
  speed?: number | null;
  wind_direction?: number | null;
  wind_speed?: number | null;
  pressure?: number | null;
  notes?: string | null;
  category?: string | null;
}

const parseDateSafely = (dateStr: string) => {
  if (!dateStr) return new Date();
  let formatted = dateStr.includes('T') ? dateStr : dateStr.replace(' ', 'T');
  if (!formatted.endsWith('Z') && !/[+-]\d{2}:\d{2}$/.test(formatted)) {
    formatted += 'Z';
  }
  const d = new Date(formatted);
  return isNaN(d.getTime()) ? new Date() : d;
};

export default function PublicLogbookViewPage() {
  const params = useParams();
  const logbookId = params.id as string;

  const [logbook, setLogbook] = useState<Logbook | null>(null);
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [track, setTrack] = useState<GpsPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [layer, setLayer] = useState<MapLayerId>('openwaters');
  const [publicRoutes, setPublicRoutes] = useState<PlannedRoute[]>([]);
  const [publicMedia, setPublicMedia] = useState<MediaItem[]>([]);
  const [showAshore, setShowAshore] = useState(true);
  const [lightboxMedia, setLightboxMedia] = useState<MediaItem | null>(null);
  const [mounted, setMounted] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState<'connecting' | 'live' | 'reconnecting'>('connecting');
  const [replayProgress, setReplayProgress] = useState<number | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<1 | 5 | 20 | 60>(5);
  const [followCam, setFollowCam] = useState(true);
  const replayMarkerRef = useRef<maplibregl.Marker | null>(null);
  const replayElRef = useRef<HTMLDivElement | null>(null);
  const mediaMarkersRef = useRef<maplibregl.Marker[]>([]);
  const lastCamPanRef = useRef<number>(0);
  const hasFittedBoundsRef = useRef(false);
  const prevLayerRef = useRef<MapLayerId>('openwaters');

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<any | null>(null);

  useEffect(() => {
    setMounted(true);
  }, []);

  // 1. Fetch Logbook details and entries
  useEffect(() => {
    if (!mounted || !logbookId) return;

    async function loadData() {
      try {
        setLoading(true);
        setLoadError(null);
        const logData = await publicApi.getLogbook(logbookId);
        setLogbook(logData);

        const entriesData = await publicApi.listEntries(logbookId);
        setEntries(entriesData as unknown as LogEntry[]);
        publicApi.listMedia(logData.id).then(setPublicMedia).catch(() => setPublicMedia([]));

        try {
          const gpsData = await publicApi.getGpsTrack(logData.id);
          const sortedGps = [...gpsData].sort(
            (a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime()
          );
          setTrack(sortedGps as unknown as GpsPoint[]);
        } catch (gpsErr) {
          console.warn('Public GPS track unavailable:', gpsErr);
          setTrack([]);
        }
      } catch (err: any) {
        setLoadError(err?.message || 'Tento veřejný lodní deník není dostupný.');
      } finally {
        setLoading(false);
      }
    }

    loadData();
  }, [mounted, logbookId]);

  const drawPublicRoute = (map: any, pts: GpsPoint[], force = false) => {
    if (!map || (!force && !map.isStyleLoaded()) || pts.length === 0) return;
    for (const lid of ['route', 'pub-sail', 'pub-motor', 'pub-stationary', 'pub-ashore']) {
      if (map.getLayer(lid)) map.removeLayer(lid);
    }
    if (map.getSource('route')) map.removeSource('route');
    const geojson = buildSegmentedTrackGeoJson(pts, { showAshore });
    map.addSource('route', { type: 'geojson', data: geojson as any });
    map.addLayer({
      id: 'pub-sail', type: 'line', source: 'route',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'sail']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.sail, 'line-width': 4 },
    });
    map.addLayer({
      id: 'pub-motor', type: 'line', source: 'route',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'motor']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': '#7170ff', 'line-width': 4 },
    });
    map.addLayer({
      id: 'pub-stationary', type: 'line', source: 'route',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'stationary']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.stationary, 'line-width': 3 },
    });
    map.addLayer({
      id: 'pub-ashore', type: 'line', source: 'route',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'ashore']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.ashore, 'line-width': 3, 'line-dasharray': [2, 2] },
    });
    const coordinates = pts.map(p => [p.longitude, p.latitude]);
    if (!hasFittedBoundsRef.current) {
      const bounds = coordinates.reduce(
        (acc, coord) => acc.extend(coord as [number, number]),
        new maplibregl.LngLatBounds(coordinates[0] as [number, number], coordinates[0] as [number, number]),
      );
      map.fitBounds(bounds, { padding: 50, maxZoom: 15 });
      hasFittedBoundsRef.current = true;
    }
  };

  // 2. Initialize map once per logbook
  useEffect(() => {
    if (!mounted || !mapContainerRef.current || !logbook) return;
    const map = createMap({
      container: mapContainerRef.current,
      style: getMapStyle(prevLayerRef.current),
      center: [20.7150, 38.8300],
      zoom: 9,
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl(), 'top-left');
    const detachFallback = attachOpenWatersFallback(
      map,
      () => prevLayerRef.current === 'openwaters',
      () => setLayer('seamap'),
    );
    map.on('load', () => drawPublicRoute(map, track, true));
    const ro = new ResizeObserver(() => map.resize());
    ro.observe(mapContainerRef.current);
    return () => {
      detachFallback();
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, [mounted, logbook]);

  // 3. Update route when track loads
  useEffect(() => {
    const map = mapRef.current;
    if (!map || track.length === 0) return;
    if (map.isStyleLoaded()) {
      drawPublicRoute(map, track);
    }
  }, [track, showAshore]);

  // 4. Switch style without recreating WebGL context
  useEffect(() => {
    const map = mapRef.current;
    if (!map || prevLayerRef.current === layer) return;
    prevLayerRef.current = layer;
    map.setStyle(getMapStyle(layer));
    const onStyleLoad = () => drawPublicRoute(map, track, true);
    map.on('style.load', onStyleLoad);
    return () => {
      map.off('style.load', onStyleLoad);
    };
  }, [layer]);

  useEffect(() => {
    if (!logbook?.id) return;
    routesApi.listPublicForLogbook(logbook.id).then(setPublicRoutes).catch(() => setPublicRoutes([]));
  }, [logbook?.id]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const draw = (force = false) => {
      if (!force && !map.isStyleLoaded()) return;
      if (map.getLayer('public-planned-route-line')) map.removeLayer('public-planned-route-line');
      if (map.getSource('public-planned-route')) map.removeSource('public-planned-route');
      if (publicRoutes.length === 0) return;
      const r = publicRoutes[0];
      const coords = (r.geometry_coordinates && r.geometry_coordinates.length >= 2)
        ? r.geometry_coordinates
        : r.waypoints.map((w) => [w.longitude, w.latitude]);
      if (coords.length < 2) return;
      map.addSource('public-planned-route', {
        type: 'geojson',
        data: { type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: {} },
      });
      map.addLayer({
        id: 'public-planned-route-line',
        type: 'line',
        source: 'public-planned-route',
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': '#22d3ee', 'line-width': 3, 'line-dasharray': [2, 2], 'line-opacity': 0.9 },
      });
    };
    const onStyleLoad = () => draw(true);
    draw(false);
    map.on('style.load', onStyleLoad);
    return () => { map.off('style.load', onStyleLoad); };
  }, [publicRoutes, layer]);

  // 5. Connect anonymous SSE live stream for public logbook
  useEffect(() => {
    if (!mounted || !logbook?.id || !logbook?.vessel_id) return;
    setLiveStatus('connecting');
    const es = new EventSource(`${API_BASE}/tracking/stream/public/logbook/${logbook.id}`);

    es.onopen = () => setLiveStatus('live');
    es.onerror = () => setLiveStatus('reconnecting');
    es.addEventListener('connected', () => setLiveStatus('live'));
    es.addEventListener('gps_point', (ev: MessageEvent) => {
      try {
        const pt = JSON.parse(ev.data) as GpsPoint;
        if (typeof pt.latitude !== 'number' || typeof pt.longitude !== 'number') return;
        setTrack((prev) => {
          if (pt.id !== undefined && prev.some((p) => p.id === pt.id)) return prev;
          return [...prev, pt].sort(
            (a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime(),
          );
        });
      } catch {
        // Ignore malformed SSE event
      }
    });

    return () => {
      es.close();
    };
  }, [mounted, logbook?.id, logbook?.vessel_id]);

  // Draw public EXIF/ISO6709 media markers
  useEffect(() => {
    const map = mapRef.current;
    mediaMarkersRef.current.forEach((m) => m.remove());
    mediaMarkersRef.current = [];
    if (!map) return;
    publicMedia.forEach((m) => {
      if (typeof m.gps_latitude !== 'number' || typeof m.gps_longitude !== 'number') return;
      const isVid = m.type === 'video';
      const el = document.createElement('div');
      el.className = `w-7 h-7 rounded-full border-2 ${isVid ? 'border-purple-400' : 'border-emerald-400'} bg-slate-900/90 shadow-lg flex items-center justify-center text-sm cursor-pointer hover:scale-110 transition`;
      el.textContent = isVid ? '🎬' : '📷';
      el.addEventListener('click', () => setLightboxMedia(m));
      mediaMarkersRef.current.push(
        new maplibregl.Marker({ element: el }).setLngLat([m.gps_longitude, m.gps_latitude]).addTo(map),
      );
    });
    return () => {
      mediaMarkersRef.current.forEach((m) => m.remove());
      mediaMarkersRef.current = [];
    };
  }, [publicMedia, layer]);

  // 6. Smooth 60fps Replay loop & marker + growing trail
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
  const activeStory = activeReplay ? findActiveStoryItem(activeReplay.timestampMs, entries, publicMedia) : null;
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
        if (map.getLayer('pub-replay-trail-line')) map.removeLayer('pub-replay-trail-line');
        if (map.getSource('pub-replay-trail')) map.removeSource('pub-replay-trail');
      }
      return;
    }
    if (!replayMarkerRef.current) {
      const el = document.createElement('div');
      el.className = 'w-8 h-8 rounded-full bg-amber-500/95 border-2 border-white shadow-xl flex items-center justify-center text-sm pointer-events-none';
      replayElRef.current = el;
      replayMarkerRef.current = new maplibregl.Marker({ element: el }).setLngLat(activeReplay.lngLat).addTo(map);
    } else {
      replayMarkerRef.current.setLngLat(activeReplay.lngLat);
    }
    if (replayElRef.current) {
      replayElRef.current.textContent = SEGMENT_ICONS[activeReplay.mode] || '⛵';
      replayElRef.current.style.backgroundColor =
        activeReplay.mode === 'ashore' ? '#f97316' : (activeReplay.mode === 'sail' ? '#10b981' : '#7170ff');
    }
    if (map.isStyleLoaded() && activeReplay.trailCoordinates.length >= 2) {
      const data: any = { type: 'Feature', geometry: { type: 'LineString', coordinates: activeReplay.trailCoordinates }, properties: {} };
      const existing = map.getSource('pub-replay-trail') as maplibregl.GeoJSONSource | undefined;
      if (existing) existing.setData(data);
      else {
        map.addSource('pub-replay-trail', { type: 'geojson', data });
        map.addLayer({
          id: 'pub-replay-trail-line', type: 'line', source: 'pub-replay-trail',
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
  }, [replayProgress, track, layer, followCam, replayPlaying]);

  if (!mounted) {
    return <div className="min-h-screen bg-[#08090a]" />;
  }

  return (
    <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] font-sans flex flex-col h-screen overflow-hidden">
      {/* Header */}
      <header className="bg-[#0f1011] border-b border-white/[0.05] px-6 py-4 flex-shrink-0 flex items-center justify-between">
        <div className="flex items-center gap-4">
          <Link href="/" className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700/60 rounded-lg text-xs font-semibold tracking-tight transition flex items-center gap-1.5 shadow-lg shadow-black/20">
            🏠 Domů
          </Link>
          <div className="flex items-center gap-2">
            <span className={`text-xs font-bold uppercase tracking-wider px-2 py-0.5 rounded-full border ${
              liveStatus === 'live'
                ? 'text-emerald-300 bg-emerald-950/40 border-emerald-700/40'
                : 'text-amber-300 bg-amber-950/40 border-amber-700/40 animate-pulse'
            }`}>{liveStatus === 'live' ? 'Live' : 'Reconnect'}</span>
            <h1 className="text-sm font-semibold tracking-tight text-[#f7f8f8]">
              {logbook ? `${logbook.title} (Loď: ${logbook.vessel_name})` : loadError ? 'Deník není dostupný' : 'Načítám...'}
            </h1>
          </div>
        </div>
        <div className="text-[11px] text-[#8a8f98] font-medium hidden sm:block">
          Veřejná sledovací trasa
        </div>
      </header>

      {/* Main split view */}
      <div className="flex-1 flex flex-col md:flex-row overflow-hidden relative">
        {/* Left Side: Map Container */}
        <div className="w-full md:w-3/5 h-1/2 md:h-full md:flex-1 relative bg-[#0c1b2e] border-b md:border-b-0 md:border-r border-white/[0.05]">
          <div ref={mapContainerRef} className="w-full h-full" />
          
          {/* Compact Cinematic Replay bar */}
          {track.length > 1 && (
            <div className="absolute top-3 right-3 left-14 sm:left-auto z-10 bg-[#0f1011]/95 border border-white/[0.08] rounded-lg px-2.5 py-1.5 shadow-2xl backdrop-blur-sm flex items-center gap-2 max-w-[calc(100%-68px)] sm:w-[390px]">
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
                className={`px-1.5 py-0.5 rounded text-[10px] shrink-0 ${followCam ? 'bg-amber-600/80 text-white' : 'bg-white/[0.06] text-slate-400'}`}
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
                  : (track[track.length - 1]
                    ? parseDateSafely(track[track.length - 1].timestamp).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' })
                    : '')}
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

          {activeReplay && activeStory && (
            <div className="absolute top-14 right-3 z-10 bg-[#0f1011]/95 border border-amber-500/40 rounded-lg px-3 py-2 text-[11px] max-w-[280px] shadow-2xl space-y-1">
              <div className="text-[10px] text-amber-300 font-semibold">
                {SEGMENT_ICONS[activeReplay.mode]} {SEGMENT_LABELS_CS[activeReplay.mode]}
              </div>
              {activeStory.kind === 'media' ? (
                <button
                  type="button"
                  onClick={() => setLightboxMedia(activeStory.item as MediaItem)}
                  className="text-left text-slate-100 hover:text-white underline line-clamp-2"
                >
                  {activeStory.item.type === 'video' ? '🎬 ' : '📷 '}
                  {activeStory.item.caption || 'Médium z plavby'}
                </button>
              ) : (
                <p className="text-slate-200 line-clamp-2">{activeStory.item.notes || 'Záznam z plavby'}</p>
              )}
            </div>
          )}

          {lightboxMedia && (
            <div
              className="fixed inset-0 bg-black/90 z-50 flex items-center justify-center p-4"
              onClick={() => setLightboxMedia(null)}
            >
              <div className="max-w-4xl max-h-[90vh] flex flex-col items-center gap-2" onClick={(e) => e.stopPropagation()}>
                {lightboxMedia.type === 'video' ? (
                  <video src={lightboxMedia.url} controls playsInline className="max-h-[80vh] max-w-full rounded-lg bg-black" />
                ) : (
                  <img src={lightboxMedia.url} alt={lightboxMedia.caption || 'Fotografie'} className="max-h-[80vh] w-auto rounded-lg" />
                )}
                <div className="flex items-center gap-4 text-xs text-slate-200">
                  <span>{lightboxMedia.caption || ''}</span>
                  <button type="button" onClick={() => setLightboxMedia(null)} className="px-3 py-1 bg-slate-700 rounded">Zavřít</button>
                </div>
              </div>
            </div>
          )}

          {/* Layer switcher */}
          <div className="absolute bottom-6 left-6 z-10 bg-[#0f1011]/90 border border-white/[0.08] rounded-lg p-1 flex flex-wrap gap-1 shadow-2xl backdrop-blur-sm">
            {MAP_LAYERS.map((opt) => (
              <button
                key={opt.id}
                onClick={() => setLayer(opt.id)}
                title={opt.description}
                className={`px-3 py-1 rounded text-[10px] font-medium transition ${
                  layer === opt.id ? 'bg-[#5e6ad2] text-white' : 'text-[#8a8f98] hover:text-white'
                }`}
              >
                {opt.shortLabel}
              </button>
            ))}
          </div>
        </div>

        {/* Right Side: Logbook Timeline */}
        <div className="md:w-2/5 h-1/2 md:h-full overflow-y-auto bg-[#08090a]/70 backdrop-blur-lg flex flex-col">
          <div className="p-6 border-b border-white/[0.05] space-y-2 bg-[#0f1011]/20">
            <div className="flex justify-between items-center">
              <h3 className="text-xs font-semibold text-[#8a8f98] uppercase tracking-wider">Chronologické záznamy plavby</h3>
              <span className="text-[10px] font-mono-custom text-slate-500">Celkem {entries.length} bodů</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[10px]">
              <span className="px-2 py-0.5 rounded bg-emerald-950/50 border border-emerald-700/40 text-emerald-200 font-mono">
                ⛵ {splitStats.seaDistanceNm.toFixed(1)} NM
              </span>
              {splitStats.ashoreDistanceKm > 0 && (
                <button
                  type="button"
                  onClick={() => setShowAshore((v) => !v)}
                  className={`px-2 py-0.5 rounded border font-mono ${
                    showAshore
                      ? 'bg-orange-950/50 border-orange-700/40 text-orange-200'
                      : 'bg-slate-900 border-slate-700 text-slate-400'
                  }`}
                >
                  🥾 {splitStats.ashoreDistanceKm.toFixed(1)} km
                </button>
              )}
              {publicMedia.length > 0 && (
                <span className="px-2 py-0.5 rounded bg-indigo-950/50 border border-indigo-700/40 text-indigo-200 font-mono">
                  📷 {publicMedia.length}
                </span>
              )}
            </div>
          </div>

          <div className="flex-1 p-6 space-y-4">
            {loading ? (
              <div className="text-center py-12">
                <div className="animate-spin w-6 h-6 border-2 border-blue-500 border-t-transparent rounded-full mx-auto" />
                <p className="text-xs text-slate-500 mt-3 uppercase tracking-wider font-medium">Načítám data...</p>
              </div>
            ) : loadError ? (
              <div role="alert" className="text-center py-12 bg-red-950/30 border border-red-800/50 rounded-xl p-6">
                <p className="text-sm font-semibold text-red-200">{loadError}</p>
              </div>
            ) : entries.length === 0 ? (
              <div className="text-center py-16 bg-[#0f1011]/40 border border-white/[0.03] rounded-xl p-8">
                <span className="text-3xl mb-2 block">📝</span>
                <p className="text-sm font-semibold text-slate-300">Žádné veřejné záznamy</p>
                <p className="text-xs text-slate-500 mt-1 max-w-xs mx-auto">V tomto deníku zatím nejsou žádné záznamy kapitána o plavbě.</p>
              </div>
            ) : (
              <div className="relative border-l border-white/[0.05] pl-6 ml-3 space-y-8">
                {entries.map((entry) => (
                  <div key={entry.id} className="relative group">
                    {/* Pulsating timeline node */}
                    <span className="absolute -left-[31px] top-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-slate-900 border border-white/[0.1] group-hover:border-[#7170ff]/80 transition">
                      <span className="h-1.5 w-1.5 rounded-full bg-slate-500 group-hover:bg-[#7170ff] transition" />
                    </span>

                    <div className="bg-[#0f1011] border border-white/[0.05] rounded-xl p-4 shadow-sm hover:border-[#5e6ad2]/20 transition">
                      <div className="flex justify-between items-center mb-2 flex-wrap gap-1.5">
                        <span className="text-[10px] font-mono-custom text-[#7170ff] font-medium">
                          {parseDateSafely(entry.timestamp).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' })}
                        </span>
                        <span className="text-[10px] text-slate-500">
                          {parseDateSafely(entry.timestamp).toLocaleDateString('cs-CZ')}
                        </span>
                      </div>
                      
                      {entry.notes && (
                        <p className="text-xs text-[#d0d6e0] leading-relaxed mb-3">{entry.notes}</p>
                      )}

                      {/* Info grid */}
                      <div className="grid grid-cols-2 gap-2 text-[10px] text-slate-500 bg-white/[0.01] border border-white/[0.03] p-2 rounded">
                        {entry.latitude !== null && entry.latitude !== undefined && entry.longitude !== null && entry.longitude !== undefined && (
                          <div>📍 Pozice: <span className="text-slate-300 font-mono-custom">{formatCoords(entry.latitude, entry.longitude, 4)}</span></div>
                        )}
                        {entry.speed !== null && entry.speed !== undefined && (
                          <div>🚀 Rychlost: <span className="text-slate-300 font-mono-custom">{entry.speed} kn</span></div>
                        )}
                        {entry.course !== null && entry.course !== undefined && (
                          <div>🧭 Kurz: <span className="text-slate-300 font-mono-custom">{entry.course}°</span></div>
                        )}
                        {entry.pressure !== null && entry.pressure !== undefined && (
                          <div>📊 Tlak: <span className="text-slate-300 font-mono-custom">{entry.pressure} hPa</span></div>
                        )}
                        {entry.wind_speed !== null && entry.wind_speed !== undefined && (
                          <div>💨 Vítr: <span className="text-slate-300 font-mono-custom">{entry.wind_speed} kn {entry.wind_direction ? `(${entry.wind_direction}°)` : ''}</span></div>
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
    </div>
  );
}
