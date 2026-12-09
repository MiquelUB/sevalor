"use client";

import React, { useEffect, useState, useCallback } from "react";
import { Play, Square, MapPin, Clock, Truck, AlertCircle, ChevronDown, ChevronUp } from "lucide-react";
import { localDB } from "@/lib/db";
import { apiFetch } from "@/lib/api";
import MorningBriefing from "./MorningBriefing";
import EveningCheckoutModal from "./EveningCheckoutModal";

export interface JornadaActivaState {
  id: string;
  usuari_id?: string | null;
  data_inici: string;
  lat_inici: number;
  lon_inici: number;
  vehicle_id?: string | null;
  km_inicials?: number | null;
}

const STORAGE_KEY = "sevalor_jornada_activa";

function getCurrentUserIdLocal(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem("sevalor_user");
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed?.id ? String(parsed.id) : null;
  } catch {
    return null;
  }
}

function formatElapsedFromIso(dataInici?: string | null): string {
  if (!dataInici) return "00:00:00";
  const startMs = new Date(dataInici).getTime();
  if (!Number.isFinite(startMs)) return "00:00:00";
  const diffSec = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
  const hrs = String(Math.floor(diffSec / 3600)).padStart(2, "0");
  const mins = String(Math.floor((diffSec % 3600) / 60)).padStart(2, "0");
  const secs = String(diffSec % 60).padStart(2, "0");
  return `${hrs}:${mins}:${secs}`;
}

interface ControlHorariBarProps {
  fitxatgeOnly?: boolean;
}

