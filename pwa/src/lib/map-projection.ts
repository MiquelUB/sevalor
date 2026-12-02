/**
 * Motor matemàtic de projecció Web Mercator (EPSG:3857) amb precisió sub-píxel
 * per al visor cartogràfic GIS de Sevalor Suite.
 *
 * Garanteix alineació exacta entre rajoles ESRI/OpenStreetMap i coordenades GPS WGS84 reals.
 */

const MAX_LAT = 85.05112878;
export const TILE_SIZE = 256;

export interface LatLng {
  lat: number;
  lng: number;
}

export interface WorldPoint {
  x: number;
  y: number;
}

export interface ScreenPoint {
  x: number;
  y: number;
  visible: boolean;
}

export interface VisibleTile {
  key: string;
  tx: number;
  ty: number;
  wrappedTx: number;
  left: number;
  top: number;
}

export function clampLat(lat: number): number {
  return Math.max(-MAX_LAT, Math.min(MAX_LAT, lat));
}

export function latLngToWorldPx(lat: number, lng: number, zoom: number): WorldPoint {
  const worldSize = TILE_SIZE * Math.pow(2, zoom);
  const x = ((lng + 180) / 360) * worldSize;
  const sinLat = Math.sin((clampLat(lat) * Math.PI) / 180);
  const y = (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * worldSize;
  return { x, y };
}

export function worldPxToLatLng(x: number, y: number, zoom: number): LatLng {
  const worldSize = TILE_SIZE * Math.pow(2, zoom);
  const lng = (x / worldSize) * 360 - 180;
  const n = Math.PI - (2 * Math.PI * y) / worldSize;
  const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  return {
    lat: clampLat(lat),
    lng: ((lng + 540) % 360) - 180,
  };
}

export function projectLatLngToViewport(
  point: LatLng,
  center: LatLng,
  zoom: number,
  viewportWidth: number,
  viewportHeight: number
): ScreenPoint {
  const cWorld = latLngToWorldPx(center.lat, center.lng, zoom);
  const pWorld = latLngToWorldPx(point.lat, point.lng, zoom);
  const x = viewportWidth / 2 + (pWorld.x - cWorld.x);
  const y = viewportHeight / 2 + (pWorld.y - cWorld.y);
  const margin = 80;
  const visible =
    x >= -margin &&
    x <= viewportWidth + margin &&
    y >= -margin &&
    y <= viewportHeight + margin;
  return { x, y, visible };
}

export function computeVisibleTiles(
  center: LatLng,
  zoom: number,
  viewportWidth: number,
  viewportHeight: number
): VisibleTile[] {
  const n = Math.pow(2, zoom);
  const cWorld = latLngToWorldPx(center.lat, center.lng, zoom);
  const originX = cWorld.x - viewportWidth / 2;
  const originY = cWorld.y - viewportHeight / 2;

  const minTx = Math.floor(originX / TILE_SIZE) - 1;
  const maxTx = Math.floor((originX + viewportWidth) / TILE_SIZE) + 1;
  const minTy = Math.max(0, Math.floor(originY / TILE_SIZE) - 1);
  const maxTy = Math.min(n - 1, Math.floor((originY + viewportHeight) / TILE_SIZE) + 1);

  const tiles: VisibleTile[] = [];
  for (let ty = minTy; ty <= maxTy; ty++) {
    for (let tx = minTx; tx <= maxTx; tx++) {
      const wrappedTx = ((tx % n) + n) % n;
      tiles.push({
        key: `${zoom}-${tx}-${ty}`,
        tx,
        ty,
        wrappedTx,
        left: tx * TILE_SIZE - originX,
        top: ty * TILE_SIZE - originY,
      });
    }
  }
  return tiles;
}

export function computeFitBounds(
  points: LatLng[],
  viewportWidth: number,
  viewportHeight: number,
  padding = 76,
  minZoom = 6,
  maxZoom = 16
): { center: LatLng; zoom: number } | null {
  if (points.length === 0) return null;
  if (points.length === 1) {
    return { center: points[0], zoom: Math.min(15, maxZoom) };
  }

  const availW = Math.max(120, viewportWidth - padding * 2);
  const availH = Math.max(120, viewportHeight - padding * 2);

  let bestZoom = minZoom;
  for (let z = maxZoom; z >= minZoom; z--) {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const p of points) {
      const wp = latLngToWorldPx(p.lat, p.lng, z);
      if (wp.x < minX) minX = wp.x;
      if (wp.x > maxX) maxX = wp.x;
      if (wp.y < minY) minY = wp.y;
      if (wp.y > maxY) maxY = wp.y;
    }
    if (maxX - minX <= availW && maxY - minY <= availH) {
      bestZoom = z;
      break;
    }
  }

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of points) {
    const wp = latLngToWorldPx(p.lat, p.lng, bestZoom);
    if (wp.x < minX) minX = wp.x;
    if (wp.x > maxX) maxX = wp.x;
    if (wp.y < minY) minY = wp.y;
    if (wp.y > maxY) maxY = wp.y;
  }

  const center = worldPxToLatLng((minX + maxX) / 2, (minY + maxY) / 2, bestZoom);
  return { center, zoom: bestZoom };
}
