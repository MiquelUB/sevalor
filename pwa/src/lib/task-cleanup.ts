/**
 * Neteja segura de dades remanents locals d'una ordre de treball (tasca)
 * un cop finalitzada i validada al servidor.
 *
 * Regla de seguretat inviolable:
 * NOMÉS esborra dades locals d'una tasca quan NO queda cap element pendent
 * de pujar al servidor a cap cua de sincronització (`db.sync_queue`,
 * `localDB.sync_queue`) ni cap tiquet o incidència sense sincronitzar
 * associats a aquesta tasca.
 */

import { localDB } from "@/lib/db";
import { db } from "@/lib/offline/db";
import { clearActiveOrdreId, OT_COMPLETED_EVENT } from "@/lib/active-ot";

export interface CleanupResult {
  cleaned: boolean;
  reason?:
    | "invalid_feina_id"
    | "pending_sync_queue"
    | "pending_local_sync_queue"
    | "pending_tickets"
    | "pending_incidencies";
  deletedCounts?: {
    cameraCaptures: number;
    localOrdres: number;
    encryptedOrdres: number;
    localPicking: number;
    syncedTickets: number;
    syncedIncidencies: number;
    storageKeys: number;
  };
}

function payloadReferencesFeina(payload: unknown, feinaId: string): boolean {
  if (!payload || typeof payload !== "object") return false;
  const p = payload as Record<string, unknown>;
  const candidates = [p.ordre_id, p.ordre_treball_id, p.feina_id, p.ot_id];
  return candidates.some((val) => val != null && String(val) === feinaId);
}

export async function netejarDadesRemanentsTascaConfirmada(
  feinaId: string
): Promise<CleanupResult> {
  const cleanId = (feinaId || "").trim();
  if (!cleanId) {
    return { cleaned: false, reason: "invalid_feina_id" };
  }

  // 1. Comprovar cua de sincronització principal (`SevalorLocalDB.sync_queue`)
  const offlineQueueItems = await db.sync_queue.toArray();
  const hasPendingOfflineQueue = offlineQueueItems.some((item) =>
    payloadReferencesFeina(item.payload, cleanId)
  );
  if (hasPendingOfflineQueue) {
    return { cleaned: false, reason: "pending_sync_queue" };
  }

  // 2. Comprovar cua de sincronització de camp (`SevalorFieldDB.sync_queue`)
  const fieldQueueItems = await localDB.sync_queue.toArray();
  const hasPendingFieldQueue = fieldQueueItems.some((item) =>
    payloadReferencesFeina(item.payload, cleanId)
  );
  if (hasPendingFieldQueue) {
    return { cleaned: false, reason: "pending_local_sync_queue" };
  }

  // 3. Comprovar tiquets vinculats a aquesta tasca pendents de pujar
  const linkedTickets = await localDB.tiquets
    .filter((t) => t.ordre_treball_id === cleanId)
    .toArray();
  if (linkedTickets.some((t) => t.estat_sync !== "SINCRONITZAT")) {
    return { cleaned: false, reason: "pending_tickets" };
  }

  // 4. Comprovar incidències vinculades a aquesta tasca pendents de pujar
  const linkedIncidencies = await localDB.incidencies
    .filter((inc) => inc.ordre_id === cleanId)
    .toArray();
  if (linkedIncidencies.some((inc) => inc.estat_sync !== "SINCRONITZAT")) {
    return { cleaned: false, reason: "pending_incidencies" };
  }

  // --- TOT CONFIRMAT PUJAT AL SERVIDOR: PROCEDIR A LA NETEJA SEGURA ---
  const capturesToDelete = await localDB.camera_captures
    .filter((c) => c.ordre_treball_id === cleanId)
    .toArray();
  if (capturesToDelete.length > 0) {
    await localDB.camera_captures.bulkDelete(capturesToDelete.map((c) => c.id));
  }

  const existedLocalOrdre = (await localDB.ordres.get(cleanId)) ? 1 : 0;
  if (existedLocalOrdre) {
    await localDB.ordres.delete(cleanId);
  }

  const existedEncryptedOrdre = (await db.ordres.get(cleanId)) ? 1 : 0;
  if (existedEncryptedOrdre) {
    await db.ordres.delete(cleanId);
  }

  // Esborrar línies locals de picking d'aquesta OT i netejar cache d'estoc de furgoneta
  const pickingToDelete = await localDB.picking
    .filter((p) => {
      const rec = p as unknown as Record<string, unknown>;
      return rec.ordre_treball_id === cleanId || p.picking_id === cleanId || !rec.ordre_treball_id;
    })
    .toArray();
  if (pickingToDelete.length > 0) {
    await localDB.picking.bulkDelete(pickingToDelete.map((p) => p.id));
  }
  await db.vehicle_stock.clear().catch(() => {});

  const syncedTicketIds = linkedTickets
    .filter((t) => t.estat_sync === "SINCRONITZAT")
    .map((t) => t.id);
  if (syncedTicketIds.length > 0) {
    await localDB.tiquets.bulkDelete(syncedTicketIds);
  }

  const syncedIncIds = linkedIncidencies
    .filter((inc) => inc.estat_sync === "SINCRONITZAT")
    .map((inc) => inc.id);
  if (syncedIncIds.length > 0) {
    await localDB.incidencies.bulkDelete(syncedIncIds);
  }

  // Netejar possibles esborranys en localStorage/sessionStorage associats a aquesta tasca
  let storageKeys = 0;
  const cleanupStorage = (storage: Storage | undefined) => {
    if (!storage) return;
    const keysToRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (
        key &&
        key.includes(cleanId) &&
        !key.startsWith("sevalor_auth") &&
        !key.startsWith("sevalor_user") &&
        !key.startsWith("sevalor_jornada")
      ) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      storage.removeItem(key);
      storageKeys += 1;
    }
  };

  if (typeof window !== "undefined") {
    cleanupStorage(window.localStorage);
    cleanupStorage(window.sessionStorage);
    clearActiveOrdreId(cleanId);
    window.dispatchEvent(new CustomEvent(OT_COMPLETED_EVENT, { detail: { feinaId: cleanId } }));
  }

  return {
    cleaned: true,
    deletedCounts: {
      cameraCaptures: capturesToDelete.length,
      localOrdres: existedLocalOrdre,
      encryptedOrdres: existedEncryptedOrdre,
      localPicking: pickingToDelete.length,
      syncedTickets: syncedTicketIds.length,
      syncedIncidencies: syncedIncIds.length,
      storageKeys,
    },
  };
}
