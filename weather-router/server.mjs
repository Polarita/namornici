/**
 * Modular Sailing Weather Router HTTP microservice (Node.js 22, zero npm deps).
 * Wraps the MIT-licensed Tacktician routing core (7,381 ORC polars from jieter/orc-data,
 * EMODnet/OSM depth quadtree mesh, live Open-Meteo wind/waves/currents).
 *
 * Security:
 * - All endpoints except GET /health require X-Api-Key matching WEATHER_ROUTER_API_KEY_FILE.
 * - Request bodies capped at 64 KiB; concurrent route computations capped at MAX_CONCURRENT=2.
 * - Never logs API keys or full user routes.
 */
import crypto from 'node:crypto';
import { readFile } from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const PORT = Number(process.env.PORT || 3001);
const HOST = process.env.HOST || '0.0.0.0';
const TACK_SITE = process.env.TACKTICIAN_SITE_DIR || '/app/tacktician/site';
const API_KEY_FILE = process.env.WEATHER_ROUTER_API_KEY_FILE || '/run/secrets/weather_router_api_key';
const MAX_BODY_BYTES = 64 * 1024;
const MAX_CONCURRENT = 2;
const MARGINS = [0.5, 1.5];

// Install a file:// fetch shim before importing Tacktician modules so local mesh & polar
// assets load directly from the read-only mounted volume while Open-Meteo uses native fetch.
const nativeFetch = globalThis.fetch;
const MIME_BY_EXT = {
  '.json': 'application/json',
  '.bin': 'application/octet-stream',
  '.js': 'text/javascript',
};

globalThis.fetch = async (input, init) => {
  const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.href : input?.url || '';
  if (urlStr.startsWith('file://')) {
    try {
      const filePath = fileURLToPath(urlStr);
      const buf = await readFile(filePath);
      const ext = path.extname(filePath).toLowerCase();
      return new Response(buf, {
        status: 200,
        headers: { 'content-type': MIME_BY_EXT[ext] || 'application/octet-stream' },
      });
    } catch (err) {
      if (err?.code === 'ENOENT') {
        return new Response('Not found', { status: 404 });
      }
      throw err;
    }
  }
  const signal = init?.signal || AbortSignal.timeout(25000);
  return nativeFetch(input, { ...init, signal });
};

const apiKeyBuf = Buffer.from((await readFile(API_KEY_FILE, 'utf8')).trim(), 'utf8');
if (apiKeyBuf.length < 16) {
  throw new Error('WEATHER_ROUTER_API_KEY_FILE is missing or too short');
}

const loadMod = (name) => import(pathToFileURL(path.join(TACK_SITE, name)).href);
const [{ Boats }, { planFar }, { meshIndex, meshOver, mercator }, { fetchWind }, { join, region, NoRouteError, RouteError }, { comfort }] =
  await Promise.all([
    loadMod('polar.js'),
    loadMod('meshroute.js'),
    loadMod('mesh.js'),
    loadMod('wind.js'),
    loadMod('router.js'),
    loadMod('comfort.js'),
  ]);

const dataFolderUrl = pathToFileURL(path.join(TACK_SITE, 'data')).href + '/';
const boats = await Boats.load(dataFolderUrl);
const mIndex = await meshIndex();

const defaultBoatObj =
  boats.search('Bavaria 46', 1)[0] ||
  boats.search('Bavaria', 1)[0] ||
  (boats.suggested?.[0] != null ? boats.list[boats.suggested[0]] : null) ||
  boats.list[0];

// Concurrency semaphore
let activeJobs = 0;
const waiters = [];
async function withSlot(fn) {
  if (activeJobs >= MAX_CONCURRENT) {
    await new Promise((resolve) => waiters.push(resolve));
  }
  activeJobs += 1;
  try {
    return await fn();
  } finally {
    activeJobs -= 1;
    const next = waiters.shift();
    if (next) next();
  }
}

function authorized(req) {
  const provided = String(req.headers['x-api-key'] || '');
  const pBuf = Buffer.from(provided, 'utf8');
  if (pBuf.length !== apiKeyBuf.length) return false;
  return crypto.timingSafeEqual(pBuf, apiKeyBuf);
}

function sendJson(res, status, obj) {
  const body = Buffer.from(JSON.stringify(obj), 'utf8');
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': body.length,
    connection: 'close',
  });
  res.end(body);
}