export default function ControlHorariBar({ fitxatgeOnly = false }: ControlHorariBarProps) {
  const [jornada, setJornada] = useState<JornadaActivaState | null>(null);
  const [elapsed, setElapsed] = useState<string>("00:00:00");
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isCollapsed, setIsCollapsed] = useState<boolean>(!fitxatgeOnly);

  // Modals de Torn
  const [isMorningOpen, setIsMorningOpen] = useState(false);
  const [isEveningOpen, setIsEveningOpen] = useState(false);

  useEffect(() => {
    if (fitxatgeOnly) {
      setIsCollapsed(false);
    }
  }, [fitxatgeOnly]);

  const parseServerJornada = useCallback((act: any): JornadaActivaState | null => {
    if (!act?.id || act.estat !== "EN_CURS") return null;
    let lat = 0.0;
    let lon = 0.0;
    if (typeof act.geolocalitzacio_inici === "string" && act.geolocalitzacio_inici.includes(",")) {
      const parts = act.geolocalitzacio_inici.split(",");
      lat = parseFloat(parts[0]) || 0.0;
      lon = parseFloat(parts[1]) || 0.0;
    }
    return {
      id: String(act.id),
      usuari_id: getCurrentUserIdLocal(),
      data_inici: act.hora_inici || new Date().toISOString(),
      lat_inici: lat,
      lon_inici: lon,
      vehicle_id: act.vehicle_id || null,
    };
  }, []);

  const loadJornadaState = useCallback(async () => {
    const currentUserId = getCurrentUserIdLocal();
    let localState: JornadaActivaState | null = null;
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as JornadaActivaState;
        if (parsed?.id && parsed?.data_inici) {
          if (!parsed.usuari_id || !currentUserId || parsed.usuari_id === currentUserId) {
            localState = parsed;
            setJornada(parsed);
            setElapsed(formatElapsedFromIso(parsed.data_inici));
          } else {
            localStorage.removeItem(STORAGE_KEY);
          }
        }
      }
    } catch {
      localStorage.removeItem(STORAGE_KEY);
    }

    // Sempre reconciliar amb el servidor quan estem online perquè el rellotge mai quedi obsolet
    if (typeof navigator !== "undefined" && navigator.onLine) {
      try {
        const act = await apiFetch<any>("/operari/jornada/activa");
        const serverState = parseServerJornada(act);
        if (serverState) {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(serverState));
          setJornada(serverState);
          setElapsed(formatElapsedFromIso(serverState.data_inici));
          setErrorMsg(null);
          return;
        }
      } catch (err: unknown) {
        const status = (err as { status?: number })?.status;
        const msg = err instanceof Error ? err.message.toLowerCase() : "";
        const noActiveOnServer =
          status === 404 || msg.includes("404") || msg.includes("no hi ha jornada activa");
        if (noActiveOnServer) {
          const pendingOfflineStart = await localDB.sync_queue
            .filter((q) => q.acció === "FITXAR_JORNADA" && q.payload?.tipus === "INICI")
            .count()
            .catch(() => 0);
          if (pendingOfflineStart === 0) {
            localStorage.removeItem(STORAGE_KEY);
            setJornada(null);
            setElapsed("00:00:00");
            return;
          }
        }
      }
    }

    if (!localState) {
      setJornada(null);
      setElapsed("00:00:00");
    }
  }, [parseServerJornada]);

  useEffect(() => {
    void loadJornadaState();
    const handleRefresh = () => {
      void loadJornadaState();
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void loadJornadaState();
      }
    };
    window.addEventListener("sevalor-jornada-updated", handleRefresh);
    window.addEventListener("online", handleRefresh);
    window.addEventListener("focus", handleRefresh);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.removeEventListener("sevalor-jornada-updated", handleRefresh);
      window.removeEventListener("online", handleRefresh);
      window.removeEventListener("focus", handleRefresh);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [loadJornadaState]);

  // Cronòmetre en viu
  useEffect(() => {
    if (!jornada?.data_inici) {
      setElapsed("00:00:00");
      return;
    }
    const updateTimer = () => {
      setElapsed(formatElapsedFromIso(jornada.data_inici));
    };
    updateTimer();
    const interval = window.setInterval(updateTimer, 1000);
    return () => window.clearInterval(interval);
  }, [jornada?.id, jornada?.data_inici]);

  const obtenirPosicioGPS = (): Promise<{ latitud: number; longitud: number }> => {
    return new Promise((resolve, reject) => {
      if (typeof navigator === "undefined" || !navigator.geolocation) {
        reject(new Error("El dispositiu no suporta geolocalització GPS."));
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => resolve({ latitud: pos.coords.latitude, longitud: pos.coords.longitude }),
        () => reject(new Error("Permís GPS denegat o senyal insuficient.")),
        { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
      );
    });
  };

  const handleIniciarJornada = async () => {
    if (!fitxatgeOnly) {
      setIsMorningOpen(true);
      return;
    }
    // Mode només fitxatge (operari sota Cap de Colla): inici directe amb GPS silenciós
    setLoading(true);
    setErrorMsg(null);
    try {
      let lat = 0.0;
      let lon = 0.0;
      try {
        const coords = await obtenirPosicioGPS();
        lat = coords.latitud;
        lon = coords.longitud;
      } catch {
        // GPS silenciós: no bloquegem ni disparem alarma a /operari
      }
      const nowIso = new Date().toISOString();
      let novaId = crypto.randomUUID();
      let horaIniciEf = nowIso;
      if (navigator.onLine) {
        try {
          const res = await apiFetch<{ id: string; hora_inici?: string }>("/operari/jornada/inici", {
            method: "POST",
            body: JSON.stringify({ latitud: lat, longitud: lon, lat, lon }),
          });
          novaId = res.id;
          horaIniciEf = res.hora_inici || nowIso;
        } catch (startErr: unknown) {
          const msg = startErr instanceof Error ? startErr.message.toLowerCase() : "";
          if (msg.includes("ja hi ha una jornada") || msg.includes("en curs")) {
            const act = await apiFetch<any>("/operari/jornada/activa");
            const synced = parseServerJornada(act);
            if (synced) {
              localStorage.setItem(STORAGE_KEY, JSON.stringify(synced));
              setJornada(synced);
              setElapsed(formatElapsedFromIso(synced.data_inici));
              window.dispatchEvent(new Event("sevalor-jornada-updated"));
              return;
            }
          }
          throw startErr;
        }
      } else {
        await localDB.sync_queue.add({
          id: crypto.randomUUID(),
          bloc_uuid: crypto.randomUUID(),
          acció: "FITXAR_JORNADA",
          payload: { tipus: "INICI", latitud: lat, longitud: lon, timestamp: nowIso },
          timestamp: Date.now(),
          intents: 0,
        });
      }
      const jState: JornadaActivaState = {
        id: novaId,
        usuari_id: getCurrentUserIdLocal(),
        data_inici: horaIniciEf,
        lat_inici: lat,
        lon_inici: lon,
      };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(jState));
      setJornada(jState);
      setElapsed(formatElapsedFromIso(jState.data_inici));
      window.dispatchEvent(new Event("sevalor-jornada-updated"));
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "No s'ha pogut iniciar la jornada.");
    } finally {
      setLoading(false);
    }
  };

  const handleFinalitzarJornada = async () => {
    if (!fitxatgeOnly) {
      setIsEveningOpen(true);
      return;
    }
    if (!jornada?.id) return;
    // Mode només fitxatge (operari sota Cap de Colla / sense OT directa): tancament directe amb GPS silenciós
    setLoading(true);
    setErrorMsg(null);
    try {
      let lat = 0.0;
      let lon = 0.0;
      try {
        const coords = await obtenirPosicioGPS();
        lat = coords.latitud;
        lon = coords.longitud;
      } catch {
        // GPS silenciós
      }
      const nowIso = new Date().toISOString();
      if (navigator.onLine) {
        try {
          await apiFetch(`/operari/jornada/${jornada.id}/fi`, {
            method: "POST",
            body: JSON.stringify({ latitud: lat, longitud: lon, lat, lon }),
          });
        } catch (stopErr: unknown) {
          const status = (stopErr as { status?: number })?.status;
          const msg = stopErr instanceof Error ? stopErr.message.toLowerCase() : "";
          const alreadyClosed =
            status === 404 ||
            msg.includes("ja està tancada") ||
            msg.includes("no trobada");
          if (!alreadyClosed) {
            throw stopErr;
          }
        }
      } else {
        await localDB.sync_queue.add({
          id: crypto.randomUUID(),
          bloc_uuid: crypto.randomUUID(),
          acció: "FITXAR_JORNADA",
          payload: { tipus: "FI", jornada_id: jornada.id, latitud: lat, longitud: lon, timestamp: nowIso },
          timestamp: Date.now(),
          intents: 0,
        });
      }
      localStorage.removeItem(STORAGE_KEY);
      setJornada(null);
      setElapsed("00:00:00");
      window.dispatchEvent(new Event("sevalor-jornada-updated"));
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "No s'ha pogut finalitzar la jornada.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <div className={`bg-surface-container-low dark:bg-slate-900 border-b border-outline-variant/25 dark:border-slate-800 px-3 sm:px-4 ${jornada && isCollapsed ? "py-1.5" : "py-2.5"} text-on-surface dark:text-slate-100 transition-all duration-200 w-full`}>
        <div className="flex items-center justify-between gap-2 max-w-md mx-auto min-w-0">
          {jornada ? (
            isCollapsed ? (
              <div className="flex items-center justify-between gap-2 w-full min-w-0">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="w-2 h-2 rounded-full bg-secondary animate-pulse shrink-0" />
                  <div className="flex items-center gap-1 font-mono text-xs font-bold text-on-surface dark:text-slate-100 shrink-0">
                    <Clock className="w-3.5 h-3.5 text-secondary shrink-0" />
                    <span data-testid="jornada-timer">{elapsed}</span>
                  </div>
                  {jornada.vehicle_id && (
                    <span className="text-[9px] font-bold uppercase px-1.5 py-0.5 rounded bg-secondary-container text-on-secondary-container shrink-0">
                      Flota OK
                    </span>
                  )}
                  <span className="text-[10px] text-on-surface-variant dark:text-slate-400 font-medium hidden sm:inline truncate">
                    Torn en curs
                  </span>
                </div>

                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    data-testid="btn-finalitzar-jornada"
                    disabled={loading}
                    onClick={handleFinalitzarJornada}
                    className="min-h-[32px] px-2.5 py-1 rounded-md bg-error text-on-error font-bold text-[10px] uppercase tracking-wider flex items-center gap-1 active:scale-95 transition-transform disabled:opacity-50 shadow-sm shrink-0"
                  >
                    <Square className="w-2.5 h-2.5 fill-current" />
                    <span>Tancar Torn</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setIsCollapsed(false)}
                    title="Mostrar detalls del torn"
                    className="p-1 rounded text-on-surface-variant hover:text-on-surface shrink-0"
                  >
                    <ChevronDown className="w-4 h-4" />
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex items-center justify-between gap-2 w-full min-w-0">
                <div className="flex items-center gap-2 min-w-0 flex-1">
                  <span className="w-2.5 h-2.5 rounded-full bg-secondary animate-pulse shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <Clock className="w-3.5 h-3.5 text-secondary shrink-0" />
                      <span
                        data-testid="jornada-timer"
                        className="font-mono font-bold text-sm tracking-tight text-on-surface dark:text-slate-100"
                      >
                        {elapsed}
                      </span>
                      {jornada.vehicle_id && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-bold uppercase px-1.5 py-0.5 rounded bg-secondary-container text-on-secondary-container">
                          <Truck className="w-3 h-3" /> Flota OK
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-on-surface-variant dark:text-slate-400 flex items-center gap-1 truncate">
                      <MapPin className="w-3 h-3 text-primary shrink-0" />
                      <span className="truncate">
                        Torn actiu ({jornada.lat_inici.toFixed(4)}, {jornada.lon_inici.toFixed(4)})
                      </span>
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    data-testid="btn-finalitzar-jornada"
                    disabled={loading}
                    onClick={handleFinalitzarJornada}
                    className="min-h-[36px] px-2.5 py-1.5 rounded-lg bg-error text-on-error font-bold text-[11px] uppercase tracking-wider flex items-center gap-1 active:scale-95 transition-transform disabled:opacity-50 shrink-0 shadow-sm"
                  >
                    <Square className="w-3 h-3 fill-current" />
                    <span>{loading ? "GPS..." : "Tancar"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setIsCollapsed(true)}
                    title="Amagar detalls del torn"
                    aria-label="Amagar detalls del torn"
                    className="p-1.5 rounded-lg text-on-surface-variant hover:text-on-surface flex items-center gap-0.5 text-[10px] font-bold shrink-0"
                  >
                    <ChevronUp className="w-4 h-4" />
                  </button>
                </div>
              </div>
            )
          ) : (
            <>
              <div className="flex items-center gap-2 min-w-0 flex-1">
                <span className="w-2.5 h-2.5 rounded-full bg-outline shrink-0" />
                <div className="min-w-0">
                  <p className="text-xs font-bold uppercase tracking-wider text-on-surface dark:text-slate-100 truncate">
                    Torn Sense Iniciar
                  </p>
                  <p className="text-[11px] text-on-surface-variant dark:text-slate-400 truncate">
                    Fitxatge GPS obligatori (FR-004)
                  </p>
                </div>
              </div>

              <button
                type="button"
                data-testid="btn-iniciar-jornada"
                disabled={loading}
                onClick={handleIniciarJornada}
                className="min-h-[40px] px-3 py-2 rounded-lg bg-primary text-on-primary font-bold text-[11px] sm:text-xs uppercase tracking-wider flex items-center gap-1.5 active:scale-95 transition-transform disabled:opacity-50 shrink-0 shadow-sm"
              >
                <Play className="w-3.5 h-3.5 fill-current shrink-0" />
                <span>{loading ? "GPS..." : "Iniciar Jornada"}</span>
              </button>
            </>
          )}
        </div>

        {errorMsg && (
          <div
            data-testid="jornada-error"
            className="mt-2 max-w-md mx-auto flex items-center gap-1.5 text-xs font-semibold text-error bg-error-container/30 px-2.5 py-1.5 rounded"
          >
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}
      </div>

      {/* Assistent Matinal (US1) */}
      <MorningBriefing
        isOpen={isMorningOpen}
        onClose={() => setIsMorningOpen(false)}
        onCompleted={() => {
          loadJornadaState();
          setIsMorningOpen(false);
        }}
      />

      {/* Assistent de Tancament de Torn (US3 / FR-009) */}
      <EveningCheckoutModal
        jornada={jornada}
        isOpen={isEveningOpen}
        onClose={() => setIsEveningOpen(false)}
        onFinished={() => {
          loadJornadaState();
          setIsEveningOpen(false);
        }}
      />
    </>
  );
}
