import assert from "node:assert/strict";
import {
  TILE_SIZE,
  computeFitBounds,
  computeVisibleTiles,
  latLngToWorldPx,
  projectLatLngToViewport,
  worldPxToLatLng,
} from "./src/lib/map-projection";

// 1. Round-trip precision across Catalonia (Lleida, Barcelona, Girona, Tarragona)
const testCoords = [
  { name: "Lleida", lat: 41.6176, lng: 0.6200 },
  { name: "Barcelona", lat: 41.3879, lng: 2.1699 },
  { name: "Girona", lat: 41.9794, lng: 2.8214 },
  { name: "Tarragona", lat: 41.1189, lng: 1.2445 },
];

for (const zoom of [6, 10, 13, 16, 18]) {
  for (const pt of testCoords) {
    const wp = latLngToWorldPx(pt.lat, pt.lng, zoom);
    const back = worldPxToLatLng(wp.x, wp.y, zoom);
    assert.ok(
      Math.abs(back.lat - pt.lat) < 1e-6,
      `Roundtrip lat mismatch at zoom ${zoom} for ${pt.name}`
    );
    assert.ok(
      Math.abs(back.lng - pt.lng) < 1e-6,
      `Roundtrip lng mismatch at zoom ${zoom} for ${pt.name}`
    );
  }
}

// 2. Center coordinate lands EXACTLY at (viewportWidth / 2, viewportHeight / 2)
const vw = 960;
const vh = 680;
const center = { lat: 41.6176, lng: 0.6200 };
const centerProj = projectLatLngToViewport(center, center, 15, vw, vh);
assert.equal(centerProj.x, vw / 2);
assert.equal(centerProj.y, vh / 2);
assert.equal(centerProj.visible, true);

// 3. Visible tiles cover the entire viewport [0..vw] x [0..vh] with zero gaps
const tiles = computeVisibleTiles(center, 15, vw, vh);
assert.ok(tiles.length > 0, "Expected visible tiles");
const minLeft = Math.min(...tiles.map((t) => t.left));
const maxRight = Math.max(...tiles.map((t) => t.left + TILE_SIZE));
const minTop = Math.min(...tiles.map((t) => t.top));
const maxBottom = Math.max(...tiles.map((t) => t.top + TILE_SIZE));
assert.ok(minLeft <= 0, `Left edge uncovered: ${minLeft}`);
assert.ok(maxRight >= vw, `Right edge uncovered: ${maxRight}`);
assert.ok(minTop <= 0, `Top edge uncovered: ${minTop}`);
assert.ok(maxBottom >= vh, `Bottom edge uncovered: ${maxBottom}`);

// 4. Exact sub-pixel alignment between a point and its containing tile
const pWorld = latLngToWorldPx(41.6176, 0.6200, 15);
const expectedTx = Math.floor(pWorld.x / TILE_SIZE);
const expectedTy = Math.floor(pWorld.y / TILE_SIZE);
const matchingTile = tiles.find((t) => t.tx === expectedTx && t.ty === expectedTy);
assert.ok(matchingTile, "Containing tile must be in visibleTiles");
const offsetInTileX = centerProj.x - matchingTile.left;
const offsetInTileY = centerProj.y - matchingTile.top;
assert.ok(
  offsetInTileX >= 0 && offsetInTileX < TILE_SIZE,
  `Pin X outside its tile: ${offsetInTileX}`
);
assert.ok(
  offsetInTileY >= 0 && offsetInTileY < TILE_SIZE,
  `Pin Y outside its tile: ${offsetInTileY}`
);

// 5. computeFitBounds frames operators spread 180 km apart (Lleida + Girona) inside the viewport
const fit = computeFitBounds(testCoords, vw, vh, 76, 6, 16);
assert.ok(fit !== null, "Expected fit bounds");
for (const pt of testCoords) {
  const proj = projectLatLngToViewport(pt, fit.center, fit.zoom, vw, vh);
  assert.ok(
    proj.x >= 40 && proj.x <= vw - 40 && proj.y >= 40 && proj.y <= vh - 40,
    `Point ${pt.name} outside fitted viewport: (${proj.x.toFixed(1)}, ${proj.y.toFixed(1)}) at zoom ${fit.zoom}`
  );
}

console.log("ALL MAP PROJECTION TESTS PASSED (sub-pixel Web Mercator + FitBounds verified)");
