"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Clock, Play, Square, CheckCircle2, AlertCircle } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface MeuFitxatgeEstat {
  jornada_activa: boolean;
  jornada_id?: string | null;
  data_jornada?: string | null;
  hora_inici?: string | null;
  hora_fi?: string | null;
  estat?: string | null;
  hores_ordinaries?: number;
  hores_extraordinaries?: number;
}

export function FitxatgeOficinaBox() {
  const [estat, setEstat] = useState<MeuFitxatgeEstat | null>(null);
  const [carregant, setCarregant] = useState<boolean>(true);
  const [enviant, setEnviant] = useState<boolean>(false);
  const [elapsed, setElapsed] = useState<string>("00:00:00");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const carregarEstat = useCallback(async () => {
    try {
      const data = await apiFetch<MeuFitxatgeEstat>("/gestio/control-horari/meu-estat");
      setEstat(data);
      setErrorMsg(null);
    } catch {
      setEstat(null);
    } finally {
      setCarregant(false);
    }
  }, []);

  useEffect(() => {
    void carregarEstat();
  }, [carregarEstat]);

  useEffect(() => {
    if (!estat?.jornada_activa || !estat?.hora_inici) {
      setElapsed("00:00:00");
      return;
    }
    const updateTimer = () => {
      const startMs = new Date(estat.hora_inici!).getTime();
      const diffSec = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
      const h = String(Math.floor(diffSec / 3600)).padStart(2, "0");
      const m = String(Math.floor((diffSec % 3600) / 60)).padStart(2, "0");
      const s = String(diffSec % 60).padStart(2, "0");
      setElapsed(`${h}:${m}:${s}`);
    };
    updateTimer();
    const timer = setInterval(updateTimer, 1000);
    return () => clearInterval(timer);
  }, [estat?.jornada_activa, estat?.hora_inici]);

  const formatHora = (iso?: string | null) => {
    if (!iso) return "--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--";
    return d.toLocaleTimeString("ca-ES", { hour: "2-digit", minute: "2-digit" });
  };

  const handleIniciar = async () => {
    setEnviant(true);
    setErrorMsg(null);
    try {
      const res = await apiFetch<MeuFitxatgeEstat>("/gestio/control-horari/meu-inici", {
        method: "POST",
      });
      setEstat(res);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "No s'ha pogut iniciar la jornada.");
    } finally {
      setEnviant(false);
    }
  };

  const handleFinalitzar = async () => {
    setEnviant(true);
    setErrorMsg(null);
    try {
      const res = await apiFetch<MeuFitxatgeEstat>("/gestio/control-horari/meu-fi", {
        method: "POST",
      });
      setEstat(res);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "No s'ha pogut finalitzar la jornada.");
    } finally {
      setEnviant(false);
    }
  };

  const activa = Boolean(estat?.jornada_activa);
  const totalHoresAvui =
    Number(estat?.hores_ordinaries || 0) + Number(estat?.hores_extraordinaries || 0);

  return (
    <section
      data-testid="fitxatge-oficina-box"
      className="w-full rounded-xl bg-surface-container-lowest border border-outline-variant/30 px-lg py-md shadow-sm flex flex-col sm:flex-row sm:items-center sm:justify-between gap-md"
    >
      <div className="flex items-center gap-md min-w-0">
        <div
          className={`w-10 h-10 rounded-lg flex items-center justify-center shrink-0 ${
            activa
              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
              : "bg-primary/10 text-primary"
          }`}
        >
          <Clock className="w-5 h-5" />
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="font-body-strong text-sm text-on-surface">
              Fitxatge de Jornada d&apos;Oficina
            </h2>
            {activa ? (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                En curs · {elapsed}
              </span>
            ) : estat?.estat === "COMPLERT" ? (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                Finalitzada ({totalHoresAvui.toFixed(2)} h)
              </span>
            ) : (
              <span className="text-xs text-on-surface-variant">
                {carregant ? "Comprovant estat..." : "Jornada pendent d'iniciar"}
              </span>
            )}
          </div>
          <p className="text-xs text-on-surface-variant mt-0.5">
            {activa
              ? `Inici registrat a les ${formatHora(estat?.hora_inici)} (sense geolocalització GPS).`
              : estat?.estat === "COMPLERT"
              ? `Darrer torn avui: ${formatHora(estat?.hora_inici)} – ${formatHora(estat?.hora_fi)}.`
              : "Registra l'inici i el final de la teva jornada laboral diària (RDL 8/2019)."}
          </p>
          {errorMsg && (
            <p className="text-xs text-error font-medium flex items-center gap-1 mt-1">
              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
              <span>{errorMsg}</span>
            </p>
          )}
        </div>
      </div>

      <div className="flex items-center gap-sm shrink-0">
        {activa ? (
          <button
            type="button"
            data-testid="btn-gestio-final-jornada"
            disabled={enviant || carregant}
            onClick={handleFinalitzar}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-semibold text-xs transition-colors disabled:opacity-50 shadow-sm cursor-pointer"
          >
            <Square className="w-3.5 h-3.5 fill-current" />
            <span>{enviant ? "Tancant..." : "Final Jornada"}</span>
          </button>
        ) : (
          <button
            type="button"
            data-testid="btn-gestio-inici-jornada"
            disabled={enviant || carregant}
            onClick={handleIniciar}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary hover:opacity-90 text-on-primary font-semibold text-xs transition-opacity disabled:opacity-50 shadow-sm cursor-pointer"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            <span>{enviant ? "Registrant..." : "Inici Jornada"}</span>
          </button>
        )}
      </div>
    </section>
  );
}
