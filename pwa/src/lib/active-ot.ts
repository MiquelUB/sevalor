/**
 * Gestió centralitzada de l'Ordre de Treball (OT) activa a la PWA `/operari`.
 *
 * Garanteix que tots els mòduls (Feines, Picking/Material, Vehicles, Plànols,
 * Tiquets, Incidències) mostrin exclusivament dades de l'OT activa i que en
 * canviar o tancar una OT tota la informació s'actualitzi o s'esborri netament.
 */

export const ACTIVE_OT_STORAGE_KEY = "sevalor_active_ordre_id";
export const ACTIVE_OT_EVENT = "sevalor-active-ot-changed";
export const OT_COMPLETED_EVENT = "sevalor-ot-completed";

export const ACTIVE_OT_ESTATS_SET = new Set<string>([
  "PENDENT",
  "ASSIGNADA",
  "PROGRAMADA",
  "EN_CURS",
  "EN_RUTA",
  "EN_OBRA",
  "EN_TRANSIT",
  "PAUSADA",
]);

export function isOrdreActivaEstat(estat?: string | null): boolean {
  if (!estat) return true;
  return ACTIVE_OT_ESTATS_SET.has(estat.trim().toUpperCase());
}

export function getActiveOrdreId(): string {
  if (typeof window === "undefined") return "";
  try {
    return (
      sessionStorage.getItem(ACTIVE_OT_STORAGE_KEY) ||
      localStorage.getItem(ACTIVE_OT_STORAGE_KEY) ||
      ""
    ).trim();
  } catch {
    return "";
  }
}

export function setActiveOrdreId(ordreId: string): void {
  if (typeof window === "undefined") return;
  const clean = (ordreId || "").trim();
  try {
    if (clean) {
      sessionStorage.setItem(ACTIVE_OT_STORAGE_KEY, clean);
      localStorage.setItem(ACTIVE_OT_STORAGE_KEY, clean);
    } else {
      sessionStorage.removeItem(ACTIVE_OT_STORAGE_KEY);
      localStorage.removeItem(ACTIVE_OT_STORAGE_KEY);
    }
    window.dispatchEvent(new CustomEvent(ACTIVE_OT_EVENT, { detail: { ordreId: clean } }));
  } catch {
    // Ignorar errors de quota d'emmagatzematge
  }
}

export function clearActiveOrdreId(onlyIfMatchesId?: string): void {
  if (typeof window === "undefined") return;
  try {
    const current = getActiveOrdreId();
    if (onlyIfMatchesId && current && current !== onlyIfMatchesId.trim()) {
      return;
    }
    sessionStorage.removeItem(ACTIVE_OT_STORAGE_KEY);
    localStorage.removeItem(ACTIVE_OT_STORAGE_KEY);
    window.dispatchEvent(new CustomEvent(ACTIVE_OT_EVENT, { detail: { ordreId: "" } }));
  } catch {
    // Ignorar
  }
}
