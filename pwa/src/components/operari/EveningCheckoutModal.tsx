"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import {
  FileCheck2,
  Gauge,
  Square,
  X,
  AlertCircle,
  ShieldAlert,
  CheckCircle2,
  Package,
  RefreshCw,
} from "lucide-react";
import { localDB } from "@/lib/db";
import { apiFetch } from "@/lib/api";
import { obtenirPosicioGPSResilient } from "@/lib/gps-tracking";
import CameraInput from "@/components/CameraInput";
import { JornadaActivaState } from "./ControlHorariBar";

interface EveningCheckoutModalProps {
  jornada: JornadaActivaState | null;
  isOpen: boolean;
  onClose: () => void;
  onFinished: () => void;
}

interface EstatTancamentServer {
  jornada_activa_id?: string | null;
  te_vehicle_assignat: boolean;
  vehicle_id?: string | null;
  vehicle_matricula?: string | null;
  vehicle_marca_model?: string | null;
  te_material_pendent_retorn: boolean;
  materials_pendents_count: number;
  te_tiquets_pendents_custodia: boolean;
  tiquets_pendents_custodia_count: number;
  te_picking_pendent: boolean;
  picking_pendent_count: number;
}

export default function EveningCheckoutModal({
  jornada,
  isOpen,
  onClose,
  onFinished,
}: EveningCheckoutModalProps) {
  const [fotoOdometreFinal, setFotoOdometreFinal] = useState<Blob | null>(null);
  const [orphanCount, setOrphanCount] = useState<number>(0);
  const [pendingTicketsCount, setPendingTicketsCount] = useState<number>(0);
  const [custodiaPaperConfirmada, setCustodiaPaperConfirmada] = useState(false);
  const [materialsRetornatsConfirmats, setMaterialsRetornatsConfirmats] = useState(false);
  const [checkingState, setCheckingState] = useState(true);
  const [estatTancament, setEstatTancament] = useState<EstatTancamentServer>({
    te_vehicle_assignat: false,
    te_material_pendent_retorn: false,
    materials_pendents_count: 0,
    te_tiquets_pendents_custodia: false,
    tiquets_pendents_custodia_count: 0,
    te_picking_pendent: false,
    picking_pendent_count: 0,
  });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let active = true;
    setError(null);
    setFotoOdometreFinal(null);
    setCustodiaPaperConfirmada(false);
    setMaterialsRetornatsConfirmats(false);

    const verificarEstatReal = async () => {
      setCheckingState(true);
      try {
        const [orphans, pendTiquets, pendQueue, tiquetsLocalsAvui, pickingLocals] =
          await Promise.all([
            localDB.camera_captures.filter((c) => !c.assignada).count(),
            localDB.tiquets
              .filter((t) => t.estat_sync === "PENDENT" || t.estat_sync === "ERROR")
              .count(),
            localDB.sync_queue.filter((q) => q.acció === "CREAR_TIQUET").count(),
            localDB.tiquets.filter((t) => !t.custodia_confirmada).count(),
            localDB.picking
              .filter(
                (p) =>
                  (p.quantitat_carregada_pick_in || 0) > 0 &&
                  (p.quantitat_retornada_pick_out || 0) === 0
              )
              .count(),
          ]);

        // Fallback inicial basat en l'estat real local (sense inventar requisits)
        let estatResolt: EstatTancamentServer = {
          jornada_activa_id: jornada?.id || null,
          te_vehicle_assignat: Boolean(jornada?.vehicle_id),
          vehicle_id: jornada?.vehicle_id || null,
          te_material_pendent_retorn: pickingLocals > 0,
          materials_pendents_count: pickingLocals,
          te_tiquets_pendents_custodia: tiquetsLocalsAvui > 0,
          tiquets_pendents_custodia_count: tiquetsLocalsAvui,
          te_picking_pendent: false,
          picking_pendent_count: 0,
        };

        // Consultar estat real al servidor sempre que hi hagi connexió
        if (typeof navigator !== "undefined" && navigator.onLine) {
          try {
            const remote = await apiFetch<EstatTancamentServer>("/operari/jornada/estat-tancament");
            if (remote) {
              estatResolt = {
                ...remote,
                te_vehicle_assignat: Boolean(remote.te_vehicle_assignat),
                te_material_pendent_retorn:
                  Boolean(remote.te_material_pendent_retorn) || pickingLocals > 0,
                materials_pendents_count: Math.max(
                  remote.materials_pendents_count || 0,
                  pickingLocals
                ),
                te_tiquets_pendents_custodia:
                  Boolean(remote.te_tiquets_pendents_custodia) || tiquetsLocalsAvui > 0,
                tiquets_pendents_custodia_count: Math.max(
                  remote.tiquets_pendents_custodia_count || 0,
                  tiquetsLocalsAvui
                ),
              };
            }
          } catch {
            // Si falla la xarxa, mantenim l'estat resolt localment
          }
        }

        if (active) {
          setOrphanCount(orphans);
          setPendingTicketsCount(pendTiquets + pendQueue);
          setEstatTancament(estatResolt);
        }
      } catch {
        // Ignorar errors puntuals d'IndexedDB
      } finally {
        if (active) setCheckingState(false);
      }
    };

    void verificarEstatReal();
    return () => {
      active = false;
    };
  }, [isOpen, jornada?.id, jornada?.vehicle_id]);

  if (!isOpen || !jornada) return null;

  const calOdometre = estatTancament.te_vehicle_assignat;
  const calRetornMaterial = estatTancament.te_material_pendent_retorn;
  const calCustodiaPaper = estatTancament.te_tiquets_pendents_custodia;

  const obtenirGPS = () => obtenirPosicioGPSResilient({ maximumAgeMs: 0 });

  const handleConfirmarTancament = async () => {
    const orphans = await localDB.camera_captures.filter((c) => !c.assignada).count();
    if (orphans > 0) {
      setOrphanCount(orphans);
      setError("Imatges sense assignar, assigna abans de tancar");
      return;
    }

    const pendTiquets = await localDB.tiquets
      .filter((t) => t.estat_sync === "PENDENT" || t.estat_sync === "ERROR")
      .count();
    const pendQueue = await localDB.sync_queue.filter((q) => q.acció === "CREAR_TIQUET").count();
    if (pendTiquets + pendQueue > 0) {
      setPendingTicketsCount(pendTiquets + pendQueue);
      setError("Sincronitzant tiquets amb el servidor... Espera la confirmació de pujada abans de tancar.");
      return;
    }

    if (calOdometre && !fotoOdometreFinal) {
      setError("És obligatori capturar en viu la fotografia de l'odòmetre final del vehicle assignat.");
      return;
    }

    if (calRetornMaterial && !materialsRetornatsConfirmats) {
      setError("Confirma que has retornat o registrat el material pendent abans de tancar el torn.");
      return;
    }

    if (calCustodiaPaper && !custodiaPaperConfirmada) {
      setError("És obligatori confirmar la custòdia física dels tiquets en paper d'avui (FR-009).");
      return;
    }

    setLoading(true);
    setError(null);
    try {
      let coords = { latitud: 0.0, longitud: 0.0 };
      try {
        const gps = await obtenirGPS();
        coords = { latitud: gps.latitud, longitud: gps.longitud };
      } catch {
        // GPS silenciós: mai bloquejar el tancament del torn si falla o es denega el GPS
      }
      const nowIso = new Date().toISOString();

      if (navigator.onLine) {
        if (calOdometre && fotoOdometreFinal) {
          const formOdo = new FormData();
          formOdo.append("foto_odometre", fotoOdometreFinal, `odometre_fi_${Date.now()}.webp`);
          if (estatTancament.vehicle_id) {
            formOdo.append("vehicle_id", estatTancament.vehicle_id);
          }
          formOdo.append("moment", "FI");
          await apiFetch(`/operari/jornada/${jornada.id}/odometre-foto`, {
            method: "POST",
            body: formOdo,
          });
        }

        if (calCustodiaPaper) {
          await apiFetch("/operari/tiquets/checkout-custodia", {
            method: "POST",
            body: JSON.stringify({}),
          }).catch(() => {});
        }

        try {
          await apiFetch(`/operari/jornada/${jornada.id}/fi`, {
            method: "POST",
            body: JSON.stringify({
              latitud: coords.latitud,
              longitud: coords.longitud,
              lat: coords.latitud,
              lon: coords.longitud,
            }),
          });
        } catch (closeErr: unknown) {
          const status = (closeErr as { status?: number })?.status;
          const msg = closeErr instanceof Error ? closeErr.message.toLowerCase() : "";
          const alreadyClosed =
            status === 404 ||
            msg.includes("ja està tancada") ||
            msg.includes("no trobada");
          if (!alreadyClosed) {
            throw closeErr;
          }
        }
      } else {
        await localDB.sync_queue.add({
          id: crypto.randomUUID(),
          bloc_uuid: crypto.randomUUID(),
          acció: "FITXAR_JORNADA",
          payload: {
            jornada_id: jornada.id,
            tipus: "FI",
            latitud: coords.latitud,
            longitud: coords.longitud,
            odometre_foto_final: Boolean(calOdometre && fotoOdometreFinal),
            custodia_paper_confirmada: calCustodiaPaper ? custodiaPaperConfirmada : true,
            materials_retornats: calRetornMaterial ? materialsRetornatsConfirmats : true,
            timestamp: nowIso,
          },
          timestamp: Date.now(),
          intents: 0,
        });
      }

      if (calCustodiaPaper) {
        await localDB.tiquets.toCollection().modify({ custodia_confirmada: true }).catch(() => {});
      }

      await localDB.fichajes
        .update(jornada.id, {
          hora_fi: nowIso,
          latitud_fi: coords.latitud,
          longitud_fi: coords.longitud,
          estat: "COMPLERT",
        })
        .catch(() => {});

      localStorage.removeItem("sevalor_jornada_activa");
      window.dispatchEvent(new Event("sevalor-jornada-updated"));
      onFinished();
      onClose();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Error finalitzant el torn.");
    } finally {
      setLoading(false);
    }
  };

  const blockedByRequiredFields =
    checkingState ||
    loading ||
    orphanCount > 0 ||
    pendingTicketsCount > 0 ||
    (calOdometre && !fotoOdometreFinal) ||
    (calRetornMaterial && !materialsRetornatsConfirmats) ||
    (calCustodiaPaper && !custodiaPaperConfirmada);

  return (
    <div
      data-testid="evening-checkout-modal"
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-3 sm:p-4 animate-in fade-in duration-200"
    >
      <div className="bg-surface-container-lowest dark:bg-slate-900 text-on-surface dark:text-slate-100 w-full max-w-md max-h-[90dvh] rounded-2xl shadow-2xl border border-outline-variant/30 dark:border-slate-700 overflow-hidden flex flex-col">
        {/* Capçalera */}
        <div className="bg-error text-on-error p-4 flex items-center justify-between gap-2 shrink-0 shadow-sm">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <ShieldAlert className="w-4 h-4 text-on-error opacity-90 shrink-0" />
              <p className="text-[11px] font-bold uppercase tracking-wider opacity-90 truncate">
                Fi de Torn • Tancament GPS
              </p>
            </div>
            <h2 className="text-base sm:text-lg font-black tracking-tight mt-0.5 truncate">
              Tancament de Jornada
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tancar modal"
            className="p-2 rounded-lg bg-white/10 hover:bg-white/20 active:scale-95 transition-transform shrink-0"
          >
            <X className="w-5 h-5 text-on-error" />
          </button>
        </div>

        <div className="p-4 sm:p-5 space-y-4 overflow-y-auto flex-1">
          {error && (
            <div
              data-testid="checkout-error"
              className="p-3 rounded-xl bg-error-container text-on-error-container text-xs font-bold flex items-center gap-2 border border-error/20"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {checkingState ? (
            <div className="py-8 flex flex-col items-center justify-center gap-2 text-xs text-on-surface-variant">
              <RefreshCw className="w-5 h-5 animate-spin text-primary" />
              <span>Comprovant vehicle, material i tiquets d&apos;avui...</span>
            </div>
          ) : (
            <>
              {orphanCount > 0 && (
                <div className="p-3 rounded-xl bg-amber-500/15 border border-amber-500/40 text-amber-800 dark:text-amber-300 text-xs font-bold flex items-center justify-between gap-2">
                  <span>Imatges sense assignar ({orphanCount}), assigna abans de tancar</span>
                  <Link
                    href="/operari/camera"
                    onClick={onClose}
                    className="px-2.5 py-1 rounded-lg bg-amber-600 text-white text-[11px] font-bold shrink-0"
                  >
                    Assignar ara
                  </Link>
                </div>
              )}

              {pendingTicketsCount > 0 && (
                <div className="p-3 rounded-xl bg-error-container text-on-error-container text-xs font-bold border border-error/30">
                  Hi ha {pendingTicketsCount} tiquet(s) pendents de pujada al servidor. Espera la sincronització abans de tancar.
                </div>
              )}

              {/* 1. Odòmetre final: NOMÉS si té vehicle assignat */}
              {calOdometre && (
                <div data-testid="checkout-odometre-box">
                  <label className="text-xs font-bold uppercase text-on-surface dark:text-slate-200 flex items-center gap-1.5 mb-1.5">
                    <Gauge className="w-4 h-4 text-primary shrink-0" />
                    <span className="truncate">
                      Odòmetre Final{estatTancament.vehicle_matricula ? ` (${estatTancament.vehicle_matricula})` : ""} *
                    </span>
                  </label>
                  <CameraInput
                    captured={Boolean(fotoOdometreFinal)}
                    label="Capturar Odòmetre Final (Càmera en viu)"
                    onCapture={(blob) => {
                      setFotoOdometreFinal(blob);
                      setError(null);
                    }}
                  />
                </div>
              )}

              {/* 2. Retorn de Materials: NOMÉS si queda material/eines pendents de retorn */}
              {calRetornMaterial && (
                <label
                  data-testid="checkout-materials-box"
                  className="flex items-start gap-3 p-3.5 rounded-xl bg-surface-container-low dark:bg-slate-800/70 border border-outline-variant/30 cursor-pointer select-none"
                >
                  <input
                    type="checkbox"
                    data-testid="checkbox-checkout-materials"
                    checked={materialsRetornatsConfirmats}
                    onChange={(e) => setMaterialsRetornatsConfirmats(e.target.checked)}
                    className="mt-1 w-4 h-4 rounded text-secondary focus:ring-secondary shrink-0"
                  />
                  <span className="text-xs text-on-surface dark:text-slate-200 leading-relaxed">
                    <strong className="flex items-center gap-1 text-on-surface dark:text-white font-bold">
                      <Package className="w-3.5 h-3.5 text-primary shrink-0" />
                      Pick-Out pendent ({estatTancament.materials_pendents_count})
                    </strong>
                    Confirmo que he retornat les eines o registrat els materials sobrants a la nau/furgoneta.
                  </span>
                </label>
              )}

              {/* 3. Custòdia de Tiquets en Paper: NOMÉS si té tiquets pendents d'avui */}
              {calCustodiaPaper && (
                <label
                  data-testid="checkout-custodia-box"
                  className="flex items-start gap-3 p-3.5 rounded-xl bg-secondary-container/20 border-2 border-secondary cursor-pointer select-none"
                >
                  <input
                    type="checkbox"
                    data-testid="checkbox-custodia-paper"
                    checked={custodiaPaperConfirmada}
                    onChange={(e) => setCustodiaPaperConfirmada(e.target.checked)}
                    className="mt-1 w-4 h-4 rounded text-secondary focus:ring-secondary shrink-0"
                  />
                  <span className="text-xs text-on-surface dark:text-slate-200 leading-relaxed">
                    <strong className="flex items-center gap-1 text-secondary font-black uppercase text-[11px] tracking-wide mb-0.5">
                      <FileCheck2 className="w-4 h-4 shrink-0" />
                      Custòdia de Tiquets ({estatTancament.tiquets_pendents_custodia_count})
                    </strong>
                    Confirmo que conservo físicament els tiquets de despesa generats avui per lliurar-los a administració.
                  </span>
                </label>
              )}

              {/* Resum net quan no hi ha cap pas extra pendent (ex: copilot, material retornat i sense tiquets) */}
              {!calOdometre && !calRetornMaterial && !calCustodiaPaper && (
                <div
                  data-testid="checkout-tot-net"
                  className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-800 dark:text-emerald-300 text-xs flex items-start gap-2.5"
                >
                  <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <p className="font-bold">Tot llest per tancar la jornada</p>
                    <p className="text-[11px] opacity-90 mt-0.5">
                      No tens vehicle assignat, ni material pendent de retorn, ni tiquets pendents de custòdia. En prémer el botó es registrarà la teva posició GPS de sortida.
                    </p>
                  </div>
                </div>
              )}
            </>
          )}

          {/* Botó de finalització */}
          <button
            type="button"
            data-testid="btn-confirmar-checkout-jornada"
            disabled={blockedByRequiredFields}
            onClick={handleConfirmarTancament}
            className="w-full min-h-[48px] px-4 py-3 bg-error text-on-error font-bold rounded-xl flex items-center justify-center gap-2 uppercase text-xs tracking-wider disabled:opacity-50 active:scale-95 transition-all shadow-md"
          >
            <Square className="w-4 h-4 fill-current shrink-0" />
            <span className="truncate">
              {loading
                ? "Tancant Torn amb GPS..."
                : calCustodiaPaper
                ? "Confirmar i Fitxar Sortida"
                : "Fitxar Sortida de Torn"}
            </span>
          </button>
        </div>
      </div>
    </div>
  );
}