async function readJsonBody(req) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > MAX_BODY_BYTES) {
      const e = new Error('Request body too large');
      e.statusCode = 413;
      throw e;
    }
    chunks.push(chunk);
  }
  if (total === 0) return {};
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    const e = new Error('Invalid JSON body');
    e.statusCode = 400;
    throw e;
  }
}

function boatSummary(b) {
  return {
    id: b.id,
    type: b.type,
    name: b.name || '',
    sailnumber: b.sailnumber || '',
    draft: Number(b.draft || 0),
    length: Number(b.length || 0),
  };
}

function resolveBoat(boatIdRaw) {
  if (boatIdRaw !== undefined && boatIdRaw !== null && boatIdRaw !== '') {
    const id = Number(boatIdRaw);
    if (Number.isInteger(id) && id >= 0 && id < boats.list.length) {
      return boats.list[id];
    }
  }
  return defaultBoatObj;
}

function normalizeWaypoints(raw) {
  if (!Array.isArray(raw) || raw.length < 2 || raw.length > 15) {
    const e = new Error('Zadejte 2 až 15 waypointů.');
    e.statusCode = 400;
    throw e;
  }
  return raw.map((wp, idx) => {
    const lat = Number(wp?.latitude);
    const lon = Number(wp?.longitude);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      const e = new Error(`Neplatné souřadnice u waypointu ${idx + 1}.`);
      e.statusCode = 400;
      throw e;
    }
    return { name: String(wp?.name || `WP ${idx + 1}`).slice(0, 120), latitude: lat, longitude: lon };
  });
}

function computeComfortStats(routeObj, boatLength) {
  const pts = routeObj.points;
  const scores = [];
  const step = Math.max(1, Math.floor(pts.lat.length / 40));
  for (let i = 0; i < pts.lat.length - 1; i += step) {
    const val = comfort(
      {
        tws: pts.tws[i] ?? 0,
        twa: Math.abs(pts.twa[i] ?? 90),
        speed: pts.speed[i] ?? 0,
        motoring: Boolean(pts.motoring[i]),
      },
      boatLength || 0,
    );
    if (Number.isFinite(val)) scores.push(val);
  }
  if (!scores.length) return { comfort_min: null, comfort_avg: null, comfort_max: null };
  const min = Math.round(Math.min(...scores));
  const max = Math.round(Math.max(...scores));
  const avg = Math.round(scores.reduce((a, b) => a + b, 0) / scores.length);
  return { comfort_min: min, comfort_avg: avg, comfort_max: max };
}

function bboxSlack([west, south, east, north]) {
  const span = Math.max(east - west, north - south, 0.2);
  const slack = 0.15 * span;
  return [west - slack, south - slack, east + slack, north + slack];
}

function ensureMeshCoverage(waypoints) {
  // Check against Tacktician's mesh coverage bounds from index.json
  const bounds = mIndex?.bounds;
  if (!Array.isArray(bounds) || bounds.length !== 4) return;
  const [minLon, minLat, maxLon, maxLat] = bounds;
  for (const wp of waypoints) {
    if (wp.longitude < minLon || wp.longitude > maxLon || wp.latitude < minLat || wp.latitude > maxLat) {
      const e = new Error(
        'Trasa leží mimo evropský hloubkový mesh (Středomoří/Evropa). Pro tuto oblast použijte globální motor Auto-sea-way.',
      );
      e.statusCode = 422;
      throw e;
    }
  }
}

async function fetchWeatherForBox(bbox) {
  const span = Math.max(bbox[2] - bbox[0], bbox[3] - bbox[1]);
  const perSide = span > 8 ? 9 : undefined;
  const box = bboxSlack(bbox);
  const [wind, current] = await Promise.all([
    fetchWind(box, perSide),
    fetchWind(box, perSide, 'current').catch(() => null),
  ]);
  return { wind, current };
}

