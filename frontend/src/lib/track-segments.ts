/**
 * Shared track segmentation, split sea/ashore statistics, and smooth 60fps replay engine.
 * Used identically by /map and /public/logbook/[id].
 */

export interface TrackPointLike {
  id?: number;
  latitude: number;
  longitude: number;
  speed?: number | null;
  course?: number | null;
  altitude?: number | null;
  timestamp: string;
  terrain?: string | null;
  activity_mode?: string | null;
  water_depth_m?: number | null;
}

export type TrackSegmentMode = 'sail' | 'motor' | 'stationary' | 'ashore';

export const SEGMENT_COLORS: Record<TrackSegmentMode, string> = {
  sail: '#10b981',       // emerald
  motor: '#3b82f6',      // blue
  stationary: '#f59e0b', // amber
  ashore: '#f97316',     // orange (dashed)
};

export const SEGMENT_LABELS_CS: Record<TrackSegmentMode, string> = {
  sail: 'Pod plachtami',
  motor: 'Na motor',
  stationary: 'V přístavu / na kotvě',
  ashore: 'Výlet na břehu',
};

export const SEGMENT_ICONS: Record<TrackSegmentMode, string> = {
  sail: '⛵',
  motor: '🚤',
  stationary: '⚓',
  ashore: '🥾',
};

export function parseTrackDateMs(dateStr: string | null | undefined): number {
  if (!dateStr) return 0;
  let formatted = dateStr.includes('T') ? dateStr : dateStr.replace(' ', 'T');
  if (!formatted.endsWith('Z') && !/[+-]\d{2}:\d{2}$/.test(formatted)) {
    formatted += 'Z';
  }
  const ms = Date.parse(formatted);
  return Number.isFinite(ms) ? ms : 0;
}

export function haversineMeters(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371000;
  const phi1 = (lat1 * Math.PI) / 180;
  const phi2 = (lat2 * Math.PI) / 180;
  const dPhi = ((lat2 - lat1) * Math.PI) / 180;
  const dLam = ((lon2 - lon1) * Math.PI) / 180;
  const a =
    Math.sin(dPhi / 2) * Math.sin(dPhi / 2) +
    Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLam / 2) * Math.sin(dLam / 2);
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

export function bearingDegrees(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const phi1 = (lat1 * Math.PI) / 180;
  const phi2 = (lat2 * Math.PI) / 180;
  const dLam = ((lon2 - lon1) * Math.PI) / 180;
  const y = Math.sin(dLam) * Math.cos(phi2);
  const x = Math.cos(phi1) * Math.sin(phi2) - Math.sin(phi1) * Math.cos(phi2) * Math.cos(dLam);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

export function classifyTrackPointMode(pt: TrackPointLike): TrackSegmentMode {
  const mode = (pt.activity_mode || '').toUpperCase();
  if (mode === 'ASHORE' || pt.terrain === 'land') return 'ashore';
  if (mode === 'UNDERWAY_SAIL') return 'sail';
  if (mode === 'MOORED' || mode === 'ANCHORED') return 'stationary';
  return 'motor';
}

export function buildSegmentedTrackGeoJson(
  points: TrackPointLike[],
  options: { showAshore?: boolean } = {},
) {
  const showAshore = options.showAshore !== false;
  const valid = points.filter(
    (p) => typeof p.latitude === 'number' && typeof p.longitude === 'number',
  );
  const features: any[] = [];

  let curMode: TrackSegmentMode | null = null;
  let curCoords: [number, number][] = [];

  const flush = () => {
    if (curMode && curCoords.length >= 2) {
      if (showAshore || curMode !== 'ashore') {
        features.push({
          type: 'Feature',
          geometry: { type: 'LineString', coordinates: curCoords },
          properties: { mode: curMode },
        });
      }
    }
    curCoords = [];
  };

  for (let i = 0; i < valid.length; i++) {
    const p = valid[i];
    const mode = classifyTrackPointMode(p);
    const coord: [number, number] = [p.longitude, p.latitude];
    if (curMode === null) {
      curMode = mode;
      curCoords = [coord];
    } else if (mode === curMode) {
      curCoords.push(coord);
    } else {
      curCoords.push(coord);
      flush();
      curMode = mode;
      curCoords = [coord];
    }
  }
  flush();

  for (let i = 0; i < valid.length; i++) {
    const p = valid[i];
    const mode = classifyTrackPointMode(p);
    if (!showAshore && mode === 'ashore') continue;
    features.push({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [p.longitude, p.latitude] },
      properties: {
        index: i + 1,
        mode,
        speed: p.speed ?? null,
        course: p.course ?? null,
        timestamp: p.timestamp,
      },
    });
  }

  return { type: 'FeatureCollection', features };
}

export interface SplitTrackStats {
  seaDistanceNm: number;
  ashoreDistanceKm: number;
  seaPointsCount: number;
  ashorePointsCount: number;
  avgSeaSpeedKn: number;
  maxSeaSpeedKn: number;
}

