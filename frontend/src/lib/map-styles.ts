/**
 * Shared MapLibre GL style definitions for Logbook maps.
 * Keeps nautical charts, bathymetry layers, satellite, and OSM consistent across pages.
 */

export type MapLayerId = 'openwaters' | 'seamap' | 'emodnet' | 'satellite' | 'osm';

export interface MapLayerOption {
  id: MapLayerId;
  label: string;
  shortLabel: string;
  description: string;
}

export const OPENWATERS_STYLE_URL = 'https://tiles.openwaters.io/seamap/style.json';

export const MAP_LAYERS: MapLayerOption[] = [
  {
    id: 'openwaters',
    label: 'Námořní (hloubky)',
    shortLabel: 'Námořní',
    description: 'OpenWaters Seamap — vektorová námořní mapa s hloubkami, vrstevnicemi a značkami.',
  },
  {
    id: 'emodnet',
    label: 'EMODnet hloubky',
    shortLabel: 'EMODnet',
    description: 'Evropský batymetrický model EMODnet + OpenSeaMap značky.',
  },
  {
    id: 'seamap',
    label: 'OpenSeaMap',
    shortLabel: 'SeaMap',
    description: 'OpenStreetMap + námořní vrstva OpenSeaMap (majáky, bóje, mariny).',
  },
  {
    id: 'satellite',
    label: 'Satelit',
    shortLabel: 'Satelit',
    description: 'Esri World Imagery — vhodné pro kontrolu zátok a kotvišť.',
  },
  {
    id: 'osm',
    label: 'OSM',
    shortLabel: 'OSM',
    description: 'Základní OpenStreetMap podklad.',
  },
];

export function getMapStyle(layerType: MapLayerId): any {
  if (layerType === 'openwaters') {
    return OPENWATERS_STYLE_URL;
  }

  if (layerType === 'satellite') {
    return {
      version: 8,
      sources: {
        satellite: {
          type: 'raster',
          tiles: [
            'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
          ],
          tileSize: 256,
          attribution: 'Tiles &copy; Esri &mdash; Source: Esri, USDA, USGS, and the GIS User Community',
        },
      },
      layers: [
        {
          id: 'satellite',
          type: 'raster',
          source: 'satellite',
          minzoom: 0,
          maxzoom: 19,
        },
      ],
    };
  }

  const style: any = {
    version: 8,
    sources: {
      osm: {
        type: 'raster',
        tiles: [
          'https://a.tile.openstreetmap.org/{z}/{x}/{y}.png',
          'https://b.tile.openstreetmap.org/{z}/{x}/{y}.png',
          'https://c.tile.openstreetmap.org/{z}/{x}/{y}.png',
        ],
        tileSize: 256,
        attribution: '&copy; OpenStreetMap contributors',
      },
    },
    layers: [
      {
        id: 'osm',
        type: 'raster',
        source: 'osm',
        minzoom: 0,
        maxzoom: 19,
      },
    ],
  };

  if (layerType === 'emodnet') {
    style.sources.emodnet = {
      type: 'raster',
      tiles: [
        'https://tiles.emodnet-bathymetry.eu/latest/mean_atlas_land/web_mercator/{z}/{x}/{y}.png',
      ],
      tileSize: 256,
      maxzoom: 14,
      attribution: '&copy; EMODnet Bathymetry',
    };
    style.layers.push({
      id: 'emodnet',
      type: 'raster',
      source: 'emodnet',
      minzoom: 0,
      maxzoom: 14,
      paint: { 'raster-opacity': 0.85 },
    });
  }

  if (layerType === 'seamap' || layerType === 'emodnet') {
    style.sources.openseamap = {
      type: 'raster',
      tiles: ['https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png'],
      tileSize: 256,
      attribution: '&copy; OpenSeaMap contributors',
    };
    style.layers.push({
      id: 'openseamap',
      type: 'raster',
      source: 'openseamap',
      minzoom: 0,
      maxzoom: 19,
    });
  }

  return style;
}

/**
 * Attach a one-shot fallback listener on a MapLibre map instance so that if the
 * OpenWaters vector chart style or its tiles fail to load (e.g. HTTP 403 from a
 * strict Referrer-Policy / privacy extension or upstream outage), the map cleanly
 * switches to the OpenStreetMap + OpenSeaMap raster style instead of staying blank.
 */
export function attachOpenWatersFallback(
  map: any,
  isOpenWatersActive: () => boolean,
  onFallbackToSeamap: () => void,
): () => void {
  let triggered = false;
  const handler = (ev: any) => {
    if (triggered || !isOpenWatersActive()) return;
    const status = ev?.error?.status ?? ev?.status;
    const url = String(ev?.error?.url || ev?.url || '').toLowerCase();
    const msg = String(ev?.error?.message || ev?.message || '').toLowerCase();
    const combined = `${url} ${msg}`;

    const isCriticalStatus =
      status === 401 || status === 403 || (typeof status === 'number' && status >= 500);
    const isCriticalAsset404 =
      status === 404 &&
      (combined.includes('style.json') ||
        combined.includes('tiles.json') ||
        combined.includes('raster.json') ||
        combined.includes('vector.json') ||
        combined.includes('sprite'));
    const isStyleOrNetworkFailure =
      combined.includes('style.json') ||
      combined.includes('tiles.json') ||
      combined.includes('raster.json') ||
      combined.includes('vector.json') ||
      combined.includes('failed to fetch') ||
      combined.includes('networkerror') ||
      combined.includes('cors') ||
      combined.includes('forbidden') ||
      combined.includes('403');

    if (isCriticalStatus || isCriticalAsset404 || isStyleOrNetworkFailure) {
      triggered = true;
      onFallbackToSeamap();
    }
  };
  map.on('error', handler);
  return () => {
    map.off('error', handler);
  };
}