async function planPassage(body, departOverrideMs = null, weatherCache = null) {
  const waypoints = normalizeWaypoints(body.waypoints);
  ensureMeshCoverage(waypoints);

  const boat = resolveBoat(body.boat_id);
  const pace = Math.max(0.5, Math.min(1.2, Number(body.pace ?? 1.0) || 1.0));
  const polar = boats.polar(boat.id).scaled(pace);
  const minDepth = Math.max(0, Math.min(30, Number(body.min_depth_m ?? Math.max(1.5, (boat.draft || 2.0) + 0.5))));
  const tackPenalty = Math.max(0, Math.min(600, Number(body.tack_penalty_sec ?? 60)));
  const motorSpeed = Math.max(0, Math.min(15, Number(body.motor_speed_kn ?? 5.5)));
  const motorWind = Math.max(0, Math.min(20, Number(body.motor_wind_kn ?? 4.0)));
  const maxWind = Math.max(10, Math.min(60, Number(body.max_wind_kn ?? 35)));
  const maxWaves = Math.max(0.5, Math.min(10, Number(body.max_waves_m ?? 3.5)));
  const avoid = Array.isArray(body.avoid) ? body.avoid.map(String) : [];

  const departBase = departOverrideMs ?? (body.depart_utc ? Date.parse(body.depart_utc) : Date.now());
  if (!Number.isFinite(departBase)) {
    const e = new Error('Neplatný formát depart_utc.');
    e.statusCode = 400;
    throw e;
  }

  // Whole-route bbox for shared forecast
  const lats = waypoints.map((w) => w.latitude);
  const lons = waypoints.map((w) => w.longitude);
  const wholeBbox = [
    Math.min(...lons) - 0.5,
    Math.min(...lats) - 0.5,
    Math.max(...lons) + 0.5,
    Math.max(...lats) + 0.5,
  ];
  const weather = weatherCache || (await fetchWeatherForBox(wholeBbox));

  const legs = [];
  let curDepart = departBase;
  let prevMotoring = false;
  const lastIdx = waypoints.length - 2;

  for (let k = 0; k <= lastIdx; k++) {
    const start = [waypoints[k].latitude, waypoints[k].longitude];
    const end = [waypoints[k + 1].latitude, waypoints[k + 1].longitude];
    let bestLeg = null;
    let lastErr = null;

    for (const margin of MARGINS) {
      const bbox = region(start, end, margin);
      try {
        const found = await planFar({
          start,
          end,
          depart: curDepart,
          bbox,
          wind: weather.wind,
          current: weather.current,
          polar,
          tackPenalty,
          motorSpeed,
          motorWind,
          minDepth,
          fromHarbour: k === 0,
          toHarbour: k === lastIdx,
          maxWind,
          maxWaves,
          avoid,
          late: k > 0,
          motoring: prevMotoring,
        });
        bestLeg = found.polish() ?? found;
        break;
      } catch (err) {
        lastErr = err;
        if (err instanceof NoRouteError || err instanceof RouteError) {
          continue;
        }
        throw err;
      }
    }

    if (!bestLeg) {
      const e = new Error(
        `Úsek ${k + 1} nelze naplánovat s hloubkou ${minDepth.toFixed(1)} m (${lastErr?.message || 'mimo hloubkový mesh nebo neprůjezdný úsek'}). Zkuste posunout bod do volnější vody nebo použít globální motor Auto-sea-way.`,
      );
      e.statusCode = 422;
      throw e;
    }

    legs.push(bestLeg);
    curDepart = bestLeg.summary.arrive;
    prevMotoring = Boolean(bestLeg.points.motoring.at(-1));
  }

  const combined = legs.length === 1 ? legs[0] : join(legs);
  const coords = combined.points.lat.map((lat, i) => [
    Number(combined.points.lon[i].toFixed(6)),
    Number(lat.toFixed(6)),
  ]);
  const cStats = computeComfortStats(combined, boat.length);
  const windArr = combined.summary.wind || [0, 0];

  return {
    engine: 'weather',
    geometry_coordinates: coords,
    total_distance_nm: Number((combined.summary.distance || 0).toFixed(2)),
    estimated_duration_hours: Number((combined.summary.hours || 0).toFixed(2)),
    leg_distances_nm: legs.map((l) => Number((l.summary.distance || 0).toFixed(2))),
    depart_utc: new Date(combined.summary.depart).toISOString(),
    arrival_utc: new Date(combined.summary.arrive).toISOString(),
    tacks: Number(combined.summary.tacks || 0),
    gybes: Number(combined.summary.gybes || 0),
    motor_hours: Number((combined.summary.motorHours || 0).toFixed(2)),
    wind_min_kn: Number.isFinite(windArr[0]) ? Number(windArr[0].toFixed(1)) : null,
    wind_max_kn: Number.isFinite(windArr[1]) ? Number(windArr[1].toFixed(1)) : null,
    ...cStats,
    boat: boatSummary(boat),
    min_depth_m: minDepth,
    pace,
    warnings: [
      'Výpočet z Open-Meteo předpovědi, ORC poláry a EMODnet/OSM hloubkového meshe (bez přílivu). Vždy ověřte proti oficiálním námořním mapám.',
    ],
    weather,
  };
}

