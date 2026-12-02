/**
 * Servei de Tracking GPS real per a la PWA d'Operaris (Zero Mock Data).
 *
 * - Captura resilient: alta precisió (GPS natiu) amb fallback automàtic a xarxa/Wi-Fi si fa timeout.
 * - Mai inventa coordenades: rebutja (0,0) o valors fora de WGS84.
 * - Buffer offline a localStorage per drenar l'última ubicació vàlida en recuperar cobertura.
 */

import { apiFetch } from "@/lib/api";

export interface PosicioGPSCapturada {
  latitud: number;
  longitud: number;
  precisio_m?: number;
  timestamp: number;
}

export type EstatTrackingGPS =
  | "CERCAR"
  | "ACTIU"
  | "OFFLINE_DESAT"
  | "DENEGAT"
  | "SENSE_SENYAL"
  | "NO_SUPORTAT";

const PENDING_GPS_KEY = "sevalor_pending_gps";

export function esCoordenadaGPSValida(lat?: number | null, lng?: number | null): boolean {
  if (lat === null || lat === undefined || lng === null || lng === undefined) return false;
  const latN = Number(lat);
  const lngN = Number(lng);
  if (!Number.isFinite(latN) || !Number.isFinite(lngN)) return false;
  if (latN < -90 || latN > 90 || lngN < -180 || lngN > 180) return false;
  if (Math.abs(latN) < 1e-6 && Math.abs(lngN) < 1e-6) return false;
  return true;
}

export function obtenirPosicioGPSResilient(opts?: {
  highAccuracyTimeoutMs?: number;
  fallbackTimeoutMs?: number;
  maximumAgeMs?: number;
}): Promise<PosicioGPSCapturada> {
  const highTimeout = opts?.highAccuracyTimeoutMs ?? 8000;
  const lowTimeout = opts?.fallbackTimeoutMs ?? 8000;
  const maxAge = opts?.maximumAgeMs ?? 15000;

  return new Promise((resolve, reject) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      reject(new Error("El dispositiu no suporta geolocalització GPS."));
      return;
    }

    const extract = (pos: GeolocationPosition): PosicioGPSCapturada | null => {
      const lat = pos.coords.latitude;
      const lng = pos.coords.longitude;
      if (!esCoordenadaGPSValida(lat, lng)) return null;
      const acc =
        typeof pos.coords.accuracy === "number" && Number.isFinite(pos.coords.accuracy)
          ? Math.round(pos.coords.accuracy * 100) / 100
          : undefined;
      return {
        latitud: Math.round(lat * 1e6) / 1e6,
        longitud: Math.round(lng * 1e6) / 1e6,
        precisio_m: acc,
        timestamp: pos.timestamp || Date.now(),
      };
    };

    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const parsed = extract(pos);
        if (parsed) {
          resolve(parsed);
        } else {
          reject(new Error("Coordenades GPS no vàlides rebudes del dispositiu."));
        }
      },
      (err) => {
        // Si el permís ha estat denegat expressament (code === 1), no fem fallback inútil
        if (err.code === 1) {
          reject(new Error("Permís GPS denegat al navegador. Activa la ubicació per continuar."));
          return;
        }
        // Fallback a posicionament estàndard (xarxa/Wi-Fi/cel·les)
        navigator.geolocation.getCurrentPosition(
          (posLow) => {
            const parsedLow = extract(posLow);
            if (parsedLow) {
              resolve(parsedLow);
            } else {
              reject(new Error("Senyal GPS insuficient o coordenades nul·les."));
            }
          },
          (errLow) => {
            if (errLow.code === 1) {
              reject(new Error("Permís GPS denegat al navegador."));
            } else {
              reject(new Error("Senyal GPS no disponible en aquest moment."));
            }
          },
          { enableHighAccuracy: false, timeout: lowTimeout, maximumAge: Math.max(maxAge, 60000) }
        );
      },
      { enableHighAccuracy: true, timeout: highTimeout, maximumAge: maxAge }
    );
  });
}

export function desarPosicioPendentOffline(pos: PosicioGPSCapturada): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(PENDING_GPS_KEY, JSON.stringify(pos));
  } catch {
    // Ignorar quota localStorage
  }
}

export function llegirPosicioPendentOffline(): PosicioGPSCapturada | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(PENDING_GPS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PosicioGPSCapturada;
    if (esCoordenadaGPSValida(parsed?.latitud, parsed?.longitud)) {
      return parsed;
    }
  } catch {
    // Ignorar
  }
  return null;
}

export function netejarPosicioPendentOffline(): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.removeItem(PENDING_GPS_KEY);
  } catch {
    // Ignorar
  }
}

export async function enviarPosicioGpsAlServidor(pos: PosicioGPSCapturada): Promise<boolean> {
  if (!esCoordenadaGPSValida(pos.latitud, pos.longitud)) return false;

  if (typeof navigator !== "undefined" && !navigator.onLine) {
    desarPosicioPendentOffline(pos);
    return false;
  }

  try {
    await apiFetch("/operari/posicio", {
      method: "POST",
      body: JSON.stringify({
        latitud: pos.latitud,
        longitud: pos.longitud,
        precisio_m: pos.precisio_m,
      }),
    });
    netejarPosicioPendentOffline();
    return true;
  } catch {
    desarPosicioPendentOffline(pos);
    return false;
  }
}

export async function drenarPosicioPendentOffline(): Promise<boolean> {
  const pending = llegirPosicioPendentOffline();
  if (!pending) return false;
  return enviarPosicioGpsAlServidor(pending);
}
