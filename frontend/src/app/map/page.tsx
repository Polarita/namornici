'use client';

import { useEffect, useState, useRef } from 'react';
import Link from 'next/link';
import { syncOfflineEntries, blockedEntryCount } from '@/lib/offline-entries';
import { vesselsApi, gpsApi, logbooksApi, entriesApi, trackingApi, mediaApi, routesApi, aisApi, AisLiveFeed, AisLiveVessel, MediaItem, PlannedRoute, VesselTrackerConfig, StreamConnectionState } from '@/lib/api';
import { attachOpenWatersFallback, getMapStyle, MAP_LAYERS, MapLayerId } from '@/lib/map-styles';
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
import Navbar from '@/components/Navbar';
import TrackingOnboardingGuide from '@/components/TrackingOnboardingGuide';
import HardwareTrackersPanel from '@/components/HardwareTrackersPanel';
import AisRadarPanel from '@/components/AisRadarPanel';

interface GpsPoint {
  id: number;
  latitude: number;
  longitude: number;
  speed: number | null;
  course: number | null;
  timestamp: string;
  source?: string | null;
  altitude?: number | null;
  terrain?: string | null;
  activity_mode?: string | null;
  water_depth_m?: number | null;
}

interface Vessel {
  id: string;
  name: string;
  vessel_type?: string | null;
}

interface LogbookEntry {
  id: string;
  timestamp: string;
  latitude: number | null;
  longitude: number | null;
  course: number | null;
  speed: number | null;
  wind_direction: number | null;
  wind_speed: number | null;
  pressure: number | null;
  temperature: number | null;
  notes: string | null;
  category: string | null;
}

const parseDateSafely = (dateStr: any) => {
  if (typeof dateStr !== 'string') return new Date();
  let formatted = dateStr.includes('T') ? dateStr : dateStr.replace(' ', 'T');
  if (!formatted.endsWith('Z') && !/[+-]\d{2}:\d{2}$/.test(formatted)) {
    formatted += 'Z';
  }
  const d = new Date(formatted);
  return isNaN(d.getTime()) ? new Date() : d;
};