async function classifyPoints(rawPoints) {
  if (!Array.isArray(rawPoints) || rawPoints.length < 1 || rawPoints.length > 200) {
    const e = new Error('Zadejte 1 až 200 bodů.');
    e.statusCode = 400;
    throw e;
  }
  const normalized = rawPoints.map((pt, idx) => {
    const lat = Number(pt?.latitude);
    const lon = Number(pt?.longitude);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      const e = new Error(`Neplatné souřadnice u bodu ${idx + 1}.`);
      e.statusCode = 400;
      throw e;
    }
    return { lat, lon };
  });

  const [w, s, e, n] = mIndex.region;
  const inRegionCoords = [];
  const inRegionIdx = [];
  const results = normalized.map(() => ({
    in_mesh: false,
    is_water: null,
    depth_m: null,
    areas: [],
  }));

  for (let i = 0; i < normalized.length; i++) {
    const { lat, lon } = normalized[i];
    if (lon >= w && lon <= e && lat >= s && lat <= n) {
      inRegionCoords.push([lat, lon]);
      inRegionIdx.push(i);
    }
  }

  if (inRegionCoords.length > 0) {
    const mesh = await meshOver(inRegionCoords);
    for (let k = 0; k < inRegionIdx.length; k++) {
      const i = inRegionIdx[k];
      const { lat, lon } = normalized[i];
      const px = (lon + 180) / 360;
      const py = mercator(lat);
      const cell = mesh.at(px, py);
      if (cell < 0) {
        results[i] = { in_mesh: true, is_water: false, depth_m: 0, areas: [] };
        continue;
      }
      const val = mesh.value[cell];
      if (val === mesh.land) {
        results[i] = { in_mesh: true, is_water: false, depth_m: 0, areas: [] };
        continue;
      }
      const areaBits = mesh.area[cell] || 0;
      const areas = [];
      for (let b = 1; b <= (mesh.areas?.length || 0); b++) {
        if (areaBits & (1 << b)) areas.push(mesh.areas[b - 1]);
      }
      if (val === mesh.unknown) {
        results[i] = { in_mesh: true, is_water: true, depth_m: null, areas };
        continue;
      }
      const depthIdx = val - 1;
      const depthM = depthIdx >= 0 && depthIdx < mesh.depths.length ? Number(mesh.depths[depthIdx]) : null;
      results[i] = { in_mesh: true, is_water: true, depth_m: depthM, areas };
    }
  }

  return results;
}

