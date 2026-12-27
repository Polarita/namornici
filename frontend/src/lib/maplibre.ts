import * as maplibregl from 'maplibre-gl';
import { appPath } from '@/lib/paths';

let workerConfigured = false;

export function ensureMapLibreWorker(): void {
  if (workerConfigured || typeof window === 'undefined') return;
  const version =
    typeof maplibregl.getVersion === 'function' ? maplibregl.getVersion() : '6.4.1';
  const workerUrl = new URL(
    appPath(`/vendor/maplibre/${encodeURIComponent(version)}/maplibre-gl-worker.mjs`),
    window.location.origin,
  ).toString();
  maplibregl.setWorkerUrl(workerUrl);
  workerConfigured = true;
}

export function createMap(options: maplibregl.MapOptions): maplibregl.Map {
  ensureMapLibreWorker();
  return new maplibregl.Map(options);
}

export { maplibregl };
