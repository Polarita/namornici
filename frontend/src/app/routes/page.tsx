'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { createMap, maplibregl } from '@/lib/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';
import Navbar from '@/components/Navbar';
import {
  BestDepartureOption,
  logbooksApi,
  OrcBoat,
  PlannedRoute,
  RouteAnalysisResult,
  RouteLeg,
  routesApi,
  RouteWaypointInput,
  RoutingProvider,
  vesselsApi,
} from '@/lib/api';
import { attachOpenWatersFallback, getMapStyle, MAP_LAYERS, MapLayerId } from '@/lib/map-styles';
import { formatCoords } from '@/lib/units';

interface VesselItem {
  id: string;
  name: string;
}

interface LogbookItem {
  id: string;
  title: string;
  vessel_id: string | null;
}

function haversineNm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 3440.065;
  const p1 = (lat1 * Math.PI) / 180;
  const p2 = (lat2 * Math.PI) / 180;
  const dp = ((lat2 - lat1) * Math.PI) / 180;
  const dl = ((lon2 - lon1) * Math.PI) / 180;
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

function initialBearing(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const p1 = (lat1 * Math.PI) / 180;
  const p2 = (lat2 * Math.PI) / 180;
  const dl = ((lon2 - lon1) * Math.PI) / 180;
  const y = Math.sin(dl) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

function polylineNm(coords: [number, number][]): number {
  let sum = 0;
  for (let i = 0; i < coords.length - 1; i++) {
    sum += haversineNm(coords[i][1], coords[i][0], coords[i + 1][1], coords[i + 1][0]);
  }
  return sum;
}

export default function RoutesPlannerPage() {
  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);

  const [vessels, setVessels] = useState<VesselItem[]>([]);
  const [logbooks, setLogbooks] = useState<LogbookItem[]>([]);
  const [selectedVesselId, setSelectedVesselId] = useState('');
  const [selectedLogbookId, setSelectedLogbookId] = useState('');

  const [providers, setProviders] = useState<RoutingProvider[]>([]);
  const [engine, setEngine] = useState('asw');
  const [shoreBufferNm, setShoreBufferNm] = useState(0.2);
  const [canals, setCanals] = useState(true);
  const [avgSpeedKn, setAvgSpeedKn] = useState(5.5);
  const [departureAt, setDepartureAt] = useState('');
  const [isPublic, setIsPublic] = useState(false);

  const [layer, setLayer] = useState<MapLayerId>('openwaters');
  const prevLayerRef = useRef<MapLayerId>('openwaters');
  const styleFallbackDoneRef = useRef(false);

  const [savedRoutes, setSavedRoutes] = useState<PlannedRoute[]>([]);
  const [editingRouteId, setEditingRouteId] = useState<string | null>(null);
  const [routeName, setRouteName] = useState('Nová námořní trasa');
  const [routeDesc, setRouteDesc] = useState('');

  const [waypoints, setWaypoints] = useState<RouteWaypointInput[]>([]);
  const [geometryCoords, setGeometryCoords] = useState<[number, number][]>([]);
  const [serverLegs, setServerLegs] = useState<RouteLeg[] | null>(null);
  const [serverDistanceNm, setServerDistanceNm] = useState<number | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [analysis, setAnalysis] = useState<RouteAnalysisResult | null>(null);
  const [polarQuery, setPolarQuery] = useState('');
  const [polarResults, setPolarResults] = useState<OrcBoat[]>([]);
  const [selectedBoat, setSelectedBoat] = useState<OrcBoat | null>(null);
  const [minDepthM, setMinDepthM] = useState(2.3);
  const [tackPenaltySec, setTackPenaltySec] = useState(60);
  const [motorWindKn, setMotorWindKn] = useState(4.0);
  const [pacePct, setPacePct] = useState(100);
  const [weatherMeta, setWeatherMeta] = useState<Record<string, any> | null>(null);
  const [bestDepartures, setBestDepartures] = useState<BestDepartureOption[]>([]);

  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  // Load initial vessels, logbooks, providers, and saved routes
  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    Promise.all([
      vesselsApi.list(token).catch(() => []),
      logbooksApi.list(token).catch(() => []),
      routesApi.providers(token).catch(() => ({ providers: [] })),
    ]).then(([vs, lbs, provRes]) => {
      if (cancelled) return;
      setVessels(vs as VesselItem[]);
      setLogbooks(lbs as LogbookItem[]);
      const list = provRes?.providers || [];
      setProviders(list);
      const wr = list.find((p) => p.id === 'weather');
      const asw = list.find((p) => p.id === 'asw');
      if (wr?.available) setEngine('weather');
      else if (asw?.available) setEngine('asw');
      else setEngine('manual');
      if ((vs as VesselItem[]).length > 0) {
        const stored = localStorage.getItem('selectedVesselId');
        const pick = (vs as VesselItem[]).find((v) => v.id === stored) || (vs as VesselItem[])[0];
        setSelectedVesselId(pick.id);
      }
    });
    return () => { cancelled = true; };
  }, [token]);

  useEffect(() => {
    if (!token || !selectedVesselId) {
      setSavedRoutes([]);
      return;
    }
    routesApi.list(token, { vessel_id: selectedVesselId })
      .then(setSavedRoutes)
      .catch(() => setSavedRoutes([]));
  }, [token, selectedVesselId]);

  useEffect(() => {
    if (!token || engine !== 'weather') return;
    let cancelled = false;
    const timer = setTimeout(() => {
      routesApi.searchPolars(polarQuery, token, 15)
        .then((res) => {
          if (cancelled) return;
          setPolarResults(res.boats || []);
          if (!selectedBoat && res.boats?.length) {
            const pick = res.boats[0];
            setSelectedBoat(pick);
            setMinDepthM(Number(Math.max(1.5, (pick.draft || 2.0) + 0.5).toFixed(1)));
          }
        })
        .catch(() => {});
    }, 220);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [token, engine, polarQuery]);

  const vesselLogbooks = useMemo(
    () => logbooks.filter((lb) => !lb.vessel_id || lb.vessel_id === selectedVesselId),
    [logbooks, selectedVesselId],
  );

  // Derived local legs when autoroute legs are not loaded
  const computedLegs = useMemo<RouteLeg[]>(() => {
    if (serverLegs && serverLegs.length === Math.max(0, waypoints.length - 1)) {
      return serverLegs;
    }
    const speed = Math.max(0.5, avgSpeedKn || 5.5);
    let cursorMs = departureAt ? new Date(departureAt).getTime() : NaN;
    const out: RouteLeg[] = [];
    for (let i = 0; i < waypoints.length - 1; i++) {
      const a = waypoints[i];
      const b = waypoints[i + 1];
      const dist = haversineNm(a.latitude, a.longitude, b.latitude, b.longitude);
      const brg = initialBearing(a.latitude, a.longitude, b.latitude, b.longitude);
      const dur = dist / speed;
      let eta: string | null = null;
      if (!isNaN(cursorMs)) {
        cursorMs += dur * 3600 * 1000;
        eta = new Date(cursorMs).toISOString();
      }
      out.push({
        from_index: i,
        to_index: i + 1,
        from_name: a.name || `WP ${i + 1}`,
        to_name: b.name || `WP ${i + 2}`,
        distance_nm: Number(dist.toFixed(2)),
        bearing_deg: Number(brg.toFixed(1)),
        duration_hours: Number(dur.toFixed(2)),
        eta_utc: eta,
      });
    }
    return out;
  }, [waypoints, serverLegs, avgSpeedKn, departureAt]);

  const displayDistanceNm = useMemo(() => {
    if (serverDistanceNm !== null) return serverDistanceNm;
    if (geometryCoords.length >= 2) return Number(polylineNm(geometryCoords).toFixed(2));
    return Number(computedLegs.reduce((acc, l) => acc + l.distance_nm, 0).toFixed(2));
  }, [serverDistanceNm, geometryCoords, computedLegs]);

  const displayDurationH = useMemo(
    () => (displayDistanceNm > 0 ? Number((displayDistanceNm / Math.max(0.5, avgSpeedKn || 5.5)).toFixed(2)) : 0),
    [displayDistanceNm, avgSpeedKn],
  );

  // Initialize MapLibre once
  useEffect(() => {
    if (!mounted || !token || !mapContainerRef.current) return;
    const map = createMap({
      container: mapContainerRef.current,
      style: getMapStyle(prevLayerRef.current),
      center: [20.715, 38.65],
      zoom: 9,
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl(), 'top-left');

    const detachFallback = attachOpenWatersFallback(
      map,
      () => prevLayerRef.current === 'openwaters',
      () => {
        if (!styleFallbackDoneRef.current) {
          styleFallbackDoneRef.current = true;
          setLayer('seamap');
          setNotice('Externí vektorový styl OpenWaters není dostupný — přepnuto na OpenSeaMap.');
        }
      },
    );

    map.on('click', (e: any) => {
      const target = e.originalEvent?.target as HTMLElement | null;
      if (target?.closest?.('.maplibregl-marker, .maplibregl-ctrl, .maplibregl-popup')) return;
      const { lat, lng } = e.lngLat;
      setWaypoints((prev) => [
        ...prev,
        {
          name: `WP ${prev.length + 1}`,
          latitude: Number(lat.toFixed(6)),
          longitude: Number(lng.toFixed(6)),
        },
      ]);
      setGeometryCoords([]);
      setServerLegs(null);
      setServerDistanceNm(null);
    });

    const ro = new ResizeObserver(() => map.resize());
    ro.observe(mapContainerRef.current);
    return () => {
      detachFallback();
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, [mounted, token]);

  // Switch basemap style cleanly
  useEffect(() => {
    const map = mapRef.current;
    if (!map || prevLayerRef.current === layer) return;
    prevLayerRef.current = layer;
    map.setStyle(getMapStyle(layer));
  }, [layer]);

  // Draw route polyline and draggable waypoint markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const drawLine = (force = false) => {
      if (!force && !map.isStyleLoaded()) return;
      if (map.getLayer('planner-route-line')) map.removeLayer('planner-route-line');
      if (map.getLayer('planner-direct-line')) map.removeLayer('planner-direct-line');
      if (map.getSource('planner-route')) map.removeSource('planner-route');
      if (map.getSource('planner-direct')) map.removeSource('planner-direct');

      if (waypoints.length >= 2) {
        const directCoords = waypoints.map((w) => [w.longitude, w.latitude]);
        map.addSource('planner-direct', {
          type: 'geojson',
          data: { type: 'Feature', geometry: { type: 'LineString', coordinates: directCoords }, properties: {} },
        });
        map.addLayer({
          id: 'planner-direct-line',
          type: 'line',
          source: 'planner-direct',
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: {
            'line-color': geometryCoords.length >= 2 ? '#94a3b8' : '#22d3ee',
            'line-width': geometryCoords.length >= 2 ? 1.5 : 3,
            'line-dasharray': [2, 2],
            'line-opacity': geometryCoords.length >= 2 ? 0.55 : 0.95,
          },
        });
      }

      if (geometryCoords.length >= 2) {
        map.addSource('planner-route', {
          type: 'geojson',
          data: { type: 'Feature', geometry: { type: 'LineString', coordinates: geometryCoords }, properties: {} },
        });
        map.addLayer({
          id: 'planner-route-line',
          type: 'line',
          source: 'planner-route',
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#06b6d4', 'line-width': 4, 'line-opacity': 0.95 },
        });
      }
    };

    const onStyleLoad = () => drawLine(true);
    drawLine(false);
    map.on('style.load', onStyleLoad);

    markersRef.current.forEach((mk) => mk.remove());
    markersRef.current = waypoints.map((wp, idx) => {
      const el = document.createElement('div');
      el.className = 'flex h-7 w-7 items-center justify-center rounded-full border-2 border-white text-xs font-bold text-white shadow-lg cursor-grab';
      el.style.backgroundColor = idx === 0 ? '#16a34a' : idx === waypoints.length - 1 ? '#dc2626' : '#0284c7';
      el.textContent = String(idx + 1);
      el.title = wp.name || `WP ${idx + 1}`;
      const mk = new maplibregl.Marker({ element: el, draggable: true })
        .setLngLat([wp.longitude, wp.latitude])
        .addTo(map);
      mk.on('dragend', () => {
        const ll = mk.getLngLat();
        setWaypoints((prev) =>
          prev.map((item, i) =>
            i === idx ? { ...item, latitude: Number(ll.lat.toFixed(6)), longitude: Number(ll.lng.toFixed(6)) } : item,
          ),
        );
        setGeometryCoords([]);
        setServerLegs(null);
        setServerDistanceNm(null);
      });
      return mk;
    });

    return () => {
      map.off('style.load', onStyleLoad);
    };
  }, [waypoints, geometryCoords, layer]);

  const fitToCoords = (coords: [number, number][]) => {
    const map = mapRef.current;
    if (!map || coords.length === 0) return;
    if (coords.length === 1) {
      map.flyTo({ center: coords[0], zoom: 10 });
      return;
    }
    const bounds = coords.reduce(
      (b, c) => b.extend(c),
      new maplibregl.LngLatBounds(coords[0], coords[0]),
    );
    map.fitBounds(bounds, { padding: 60, maxZoom: 14 });
  };

  const handleAutoroute = async () => {
    if (!token || waypoints.length < 2) {
      setError('Přidejte na mapu alespoň 2 waypointy.');
      return;
    }
    setError('');
    setNotice('');
    setBusy('autoroute');
    try {
      const res = await routesApi.autoroute(
        {
          engine,
          waypoints,
          shore_buffer_nm: shoreBufferNm,
          canals,
          avg_speed_kn: avgSpeedKn,
          planned_departure_at: departureAt ? new Date(departureAt).toISOString() : null,
          options: engine === 'weather' ? {
            boat_id: selectedBoat?.id,
            pace: pacePct / 100,
            min_depth_m: minDepthM,
            tack_penalty_sec: tackPenaltySec,
            motor_speed_kn: avgSpeedKn,
            motor_wind_kn: motorWindKn,
          } : undefined,
        },
        token,
      );
      setGeometryCoords(res.geometry_coordinates);
      setServerLegs(res.legs);
      setServerDistanceNm(res.total_distance_nm);
      setWarnings(res.warnings || []);
      setWeatherMeta(engine === 'weather' ? (res.metadata || null) : null);
      setBestDepartures([]);
      setNotice(`Trasa spočítána (${res.engine}): ${res.total_distance_nm.toFixed(1)} NM, ~${res.estimated_duration_hours.toFixed(1)} h.`);
      fitToCoords(res.geometry_coordinates);
    } catch (err: any) {
      setError(err?.message || 'Výpočet mořské trasy selhal.');
    } finally {
      setBusy(null);
    }
  };

  const handleBestDeparture = async () => {
    if (!token || waypoints.length < 2) {
      setError('Přidejte na mapu alespoň 2 waypointy.');
      return;
    }
    setError('');
    setNotice('');
    setBusy('best-dep');
    try {
      const res = await routesApi.bestDeparture(
        {
          waypoints,
          boat_id: selectedBoat?.id,
          pace: pacePct / 100,
          depart_utc: departureAt ? new Date(departureAt).toISOString() : null,
          min_depth_m: minDepthM,
          tack_penalty_sec: tackPenaltySec,
          motor_speed_kn: avgSpeedKn,
          motor_wind_kn: motorWindKn,
          offsets_hours: [0, 3, 6, 12, 24],
        },
        token,
      );
      setBestDepartures(res.options || []);
      setNotice(`Porovnáno ${(res.options || []).length} oken vyplutí pro ${res.boat?.type || 'loď'}.`);
    } catch (err: any) {
      setError(err?.message || 'Výpočet nejvhodnějšího vyplutí selhal.');
    } finally {
      setBusy(null);
    }
  };

  const handleSave = async () => {
    if (!token || !selectedVesselId) {
      setError('Nejprve vyberte nebo vytvořte loď.');
      return;
    }
    if (!routeName.trim()) {
      setError('Zadejte název trasy.');
      return;
    }
    setError('');
    setNotice('');
    setBusy('save');
    const payload = {
      vessel_id: selectedVesselId,
      logbook_id: selectedLogbookId || null,
      name: routeName.trim(),
      description: routeDesc || null,
      is_public: isPublic,
      routing_engine: engine,
      avg_speed_kn: avgSpeedKn,
      min_depth_m: engine === 'weather' ? minDepthM : null,
      vessel_polar_id: engine === 'weather' && selectedBoat ? `${selectedBoat.id}:${selectedBoat.type}` : null,
      planned_departure_at: departureAt ? new Date(departureAt).toISOString() : null,
      waypoints,
      geometry_coordinates: geometryCoords.length >= 2 ? geometryCoords : waypoints.map((w) => [w.longitude, w.latitude] as [number, number]),
      metadata: weatherMeta ? { weather_routing: weatherMeta } : undefined,
    };
    try {
      const saved = editingRouteId
        ? await routesApi.update(editingRouteId, payload, token)
        : await routesApi.create(payload, token);
      setEditingRouteId(saved.id);
      setNotice(`Trasa „${saved.name}“ uložena (${saved.total_distance_nm.toFixed(1)} NM).`);
      const fresh = await routesApi.list(token, { vessel_id: selectedVesselId });
      setSavedRoutes(fresh);
    } catch (err: any) {
      setError(err?.message || 'Uložení trasy selhalo.');
    } finally {
      setBusy(null);
    }
  };

  const handleLoadRoute = (r: PlannedRoute) => {
    setEditingRouteId(r.id);
    setRouteName(r.name);
    setRouteDesc(r.description || '');
    setSelectedVesselId(r.vessel_id);
    setSelectedLogbookId(r.logbook_id || '');
    setEngine(r.routing_engine || 'manual');
    setAvgSpeedKn(r.avg_speed_kn || 5.5);
    setIsPublic(r.is_public);
    setDepartureAt(r.planned_departure_at ? r.planned_departure_at.slice(0, 16) : '');
    setWaypoints(r.waypoints.map((w) => ({ name: w.name, latitude: w.latitude, longitude: w.longitude, notes: w.notes })));
    setGeometryCoords(r.geometry_coordinates || []);
    setServerLegs(r.legs || null);
    setServerDistanceNm(r.total_distance_nm);
    setAnalysis((r.metadata?.last_analysis as RouteAnalysisResult) || null);
    setWarnings([]);
    const fitCoords = (r.geometry_coordinates && r.geometry_coordinates.length >= 2)
      ? r.geometry_coordinates
      : r.waypoints.map((w) => [w.longitude, w.latitude] as [number, number]);
    fitToCoords(fitCoords);
    setNotice(`Načtena trasa „${r.name}“.`);
  };

  const handleDeleteRoute = async (routeId: string) => {
    if (!token) return;
    setBusy('delete');
    try {
      await routesApi.delete(routeId, token);
      setSavedRoutes((prev) => prev.filter((r) => r.id !== routeId));
      if (editingRouteId === routeId) {
        setEditingRouteId(null);
        setAnalysis(null);
      }
      setNotice('Trasa smazána.');
    } catch (err: any) {
      setError(err?.message || 'Smazání trasy selhalo.');
    } finally {
      setBusy(null);
    }
  };

  const handleImportGpx = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || !token) return;
    setError('');
    setNotice('');
    setBusy('import');
    try {
      const res = await routesApi.importGpx(file, avgSpeedKn, token);
      setEditingRouteId(null);
      setRouteName(res.name);
      setWaypoints(res.waypoints);
      setGeometryCoords([]);
      setServerLegs(res.legs);
      setServerDistanceNm(res.total_distance_nm);
      setAnalysis(null);
      fitToCoords(res.waypoints.map((w) => [w.longitude, w.latitude]));
      setNotice(
        `Importováno ${res.waypoints.length} bodů z GPX (${res.total_distance_nm.toFixed(1)} NM)${res.downsampled ? ' — zjednodušeno na 50 bodů' : ''}.`,
      );
    } catch (err: any) {
      setError(err?.message || 'Import GPX selhal.');
    } finally {
      setBusy(null);
    }
  };

  const handleExportGpx = async () => {
    if (!token || !editingRouteId) {
      setError('Nejprve trasu uložte, pak ji můžete exportovat do GPX.');
      return;
    }
    setBusy('export');
    try {
      const blob = await routesApi.exportGpxBlob(editingRouteId, token);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${routeName.replace(/[^A-Za-z0-9._-]+/g, '_') || 'route'}.gpx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || 'Export GPX selhal.');
    } finally {
      setBusy(null);
    }
  };

  const handleAnalyze = async () => {
    if (!token || !editingRouteId) {
      setError('Nejprve trasu uložte, aby ji mohl Njořðr AI vyhodnotit.');
      return;
    }
    setError('');
    setNotice('');
    setBusy('analyze');
    try {
      const res = await routesApi.analyze(editingRouteId, token, 'cs');
      setAnalysis(res);
      setNotice(res.ai_powered ? 'AI rozbor trasy hotový (Njořðr / Neon High).' : 'Meteo souhrn připraven (fallback bez AI).');
    } catch (err: any) {
      setError(err?.message || 'Analýza trasy selhala.');
    } finally {
      setBusy(null);
    }
  };

  const moveWp = (idx: number, delta: number) => {
    const nxt = idx + delta;
    if (nxt < 0 || nxt >= waypoints.length) return;
    setWaypoints((prev) => {
      const copy = [...prev];
      const [item] = copy.splice(idx, 1);
      copy.splice(nxt, 0, item);
      return copy;
    });
    setGeometryCoords([]);
    setServerLegs(null);
    setServerDistanceNm(null);
  };

  const reverseRoute = () => {
    setWaypoints((prev) => [...prev].reverse());
    setGeometryCoords((prev) => [...prev].reverse());
    setServerLegs(null);
    setServerDistanceNm(null);
  };

  if (!mounted) return null;

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100">
        <Navbar />
        <main className="mx-auto max-w-xl px-6 py-20 text-center space-y-4">
          <h1 className="text-3xl font-bold">Plánovač námořních tras</h1>
          <p className="text-slate-400">Pro plánování, ukládání a autorouting tras se nejprve přihlaste.</p>
          <Link href="/login" className="inline-block rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500">
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
      <Navbar />

      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-4 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {MAP_LAYERS.map((opt) => (
            <button
              key={opt.id}
              onClick={() => setLayer(opt.id)}
              title={opt.description}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                layer === opt.id ? 'bg-cyan-600 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
              }`}
            >
              {opt.shortLabel}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-300">
          <span className="rounded bg-slate-800 px-2.5 py-1 font-semibold text-cyan-300">
            {displayDistanceNm.toFixed(1)} NM · ~{displayDurationH.toFixed(1)} h
          </span>
          <span className="hidden md:inline text-amber-300/90">
            Plánovací pomůcka — ověřte proti oficiálním mapám
          </span>
        </div>
      </div>

      {/* Main Split View */}
      <div className="flex flex-1 flex-col lg:flex-row min-h-0">
        {/* Map */}
        <div className="relative h-[50vh] lg:h-[calc(100vh-118px)] flex-1">
          <div ref={mapContainerRef} className="h-full w-full" />
          <div className="pointer-events-none absolute left-3 bottom-3 rounded-lg bg-slate-950/80 px-3 py-1.5 text-xs text-slate-200 backdrop-blur border border-slate-700/60">
            Kliknutím na mapu přidáte waypoint · Přetažením bodu upravíte polohu
          </div>
        </div>

        {/* Side Panel */}
        <aside className="w-full lg:w-[440px] lg:h-[calc(100vh-118px)] overflow-y-auto border-t lg:border-t-0 lg:border-l border-slate-800 bg-slate-900/95 p-4 space-y-4">
          {error && <div className="rounded-lg border border-red-700/60 bg-red-950/60 p-2.5 text-xs text-red-200">{error}</div>}
          {notice && <div className="rounded-lg border border-cyan-700/60 bg-cyan-950/50 p-2.5 text-xs text-cyan-200">{notice}</div>}
          {warnings.length > 0 && (
            <div className="rounded-lg border border-amber-700/60 bg-amber-950/40 p-2.5 text-xs text-amber-200 space-y-1">
              {warnings.map((w, i) => <div key={i}>⚠️ {w}</div>)}
            </div>
          )}

          {/* Route Header & Vessel */}
          <div className="space-y-2">
            <input
              value={routeName}
              onChange={(e) => setRouteName(e.target.value)}
              placeholder="Název trasy"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-semibold text-white"
            />
            <div className="grid grid-cols-2 gap-2">
              <select
                value={selectedVesselId}
                onChange={(e) => setSelectedVesselId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
              >
                {vessels.length === 0 && <option value="">Žádná loď</option>}
                {vessels.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
              </select>
              <select
                value={selectedLogbookId}
                onChange={(e) => setSelectedLogbookId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
              >
                <option value="">Bez vazby na deník</option>
                {vesselLogbooks.map((lb) => <option key={lb.id} value={lb.id}>{lb.title}</option>)}
              </select>
            </div>
          </div>

          {/* Engine & Settings */}
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
            <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              Routing motor (modulární)
            </label>
            <select
              value={engine}
              onChange={(e) => setEngine(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
            >
              {providers.length === 0 && <option value="manual">Manuální (přímé úseky)</option>}
              {providers.map((p) => (
                <option key={p.id} value={p.id} disabled={!p.available}>
                  {p.label} {!p.available ? `(${p.status})` : ''}
                </option>
              ))}
            </select>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="space-y-1">
                <span className="text-slate-400">Rychlost (kn)</span>
                <input
                  type="number" min="0.5" max="30" step="0.5"
                  value={avgSpeedKn}
                  onChange={(e) => setAvgSpeedKn(Number(e.target.value) || 5.5)}
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Od břehu (NM)</span>
                <input
                  type="number" min="0" max="5" step="0.1"
                  value={shoreBufferNm}
                  onChange={(e) => setShoreBufferNm(Number(e.target.value) || 0)}
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                />
              </label>
              <label className="flex items-end gap-1.5 pb-1 text-slate-300 cursor-pointer">
                <input type="checkbox" checked={canals} onChange={(e) => setCanals(e.target.checked)} />
                Průplavy
              </label>
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs items-center">
              <label className="space-y-1">
                <span className="text-slate-400">Plánovaný odjezd</span>
                <input
                  type="datetime-local"
                  value={departureAt}
                  onChange={(e) => setDepartureAt(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                />
              </label>
              <label className="flex items-center gap-1.5 pt-4 text-slate-300 cursor-pointer">
                <input type="checkbox" checked={isPublic} onChange={(e) => setIsPublic(e.target.checked)} />
                Sdílet u veřejného deníku
              </label>
            </div>
          </div>

          {/* Milestone 2: Sailing Polar & Draft Settings */}
          {engine === 'weather' && (
            <div className="rounded-lg border border-cyan-800/50 bg-cyan-950/20 p-3 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-cyan-300">⛵ ORC polára & ponor</span>
                {selectedBoat && (
                  <span className="truncate max-w-[200px] text-[10px] text-slate-300" title={selectedBoat.type}>
                    {selectedBoat.type} ({selectedBoat.draft.toFixed(2)} m)
                  </span>
                )}
              </div>
              <input
                value={polarQuery}
                onChange={(e) => setPolarQuery(e.target.value)}
                placeholder="Hledat loď z 7 381 ORC certifikátů (např. Bavaria 46)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              {polarResults.length > 0 && (
                <div className="max-h-28 overflow-y-auto rounded border border-slate-800 bg-slate-950/90 divide-y divide-slate-800/70">
                  {polarResults.slice(0, 8).map((b) => (
                    <button
                      key={b.id}
                      onClick={() => {
                        setSelectedBoat(b);
                        setMinDepthM(Number(Math.max(1.5, (b.draft || 2.0) + 0.5).toFixed(1)));
                        setPolarQuery(b.type);
                      }}
                      className={`w-full px-2 py-1 text-left flex justify-between hover:bg-slate-800 ${
                        selectedBoat?.id === b.id ? 'bg-cyan-900/40 text-cyan-200' : 'text-slate-300'
                      }`}
                    >
                      <span className="truncate">{b.type} {b.name ? `· ${b.name}` : ''}</span>
                      <span className="shrink-0 pl-2 text-[10px] text-slate-400">{b.draft.toFixed(2)} m</span>
                    </button>
                  ))}
                </div>
              )}
              <div className="grid grid-cols-4 gap-1.5">
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Hloubka (m)</span>
                  <input type="number" min="0" max="20" step="0.1" value={minDepthM} onChange={(e) => setMinDepthM(Number(e.target.value) || 0)} className="w-full rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-white" />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Obrat (s)</span>
                  <input type="number" min="0" max="600" step="10" value={tackPenaltySec} onChange={(e) => setTackPenaltySec(Number(e.target.value) || 0)} className="w-full rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-white" />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Motor &lt;kn</span>
                  <input type="number" min="0" max="15" step="0.5" value={motorWindKn} onChange={(e) => setMotorWindKn(Number(e.target.value) || 0)} className="w-full rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-white" />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Polára %</span>
                  <input type="number" min="50" max="120" step="5" value={pacePct} onChange={(e) => setPacePct(Number(e.target.value) || 100)} className="w-full rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-white" />
                </label>
              </div>
              <button
                onClick={handleBestDeparture}
                disabled={busy !== null || waypoints.length < 2}
                className="w-full rounded bg-teal-700 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-teal-600 disabled:opacity-50"
              >
                {busy === 'best-dep' ? 'Porovnávám okna vyplutí…' : '⏱️ Best Departure (srovnat +0/+3/+6/+12/+24 h)'}
              </button>
              {weatherMeta && (
                <div className="flex flex-wrap gap-1.5 pt-1 text-[10px]">
                  <span className="rounded bg-slate-900 px-2 py-0.5 text-cyan-200">Obraty: {weatherMeta.tacks ?? 0}</span>
                  <span className="rounded bg-slate-900 px-2 py-0.5 text-amber-200">Motor: {Number(weatherMeta.motor_hours ?? 0).toFixed(1)} h</span>
                  <span className="rounded bg-slate-900 px-2 py-0.5 text-emerald-200">Comfort: {weatherMeta.comfort_avg ?? '—'} %</span>
                </div>
              )}
              {bestDepartures.length > 0 && (
                <div className="space-y-1 pt-1">
                  {bestDepartures.map((opt) => (
                    <button
                      key={opt.offset_hours}
                      disabled={!!opt.error}
                      onClick={() => {
                        if (opt.geometry_coordinates?.length) setGeometryCoords(opt.geometry_coordinates);
                        if (typeof opt.distance_nm === 'number') setServerDistanceNm(opt.distance_nm);
                        if (opt.depart_utc) setDepartureAt(opt.depart_utc.slice(0, 16));
                        setWeatherMeta({ tacks: opt.tacks, motor_hours: opt.motor_hours, comfort_avg: opt.comfort_avg });
                      }}
                      className="w-full flex items-center justify-between rounded border border-slate-800 bg-slate-950/70 px-2 py-1 text-[10px] hover:border-cyan-600 disabled:opacity-50"
                    >
                      <span className="font-semibold text-white">+{opt.offset_hours} h</span>
                      {opt.error ? (
                        <span className="text-red-300 truncate max-w-[200px]">{opt.error}</span>
                      ) : (
                        <>
                          <span className="text-cyan-300">{opt.duration_hours?.toFixed(1)} h · {opt.distance_nm?.toFixed(1)} NM</span>
                          <span className="text-slate-300">CI {opt.comfort_avg ?? '—'}%</span>
                          <span className="space-x-1">
                            {opt.is_fastest && <span className="rounded bg-blue-600 px-1 py-0.5 text-[9px] text-white">Nejrychlejší</span>}
                            {opt.is_most_comfortable && <span className="rounded bg-emerald-600 px-1 py-0.5 text-[9px] text-white">Pohoda</span>}
                          </span>
                        </>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Action Buttons */}
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={handleAutoroute}
              disabled={busy !== null || waypoints.length < 2}
              className="rounded-lg bg-cyan-600 px-3 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              {busy === 'autoroute' ? 'Počítám…' : '🧭 Spočítat mořskou trasu'}
            </button>
            <button
              onClick={handleSave}
              disabled={busy !== null || !selectedVesselId}
              className="rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
            >
              {busy === 'save' ? 'Ukládám…' : editingRouteId ? '💾 Aktualizovat' : '💾 Uložit trasu'}
            </button>
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={busy !== null}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              📥 Import GPX
            </button>
            <button
              onClick={handleExportGpx}
              disabled={busy !== null || !editingRouteId}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              📤 Export GPX
            </button>
            <button
              onClick={handleAnalyze}
              disabled={busy !== null || !editingRouteId}
              className="col-span-2 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {busy === 'analyze' ? 'Analyzuji počasí a AI…' : '✨ Vyhodnotit trasu s Njořðr AI (Open-Meteo Marine)'}
            </button>
          </div>
          <input ref={fileInputRef} type="file" accept=".gpx,application/gpx+xml,text/xml" className="hidden" onChange={handleImportGpx} />

          {/* Waypoints */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Waypointy ({waypoints.length})</h2>
              <div className="flex gap-2">
                <button onClick={reverseRoute} disabled={waypoints.length < 2} className="text-xs text-cyan-400 hover:underline disabled:opacity-40">
                  Otočit
                </button>
                <button
                  onClick={() => {
                    setWaypoints([]);
                    setGeometryCoords([]);
                    setServerLegs(null);
                    setServerDistanceNm(null);
                    setEditingRouteId(null);
                    setAnalysis(null);
                    setWarnings([]);
                  }}
                  className="text-xs text-red-400 hover:underline"
                >
                  Vyčistit
                </button>
              </div>
            </div>
            {waypoints.length === 0 ? (
              <p className="rounded-lg border border-dashed border-slate-700 p-3 text-xs text-slate-400">
                Klikněte na mapu pro přidání prvního bodu nebo nahrajte GPX soubor.
              </p>
            ) : (
              <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
                {waypoints.map((wp, idx) => (
                  <div key={`${idx}-${wp.latitude}-${wp.longitude}`} className="flex items-center gap-1.5 rounded border border-slate-800 bg-slate-950/70 px-2 py-1.5 text-xs">
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-800 font-bold text-cyan-300">
                      {idx + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <input
                        value={wp.name || ''}
                        onChange={(e) => setWaypoints((prev) => prev.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))}
                        className="w-full bg-transparent text-xs font-medium text-white focus:outline-none"
                      />
                      <div className="text-[10px] text-slate-500">{formatCoords(wp.latitude, wp.longitude, 4)}</div>
                    </div>
                    <button onClick={() => moveWp(idx, -1)} disabled={idx === 0} className="px-1 text-slate-400 hover:text-white disabled:opacity-30">↑</button>
                    <button onClick={() => moveWp(idx, 1)} disabled={idx === waypoints.length - 1} className="px-1 text-slate-400 hover:text-white disabled:opacity-30">↓</button>
                    <button
                      onClick={() => {
                        setWaypoints((prev) => prev.filter((_, i) => i !== idx));
                        setGeometryCoords([]);
                        setServerLegs(null);
                        setServerDistanceNm(null);
                      }}
                      className="px-1 text-red-400 hover:text-red-300"
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Legs Table */}
          {computedLegs.length > 0 && (
            <div className="space-y-1.5">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Úseky</h2>
              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-[11px]">
                  <thead className="bg-slate-950 text-slate-400">
                    <tr>
                      <th className="px-2 py-1 text-left">Úsek</th>
                      <th className="px-2 py-1 text-right">NM</th>
                      <th className="px-2 py-1 text-right">Kurz</th>
                      <th className="px-2 py-1 text-right">Čas</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/80">
                    {computedLegs.map((l) => (
                      <tr key={`${l.from_index}-${l.to_index}`}>
                        <td className="px-2 py-1 text-slate-200">{l.from_name} → {l.to_name}</td>
                        <td className="px-2 py-1 text-right text-cyan-300">{l.distance_nm.toFixed(1)}</td>
                        <td className="px-2 py-1 text-right text-slate-300">{l.bearing_deg.toFixed(0)}°</td>
                        <td className="px-2 py-1 text-right text-slate-300">{l.duration_hours.toFixed(1)} h</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* AI Analysis */}
          {analysis && (
            <div className="rounded-lg border border-indigo-700/50 bg-indigo-950/30 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold text-indigo-300">✨ Njořðr AI Rozbor trasy</h2>
                <span className="text-[10px] text-slate-400">{analysis.ai_powered ? 'AI aktivní' : 'Meteo souhrn'}</span>
              </div>
              <p className="text-xs leading-relaxed text-slate-200 whitespace-pre-wrap">{analysis.summary}</p>
              <div className="space-y-1">
                {analysis.checkpoints.map((cp, idx) => (
                  <div key={idx} className="flex flex-wrap justify-between gap-1 rounded bg-slate-950/60 px-2 py-1 text-[10px] text-slate-300">
                    <span className="font-semibold text-white">{cp.label}</span>
                    <span>{cp.wind_speed_kn ?? '—'} kn {cp.wind_direction || ''} · {cp.point_of_sail}</span>
                    <span>vlny {cp.wave_height_m ?? '—'} m · CI {cp.comfort_score ?? '—'}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Saved Routes */}
          <div className="space-y-2 border-t border-slate-800 pt-3">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Uložené trasy ({savedRoutes.length})</h2>
            {savedRoutes.length === 0 ? (
              <p className="text-xs text-slate-500">Pro tuto loď zatím nemáte žádné uložené trasy.</p>
            ) : (
              <div className="space-y-1.5">
                {savedRoutes.map((r) => (
                  <div key={r.id} className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs">
                    <button onClick={() => handleLoadRoute(r)} className="min-w-0 flex-1 text-left">
                      <div className="truncate font-semibold text-white hover:text-cyan-300">{r.name}</div>
                      <div className="text-[10px] text-slate-400">
                        {r.total_distance_nm.toFixed(1)} NM · {r.routing_engine} · {r.waypoints.length} bodů {r.is_public ? '· Veřejná' : ''}
                      </div>
                    </button>
                    <button onClick={() => handleDeleteRoute(r.id)} className="text-red-400 hover:text-red-300 px-1.5" title="Smazat">
                      🗑️
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