const server = http.createServer(async (req, res) => {
  const t0 = Date.now();
  const parsedUrl = new URL(req.url || '/', `http://127.0.0.1:${PORT}`);
  const pathname = parsedUrl.pathname;

  try {
    if (req.method === 'GET' && pathname === '/health') {
      sendJson(res, 200, {
        ok: true,
        engine: 'tacktician-mit',
        boats_count: boats.list.length,
        mesh_ready: Boolean(mIndex),
        default_boat: boatSummary(defaultBoatObj),
      });
      return;
    }

    if (!authorized(req)) {
      sendJson(res, 401, { error: 'Unauthorized' });
      return;
    }

    if (req.method === 'GET' && pathname === '/boats') {
      const q = (parsedUrl.searchParams.get('q') || '').trim();
      const limit = Math.max(1, Math.min(50, Number(parsedUrl.searchParams.get('limit') || 25) || 25));
      let list;
      if (!q) {
        const popular = [];
        for (const brand of ['Bavaria', 'Jeanneau', 'Beneteau', 'Dufour', 'Hanse', 'Lagoon']) {
          popular.push(...boats.search(brand, 4));
        }
        const seen = new Set();
        list = popular.filter((b) => (seen.has(b.id) ? false : seen.add(b.id))).slice(0, limit);
      } else {
        list = boats.search(q, limit);
      }
      sendJson(res, 200, { boats: list.map(boatSummary), total: boats.list.length });
      return;
    }

    if (req.method === 'POST' && pathname === '/classify-points') {
      const body = await readJsonBody(req);
      const points = await withSlot(() => classifyPoints(body.points));
      console.log(`POST /classify-points 200 count=${points.length} ms=${Date.now() - t0}`);
      sendJson(res, 200, { points });
      return;
    }

    if (req.method === 'POST' && pathname === '/route') {
      const body = await readJsonBody(req);
      const result = await withSlot(() => planPassage(body));
      const { weather: _w, ...publicResult } = result;
      console.log(`POST /route 200 dist=${publicResult.total_distance_nm}nm dur=${publicResult.estimated_duration_hours}h tacks=${publicResult.tacks} ms=${Date.now() - t0}`);
      sendJson(res, 200, publicResult);
      return;
    }

    if (req.method === 'POST' && pathname === '/best-departure') {
      const body = await readJsonBody(req);
      const waypoints = normalizeWaypoints(body.waypoints);
      ensureMeshCoverage(waypoints);
      const baseMs = body.depart_utc ? Date.parse(body.depart_utc) : Date.now();
      if (!Number.isFinite(baseMs)) {
        sendJson(res, 400, { error: 'Neplatný formát depart_utc.' });
        return;
      }
      const rawOffsets = Array.isArray(body.offsets_hours) && body.offsets_hours.length > 0
        ? body.offsets_hours
        : [0, 3, 6, 12, 24];
      const offsets = rawOffsets
        .map(Number)
        .filter((n) => Number.isFinite(n) && n >= -12 && n <= 120)
        .slice(0, 6);
      if (offsets.length === 0) {
        sendJson(res, 400, { error: 'Neplatná časová okna offsets_hours.' });
        return;
      }

      const lats = waypoints.map((w) => w.latitude);
      const lons = waypoints.map((w) => w.longitude);
      const wholeBbox = [
        Math.min(...lons) - 0.5,
        Math.min(...lats) - 0.5,
        Math.max(...lons) + 0.5,
        Math.max(...lats) + 0.5,
      ];

      const out = await withSlot(async () => {
        const weather = await fetchWeatherForBox(wholeBbox);
        const options = [];
        for (const off of offsets) {
          try {
            const r = await planPassage(body, baseMs + off * 3600 * 1000, weather);
            options.push({
              offset_hours: off,
              depart_utc: r.depart_utc,
              arrival_utc: r.arrival_utc,
              duration_hours: r.estimated_duration_hours,
              distance_nm: r.total_distance_nm,
              tacks: r.tacks,
              gybes: r.gybes,
              motor_hours: r.motor_hours,
              wind_min_kn: r.wind_min_kn,
              wind_max_kn: r.wind_max_kn,
              comfort_min: r.comfort_min,
              comfort_avg: r.comfort_avg,
              comfort_max: r.comfort_max,
              geometry_coordinates: r.geometry_coordinates,
              is_fastest: false,
              is_most_comfortable: false,
            });
          } catch (err) {
            options.push({ offset_hours: off, error: err?.message || 'failed' });
          }
        }
        const okOpts = options.filter((o) => !o.error && typeof o.duration_hours === 'number');
        if (okOpts.length > 0) {
          const fastest = okOpts.reduce((a, b) => (b.duration_hours < a.duration_hours ? b : a));
          fastest.is_fastest = true;
          const withComfort = okOpts.filter((o) => typeof o.comfort_avg === 'number');
          if (withComfort.length > 0) {
            const comf = withComfort.reduce((a, b) => (b.comfort_avg > a.comfort_avg ? b : a));
            comf.is_most_comfortable = true;
          }
        }
        return { boat: boatSummary(resolveBoat(body.boat_id)), options };
      });
      console.log(`POST /best-departure 200 windows=${out.options.length} ms=${Date.now() - t0}`);
      sendJson(res, 200, out);
      return;
    }

    sendJson(res, 404, { error: 'Not found' });
  } catch (err) {
    const status = err?.statusCode || 500;
    console.warn(`${req.method} ${pathname} ${status} err=${err?.message || err}`);
    sendJson(res, status, { error: status === 500 ? 'Weather router error' : String(err?.message || 'Error') });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`logbook-weather-router listening on ${HOST}:${PORT} (boats=${boats.list.length}, default=${defaultBoatObj.type})`);
});