export default function MapPage() {
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [selectedVesselId, setSelectedVesselId] = useState<string>('');
  const [track, setTrack] = useState<GpsPoint[]>([]);
  const [entries, setEntries] = useState<LogbookEntry[]>([]);
  const [photos, setPhotos] = useState<MediaItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [layer, setLayer] = useState<MapLayerId>('openwaters');
  const [plannedRoutes, setPlannedRoutes] = useState<PlannedRoute[]>([]);
  const [showPlannedRoute, setShowPlannedRoute] = useState(true);
  const [showWindy, setShowWindy] = useState(false);
  const [showAshore, setShowAshore] = useState(true);
  const [showAis, setShowAis] = useState(true);
  const [showAisPanel, setShowAisPanel] = useState(false);
  const [includeExternalAis, setIncludeExternalAis] = useState(true);
  const [aisFeed, setAisFeed] = useState<AisLiveFeed | null>(null);
  const [aisLoading, setAisLoading] = useState(false);
  const [mediaLightbox, setMediaLightbox] = useState<{ item: MediaItem; url: string } | null>(null);

  // Modal form states for manual entry
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [newPointLat, setNewPointLat] = useState<string>('38.8300');
  const [newPointLng, setNewPointLng] = useState<string>('20.7150');
  const [newPointSpeed, setNewPointSpeed] = useState<string>('5.0');
  const [newPointCourse, setNewPointCourse] = useState<string>('180');
  const [newPointTime, setNewPointTime] = useState<string>('');

  const [mounted, setMounted] = useState(false);
  const [blockedEntries, setBlockedEntries] = useState(0);
  const [token, setToken] = useState<string | null>(null);

  // Live SSE stream state
  const [streamState, setStreamState] = useState<StreamConnectionState>('connecting');

  // PWA watchPosition live broadcaster state
  const [isBroadcasting, setIsBroadcasting] = useState(false);
  const [sentGpsCount, setSentGpsCount] = useState(0);
  const [broadcastError, setBroadcastError] = useState<string | null>(null);
  const watchIdRef = useRef<number | null>(null);
  const lastSentPosRef = useRef<{ lat: number; lng: number; time: number } | null>(null);
  const wakeLockRef = useRef<any>(null);

  // Tracking configuration modal state
  const [isTrackingModalOpen, setIsTrackingModalOpen] = useState(false);
  const [trackerConfig, setTrackerConfig] = useState<VesselTrackerConfig | null>(null);
  const [trackerLoading, setTrackerLoading] = useState(false);
  const [trackerError, setTrackerError] = useState<string | null>(null);
  const [trackerNotice, setTrackerNotice] = useState<string | null>(null);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [garminUrlInput, setGarminUrlInput] = useState('');
  const [garminPasswordInput, setGarminPasswordInput] = useState('');
  const [clearGarminPassword, setClearGarminPassword] = useState(false);
  const [garminIntervalInput, setGarminIntervalInput] = useState('300');
  const [trackerEnabledInput, setTrackerEnabledInput] = useState(true);
  const [garminSyncing, setGarminSyncing] = useState(false);

  // Cinematic 60fps Replay state
  const [replayProgress, setReplayProgress] = useState<number | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<1 | 5 | 20 | 60>(5);
  const [followCam, setFollowCam] = useState(true);
  const replayMarkerRef = useRef<maplibregl.Marker | null>(null);
  const replayElRef = useRef<HTMLDivElement | null>(null);
  const lastCamPanRef = useRef<number>(0);

  const markersRef = useRef<any[]>([]);
  const aisMarkersRef = useRef<maplibregl.Marker[]>([]);
  const aisBoundsTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const aisFeedRef = useRef<AisLiveFeed | null>(null);
  const showAisRef = useRef<boolean>(true);
  const selectedVesselIdRef = useRef<string>('');
  const includeExternalAisRef = useRef<boolean>(true);
  const tokenRef = useRef<string | null>(null);
  const hasFittedBoundsRef = useRef<boolean>(false);
  const prevLayerRef = useRef<MapLayerId>('openwaters');

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);

  // 1. Load vessels list
  useEffect(() => {
    if (!mounted || !token) {
      if (mounted) setLoading(false);
      return;
    }

    const fetchVessels = async () => {
      try {
        const data = await vesselsApi.list(token) as Vessel[];
        setVessels(data);
        if (data.length > 0) {
          setSelectedVesselId(data[0].id);
        } else {
          setLoading(false);
        }
      } catch (err) {
        console.error('Failed to fetch vessels:', err);
        setLoading(false);
      }
    };

    fetchVessels();
  }, [mounted, token]);

  // 2. Fetch track for selected vessel
  const fetchTrack = async (vesselId: string, silent = false) => {
    if (!token) return;
    if (!silent) setLoading(true);
    try {
      const points = await gpsApi.getTrack(vesselId, token) as GpsPoint[];
      // Sort points chronologically just in case
      const sortedPoints = [...points].sort(
        (a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime()
      );
      setTrack(sortedPoints);
    } catch (err) {
      console.error('Failed to fetch GPS track:', err);
    } finally {
      if (!silent) setLoading(false);
    }
  };

  const fetchEntries = async (vesselId: string) => {
    if (!token) return;
    try {
      const logbooksList = await logbooksApi.list(token, vesselId);
      const activeLogbook = logbooksList.find((l: any) => l.status === 'active');
      if (activeLogbook) {
        const entriesList = await entriesApi.list(activeLogbook.id, token);
        setEntries(entriesList);
        mediaApi.list(activeLogbook.id, token)
          .then((list) => setPhotos(list))
          .catch(() => setPhotos([]));
      } else {
        setEntries([]);
        setPhotos([]);
      }
    } catch (err) {
      console.error('Failed to fetch active logbook entries:', err);
    }
  };

  const fetchAisLive = async (vesselId: string, silent = false) => {
    const activeToken = tokenRef.current || token;
    if (!activeToken || !vesselId) return;
    if (!silent) setAisLoading(true);
    try {
      const params: { min_lat?: number; min_lon?: number; max_lat?: number; max_lon?: number; include_external?: boolean } = {
        include_external: includeExternalAisRef.current,
      };
      const map = mapRef.current;
      if (map && map.getZoom() >= 6) {
        const b = map.getBounds();
        params.min_lat = Math.max(-89.9, b.getSouth());
        params.min_lon = Math.max(-180, b.getWest());
        params.max_lat = Math.min(89.9, b.getNorth());
        params.max_lon = Math.min(180, b.getEast());
      }
      const data = await aisApi.getLive(vesselId, activeToken, params);
      setAisFeed(data);
    } catch {
      // Keep previous feed on transient errors
    } finally {
      if (!silent) setAisLoading(false);
    }
  };

  useEffect(() => {
    aisFeedRef.current = aisFeed;
  }, [aisFeed]);

  useEffect(() => {
    showAisRef.current = showAis;
  }, [showAis]);

  useEffect(() => {
    selectedVesselIdRef.current = selectedVesselId;
  }, [selectedVesselId]);

  useEffect(() => {
    includeExternalAisRef.current = includeExternalAis;
  }, [includeExternalAis]);

  useEffect(() => {
    tokenRef.current = token;
  }, [token]);

  useEffect(() => {
    if (!selectedVesselId || !token) return;
    hasFittedBoundsRef.current = false;
    setReplayProgress(null);
    setReplayPlaying(false);
    fetchTrack(selectedVesselId);
    fetchEntries(selectedVesselId);

    // Subscribe to live SSE GPS stream (JWT stays in Authorization header)
    const unsubscribe = trackingApi.subscribeVesselStream(
      selectedVesselId,
      {
        onStateChange: (state) => setStreamState(state),
        onPoint: (incoming) => {
          setTrack((prev) => {
            if (prev.some((p) => p.id === incoming.id)) return prev;
            const next = [...prev, incoming];
            next.sort((a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime());
            return next;
          });
        },
        onAisTarget: (incomingTarget) => {
          setAisFeed((prev) => {
            if (!prev) return prev;
            const others = prev.ais_targets.filter((t) => t.mmsi !== incomingTarget.mmsi);
            const nextAis = [incomingTarget, ...others];
            const dangerCount = [...nextAis, ...prev.fleet_targets, ...prev.external_targets].filter((v) => v.is_danger).length;
            return { ...prev, ais_targets: nextAis, danger_count: dangerCount };
          });
        },
      },
      token,
    );

    // Refresh logbook entries slowly (60s)
    const entriesInterval = setInterval(() => {
      fetchEntries(selectedVesselId);
    }, 60000);

    return () => {
      unsubscribe();
      clearInterval(entriesInterval);
    };
  }, [selectedVesselId, token]);

  // Stop PWA live broadcast cleanly on unmount or vessel change
  const stopLiveBroadcast = () => {
    if (watchIdRef.current !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchIdRef.current);
      watchIdRef.current = null;
    }
    if (wakeLockRef.current) {
      wakeLockRef.current.release?.().catch(() => {});
      wakeLockRef.current = null;
    }
    setIsBroadcasting(false);
  };

  useEffect(() => {
    return () => stopLiveBroadcast();
  }, [selectedVesselId]);

  const toggleLiveBroadcast = async () => {
    if (isBroadcasting) {
      stopLiveBroadcast();
      return;
    }
    if (!token || !selectedVesselId) return;
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setBroadcastError('Prohlížeč nepodporuje GPS sledování.');
      return;
    }
    setBroadcastError(null);
    setSentGpsCount(0);
    lastSentPosRef.current = null;
    setIsBroadcasting(true);

    try {
      const navAny = navigator as any;
      if (navAny.wakeLock?.request) {
        wakeLockRef.current = await navAny.wakeLock.request('screen');
      }
    } catch {
      // Wake Lock is optional; ignore denial/unsupported browsers
    }

    watchIdRef.current = navigator.geolocation.watchPosition(
      async (pos) => {
        const lat = pos.coords.latitude;
        const lng = pos.coords.longitude;
        const now = Date.now();
        const prev = lastSentPosRef.current;
        if (prev) {
          const dtSec = (now - prev.time) / 1000;
          const distM = getDistance(prev.lat, prev.lng, lat, lng);
          // Adaptive send: >= 30s or >= 25m (and never faster than 5s)
          if (dtSec < 5 || (dtSec < 30 && distM < 25)) return;
        }
        lastSentPosRef.current = { lat, lng, time: now };
        const speedKn = pos.coords.speed !== null && pos.coords.speed !== undefined && Number.isFinite(pos.coords.speed)
          ? Math.max(0, Number((pos.coords.speed * 1.943844).toFixed(2)))
          : null;
        const courseDeg = pos.coords.heading !== null && pos.coords.heading !== undefined && Number.isFinite(pos.coords.heading)
          ? Number(pos.coords.heading.toFixed(1))
          : null;
        const altM = pos.coords.altitude !== null && pos.coords.altitude !== undefined && Number.isFinite(pos.coords.altitude)
          ? Number(pos.coords.altitude.toFixed(1))
          : null;

        try {
          const saved = await gpsApi.add({
            vessel_id: selectedVesselId,
            latitude: lat,
            longitude: lng,
            speed: speedKn,
            course: courseDeg,
            altitude: altM,
            timestamp: new Date(pos.timestamp || now).toISOString(),
          }, token) as GpsPoint;
          setSentGpsCount((c) => c + 1);
          setTrack((prevTrack) => {
            if (prevTrack.some((p) => p.id === saved.id)) return prevTrack;
            return [...prevTrack, saved].sort((a, b) => parseDateSafely(a.timestamp).getTime() - parseDateSafely(b.timestamp).getTime());
          });
        } catch (err: any) {
          setBroadcastError(err?.message || 'Chyba při odesílání GPS bodu.');
        }
      },
      (err) => {
        if (err.code === 1) setBroadcastError('Přístup k poloze byl zamítnut.');
        else if (err.code === 2) setBroadcastError('GPS signál není k dispozici.');
        else setBroadcastError('Časový limit pro získání polohy.');
      },
      { enableHighAccuracy: true, maximumAge: 5000, timeout: 15000 },
    );
  };

  // Smooth 60fps requestAnimationFrame Replay loop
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
  const activeStory = activeReplay ? findActiveStoryItem(activeReplay.timestampMs, entries, photos) : null;

  // Animate replay marker, growing luminous trail, and optional follow-cam
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !activeReplay) {
      if (replayMarkerRef.current) {
        replayMarkerRef.current.remove();
        replayMarkerRef.current = null;
        replayElRef.current = null;
      }
      if (map && map.isStyleLoaded()) {
        if (map.getLayer('replay-trail-line')) map.removeLayer('replay-trail-line');
        if (map.getSource('replay-trail')) map.removeSource('replay-trail');
      }
      return;
    }

    if (!replayMarkerRef.current) {
      const el = document.createElement('div');
      el.className = 'w-9 h-9 rounded-full bg-amber-500/95 border-2 border-white shadow-2xl flex items-center justify-center text-base pointer-events-none';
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
        activeReplay.mode === 'ashore' ? '#f97316' : (activeReplay.mode === 'sail' ? '#10b981' : '#3b82f6');
    }

    if (map.isStyleLoaded() && activeReplay.trailCoordinates.length >= 2) {
      const trailData: any = {
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: activeReplay.trailCoordinates },
        properties: {},
      };
      const existing = map.getSource('replay-trail') as maplibregl.GeoJSONSource | undefined;
      if (existing) {
        existing.setData(trailData);
      } else {
        map.addSource('replay-trail', { type: 'geojson', data: trailData });
        map.addLayer({
          id: 'replay-trail-line',
          type: 'line',
          source: 'replay-trail',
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

  useEffect(() => {
    return () => {
      if (replayMarkerRef.current) {
        replayMarkerRef.current.remove();
        replayMarkerRef.current = null;
      }
    };
  }, []);

  // Tracking modal helpers
  const loadTrackerConfig = async () => {
    if (!token || !selectedVesselId) return;
    setTrackerLoading(true);
    setTrackerError(null);
    setTrackerNotice(null);
    try {
      const cfg = await trackingApi.getConfig(selectedVesselId, token);
      setTrackerConfig(cfg);
      setGarminUrlInput(cfg.garmin_kml_url || '');
      setGarminPasswordInput('');
      setClearGarminPassword(false);
      setGarminIntervalInput(String(cfg.garmin_poll_interval_sec || 300));
      setTrackerEnabledInput(cfg.is_enabled);
    } catch (err: any) {
      setTrackerConfig(null);
      if (err?.status === 403) {
        setTrackerError('Nastavení sledování může upravovat pouze vlastník plavidla.');
      } else {
        setTrackerError(err?.message || 'Nepodařilo se načíst nastavení sledování.');
      }
    } finally {
      setTrackerLoading(false);
    }
  };

  const handleOpenTrackingModal = () => {
    setRevealedToken(null);
    setIsTrackingModalOpen(true);
    void loadTrackerConfig();
  };

  const handleRotateTrackingToken = async () => {
    if (!token || !selectedVesselId) return;
    if (trackerConfig?.has_token && !confirm('Vygenerovat nový tracking token? Dosavadní token přestane fungovat.')) return;
    setTrackerError(null);
    setTrackerNotice(null);
    try {
      const res = await trackingApi.rotateToken(selectedVesselId, token);
      setRevealedToken(res.token);
      setTrackerConfig(res.config);
      setTrackerNotice('Nový token byl vygenerován. Uložte si jej — zobrazuje se pouze jednou.');
    } catch (err: any) {
      setTrackerError(err?.message || 'Chyba při generování tokenu.');
    }
  };

  const handleRevokeTrackingToken = async () => {
    if (!token || !selectedVesselId) return;
    if (!confirm('Opravdu zneplatnit aktuální tracking token?')) return;
    setTrackerError(null);
    setTrackerNotice(null);
    try {
      await trackingApi.revokeToken(selectedVesselId, token);
      setRevealedToken(null);
      await loadTrackerConfig();
      setTrackerNotice('Tracking token byl zneplatněn.');
    } catch (err: any) {
      setTrackerError(err?.message || 'Chyba při zneplatnění tokenu.');
    }
  };

  const handleSaveTrackingConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedVesselId) return;
    setTrackerError(null);
    setTrackerNotice(null);
    const intervalNum = parseInt(garminIntervalInput, 10);
    try {
      const updated = await trackingApi.updateConfig(
        selectedVesselId,
        {
          is_enabled: trackerEnabledInput,
          garmin_kml_url: garminUrlInput.trim(),
          garmin_password: garminPasswordInput ? garminPasswordInput : undefined,
          clear_garmin_password: clearGarminPassword,
          garmin_poll_interval_sec: Number.isFinite(intervalNum) ? Math.min(3600, Math.max(60, intervalNum)) : 300,
        },
        token,
      );
      setTrackerConfig(updated);
      setGarminPasswordInput('');
      setClearGarminPassword(false);
      setTrackerNotice('Nastavení sledování uloženo.');
    } catch (err: any) {
      setTrackerError(err?.message || 'Chyba při ukládání nastavení.');
    }
  };

  const handleSyncGarminNow = async () => {
    if (!token || !selectedVesselId) return;
    setGarminSyncing(true);
    setTrackerError(null);
    setTrackerNotice(null);
    try {
      const res = await trackingApi.syncGarmin(selectedVesselId, token);
      if (res.status === 'ok') {
        setTrackerNotice(`Garmin: ${res.message}`);
        await fetchTrack(selectedVesselId, true);
      } else {
        setTrackerError(`Garmin: ${res.message}`);
      }
      await loadTrackerConfig();
    } catch (err: any) {
      setTrackerError(err?.message || 'Synchronizace Garmin selhala.');
    } finally {
      setGarminSyncing(false);
    }
  };

  const copyToClipboard = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setTrackerNotice(`${label} zkopírováno do schránky.`);
    } catch {
      setTrackerError('Kopírování do schránky se nezdařilo.');
    }
  };

  // Offline entries synchronizer for Map page
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const synchronize = async () => {
      try {
        const sent = await syncOfflineEntries();
        setBlockedEntries(blockedEntryCount());
        if (sent && token && selectedVesselId) {
          await fetchTrack(selectedVesselId, true);
          await fetchEntries(selectedVesselId);
        }
      } catch {
        // A damaged/unavailable local store must stay intact for recovery.
        console.error('Offline synchronizace není dostupná; fronta zůstala zachována.');
      }
    };

    if (navigator.onLine && token) void synchronize();

    window.addEventListener('online', synchronize);
    return () => window.removeEventListener('online', synchronize);
  }, [token, selectedVesselId]);

  // 3. Initialize MapLibre Map
  useEffect(() => {
    if (typeof window === 'undefined' || !mapContainerRef.current) return;

    // Default Lefkada, Greece coords if no points loaded yet
    const initialCenter: [number, number] = [20.7150, 38.8300];

    const map = createMap({
      container: mapContainerRef.current,
      style: getMapStyle(layer),
      center: initialCenter,
      zoom: 9,
    });

    mapRef.current = map;

    // Add navigation controls
    map.addControl(new maplibregl.NavigationControl(), 'top-left');

    const detachFallback = attachOpenWatersFallback(
      map,
      () => prevLayerRef.current === 'openwaters',
      () => setLayer('seamap'),
    );

    map.on('load', () => {
      updateMapData(map, track);
    });
    map.on('moveend', () => {
      if (!showAisRef.current) return;
      if (aisBoundsTimerRef.current) clearTimeout(aisBoundsTimerRef.current);
      aisBoundsTimerRef.current = setTimeout(() => {
        const curVid = selectedVesselIdRef.current;
        if (curVid && tokenRef.current) {
          void fetchAisLive(curVid, true);
        }
      }, 900);
    });

    map.on('click', (e: any) => {
      const target = e.originalEvent?.target as HTMLElement | null;
      if (target?.closest?.('.maplibregl-marker, .maplibregl-ctrl, .maplibregl-popup')) {
        return;
      }
      const { lng, lat } = e.lngLat;
      setNewPointLat(lat.toFixed(6));
      setNewPointLng(lng.toFixed(6));
      setNewPointTime(new Date(new Date().getTime() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16));
      setIsModalOpen(true);
    });

    const resizeObserver = new ResizeObserver(() => map.resize());
    resizeObserver.observe(mapContainerRef.current);
    return () => {
      detachFallback();
      if (aisBoundsTimerRef.current) clearTimeout(aisBoundsTimerRef.current);
      resizeObserver.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, [mounted, token]);

  // 4. Update track line and points when track changes
  useEffect(() => {
    if (mapRef.current) {
      if (mapRef.current.isStyleLoaded()) {
        updateMapData(mapRef.current, track);
      } else {
        const onMapLoad = () => {
          if (mapRef.current) {
            updateMapData(mapRef.current, track);
            mapRef.current.off('load', onMapLoad);
          }
        };
        mapRef.current.on('load', onMapLoad);
      }
    }
  }, [layer, track, showAshore]);

  // 6. Draw HTML markers for logbook entries and wind vectors
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    // Clear old markers
    markersRef.current.forEach(m => m.remove());
    markersRef.current = [];

    // Draw markers for log entries
    entries.forEach((entry) => {
      if (typeof entry.latitude !== 'number' || typeof entry.longitude !== 'number') return;

      // Create a container for our marker
      const el = document.createElement('div');
      el.className = 'group relative flex flex-col items-center justify-center';

      // 1. Wind arrow styling (if wind data exists)
      let windArrowHtml = '';
      if (entry.wind_direction !== null && entry.wind_direction !== undefined && entry.wind_speed !== null && entry.wind_speed !== undefined) {
        const wSpeed = Number(entry.wind_speed);
        const wDir = Number(entry.wind_direction);

        // Color based on wind speed (knots)
        let color = '#38bdf8'; // light blue (< 10 kn)
        if (wSpeed >= 10 && wSpeed < 18) {
          color = '#22c55e'; // green (10-18 kn)
        } else if (wSpeed >= 18 && wSpeed < 27) {
          color = '#eab308'; // yellow (18-27 kn)
        } else if (wSpeed >= 27) {
          color = '#ef4444'; // red (>= 27 kn)
        }

        // Glyph '➔' points East (90° compass) at 0deg CSS rotation.
        // To point downwind (wDir + 180° compass), CSS rotation is (wDir + 90) % 360.
        const rotation = (wDir + 90) % 360;

        windArrowHtml = `
          <div style="transform: rotate(${rotation}deg); color: ${color}; font-size: 16px; font-weight: bold; line-height: 1;" class="transition hover:scale-125 cursor-pointer">
            ➔
          </div>
        `;
      }

      // 2. Main Marker Body (consistent categories with /logbook/new + excursion)
      const isIncident = entry.category === 'incident' || entry.category === 'safety';
      const isAnchor = entry.category === 'anchor' || entry.category === 'port';
      const isExcursion = entry.category === 'excursion';
      const markerChar = isIncident ? '🚨' : (isExcursion ? '🥾' : (isAnchor ? '⚓' : '📖'));
      const markerBg = isIncident
        ? 'bg-red-500/20 border-red-500'
        : isExcursion
          ? 'bg-orange-500/25 border-orange-400'
          : 'bg-blue-500/20 border-blue-500';

      el.innerHTML = `
        ${windArrowHtml}
        <div class="w-7 h-7 flex items-center justify-center rounded-full border-2 ${markerBg} backdrop-blur-sm bg-slate-900/80 shadow-lg text-sm transition hover:scale-110 cursor-pointer">
          ${markerChar}
        </div>
      `;

      // 3. Build popup with DOM API + textContent to prevent Stored XSS
      const entryDate = parseDateSafely(entry.timestamp);
      const localTimeStr = entryDate.toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' });
      const dateStr = entryDate.toLocaleDateString('cs-CZ');

      const popupEl = document.createElement('div');
      popupEl.className = 'bg-slate-900 border border-slate-700 text-slate-100 p-3 rounded-lg text-xs max-w-xs space-y-1.5 shadow-2xl leading-relaxed';

      const headerEl = document.createElement('div');
      headerEl.className = 'flex justify-between items-center border-b border-slate-700 pb-1.5 font-semibold text-slate-300 gap-4';
      const titleSpan = document.createElement('span');
      titleSpan.textContent = `${markerChar} Zápis v deníku`;
      const timeSpan = document.createElement('span');
      timeSpan.textContent = `${dateStr} ${localTimeStr}`;
      headerEl.append(titleSpan, timeSpan);

      const notesEl = document.createElement('p');
      notesEl.className = 'font-medium text-slate-200 whitespace-pre-wrap';
      notesEl.textContent = entry.notes || 'Bez poznámky.';

      const statsEl = document.createElement('div');
      statsEl.className = 'grid grid-cols-2 gap-1.5 text-[10px] text-slate-400 pt-1 border-t border-slate-800';
      const cells = [
        `💨 Rychlost: ${entry.speed !== null && entry.speed !== undefined ? `${Number(entry.speed).toFixed(1)} kn` : 'N/A'}`,
        `🧭 Kurz: ${entry.course !== null && entry.course !== undefined ? `${Number(entry.course).toFixed(0)}°` : 'N/A'}`,
        `🌬️ Vítr: ${entry.wind_direction !== null && entry.wind_direction !== undefined ? `${Number(entry.wind_direction).toFixed(0)}°` : 'N/A'} / ${entry.wind_speed !== null && entry.wind_speed !== undefined ? `${Number(entry.wind_speed).toFixed(0)} kn` : 'N/A'}`,
        `🌡️ Teplota: ${entry.temperature !== null && entry.temperature !== undefined ? `${Number(entry.temperature).toFixed(1)} °C` : 'N/A'}`,
      ];
      cells.forEach((txt) => {
        const cell = document.createElement('div');
        cell.textContent = txt;
        statsEl.appendChild(cell);
      });
      popupEl.append(headerEl, notesEl, statsEl);

      const popup = new maplibregl.Popup({ offset: 15, closeButton: false }).setDOMContent(popupEl);

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([entry.longitude, entry.latitude])
        .setPopup(popup)
        .addTo(map);

      markersRef.current.push(marker);
    });

    // Draw EXIF/ISO6709 GPS photo & video markers using safe DOM API + textContent
    photos.forEach((photo) => {
      if (typeof photo.gps_latitude !== 'number' || typeof photo.gps_longitude !== 'number') return;
      const isVid = photo.type === 'video';
      const pEl = document.createElement('div');
      pEl.className = `w-7 h-7 flex items-center justify-center rounded-full border-2 ${isVid ? 'border-purple-400' : 'border-emerald-400'} bg-slate-900/90 shadow-lg text-sm cursor-pointer hover:scale-110 transition`;
      pEl.textContent = isVid ? '🎬' : '📷';

      const popupEl = document.createElement('div');
      popupEl.className = 'bg-slate-900 border border-slate-700 text-slate-100 p-3 rounded-lg text-xs max-w-xs space-y-1.5 shadow-2xl';
      const titleEl = document.createElement('div');
      titleEl.className = isVid ? 'font-bold text-purple-300' : 'font-bold text-emerald-300';
      const durStr = isVid ? formatVideoDuration(photo.duration_s) : '';
      titleEl.textContent = `${photo.caption || (isVid ? 'Video z plavby' : 'Fotografie z plavby')}${durStr ? ` (${durStr})` : ''}`;
      const coordEl = document.createElement('div');
      coordEl.className = 'font-mono text-[10px] text-slate-400';
      coordEl.textContent = formatCoords(photo.gps_latitude, photo.gps_longitude, 5);
      popupEl.append(titleEl, coordEl);
      if (photo.taken_at) {
        const timeEl = document.createElement('div');
        timeEl.className = 'text-[10px] text-slate-400';
        timeEl.textContent = parseDateSafely(photo.taken_at).toLocaleString('cs-CZ');
        popupEl.appendChild(timeEl);
      }
      if (token) {
        const openBtn = document.createElement('button');
        openBtn.type = 'button';
        openBtn.className = 'mt-1 px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 text-[11px] font-semibold text-white';
        openBtn.textContent = isVid ? '▶ Přehrát video' : '🔍 Otevřít fotku';
        openBtn.addEventListener('click', () => {
          void mediaApi.fetchBlobUrl(photo.url, token).then((blobUrl) => {
            setMediaLightbox({ item: photo, url: blobUrl });
          }).catch(() => {});
        });
        popupEl.appendChild(openBtn);
      }

      const pMarker = new maplibregl.Marker({ element: pEl })
        .setLngLat([photo.gps_longitude, photo.gps_latitude])
        .setPopup(new maplibregl.Popup({ offset: 15, closeButton: false }).setDOMContent(popupEl))
        .addTo(map);
      markersRef.current.push(pMarker);
    });

    return () => {
      markersRef.current.forEach(m => m.remove());
      markersRef.current = [];
    };
  }, [entries, photos, layer, track]);

  // 5. Update map style only when layer actually changes
  useEffect(() => {
    if (!mapRef.current) return;
    if (prevLayerRef.current === layer) return;
    prevLayerRef.current = layer;
    mapRef.current.setStyle(getMapStyle(layer));

    const handleStyleLoad = () => {
      if (mapRef.current) {
        updateMapData(mapRef.current, track);
        drawAisVectors(mapRef.current, showAisRef.current ? aisFeedRef.current : null);
      }
    };

    mapRef.current.on('style.load', handleStyleLoad);
    return () => {
      if (mapRef.current) {
        mapRef.current.off('style.load', handleStyleLoad);
      }
    };
  }, [layer]);

  // Fetch saved planned routes for the active vessel (overlay comparison)
  useEffect(() => {
    if (!token || !selectedVesselId) {
      setPlannedRoutes([]);
      return;
    }
    let cancelled = false;
    routesApi.list(token, { vessel_id: selectedVesselId })
      .then((list) => { if (!cancelled) setPlannedRoutes(list); })
      .catch(() => { if (!cancelled) setPlannedRoutes([]); });
    return () => { cancelled = true; };
  }, [token, selectedVesselId]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.isStyleLoaded()) return;
    if (map.getLayer('planned-route-line')) map.removeLayer('planned-route-line');
    if (map.getSource('planned-route')) map.removeSource('planned-route');
    if (!showPlannedRoute || plannedRoutes.length === 0) return;
    const active = plannedRoutes[0];
    const coords = (active.geometry_coordinates && active.geometry_coordinates.length >= 2)
      ? active.geometry_coordinates
      : active.waypoints.map((w) => [w.longitude, w.latitude] as [number, number]);
    if (coords.length < 2) return;
    map.addSource('planned-route', {
      type: 'geojson',
      data: { type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: {} },
    });
    map.addLayer({
      id: 'planned-route-line',
      type: 'line',
      source: 'planned-route',
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': '#22d3ee', 'line-width': 3, 'line-dasharray': [2, 2], 'line-opacity': 0.9 },
    });
  }, [plannedRoutes, showPlannedRoute, layer]);

  // Poll live AIS & Polarita fleet feed when enabled
  useEffect(() => {
    if (!selectedVesselId || !token || !showAis) return;
    void fetchAisLive(selectedVesselId);
    const timer = setInterval(() => {
      void fetchAisLive(selectedVesselId, true);
    }, 45000);
    return () => clearInterval(timer);
  }, [selectedVesselId, token, showAis, includeExternalAis]);

  const drawAisVectors = (map: maplibregl.Map, feed: AisLiveFeed | null) => {
    if (!map || !map.isStyleLoaded()) return;
    if (map.getLayer('ais-vectors-line')) map.removeLayer('ais-vectors-line');
    if (map.getSource('ais-vectors')) map.removeSource('ais-vectors');
    if (!feed) return;
    const all = [...feed.ais_targets, ...feed.fleet_targets, ...feed.external_targets];
    const features: any[] = [];
    for (const v of all) {
      if (typeof v.speed !== 'number' || v.speed <= 0.3 || typeof v.course !== 'number') continue;
      const distNm = Math.min(3.0, v.speed / 6.0); // 10-minute prediction vector
      const rad = (v.course * Math.PI) / 180;
      const dLat = (distNm * Math.cos(rad)) / 60;
      const cosLat = Math.max(0.15, Math.cos((v.latitude * Math.PI) / 180));
      const dLon = (distNm * Math.sin(rad)) / (60 * cosLat);
      const color = v.is_danger ? '#ef4444' : v.source === 'fleet' ? '#a855f7' : '#14b8a6';
      features.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: [[v.longitude, v.latitude], [v.longitude + dLon, v.latitude + dLat]] },
        properties: { color, isDanger: v.is_danger },
      });
    }
    if (features.length === 0) return;
    map.addSource('ais-vectors', { type: 'geojson', data: { type: 'FeatureCollection', features } });
    map.addLayer({
      id: 'ais-vectors-line',
      type: 'line',
      source: 'ais-vectors',
      layout: { 'line-cap': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-width': 2, 'line-opacity': 0.85, 'line-dasharray': [2, 2] },
    });
  };

  // Render AIS & Fleet directional SVG markers + prediction vectors (independent of own markers)
  useEffect(() => {
    const map = mapRef.current;
    aisMarkersRef.current.forEach((m) => m.remove());
    aisMarkersRef.current = [];
    if (!map) return;
    if (!showAis || !aisFeed) {
      if (map.isStyleLoaded()) drawAisVectors(map, null);
      return;
    }
    if (map.isStyleLoaded()) {
      drawAisVectors(map, aisFeed);
    }
    const allVessels = [...aisFeed.ais_targets, ...aisFeed.fleet_targets, ...aisFeed.external_targets];
    for (const v of allVessels) {
      const angle = typeof v.heading === 'number' ? v.heading : (typeof v.course === 'number' ? v.course : 0);
      const fill = v.is_danger ? '#ef4444' : v.source === 'fleet' ? '#a855f7' : '#14b8a6';
      const el = document.createElement('div');
      el.className = v.is_danger
        ? 'w-6 h-6 flex items-center justify-center cursor-pointer animate-pulse'
        : 'w-6 h-6 flex items-center justify-center cursor-pointer hover:scale-125 transition-transform';
      el.title = v.name || `MMSI ${v.mmsi}`;

      const svgNS = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(svgNS, 'svg');
      svg.setAttribute('viewBox', '0 0 24 24');
      svg.setAttribute('width', '20');
      svg.setAttribute('height', '20');
      svg.style.transform = `rotate(${angle}deg)`;
      svg.style.filter = 'drop-shadow(0 1px 3px rgba(0,0,0,0.85))';
      const poly = document.createElementNS(svgNS, 'polygon');
      poly.setAttribute('points', '12,2 19,20 12,16 5,20');
      poly.setAttribute('fill', fill);
      poly.setAttribute('stroke', '#ffffff');
      poly.setAttribute('stroke-width', '1.6');
      svg.appendChild(poly);
      el.appendChild(svg);

      // XSS-safe DOM popup (strictly createElement + textContent)
      const popupEl = document.createElement('div');
      popupEl.className = 'bg-slate-900 border border-slate-700 text-slate-100 p-3 rounded-lg text-xs max-w-xs space-y-1 shadow-2xl';
      const titleEl = document.createElement('div');
      titleEl.className = v.is_danger ? 'font-bold text-red-300' : v.source === 'fleet' ? 'font-bold text-purple-300' : 'font-bold text-teal-300';
      titleEl.textContent = `${v.is_danger ? '⚠️ ' : v.source === 'fleet' ? '⛵ ' : '🚢 '}${v.name || `MMSI ${v.mmsi}`}${v.flag ? ` (${v.flag})` : ''}`;
      popupEl.appendChild(titleEl);
      const metaLines: string[] = [];
      metaLines.push(`MMSI: ${v.mmsi}${v.call_sign ? ` · ${v.call_sign}` : ''}`);
      if (v.ship_type) metaLines.push(`Typ: ${v.ship_type}`);
      if (v.length_m || v.beam_m) metaLines.push(`Rozměry: ${v.length_m ?? '?'} × ${v.beam_m ?? '?'} m`);
      metaLines.push(`SOG: ${typeof v.speed === 'number' ? `${v.speed.toFixed(1)} kn` : '--'} · COG: ${typeof v.course === 'number' ? `${v.course.toFixed(0)}°` : '--'}`);
      if (typeof v.distance_nm === 'number') metaLines.push(`Vzdálenost: ${v.distance_nm.toFixed(2)} NM`);
      if (typeof v.cpa === 'number' && typeof v.tcpa === 'number' && v.tcpa >= 0) {
        metaLines.push(`CPA: ${v.cpa.toFixed(2)} NM · TCPA: ${v.tcpa.toFixed(0)} min`);
      }
      if (v.destination) metaLines.push(`Cíl: ${v.destination}`);
      metaLines.push(`Zdroj: ${v.source === 'fleet' ? 'Polarita Flotila' : v.source === 'openwaters' ? 'Open Waters AIS' : v.source === 'aishub' ? 'AISHub' : 'Palubní AIS'}`);
      metaLines.forEach((line) => {
        const d = document.createElement('div');
        d.className = 'text-[11px] text-slate-300 font-mono';
        d.textContent = line;
        popupEl.appendChild(d);
      });
      if (v.public_url && (v.public_url.startsWith('/@') || v.public_url.startsWith('/public/'))) {
        const a = document.createElement('a');
        a.href = v.public_url;
        a.className = 'inline-block mt-1 text-[11px] text-purple-300 hover:text-purple-200 underline font-semibold';
        a.textContent = 'Otevřít veřejný deník →';
        popupEl.appendChild(a);
      }

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([v.longitude, v.latitude])
        .setPopup(new maplibregl.Popup({ offset: 12, closeButton: false }).setDOMContent(popupEl))
        .addTo(map);
      aisMarkersRef.current.push(marker);
    }

    return () => {
      aisMarkersRef.current.forEach((m) => m.remove());
      aisMarkersRef.current = [];
    };
  }, [aisFeed, showAis, layer]);

  const handleFocusAisVessel = (v: AisLiveVessel) => {
    setShowAis(true);
    if (mapRef.current) {
      mapRef.current.flyTo({ center: [v.longitude, v.latitude], zoom: Math.max(11, mapRef.current.getZoom()), essential: true });
    }
  };

  const aisTotalCount = aisFeed
    ? aisFeed.ais_targets.length + aisFeed.fleet_targets.length + aisFeed.external_targets.length
    : 0;

  // Method to redraw segmented GPS track lines (sail / motor / stationary / ashore) and dots
  const updateMapData = (map: any, points: GpsPoint[]) => {
    if (!map || !map.isStyleLoaded()) return;

    for (const lid of ['track-sail', 'track-motor', 'track-stationary', 'track-ashore', 'track-line', 'track-points']) {
      if (map.getLayer(lid)) map.removeLayer(lid);
    }
    if (map.getSource('track')) map.removeSource('track');

    const validPoints = points.filter(p => typeof p.latitude === 'number' && typeof p.longitude === 'number');
    if (validPoints.length === 0) return;

    const geojson = buildSegmentedTrackGeoJson(validPoints, { showAshore });
    map.addSource('track', { type: 'geojson', data: geojson as any });

    map.addLayer({
      id: 'track-sail',
      type: 'line',
      source: 'track',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'sail']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.sail, 'line-width': 4 },
    });
    map.addLayer({
      id: 'track-motor',
      type: 'line',
      source: 'track',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'motor']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.motor, 'line-width': 4 },
    });
    map.addLayer({
      id: 'track-stationary',
      type: 'line',
      source: 'track',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'stationary']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.stationary, 'line-width': 3 },
    });
    map.addLayer({
      id: 'track-ashore',
      type: 'line',
      source: 'track',
      filter: ['all', ['==', '$type', 'LineString'], ['==', ['get', 'mode'], 'ashore']],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': SEGMENT_COLORS.ashore, 'line-width': 3, 'line-dasharray': [2, 2] },
    });
    map.addLayer({
      id: 'track-points',
      type: 'circle',
      source: 'track',
      filter: ['==', '$type', 'Point'],
      paint: {
        'circle-radius': 4.5,
        'circle-color': [
          'match', ['get', 'mode'],
          'sail', SEGMENT_COLORS.sail,
          'stationary', SEGMENT_COLORS.stationary,
          'ashore', SEGMENT_COLORS.ashore,
          '#ef4444',
        ],
        'circle-stroke-width': 1.5,
        'circle-stroke-color': '#ffffff',
      },
    });

    const coordinates = validPoints.map(p => [p.longitude, p.latitude]);
    if (coordinates.length > 0 && !hasFittedBoundsRef.current) {
      const bounds = coordinates.reduce((acc, coord) => {
        return acc.extend(coord as [number, number]);
      }, new maplibregl.LngLatBounds(coordinates[0] as [number, number], coordinates[0] as [number, number]));
      map.fitBounds(bounds, { padding: 50, maxZoom: 14 });
      hasFittedBoundsRef.current = true;
    }
  };

  // Helper: Haversine distance in NM
  const calculateDistanceNM = (points: GpsPoint[]) => {
    if (points.length < 2) return 0;
    let totalMeters = 0;
    for (let i = 0; i < points.length - 1; i++) {
      const p1 = points[i];
      const p2 = points[i + 1];
      totalMeters += getDistance(p1.latitude, p1.longitude, p2.latitude, p2.longitude);
    }
    return totalMeters / 1852; // 1 NM = 1852 meters
  };

  const getDistance = (lat1: number, lon1: number, lat2: number, lon2: number) => {
    const R = 6371000; // Earth's radius in meters
    const phi1 = (lat1 * Math.PI) / 180;
    const phi2 = (lat2 * Math.PI) / 180;
    const deltaPhi = ((lat2 - lat1) * Math.PI) / 180;
    const deltaLambda = ((lon2 - lon1) * Math.PI) / 180;

    const a =
      Math.sin(deltaPhi / 2) * Math.sin(deltaPhi / 2) +
      Math.cos(phi1) *
        Math.cos(phi2) *
        Math.sin(deltaLambda / 2) *
        Math.sin(deltaLambda / 2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    return R * c;
  };

  // Compute split sea vs. ashore stats
  const splitStats = computeSplitTrackStats(track);
  const distance = splitStats.seaDistanceNm;
  const avgSpeed = splitStats.avgSeaSpeedKn;
  const maxSpeed = splitStats.maxSeaSpeedKn;

  // Focus the map on a specific point in the sidebar
  const handlePointClick = (point: GpsPoint) => {
    if (mapRef.current) {
      mapRef.current.flyTo({
        center: [point.longitude, point.latitude],
        zoom: 14,
        essential: true
      });
    }
  };

  // Open modal pre-filled with appropriate position
  const handleOpenAddModal = () => {
    if (track.length > 0) {
      const last = track[track.length - 1];
      setNewPointLat(last.latitude.toFixed(6));
      setNewPointLng(last.longitude.toFixed(6));
      setNewPointSpeed(last.speed !== null ? last.speed.toString() : '5.0');
      setNewPointCourse(last.course !== null ? last.course.toString() : '180');
    } else if (mapRef.current) {
      const center = mapRef.current.getCenter();
      setNewPointLat(center.lat.toFixed(6));
      setNewPointLng(center.lng.toFixed(6));
    }
    setNewPointTime(new Date(new Date().getTime() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16));
    setIsModalOpen(true);
  };

  const handleGetPhoneGps = () => {
    if (!navigator.geolocation) {
      alert("Tento prohlížeč nebo mobilní zařízení nepodporuje určení polohy pomocí GPS.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => {
        setNewPointLat(position.coords.latitude.toFixed(6));
        setNewPointLng(position.coords.longitude.toFixed(6));
        if (position.coords.speed !== null && position.coords.speed !== undefined) {
          // Convert m/s to knots
          const speedKnots = position.coords.speed * 1.94384;
          setNewPointSpeed(speedKnots.toFixed(1));
        }
        if (position.coords.heading !== null && position.coords.heading !== undefined && !isNaN(position.coords.heading)) {
          setNewPointCourse(Math.round(position.coords.heading).toString());
        }
      },
      (error) => {
        let msg = "Nepodařilo se načíst polohu GPS.";
        if (error.code === 1) msg = "Přístup k poloze byl zamítnut. Povolte GPS v nastavení prohlížeče.";
        else if (error.code === 2) msg = "GPS signál není k dispozici.";
        else if (error.code === 3) msg = "Vypršel časový limit pro získání polohy GPS.";
        alert(msg);
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
    );
  };

  // Handle addition of new GPS Point to database
  const handleAddPointSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    if (!selectedVesselId) {
      alert("Chyba: Před přidáním GPS bodu musíte vybrat nebo vytvořit plavidlo.");
      return;
    }

    const parsedLat = parseFloat(newPointLat);
    const parsedLng = parseFloat(newPointLng);
    if (!Number.isFinite(parsedLat) || !Number.isFinite(parsedLng) || parsedLat < -90 || parsedLat > 90 || parsedLng < -180 || parsedLng > 180) {
      alert('Zadejte platné souřadnice (Lat -90..90, Lng -180..180).');
      return;
    }

    try {
      await gpsApi.add({
        vessel_id: selectedVesselId,
        latitude: parseFloat(newPointLat),
        longitude: parseFloat(newPointLng),
        speed: newPointSpeed ? parseFloat(newPointSpeed) : null,
        course: newPointCourse ? parseFloat(newPointCourse) : null,
        timestamp: new Date(newPointTime).toISOString()
      }, token);

      setIsModalOpen(false);
      await fetchTrack(selectedVesselId);
    } catch (err: any) {
      alert(`Chyba při ukládání bodu: ${err.message}`);
    }
  };

  // Handle deleting a GPS Point
  const handleDeletePoint = async (e: React.MouseEvent, pointId: number) => {
    e.stopPropagation(); // prevent map centering
    if (!token || !selectedVesselId) return;
    if (!confirm("Opravdu chcete tento GPS bod smazat?")) return;

    try {
      await gpsApi.delete(pointId, token);
      await fetchTrack(selectedVesselId);
    } catch (err: any) {
      alert(`Chyba při mazání bodu: ${err.message}`);
    }
  };

  // Hydration state
  if (!mounted) {
    return (
      <div className="min-h-screen bg-slate-900" />
    );
  }

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-900 flex flex-col">
        <Navbar />
        <main className="flex-1 flex flex-col items-center justify-center p-6 gap-4 text-center">
          <p className="text-slate-300">Pro zobrazení mapy se musíte přihlásit.</p>
          <Link href="/login" className="px-5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold transition">
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-900 flex flex-col lg:h-dvh">
      <Navbar />
      {blockedEntries > 0 && (
        <p role="alert" className="bg-amber-950 text-amber-200 px-4 py-3">
          {blockedEntries} zápisů vyžaduje ruční kontrolu po odmítnutí serverem. Data zůstala uložená v tomto prohlížeči; automatické opakování je zastavené.
        </p>
      )}
      {/* Compact map action bar */}
      <div className="bg-slate-800 border-b border-slate-700 px-4 py-2.5 flex-shrink-0 flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <h1 className="text-base font-bold text-slate-100 flex items-center gap-2">
            🗺️ Mapa & Trasa plavby
          </h1>
          {selectedVesselId && (
            <span
              className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider border ${
                streamState === 'live'
                  ? 'bg-emerald-950/70 border-emerald-700/60 text-emerald-300'
                  : streamState === 'error'
                  ? 'bg-red-950/70 border-red-700/60 text-red-300'
                  : 'bg-amber-950/70 border-amber-700/60 text-amber-300'
              }`}
              title="Stav živého přenosu SSE"
            >
              {streamState === 'live' ? '● Live' : streamState === 'error' ? '● Offline' : '● Reconnect'}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {/* Vessel Selector / Warnings */}
          {vessels.length === 0 ? (
            <span className="text-xs text-red-400 font-semibold animate-pulse">
              ⚠️ Nemáte žádné plavidlo. Vytvořte ho v sekci 'Plavidla' nebo obnovte stránku.
            </span>
          ) : (
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-400 font-medium">Plavidlo:</span>
              <select
                value={selectedVesselId}
                onChange={(e) => setSelectedVesselId(e.target.value)}
                className="bg-slate-700 border border-slate-600 rounded-lg px-3 py-1.5 text-slate-100 text-sm focus:outline-none focus:border-blue-500"
              >
                {vessels.map((v) => (
                  <option key={v.id} value={v.id}>
                    🚢 {v.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <button
            onClick={() => void toggleLiveBroadcast()}
            disabled={!selectedVesselId}
            className={`px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium transition shadow-md ${
              isBroadcasting
                ? 'bg-emerald-600 hover:bg-emerald-700 text-white animate-pulse'
                : 'bg-slate-700 hover:bg-slate-600 disabled:bg-slate-800 text-slate-100 border border-slate-600'
            }`}
          >
            {isBroadcasting ? `⏹ GPS (${sentGpsCount})` : '📍 Vysílat GPS'}
          </button>

          <button
            onClick={handleOpenTrackingModal}
            disabled={!selectedVesselId}
            className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 disabled:bg-slate-800 text-slate-100 border border-slate-600 rounded-lg text-xs sm:text-sm font-medium transition shadow-md"
          >
            📡 Sledování
          </button>

          <button
            onClick={handleOpenAddModal}
            disabled={!selectedVesselId}
            className="px-4 py-1.5 bg-blue-600 hover:bg-blue-700 disabled:bg-slate-700 text-white rounded-lg text-sm font-medium transition shadow-md"
          >
            + Přidat bod
          </button>
        </div>
      </div>

      {broadcastError && (
        <div role="alert" className="bg-red-950/80 border-b border-red-800 text-red-200 px-4 py-1.5 text-xs flex justify-between items-center gap-2">
          <span>GPS vysílání: {broadcastError}</span>
          <button onClick={() => setBroadcastError(null)} className="text-red-300 hover:text-white font-bold">✕</button>
        </div>
      )}

      {/* Map layer controls, separate from native zoom */}
      <div className="flex flex-wrap gap-1 bg-slate-900/80 backdrop-blur border border-slate-700 p-1.5 rounded-lg">
        {MAP_LAYERS.map((opt) => (
          <button
            key={opt.id}
            onClick={() => setLayer(opt.id)}
            title={opt.description}
            className={`px-3 py-1.5 rounded text-xs font-semibold transition ${
              layer === opt.id
                ? 'bg-blue-600 text-white'
                : 'text-slate-300 hover:bg-slate-800'
            }`}
          >
            {opt.shortLabel}
          </button>
        ))}
        {plannedRoutes.length > 0 && (
          <button
            onClick={() => setShowPlannedRoute(!showPlannedRoute)}
            className={`px-3 py-1.5 rounded text-xs font-semibold transition ${
              showPlannedRoute
                ? 'bg-cyan-600 text-white'
                : 'text-slate-300 hover:bg-slate-800'
            }`}
          >
            🧭 Plán ({plannedRoutes[0].total_distance_nm.toFixed(1)} NM)
          </button>
        )}
        <button
          type="button"
          onClick={() => setShowAshore((v) => !v)}
          className={`px-3 py-1.5 rounded text-xs font-semibold border transition ${
            showAshore
              ? 'bg-orange-950/60 text-orange-200 border-orange-500/40'
              : 'bg-slate-800 text-slate-400 border-slate-700'
          }`}
          title="Zobrazit/skrýt trasy výletů na břehu"
        >
          🥾 Výlety ({splitStats.ashoreDistanceKm.toFixed(1)} km)
        </button>
        <Link
          href="/routes"
          className="px-3 py-1.5 rounded text-xs font-semibold bg-slate-800 text-cyan-300 hover:bg-slate-700 border border-cyan-500/30 transition"
        >
          + Plánovač tras
        </Link>
        <button
          type="button"
          onClick={() => setShowAis((v) => !v)}
          className={`px-3 py-1.5 rounded text-xs font-semibold transition flex items-center gap-1.5 ${
            showAis && (aisFeed?.danger_count || 0) > 0
              ? 'bg-red-600 text-white animate-pulse'
              : showAis
              ? 'bg-teal-600 text-white'
              : 'text-slate-300 hover:bg-slate-800'
          }`}
          title="Zobrazit/skrýt okolní lodě (AIS + Polarita Flotila)"
        >
          {showAis && (aisFeed?.danger_count || 0) > 0
            ? `⚠️ CPA (${aisFeed?.danger_count})`
            : `📡 AIS & Flotila (${aisTotalCount})`}
        </button>
        <button
          type="button"
          onClick={() => setShowAisPanel((v) => !v)}
          className={`px-3 py-1.5 rounded text-xs font-semibold border transition ${
            showAisPanel
              ? 'bg-teal-950/70 text-teal-200 border-teal-500/50'
              : 'bg-slate-800 text-slate-300 border-slate-700 hover:bg-slate-700'
          }`}
        >
          📋 Radar
        </button>
        <button
          onClick={() => setShowWindy(!showWindy)}
          className={`px-3 py-1.5 rounded text-xs font-semibold transition flex items-center gap-1.5 ${
            showWindy
              ? 'bg-orange-600 text-white animate-pulse'
              : 'text-slate-300 hover:bg-slate-800'
          }`}
        >
          💨 Windy Radar
        </button>
      </div>



      {/* Main Content Area */}
      <div className="flex flex-col lg:flex-row flex-1 min-h-0 relative lg:overflow-hidden">

        {/* Map Container Area */}
        <div className="relative w-full min-w-0 h-[55dvh] min-h-[360px] shrink-0 lg:shrink lg:flex-1 lg:h-full lg:min-h-0 bg-slate-950">
          <div ref={mapContainerRef} className="w-full h-full" />

          {/* CPA/TCPA Collision Warning Banner */}
          {showAis && (aisFeed?.danger_count || 0) > 0 && (
            <div role="alert" className="absolute top-3 left-14 right-3 sm:right-auto z-20 bg-red-950/95 backdrop-blur border border-red-500 rounded-xl px-3.5 py-2 shadow-2xl flex items-center gap-3 text-xs text-red-100">
              <span className="font-bold animate-pulse">⚠️ Kolizní riziko CPA/TCPA: {aisFeed?.danger_count}</span>
              <button
                type="button"
                onClick={() => setShowAisPanel(true)}
                className="px-2 py-0.5 rounded bg-red-600 hover:bg-red-500 text-white font-semibold"
              >
                Otevřít radar
              </button>
            </div>
          )}

          {/* Quick Helper Banner (hidden while replay bar visible on small screens) */}
          {track.length <= 1 && (
            <div className="absolute bottom-4 left-4 z-10 bg-slate-900/90 border border-slate-700 px-3 py-1.5 rounded-lg text-xs text-slate-300 shadow-md pointer-events-none hidden sm:block">
              📍 Kliknutím do mapy vyberete souřadnice a přidáte nový GPS bod.
            </div>
          )}

          {/* Story Overlay Card during Cinematic Replay */}
          {activeReplay && activeStory && (
            <div className="absolute bottom-16 left-3 right-3 sm:right-auto z-10 bg-slate-900/95 backdrop-blur border border-amber-500/40 rounded-xl px-3.5 py-2.5 shadow-2xl max-w-[calc(100%-24px)] sm:w-[380px] text-xs space-y-1">
              <div className="flex items-center justify-between gap-2 text-[10px] text-amber-300 font-semibold">
                <span>{SEGMENT_ICONS[activeReplay.mode]} {SEGMENT_LABELS_CS[activeReplay.mode]}</span>
                <span className="font-mono text-slate-300">
                  {new Date(activeReplay.timestampMs).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' })}
                  {activeReplay.depthM !== null ? ` · ${activeReplay.depthM} m` : ''}
                </span>
              </div>
              {activeStory.kind === 'media' ? (
                <div className="flex items-center justify-between gap-2">
                  <p className="text-slate-100 font-medium line-clamp-2">
                    {activeStory.item.type === 'video' ? '🎬 ' : '📷 '}
                    {activeStory.item.caption || (activeStory.item.type === 'video' ? 'Video z plavby' : 'Fotografie z plavby')}
                  </p>
                  {token && (
                    <button
                      type="button"
                      onClick={() => {
                        void mediaApi.fetchBlobUrl(activeStory.item.url, token).then((u) => {
                          setMediaLightbox({ item: activeStory.item as MediaItem, url: u });
                        }).catch(() => {});
                      }}
                      className="px-2 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-[10px] font-semibold text-white shrink-0"
                    >
                      Otevřít
                    </button>
                  )}
                </div>
              ) : (
                <p className="text-slate-200 line-clamp-2">{activeStory.item.notes || 'Záznam z plavby'}</p>
              )}
            </div>
          )}

          {/* Cinematic 60fps Replay Bar */}
          {track.length > 1 && (
            <div className="absolute bottom-3 left-3 right-3 sm:right-auto z-10 bg-slate-900/95 backdrop-blur border border-slate-700 rounded-xl px-3 py-2 shadow-2xl flex flex-wrap items-center gap-2 max-w-[calc(100%-24px)] sm:w-[480px]">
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
                className="w-8 h-8 flex items-center justify-center rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold shrink-0"
                title={replayPlaying ? 'Pozastavit přehrávání' : 'Přehrát trasu'}
              >
                {replayPlaying ? '⏸' : '▶'}
              </button>
              <button
                type="button"
                onClick={() => setReplaySpeed((s) => (s === 1 ? 5 : s === 5 ? 20 : s === 20 ? 60 : 1))}
                className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 text-[11px] font-mono font-semibold shrink-0"
                title="Rychlost přehrávání"
              >
                {replaySpeed}×
              </button>
              <button
                type="button"
                onClick={() => setFollowCam((v) => !v)}
                className={`px-2 py-1 rounded border text-[11px] font-semibold shrink-0 transition ${
                  followCam ? 'bg-amber-600/80 border-amber-400 text-white' : 'bg-slate-800 border-slate-600 text-slate-300'
                }`}
                title="Automaticky sledovat kamerou"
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
                aria-label="Časová osa plavby"
                className="flex-1 min-w-[90px] accent-amber-400"
              />
              <div className="text-[10px] font-mono text-slate-300 shrink-0">
                {(() => {
                  if (activeReplay) {
                    const t = new Date(activeReplay.timestampMs).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' });
                    const spd = activeReplay.speedKn !== null ? ` · ${activeReplay.speedKn.toFixed(1)} kn` : '';
                    return `${SEGMENT_ICONS[activeReplay.mode]} ${t}${spd}`;
                  }
                  const pt = track[track.length - 1];
                  if (!pt) return '';
                  const t = parseDateSafely(pt.timestamp).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit' });
                  const spd = typeof pt.speed === 'number' ? ` · ${pt.speed.toFixed(1)} kn` : '';
                  return `${t}${spd}`;
                })()}
              </div>
              {replayProgress !== null && (
                <button
                  type="button"
                  onClick={() => {
                    setReplayPlaying(false);
                    setReplayProgress(null);
                  }}
                  className="text-slate-400 hover:text-white text-xs font-bold px-1 shrink-0"
                  title="Zpět na živou pozici"
                >
                  ✕
                </button>
              )}
            </div>
          )}

          {mediaLightbox && (
            <div
              className="fixed inset-0 bg-black/90 z-50 flex items-center justify-center p-4"
              onClick={() => { URL.revokeObjectURL(mediaLightbox.url); setMediaLightbox(null); }}
            >
              <div className="max-w-4xl max-h-[90vh] flex flex-col items-center gap-2" onClick={(e) => e.stopPropagation()}>
                {mediaLightbox.item.type === 'video' ? (
                  <video src={mediaLightbox.url} controls playsInline className="max-h-[80vh] max-w-full rounded-lg bg-black" />
                ) : (
                  <img src={mediaLightbox.url} alt={mediaLightbox.item.caption || 'Médium'} className="max-h-[80vh] w-auto rounded-lg" />
                )}
                <div className="flex items-center gap-4 text-xs text-slate-200">
                  <span>{mediaLightbox.item.caption || ''}</span>
                  <button
                    type="button"
                    onClick={() => { URL.revokeObjectURL(mediaLightbox.url); setMediaLightbox(null); }}
                    className="px-3 py-1 bg-slate-700 hover:bg-slate-600 rounded"
                  >
                    Zavřít
                  </button>
                </div>
              </div>
            </div>
          )}

          {loading && (
            <div className="absolute inset-0 bg-slate-900/50 backdrop-blur-sm flex items-center justify-center z-20">
              <div className="bg-slate-800 border border-slate-700 px-6 py-4 rounded-lg text-slate-100 flex items-center gap-3 shadow-xl">
                <svg className="animate-spin h-5 w-5 text-blue-500" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"></circle>
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                </svg>
                <span>Načítám trasu a GPS body...</span>
              </div>
            </div>
          )}
        </div>

        {/* AIS & Fleet Radar side panel */}
        {showAisPanel && (
          <AisRadarPanel
            feed={aisFeed}
            loading={aisLoading}
            includeExternal={includeExternalAis}
            onToggleExternal={(next) => setIncludeExternalAis(next)}
            onRefresh={() => { if (selectedVesselId) void fetchAisLive(selectedVesselId); }}
            onFocusVessel={handleFocusAisVessel}
            onClose={() => setShowAisPanel(false)}
          />
        )}

        {/* Windy Radar side panel */}
        {showWindy && (
          <div className="w-full lg:w-96 bg-slate-900 border-t lg:border-l border-slate-700 flex flex-col flex-shrink-0 h-[420px] lg:h-full relative z-10">
            <div className="p-3 border-b border-slate-700 flex justify-between items-center bg-slate-900">
              <span className="text-sm font-semibold text-orange-400 flex items-center gap-1.5">
                💨 Windy Radar
              </span>
              <button
                onClick={() => setShowWindy(false)}
                className="text-xs text-slate-400 hover:text-slate-200"
              >
                ✕ Zavřít
              </button>
            </div>
            <div className="flex-1 bg-slate-950">
              <iframe
                src={`https://embed.windy.com/embed2.html?lat=${track[track.length - 1]?.latitude || 38.8300}&lon=${track[track.length - 1]?.longitude || 20.7150}&zoom=8&level=surface&overlay=wind&menu=&message=true&marker=true&calendar=now&pressure=true&type=map&location=coordinates&detail=true&metricWind=default&metricTemp=default`}
                width="100%"
                height="100%"
                title="Windy Radar"
                frameBorder="0"
                className="w-full h-full"
              ></iframe>
            </div>
          </div>
        )}

        {/* Sidebar */}
        <div className="w-full lg:w-80 bg-slate-800 border-t lg:border-l border-slate-700 flex flex-col flex-shrink-0 lg:h-full">
          {/* Stats Header */}
          <div className="p-4 border-b border-slate-700">
            <h2 className="text-slate-100 font-semibold mb-3 flex items-center gap-2">
              📈 Statistiky trasy
            </h2>

            <div className="flex flex-wrap gap-2 text-[10px] mb-2.5 text-slate-300">
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-1 rounded bg-emerald-500" /> Plachty</span>
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-1 rounded bg-blue-500" /> Motor</span>
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-1 rounded bg-amber-500" /> Kotva</span>
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-1 rounded bg-orange-500" /> Výlet</span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="bg-slate-900/60 rounded border border-slate-700/50 p-2.5">
                <p className="text-slate-400 text-[10px] uppercase font-bold tracking-wider">Plavba (moře)</p>
                <p className="text-slate-100 text-base font-bold mt-0.5">
                  {distance.toFixed(2)} <span className="text-xs font-normal text-slate-400">NM</span>
                </p>
              </div>
              {splitStats.ashoreDistanceKm > 0 && (
                <div className="col-span-2 bg-orange-950/30 rounded border border-orange-700/40 p-2 flex items-center justify-between text-xs">
                  <span className="text-orange-200 font-semibold">🥾 Výlety na břehu</span>
                  <span className="font-mono font-bold text-orange-100">{splitStats.ashoreDistanceKm.toFixed(2)} km</span>
                </div>
              )}
              <div className="bg-slate-900/60 rounded border border-slate-700/50 p-2.5">
                <p className="text-slate-400 text-[10px] uppercase font-bold tracking-wider">Prům. rychlost</p>
                <p className="text-slate-100 text-base font-bold mt-0.5">
                  {avgSpeed.toFixed(1)} <span className="text-xs font-normal text-slate-400">kn</span>
                </p>
              </div>
              <div className="bg-slate-900/60 rounded border border-slate-700/50 p-2.5">
                <p className="text-slate-400 text-[10px] uppercase font-bold tracking-wider">Max. rychlost</p>
                <p className="text-slate-100 text-base font-bold mt-0.5">
                  {maxSpeed.toFixed(1)} <span className="text-xs font-normal text-slate-400">kn</span>
                </p>
              </div>
              <div className="bg-slate-900/60 rounded border border-slate-700/50 p-2.5">
                <p className="text-slate-400 text-[10px] uppercase font-bold tracking-wider">Počet bodů</p>
                <p className="text-slate-100 text-base font-bold mt-0.5">{track.length}</p>
              </div>
            </div>
          </div>

          {/* Track points list */}
          <div className="flex-1 overflow-y-auto p-4 flex flex-col min-h-0">
            <h3 className="text-slate-300 text-xs font-bold uppercase tracking-wider mb-3">
              Historie GPS Bodů
            </h3>

            {track.length === 0 ? (
              <div className="flex-1 flex flex-col items-center justify-center text-center p-6 text-slate-500">
                <p className="text-sm">Žádné GPS body k zobrazení.</p>
                <p className="text-xs mt-1">Vytvořte nové body ručně nebo kliknutím na mapu.</p>
              </div>
            ) : (
              <div className="space-y-2 min-h-0 flex-1">
                {track.map((point, i) => (
                  <div
                    key={i}
                    onClick={() => handlePointClick(point)}
                    className="bg-slate-900/40 hover:bg-slate-900/80 border border-slate-700/30 hover:border-blue-500/50 rounded-lg p-3 text-sm cursor-pointer transition flex flex-col gap-1.5"
                  >
                    <div className="flex justify-between items-center">
                      <span className="text-slate-400 font-mono text-xs">#{i + 1}</span>
                      <div className="flex items-center gap-2">
                        <span className="text-slate-500 text-[10px]">
                          {parseDateSafely(point.timestamp).toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                        </span>
                        <button
                          onClick={(e) => handleDeletePoint(e, point.id)}
                          className="text-slate-500 hover:text-red-400 p-1 rounded hover:bg-slate-800 transition"
                          title="Smazat bod"
                        >
                          <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                          </svg>
                        </button>
                      </div>
                    </div>
                    <div className="flex justify-between text-slate-100 font-medium font-mono text-xs">
                      <span>{formatCoords(point.latitude, point.longitude, 5)}</span>
                    </div>
                    <div className="flex justify-between text-[11px] text-slate-400 border-t border-slate-800/60 pt-1.5">
                      <span>Rychlost: {typeof point.speed === 'number' ? `${point.speed.toFixed(1)} kn` : '--'}</span>
                      <span>Kurs: {typeof point.course === 'number' ? `${point.course.toFixed(0)}°` : '--'}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Manual GPS Point Entry Modal */}
      {isModalOpen && (
        <div className="fixed inset-0 bg-slate-950/70 backdrop-blur-sm flex items-center justify-center z-50 p-4 animate-fadeIn">
          <div className="bg-slate-800 border border-slate-700 rounded-xl w-full max-w-md shadow-2xl overflow-hidden">
            <div className="bg-slate-900 px-6 py-4 border-b border-slate-700 flex justify-between items-center">
              <h3 className="text-slate-100 font-bold flex items-center gap-2 text-lg">
                📍 Nový GPS bod
              </h3>
              <button
                onClick={() => setIsModalOpen(false)}
                className="text-slate-400 hover:text-white transition text-xl font-bold"
              >
                &times;
              </button>
            </div>

            <form onSubmit={handleAddPointSubmit} className="p-6 space-y-4">
              <button
                type="button"
                onClick={handleGetPhoneGps}
                className="w-full py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold uppercase tracking-wider transition flex items-center justify-center gap-1.5 shadow"
              >
                📱 Načíst aktuální GPS z telefonu
              </button>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-slate-300 text-xs font-bold uppercase tracking-wide mb-1.5">
                    Zeměpisná šířka (Lat)
                  </label>
                  <input
                    type="number"
                    step="any"
                    min="-90"
                    max="90"
                    value={newPointLat}
                    onChange={(e) => setNewPointLat(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-slate-100 font-mono text-sm focus:outline-none focus:border-blue-500"
                    required
                  />
                </div>
                <div>
                  <label className="block text-slate-300 text-xs font-bold uppercase tracking-wide mb-1.5">
                    Zeměpisná délka (Lng)
                  </label>
                  <input
                    type="number"
                    step="any"
                    min="-180"
                    max="180"
                    value={newPointLng}
                    onChange={(e) => setNewPointLng(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-slate-100 font-mono text-sm focus:outline-none focus:border-blue-500"
                    required
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-slate-300 text-xs font-bold uppercase tracking-wide mb-1.5">
                    Rychlost (SOG kn)
                  </label>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    value={newPointSpeed}
                    onChange={(e) => setNewPointSpeed(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-slate-100 text-sm focus:outline-none focus:border-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-slate-300 text-xs font-bold uppercase tracking-wide mb-1.5">
                    Kurs (COG °)
                  </label>
                  <input
                    type="number"
                    step="1"
                    min="0"
                    max="360"
                    value={newPointCourse}
                    onChange={(e) => setNewPointCourse(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-slate-100 text-sm focus:outline-none focus:border-blue-500"
                  />
                </div>
              </div>

              <div>
                <label className="block text-slate-300 text-xs font-bold uppercase tracking-wide mb-1.5">
                  Datum a čas (místní)
                </label>
                <input
                  type="datetime-local"
                  value={newPointTime}
                  onChange={(e) => setNewPointTime(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-slate-100 text-sm focus:outline-none focus:border-blue-500"
                  required
                />
              </div>

              <div className="flex gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="flex-1 py-2 bg-slate-700 hover:bg-slate-600 text-slate-300 rounded-lg text-sm font-medium transition"
                >
                  Zrušit
                </button>
                <button
                  type="submit"
                  className="flex-1 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-sm font-medium transition"
                >
                  Uložit bod
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Live Tracking Configuration Modal */}
      {isTrackingModalOpen && (
        <div className="fixed inset-0 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center z-50 p-4 overflow-y-auto">
          <div className="bg-slate-800 border border-slate-700 rounded-xl w-full max-w-2xl shadow-2xl overflow-hidden my-auto">
            <div className="bg-slate-900 px-5 py-4 border-b border-slate-700 flex justify-between items-center">
              <h3 className="text-slate-100 font-bold flex items-center gap-2 text-base">
                📡 Živé sledování & Garmin inReach
              </h3>
              <button
                onClick={() => setIsTrackingModalOpen(false)}
                className="text-slate-400 hover:text-white transition text-xl font-bold"
                aria-label="Zavřít nastavení sledování"
              >
                &times;
              </button>
            </div>

            <div className="p-5 space-y-4 max-h-[80vh] overflow-y-auto text-sm">
              {trackerLoading && (
                <p className="text-slate-400 text-xs">Načítám konfiguraci...</p>
              )}
              {trackerError && (
                <div role="alert" className="bg-red-950/70 border border-red-700/70 text-red-200 rounded-lg p-3 text-xs">
                  {trackerError}
                </div>
              )}
              {trackerNotice && (
                <div className="bg-emerald-950/70 border border-emerald-700/70 text-emerald-200 rounded-lg p-3 text-xs">
                  {trackerNotice}
                </div>
              )}

              {trackerConfig && (
                <>
                  {/* Status summary */}
                  <div className="bg-slate-900/60 border border-slate-700/70 rounded-lg p-3 flex flex-wrap justify-between gap-2 text-xs text-slate-300">
                    <div>Poslední bod: <span className="font-mono text-slate-100">{trackerConfig.last_point_at ? parseDateSafely(trackerConfig.last_point_at).toLocaleString('cs-CZ') : 'žádný'}</span></div>
                    <div>Zdroj: <span className="font-mono text-blue-300">{trackerConfig.last_source || '—'}</span></div>
                  </div>

                  {/* Token management */}
                  <div className="space-y-2 border-t border-slate-700 pt-3">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <span className="text-xs font-bold uppercase tracking-wider text-slate-300">Tracking Token</span>
                      <span className="text-xs font-mono text-slate-400">
                        {trackerConfig.has_token ? `${trackerConfig.token_prefix}…` : 'Nenastaven'}
                      </span>
                    </div>

                    {revealedToken && (
                      <div className="bg-amber-950/60 border border-amber-600/60 rounded-lg p-3 space-y-2">
                        <p className="text-[11px] text-amber-200 font-semibold">Zkopírujte token nyní — znovu se již nezobrazí:</p>
                        <div className="flex items-center gap-2">
                          <code className="flex-1 bg-slate-950 px-2 py-1.5 rounded text-[11px] text-amber-100 font-mono break-all select-all">
                            {revealedToken}
                          </code>
                          <button
                            type="button"
                            onClick={() => void copyToClipboard(revealedToken, 'Token')}
                            className="px-2.5 py-1.5 bg-amber-600 hover:bg-amber-500 text-white rounded text-xs font-semibold shrink-0"
                          >
                            Kopírovat
                          </button>
                        </div>
                      </div>
                    )}

                    <div className="flex gap-2 flex-wrap">
                      <button
                        type="button"
                        onClick={() => void handleRotateTrackingToken()}
                        className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-semibold"
                      >
                        {trackerConfig.has_token ? 'Rotovat token' : 'Vygenerovat token'}
                      </button>
                      {trackerConfig.has_token && (
                        <button
                          type="button"
                          onClick={() => void handleRevokeTrackingToken()}
                          className="px-3 py-1.5 bg-red-900/70 hover:bg-red-800 border border-red-700/60 text-red-100 rounded-lg text-xs font-semibold"
                        >
                          Zneplatnit
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Multi-platform Zero-Config QR & Setup Guide */}
                  <TrackingOnboardingGuide
                    trackerConfig={trackerConfig}
                    vesselName={vessels.find((v) => v.id === selectedVesselId)?.name || 'lod'}
                    revealedToken={revealedToken}
                    onCopy={(text, label) => void copyToClipboard(text, label)}
                    onRotateToken={() => void handleRotateTrackingToken()}
                  />

                  {/* Endpoint URLs */}
                  <div className="space-y-2 border-t border-slate-700 pt-3">
                    <p className="text-xs font-bold uppercase tracking-wider text-slate-300">Mobilní aplikace (HTTP ingest)</p>
                    <div className="space-y-1.5">
                      <label className="text-[11px] text-slate-400">OwnTracks (POST JSON, token v Bearer / Basic / X-Tracking-Token):</label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          readOnly
                          value={trackerConfig.owntracks_url}
                          className="flex-1 min-w-0 bg-slate-900 border border-slate-700 rounded px-2.5 py-1 text-[11px] font-mono text-slate-200"
                        />
                        <button
                          type="button"
                          onClick={() => void copyToClipboard(trackerConfig.owntracks_url, 'OwnTracks URL')}
                          className="px-2.5 py-1 bg-slate-700 hover:bg-slate-600 text-slate-100 rounded text-xs shrink-0"
                        >
                          Kopírovat
                        </button>
                      </div>
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-[11px] text-slate-400">Traccar Client / OsmAnd (GET/POST, parametr id nebo token):</label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          readOnly
                          value={trackerConfig.osmand_url}
                          className="flex-1 min-w-0 bg-slate-900 border border-slate-700 rounded px-2.5 py-1 text-[11px] font-mono text-slate-200"
                        />
                        <button
                          type="button"
                          onClick={() => void copyToClipboard(trackerConfig.osmand_url, 'OsmAnd URL')}
                          className="px-2.5 py-1 bg-slate-700 hover:bg-slate-600 text-slate-100 rounded text-xs shrink-0"
                        >
                          Kopírovat
                        </button>
                      </div>
                    </div>
                    {trackerConfig.signalk_url && (
                      <div className="space-y-1.5">
                        <label className="text-[11px] text-slate-400">Signal K / NMEA 2000 (POST Delta JSON):</label>
                        <div className="flex gap-2">
                          <input
                            type="text"
                            readOnly
                            value={trackerConfig.signalk_url}
                            className="flex-1 min-w-0 bg-slate-900 border border-slate-700 rounded px-2.5 py-1 text-[11px] font-mono text-slate-200"
                          />
                          <button
                            type="button"
                            onClick={() => void copyToClipboard(trackerConfig.signalk_url!, 'Signal K URL')}
                            className="px-2.5 py-1 bg-slate-700 hover:bg-slate-600 text-slate-100 rounded text-xs shrink-0"
                          >
                            Kopírovat
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Polarita Hardware Trackers (Teltonika Codec 8 / 8E) */}
                  <HardwareTrackersPanel
                    token={token}
                    vesselId={selectedVesselId}
                    vesselName={vessels.find((v) => v.id === selectedVesselId)?.name || 'Loď'}
                  />

                  {/* Garmin MapShare KML form */}
                  <form onSubmit={handleSaveTrackingConfig} className="space-y-3 border-t border-slate-700 pt-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-xs font-bold uppercase tracking-wider text-slate-300">Garmin inReach (MapShare KML)</p>
                      <label className="flex items-center gap-1.5 text-xs text-slate-300">
                        <input
                          type="checkbox"
                          checked={trackerEnabledInput}
                          onChange={(e) => setTrackerEnabledInput(e.target.checked)}
                          className="accent-blue-500"
                        />
                        Aktivní
                      </label>
                    </div>

                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">MapShare KML URL (https://share.garmin.com/Feed/Share/...)</label>
                      <input
                        type="url"
                        value={garminUrlInput}
                        onChange={(e) => setGarminUrlInput(e.target.value)}
                        placeholder="https://share.garmin.com/Feed/Share/..."
                        className="w-full px-3 py-1.5 bg-slate-900 border border-slate-700 rounded-lg text-xs font-mono text-slate-100 focus:outline-none focus:border-blue-500"
                      />
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">
                          Heslo MapShare {trackerConfig.has_garmin_password ? '(uloženo)' : '(volitelné)'}
                        </label>
                        <input
                          type="password"
                          value={garminPasswordInput}
                          onChange={(e) => setGarminPasswordInput(e.target.value)}
                          placeholder={trackerConfig.has_garmin_password ? '•••••• (ponechat)' : 'Bez hesla'}
                          disabled={clearGarminPassword}
                          className="w-full px-3 py-1.5 bg-slate-900 border border-slate-700 rounded-lg text-xs text-slate-100 focus:outline-none focus:border-blue-500 disabled:opacity-50"
                        />
                        {trackerConfig.has_garmin_password && (
                          <label className="flex items-center gap-1.5 text-[11px] text-slate-400 mt-1">
                            <input
                              type="checkbox"
                              checked={clearGarminPassword}
                              onChange={(e) => setClearGarminPassword(e.target.checked)}
                            />
                            Odstranit uložené heslo
                          </label>
                        )}
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">Interval dotazování (s, min. 60)</label>
                        <input
                          type="number"
                          min={60}
                          max={3600}
                          value={garminIntervalInput}
                          onChange={(e) => setGarminIntervalInput(e.target.value)}
                          className="w-full px-3 py-1.5 bg-slate-900 border border-slate-700 rounded-lg text-xs font-mono text-slate-100 focus:outline-none focus:border-blue-500"
                        />
                      </div>
                    </div>

                    {trackerConfig.last_garmin_status && (
                      <p className="text-[11px] text-slate-400">
                        Stav Garmin: <span className="text-slate-200">{trackerConfig.last_garmin_status}</span>
                        {trackerConfig.last_garmin_poll_at && (
                          <> ({parseDateSafely(trackerConfig.last_garmin_poll_at).toLocaleString('cs-CZ')})</>
                        )}
                      </p>
                    )}

                    <div className="flex gap-2 flex-wrap pt-1">
                      <button
                        type="submit"
                        className="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-semibold"
                      >
                        Uložit nastavení
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleSyncGarminNow()}
                        disabled={garminSyncing || !trackerConfig.garmin_kml_url}
                        className="px-4 py-1.5 bg-emerald-700 hover:bg-emerald-600 disabled:bg-slate-700 text-white rounded-lg text-xs font-semibold"
                      >
                        {garminSyncing ? 'Synchronizuji...' : '🔄 Synchronizovat Garmin'}
                      </button>
                    </div>
                  </form>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