export function computeSplitTrackStats(points: TrackPointLike[]): SplitTrackStats {
  let seaMeters = 0;
  let ashoreMeters = 0;
  let seaPointsCount = 0;
  let ashorePointsCount = 0;
  const seaSpeeds: number[] = [];

  for (const p of points) {
    const mode = classifyTrackPointMode(p);
    if (mode === 'ashore') {
      ashorePointsCount += 1;
    } else {
      seaPointsCount += 1;
      if (typeof p.speed === 'number' && Number.isFinite(p.speed)) {
        seaSpeeds.push(p.speed);
      }
    }
  }

  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    const segM = haversineMeters(a.latitude, a.longitude, b.latitude, b.longitude);
    if (classifyTrackPointMode(a) === 'ashore' || classifyTrackPointMode(b) === 'ashore') {
      ashoreMeters += segM;
    } else {
      seaMeters += segM;
    }
  }

  return {
    seaDistanceNm: seaMeters / 1852,
    ashoreDistanceKm: ashoreMeters / 1000,
    seaPointsCount,
    ashorePointsCount,
    avgSeaSpeedKn: seaSpeeds.length > 0 ? seaSpeeds.reduce((s, v) => s + v, 0) / seaSpeeds.length : 0,
    maxSeaSpeedKn: seaSpeeds.length > 0 ? Math.max(...seaSpeeds) : 0,
  };
}

export interface InterpolatedReplayState {
  lngLat: [number, number];
  bearingDeg: number;
  mode: TrackSegmentMode;
  speedKn: number | null;
  depthM: number | null;
  timestampMs: number;
  trailCoordinates: [number, number][];
}

export function interpolateReplayAt(
  points: TrackPointLike[],
  progress: number,
): InterpolatedReplayState | null {
  if (points.length === 0) return null;
  const clamped = Math.max(0, Math.min(points.length - 1, progress));
  const i0 = Math.floor(clamped);
  const i1 = Math.min(points.length - 1, i0 + 1);
  const t = clamped - i0;
  const p0 = points[i0];
  const p1 = points[i1];

  const lat = p0.latitude + (p1.latitude - p0.latitude) * t;
  const lon = p0.longitude + (p1.longitude - p0.longitude) * t;
  const t0 = parseTrackDateMs(p0.timestamp);
  const t1 = parseTrackDateMs(p1.timestamp);
  const tsMs = t0 && t1 ? t0 + (t1 - t0) * t : t0 || t1;

  const speedKn =
    typeof p0.speed === 'number' && typeof p1.speed === 'number'
      ? p0.speed + (p1.speed - p0.speed) * t
      : (typeof p0.speed === 'number' ? p0.speed : (typeof p1.speed === 'number' ? p1.speed : null));

  const bearingDeg =
    i0 !== i1
      ? bearingDegrees(p0.latitude, p0.longitude, p1.latitude, p1.longitude)
      : (typeof p0.course === 'number' ? p0.course : 0);

  const trailCoordinates: [number, number][] = points
    .slice(0, i0 + 1)
    .map((p) => [p.longitude, p.latitude]);
  if (t > 0.001) {
    trailCoordinates.push([lon, lat]);
  }

  return {
    lngLat: [lon, lat],
    bearingDeg,
    mode: classifyTrackPointMode(p0),
    speedKn,
    depthM: typeof p0.water_depth_m === 'number' ? p0.water_depth_m : null,
    timestampMs: tsMs,
    trailCoordinates,
  };
}

export interface StoryEntryLike {
  id: string;
  timestamp: string;
  notes?: string | null;
  category?: string | null;
}

export interface StoryMediaLike {
  id: string;
  type?: string | null;
  url: string;
  thumbnail_url?: string | null;
  caption?: string | null;
  taken_at?: string | null;
  created_at?: string | null;
  duration_s?: number | null;
  ai_captioned?: boolean;
}

export type ActiveStoryItem =
  | { kind: 'media'; item: StoryMediaLike; diffMs: number }
  | { kind: 'entry'; item: StoryEntryLike; diffMs: number };

export function findActiveStoryItem(
  currentTsMs: number,
  entries: StoryEntryLike[],
  media: StoryMediaLike[],
  windowMs = 20 * 60 * 1000,
): ActiveStoryItem | null {
  if (!currentTsMs) return null;
  let bestMedia: { item: StoryMediaLike; diffMs: number } | null = null;
  for (const m of media) {
    const ms = parseTrackDateMs(m.taken_at || m.created_at);
    if (!ms) continue;
    const diff = Math.abs(ms - currentTsMs);
    if (diff <= windowMs && (!bestMedia || diff < bestMedia.diffMs)) {
      bestMedia = { item: m, diffMs: diff };
    }
  }
  if (bestMedia) {
    return { kind: 'media', item: bestMedia.item, diffMs: bestMedia.diffMs };
  }
  let bestEntry: { item: StoryEntryLike; diffMs: number } | null = null;
  for (const e of entries) {
    const ms = parseTrackDateMs(e.timestamp);
    if (!ms) continue;
    const diff = Math.abs(ms - currentTsMs);
    if (diff <= windowMs && (!bestEntry || diff < bestEntry.diffMs)) {
      bestEntry = { item: e, diffMs: diff };
    }
  }
  if (bestEntry) {
    return { kind: 'entry', item: bestEntry.item, diffMs: bestEntry.diffMs };
  }
  return null;
}

export function formatVideoDuration(sec?: number | null): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const total = Math.round(sec);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}
