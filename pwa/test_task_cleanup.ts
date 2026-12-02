import "fake-indexeddb/auto";
import assert from "node:assert";
import { localDB } from "./src/lib/db";
import { db } from "./src/lib/offline/db";
import { netejarDadesRemanentsTascaConfirmada } from "./src/lib/task-cleanup";

async function runTests() {
  console.log("=== INICIANT TEST NETEJA POST-PUJADA DE TASQUES ===");

  const feinaId = "ot-cleanup-001";
  const altraFeinaId = "ot-other-002";

  // Preparar dades locals per a feinaId i una altra feina que NO s'ha de tocar
  await localDB.ordres.put({
    id: feinaId,
    empresa_id: "emp-1",
    codi: "OT-001",
    titol: "Tasca a netejar",
    client_nom: "Client A",
    estat_local: "EN_CURS",
    data_programada: new Date().toISOString(),
  } as any);
  await localDB.ordres.put({
    id: altraFeinaId,
    empresa_id: "emp-1",
    codi: "OT-002",
    titol: "Altra tasca activa",
    client_nom: "Client B",
    estat_local: "PENDENT",
    data_programada: new Date().toISOString(),
  } as any);

  await db.ordres.put({
    id: feinaId,
    ciphertext: "deadbeef",
    iv: "00112233",
  });

  await localDB.camera_captures.put({
    id: "cap-1",
    empresa_id: "emp-1",
    blob: new Blob(["foto-bytes"], { type: "image/webp" }),
    nom_fitxer: "cap1.webp",
    ordre_treball_id: feinaId,
    assignada: true,
    created_at: new Date().toISOString(),
  });

  await localDB.tiquets.put({
    id: "tiq-pending",
    empresa_id: "emp-1",
    categoria: "FERRETERIA",
    ordre_treball_id: feinaId,
    data_despesa: new Date().toISOString(),
    estat_sync: "PENDENT",
  });

  // 1. Hi ha un tiquet PENDENT vinculat -> NO pot esborrar res!
  const res1 = await netejarDadesRemanentsTascaConfirmada(feinaId);
  assert.strictEqual(res1.cleaned, false);
  assert.strictEqual(res1.reason, "pending_tickets");
  assert.ok(await localDB.ordres.get(feinaId), "L'ordre local no s'ha d'esborrar si hi ha tiquets pendents");
  assert.ok(await db.ordres.get(feinaId), "L'ordre xifrada no s'ha d'esborrar si hi ha tiquets pendents");
  assert.ok(await localDB.camera_captures.get("cap-1"), "Les fotos no s'han d'esborrar si hi ha pujades pendents");
  console.log("1. Protecció contra esborrat amb tiquet pendent: OK");

  // 2. Tiquet marcat com SINCRONITZAT, però encara hi ha una acció a db.sync_queue -> NO pot esborrar res!
  await localDB.tiquets.update("tiq-pending", { estat_sync: "SINCRONITZAT" });
  const queueId = await db.sync_queue.add({
    action: "TANCAR_ORDRE",
    payload: { ordre_id: feinaId },
    status: "pending",
    createdAt: Date.now(),
  });

  const res2 = await netejarDadesRemanentsTascaConfirmada(feinaId);
  assert.strictEqual(res2.cleaned, false);
  assert.strictEqual(res2.reason, "pending_sync_queue");
  assert.ok(await localDB.ordres.get(feinaId));
  console.log("2. Protecció contra esborrat amb sync_queue pendent: OK");

  // 3. Cua drenada i tot confirmat pujat al servidor -> ESBORRA remanents d'aquesta tasca i respecta l'altra!
  await db.sync_queue.delete(queueId);

  const res3 = await netejarDadesRemanentsTascaConfirmada(feinaId);
  assert.strictEqual(res3.cleaned, true);
  assert.strictEqual(res3.deletedCounts?.cameraCaptures, 1);
  assert.strictEqual(res3.deletedCounts?.localOrdres, 1);
  assert.strictEqual(res3.deletedCounts?.encryptedOrdres, 1);
  assert.strictEqual(res3.deletedCounts?.syncedTickets, 1);

  assert.strictEqual(await localDB.ordres.get(feinaId), undefined);
  assert.strictEqual(await db.ordres.get(feinaId), undefined);
  assert.strictEqual(await localDB.camera_captures.get("cap-1"), undefined);
  assert.strictEqual(await localDB.tiquets.get("tiq-pending"), undefined);
  assert.ok(await localDB.ordres.get(altraFeinaId), "L'altra tasca no s'ha de tocar mai!");
  console.log("3. Neteja completa un cop confirmat tot pujat al servidor: OK");

  console.log("\n✅ TOTS ELS TESTS DE NETEJA POST-PUJADA PASSATS AL 100%.");
  process.exit(0);
}

runTests().catch((err) => {
  console.error("❌ Error en el test de neteja post-pujada:", err);
  process.exit(1);
});
