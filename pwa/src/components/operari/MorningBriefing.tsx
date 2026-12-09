"use client";

import React, { useState, useEffect } from "react";
import {
  MapPin,
  Truck,
  ClipboardList,
  PackageCheck,
  CheckCircle2,
  X,
  AlertCircle,
  Clock,
  ChevronRight,
  Camera,
} from "lucide-react";
import { localDB } from "@/lib/db";
import { apiFetch } from "@/lib/api";
import { obtenirPosicioGPSResilient } from "@/lib/gps-tracking";
import { CAMERA_LIVE_INPUT_PROPS, compressImageToWebP } from "@/lib/media";

interface VehicleItem {
  id: string;
  matricula: string;
  marca: string;
  model: string;
  odometre_acumulat?: number | null;
}

interface MorningBriefingProps {
  isOpen: boolean;
  onClose: () => void;
  onCompleted: () => void;
}

export default function MorningBriefing({
  isOpen,
  onClose,
  onCompleted,
}: MorningBriefingProps) {
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Dades dels passos
  const [jornadaId, setJornadaId] = useState<string>("");
  const [vehicles, setVehicles] = useState<VehicleItem[]>([]);
  const [selectedVehicleId, setSelectedVehicleId] = useState<string>("");
  const [fotoOdometreInici, setFotoOdometreInici] = useState<Blob | null>(null);
  const [feinesDia, setFeinesDia] = useState<any[]>([]);
  const [materialsPicking, setMaterialsPicking] = useState<any[]>([]);

  useEffect(() => {
    if (!isOpen) return;

    setError(null);
    setFotoOdometreInici(null);

    // Comprovar si ja hi ha una jornada activa al magatzem local; si no, reiniciar wizard al Pas 1
    let teJornadaGuardada = false;
    const saved = localStorage.getItem("sevalor_jornada_activa");
    if (saved) {
      try {
        const parsed = JSON.parse(saved);
        if (parsed?.id) {
          setJornadaId(parsed.id);
          setStep(2);
          teJornadaGuardada = true;
        }
      } catch {
        // Ignorar
      }
    }
    if (!teJornadaGuardada) {
      setJornadaId("");
      setSelectedVehicleId("");
      setStep(1);
    }

    // Carregar llista real de la flota de vehicles
    async function carregarVehicles() {
      if (navigator.onLine) {
        try {
          const data = await apiFetch<VehicleItem[]>("/operari/vehicles");
          if (Array.isArray(data)) {
            setVehicles(data);
          }
        } catch {
          // Mode offline
        }
      }
    }
    carregarVehicles();
  }, [isOpen]);

  if (!isOpen) return null;

  const obtenirGPS = () => obtenirPosicioGPSResilient({ maximumAgeMs: 0 });

  const handleStep1Fitxar = async () => {
    setLoading(true);
    setError(null);
    try {
      let coords = { latitud: 0.0, longitud: 0.0 };
      try {
        const gps = await obtenirGPS();
        coords = { latitud: gps.latitud, longitud: gps.longitud };
      } catch {
        // GPS silenciós: mai bloquejar l'inici del rellotge de torn si falla o es denega el GPS
      }
      const nowIso = new Date().toISOString();
      let novaJornadaId = crypto.randomUUID();
      let horaIniciEf = nowIso;
      let currentUserId: string | null = null;
      try {
        const u = JSON.parse(localStorage.getItem("sevalor_user") || "{}");
        currentUserId = u?.id ? String(u.id) : null;
      } catch {
        currentUserId = null;
      }

      if (navigator.onLine) {
        try {
          const data = await apiFetch<{ id: string; hora_inici?: string }>("/operari/jornada/inici", {
            method: "POST",
            body: JSON.stringify({
              latitud: coords.latitud,
              longitud: coords.longitud,
              lat: coords.latitud,
              lon: coords.longitud,
            }),
          });
          novaJornadaId = data.id;
          horaIniciEf = data.hora_inici || nowIso;
        } catch (startErr: unknown) {
          const msg = startErr instanceof Error ? startErr.message.toLowerCase() : "";
          if (msg.includes("ja hi ha una jornada") || msg.includes("en curs")) {
            const act = await apiFetch<any>("/operari/jornada/activa");
            if (act?.id) {
              novaJornadaId = String(act.id);
              horaIniciEf = act.hora_inici || nowIso;
              if (typeof act.geolocalitzacio_inici === "string" && act.geolocalitzacio_inici.includes(",")) {
                const parts = act.geolocalitzacio_inici.split(",");
                coords = {
                  latitud: parseFloat(parts[0]) || 0.0,
                  longitud: parseFloat(parts[1]) || 0.0,
                };
              }
            } else {
              throw startErr;
            }
          } else {
            throw startErr;
          }
        }
      } else {
        await localDB.sync_queue.add({
          id: crypto.randomUUID(),
          bloc_uuid: crypto.randomUUID(),
          acció: "FITXAR_JORNADA",
          payload: {
            tipus: "INICI",
            latitud: coords.latitud,
            longitud: coords.longitud,
            timestamp: nowIso,
          },
          timestamp: Date.now(),
          intents: 0,
        });
      }

      await localDB.fichajes.put({
        id: novaJornadaId,
        empresa_id: "",
        usuari_id: currentUserId || "",
        estat: "EN_CURS",
        hora_inici: horaIniciEf,
        latitud_inici: coords.latitud,
        longitud_inici: coords.longitud,
        estat_sync: navigator.onLine ? "SINCRONITZAT" : "PENDENT",
      });

      const guardada = {
        id: novaJornadaId,
        usuari_id: currentUserId,
        data_inici: horaIniciEf,
        lat_inici: coords.latitud,
        lon_inici: coords.longitud,
      };
      localStorage.setItem("sevalor_jornada_activa", JSON.stringify(guardada));
      window.dispatchEvent(new Event("sevalor-jornada-updated"));
      setJornadaId(novaJornadaId);
      setStep(2);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Error iniciant el torn GPS.");
    } finally {
      setLoading(false);
    }
  };

  const handleStep2Vehicle = async () => {
    if (selectedVehicleId.trim() && !fotoOdometreInici) {
      setError("Captura en viu la fotografia de l'odòmetre abans de continuar.");
      return;
    }

    setLoading(true);
    setError(null);
    try {
      if (selectedVehicleId.trim()) {
        let odometreFotoPath = "offline_odometre_inici.webp";
        if (navigator.onLine && jornadaId && fotoOdometreInici) {
          const formData = new FormData();
          formData.append("foto_odometre", fotoOdometreInici, `odometre_inici_${Date.now()}.webp`);
          formData.append("vehicle_id", selectedVehicleId.trim());
          formData.append("moment", "INICI");

          const fotoData = await apiFetch<{ foto_odometre_path?: string }>(
            `/operari/jornada/${jornadaId}/odometre-foto`,
            {
              method: "POST",
              body: formData,
            }
          );
          odometreFotoPath = fotoData.foto_odometre_path || odometreFotoPath;

          await apiFetch(`/operari/jornada/${jornadaId}/vehicle`, {
            method: "POST",
            body: JSON.stringify({
              vehicle_id: selectedVehicleId.trim(),
              odometre_foto_path: odometreFotoPath,
              fotos_check_in: [odometreFotoPath],
            }),
          });
        }

        // Actualitzar estat de la jornada al localStorage
        const saved = localStorage.getItem("sevalor_jornada_activa");
        if (saved) {
          try {
            const parsed = JSON.parse(saved);
            parsed.vehicle_id = selectedVehicleId;
            parsed.odometre_foto_inici = odometreFotoPath;
            localStorage.setItem("sevalor_jornada_activa", JSON.stringify(parsed));
            window.dispatchEvent(new Event("sevalor-jornada-updated"));
          } catch {
            // Ignorar
          }
        }
      } else {
        // Copilot / sense vehicle: desassignar explícitament el vehicle al servidor i local
        if (navigator.onLine && jornadaId) {
          await apiFetch(`/operari/jornada/${jornadaId}/vehicle`, {
            method: "POST",
            body: JSON.stringify({ vehicle_id: null }),
          }).catch(() => {});
        }
        const saved = localStorage.getItem("sevalor_jornada_activa");
        if (saved) {
          try {
            const parsed = JSON.parse(saved);
            parsed.vehicle_id = null;
            localStorage.setItem("sevalor_jornada_activa", JSON.stringify(parsed));
            window.dispatchEvent(new Event("sevalor-jornada-updated"));
          } catch {
            // Ignorar
          }
        }
      }

      // Carregar feines del dia per al Pas 3
      if (navigator.onLine) {
        const dadesFeines = await apiFetch<any[]>("/operari/feines").catch(() => []);
        setFeinesDia(Array.isArray(dadesFeines) ? dadesFeines : []);
      } else {
        const offlineFeines = await localDB.ordres.toArray();
        setFeinesDia(offlineFeines || []);
      }

      setStep(3);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Error processant el vehicle.");
    } finally {
      setLoading(false);
    }
  };

  const handleStep3ToStep4 = async () => {
    setLoading(true);
    setError(null);
    try {
      if (navigator.onLine) {
        const estat = await apiFetch<{
          te_picking_pendent?: boolean;
          picking_pendent_count?: number;
        }>("/operari/jornada/estat-tancament").catch(() => null);
        if (estat && !estat.te_picking_pendent) {
          setMaterialsPicking([]);
          // Si no hi ha cap material pendent de picking, acabem el briefing directament
          await handleFinishBriefing();
          return;
        }
        const dadesMat = await apiFetch<any[]>("/operari/materials").catch(() => []);
        const pendents = Array.isArray(dadesMat)
          ? dadesMat.filter(
              (m) =>
                Number(m.quantitat_programada ?? m.quantitat_prevista ?? 0) >
                Number(m.quantitat_carregada_pick_in ?? 0)
            )
          : [];
        setMaterialsPicking(pendents);
        if (pendents.length === 0) {
          await handleFinishBriefing();
          return;
        }
      } else {
        const offlinePicking = await localDB.picking
          .filter(
            (p) => (p.quantitat_prevista || 0) > (p.quantitat_carregada_pick_in || 0)
          )
          .toArray();
        setMaterialsPicking(offlinePicking || []);
        if (offlinePicking.length === 0) {
          await handleFinishBriefing();
          return;
        }
      }
      setStep(4);
    } catch {
      setStep(4);
    } finally {
      setLoading(false);
    }
  };

  const handleFinishBriefing = async () => {
    if (jornadaId) {
      await localDB.fichajes.update(jornadaId, { estat: "EN_CURS" }).catch(() => {});
    }
    onCompleted();
    onClose();
  };

  return (
    <div
      data-testid="morning-briefing-modal"
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4 animate-in fade-in duration-200"
    >
      <div className="bg-surface-container-lowest dark:bg-slate-900 text-on-surface dark:text-slate-100 w-full max-w-md rounded-2xl shadow-2xl border border-outline-variant/30 dark:border-slate-700 overflow-hidden flex flex-col max-h-[90dvh]">
        {/* Capçalera del Wizard */}
        <div className="bg-primary text-on-primary p-4 flex items-center justify-between shrink-0 shadow-sm">
          <div>
            <div className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-secondary-container animate-pulse" />
              <p className="text-[11px] font-bold uppercase tracking-wider text-on-primary-container">
                Assistent Matinal • Pas {step} de 4
              </p>
            </div>
            <h2 className="text-lg font-black tracking-tight mt-0.5">Inici de Torn Operatiu</h2>
          </div>
          <button
            onClick={onClose}
            className="p-2 rounded-lg bg-white/10 hover:bg-white/20 active:scale-95 transition-transform"
          >
            <X className="w-5 h-5 text-on-primary" />
          </button>
        </div>

        {/* Indicador de passos */}
        <div className="grid grid-cols-4 border-b border-outline-variant/20 bg-surface-container-low text-[11px] font-bold uppercase text-center shrink-0">
          <div className={`py-2 border-b-2 ${step === 1 ? "border-primary text-primary" : "border-transparent text-on-surface-variant"}`}>
            1. GPS
          </div>
          <div className={`py-2 border-b-2 ${step === 2 ? "border-primary text-primary" : "border-transparent text-on-surface-variant"}`}>
            2. Flota
          </div>
          <div className={`py-2 border-b-2 ${step === 3 ? "border-primary text-primary" : "border-transparent text-on-surface-variant"}`}>
            3. Feines
          </div>
          <div className={`py-2 border-b-2 ${step === 4 ? "border-secondary text-secondary" : "border-transparent text-on-surface-variant"}`}>
            4. Picking
          </div>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 flex-1">
          {error && (
            <div
              data-testid="briefing-error"
              className="p-3 rounded-xl bg-error-container text-on-error-container text-xs font-bold flex items-center gap-2 border border-error/20"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {/* PAS 1: Fitxatge GPS */}
          {step === 1 && (
            <div className="space-y-4 text-center py-4">
              <div className="w-16 h-16 rounded-2xl bg-primary/10 text-primary mx-auto flex items-center justify-center">
                <MapPin className="w-8 h-8" />
              </div>
              <div>
                <h3 className="text-base font-bold text-on-surface">1. Fitxatge GPS d&apos;Entrada</h3>
                <p className="text-xs text-on-surface-variant mt-1 max-w-xs mx-auto">
                  Es capturarà la geolocalització exacta i s&apos;obrirà el teu registre de jornada laboral (FR-004).
                </p>
              </div>

              <button
                type="button"
                data-testid="briefing-step1-btn"
                disabled={loading}
                onClick={handleStep1Fitxar}
                className="w-full min-h-[50px] bg-primary text-on-primary font-bold rounded-xl flex items-center justify-center gap-2 active:scale-95 transition-transform disabled:opacity-50 shadow-md"
              >
                <Clock className="w-5 h-5" />
                {loading ? "Obtenint coordenades GPS..." : "Fitxar Entrada de Torn"}
              </button>
            </div>
          )}

          {/* PAS 2: Check-in de Vehicle */}
          {step === 2 && (
            <div className="space-y-4 py-2">
              <div className="flex items-center gap-2.5 pb-2 border-b border-outline-variant/20">
                <div className="w-10 h-10 rounded-xl bg-secondary-container/20 text-secondary flex items-center justify-center shrink-0">
                  <Truck className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-on-surface">2. Assignació de Vehicle i Odòmetre</h3>
                  <p className="text-[11px] text-on-surface-variant">Selecciona la furgoneta o camió assignat avui.</p>
                </div>
              </div>

              <div>
                <label className="block text-xs font-bold uppercase text-on-surface mb-1.5">
                  Furgoneta / Vehicle
                </label>
                <select
                  data-testid="select-briefing-vehicle"
                  value={selectedVehicleId}
                  onChange={(e) => {
                    const vId = e.target.value;
                    setSelectedVehicleId(vId);
                    setFotoOdometreInici(null);
                  }}
                  className="w-full min-h-[46px] p-2.5 rounded-xl border border-outline-variant bg-surface-container-low text-on-surface text-sm font-medium"
                >
                  <option value="">Sense vehicle (acompanyant o a peu)</option>
                  {vehicles.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.matricula} — {v.marca} {v.model} ({v.odometre_acumulat || 0} km)
                    </option>
                  ))}
                </select>
              </div>

              {selectedVehicleId && (
                <div>
                  <label className="block text-xs font-bold uppercase text-on-surface mb-1.5">
                    Fotografia en Viu de l&apos;Odòmetre Inicial *
                  </label>
                  <label
                    data-testid="input-briefing-odometre-foto"
                    className={`w-full min-h-[56px] p-3 rounded-xl border-2 border-dashed flex items-center justify-center gap-2 cursor-pointer transition-colors ${
                      fotoOdometreInici
                        ? "border-secondary-container bg-secondary-container/10 text-secondary"
                        : "border-outline-variant bg-surface-container-low text-on-surface-variant"
                    }`}
                  >
                    {fotoOdometreInici ? (
                      <CheckCircle2 className="w-5 h-5" />
                    ) : (
                      <Camera className="w-5 h-5" />
                    )}
                    <span className="text-xs font-bold">
                      {fotoOdometreInici
                        ? "Odòmetre inicial capturat ✓"
                        : "Capturar Foto de l'Odòmetre (Càmera en viu)"}
                    </span>
                    <input
                      {...CAMERA_LIVE_INPUT_PROPS}
                      className="hidden"
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        const blob = await compressImageToWebP(file);
                        setFotoOdometreInici(blob);
                        setError(null);
                      }}
                    />
                  </label>
                </div>
              )}

              <button
                type="button"
                data-testid="briefing-step2-btn"
                disabled={loading}
                onClick={handleStep2Vehicle}
                className="w-full min-h-[50px] bg-primary text-on-primary font-bold rounded-xl flex items-center justify-center gap-2 active:scale-95 transition-transform disabled:opacity-50 shadow-md"
              >
                <span>Continuar a les Feines</span>
                <ChevronRight className="w-5 h-5" />
              </button>
            </div>
          )}

          {/* PAS 3: Resum de Feines */}
          {step === 3 && (
            <div className="space-y-4 py-2">
              <div className="flex items-center gap-2.5 pb-2 border-b border-outline-variant/20">
                <div className="w-10 h-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0">
                  <ClipboardList className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-on-surface">
                    3. Feines Assignades ({feinesDia.length})
                  </h3>
                  <p className="text-[11px] text-on-surface-variant">Ordres de treball planificades per a la teva colla.</p>
                </div>
              </div>

              <div className="max-h-56 overflow-y-auto space-y-2.5 pr-1">
                {feinesDia.length === 0 ? (
                  <div className="p-4 rounded-xl bg-surface-container-low border border-dashed border-outline-variant text-center">
                    <p className="text-xs font-bold text-on-surface">Cap ordre de treball pendent per avui</p>
                    <p className="text-[11px] text-on-surface-variant mt-0.5">
                      Podràs afegir-ne una de nova o esperar assignació del cap tècnic.
                    </p>
                  </div>
                ) : (
                  feinesDia.map((f, idx) => (
                    <div
                      key={f.id || idx}
                      className="p-3 rounded-xl bg-surface-container-low border border-outline-variant/30 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[10px] font-bold text-primary">
                          {f.codi || `#${idx + 1}`}
                        </span>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded bg-surface-container text-on-surface">
                          {f.estat || "PENDENT"}
                        </span>
                      </div>
                      <p className="font-bold text-sm text-on-surface">{f.titol}</p>
                      {f.adreca && (
                        <p className="text-on-surface-variant flex items-center gap-1 text-[11px]">
                          <MapPin className="w-3.5 h-3.5 shrink-0 text-primary" />
                          <span className="truncate">{f.adreca}</span>
                        </p>
                      )}
                    </div>
                  ))
                )}
              </div>

              <button
                type="button"
                data-testid="briefing-step3-btn"
                disabled={loading}
                onClick={handleStep3ToStep4}
                className="w-full min-h-[50px] bg-primary text-on-primary font-bold rounded-xl flex items-center justify-center gap-2 active:scale-95 transition-transform disabled:opacity-50 shadow-md"
              >
                <span>Revisar Càrrega de Materials (Pick-In)</span>
                <ChevronRight className="w-5 h-5" />
              </button>
            </div>
          )}

          {/* PAS 4: Confirmació de Picking */}
          {step === 4 && (
            <div className="space-y-4 py-2">
              <div className="flex items-center gap-2.5 pb-2 border-b border-outline-variant/20">
                <div className="w-10 h-10 rounded-xl bg-secondary-container/20 text-secondary flex items-center justify-center shrink-0">
                  <PackageCheck className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-on-surface">4. Confirmació de Càrrega (Pick-In)</h3>
                  <p className="text-[11px] text-on-surface-variant">
                    Revisa el material carregat a la furgoneta abans de sortir.
                  </p>
                </div>
              </div>

              <div className="p-3 rounded-xl bg-surface-container-low border border-outline-variant/30 text-xs">
                <p className="font-bold text-on-surface">
                  Catàleg de magatzem disponible: {materialsPicking.length} referències.
                </p>
                <p className="text-[11px] text-on-surface-variant mt-1">
                  Les línies de picking s&apos;actualitzen automàticament al magatzem sobirà a mesura que les consumeixes.
                </p>
              </div>

              <button
                type="button"
                data-testid="briefing-finish-btn"
                onClick={handleFinishBriefing}
                className="w-full min-h-[52px] bg-secondary text-on-secondary font-bold rounded-xl flex items-center justify-center gap-2 active:scale-95 transition-transform shadow-md"
              >
                <CheckCircle2 className="w-5 h-5" />
                <span>Iniciar Jornada i Començar Ruta</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
