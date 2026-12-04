"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Calendar as CalendarIcon,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  Filter,
  MapPin,
  Building2,
  ShieldAlert,
  Users,
  X,
} from "lucide-react";
import { apiFetch, extractTenantId, getApiBaseUrl, getAuthToken } from "@/lib/api";
import { useGestio } from "@/lib/gestio-context";

interface TreballadorItem {
  id: string;
  nom_complet: string;
  rol: string;
  estat: string;
}

interface RegistreItem {
  id: string;
  usuari_id: string;
  usuari_nom: string;
  usuari_rol: string;
  data_jornada: string;
  hora_inici: string | null;
  hora_fi: string | null;
  estat: string;
  origen: "OFICINA" | "GPS_CAMP";
  geolocalitzacio_inici?: string | null;
  geolocalitzacio_fi?: string | null;
  hores_ordinaries: number;
  hores_extraordinaries: number;
  hores_totals: number;
  tancament_automatic: boolean;
  motiu_incidencia?: string | null;
}

interface DiaCalendari {
  data: string;
  total_registres: number;
  total_hores: number;
  en_curs: number;
  treballadors: string[];
}

interface ResumMensual {
  total_treballadors: number;
  total_registres: number;
  total_hores_ordinaries: number;
  total_hores_extraordinaries: number;
  total_hores: number;
}

interface ControlHorariResponse {
  mes: string;
  rols_disponibles: string[];
  treballadors: TreballadorItem[];
  registres: RegistreItem[];
  calendari: DiaCalendari[];
  resum: ResumMensual;
}

const ROL_LABELS: Record<string, string> = {
  BOSS: "Boss / Gerència",
  SECRETARIA: "Secretaria",
  ENGINYER: "Enginyeria",
  COMPTABILITAT: "Comptabilitat",
  CAP_DE_COLLA: "Cap de Colla",
  OPERARI: "Operari de Camp",
};

const DIES_SETMANA = ["Dl", "Dt", "Dc", "Dj", "Dv", "Ds", "Dg"];

function getCurrentMonthISO(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function shiftMonthISO(mes: string, delta: number): string {
  const [y, m] = mes.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function formatMonthTitle(mes: string): string {
  const [y, m] = mes.split("-").map(Number);
  const d = new Date(y, m - 1, 1);
  return d.toLocaleDateString("ca-ES", { month: "long", year: "numeric" });
}

function formatHoraLocal(iso?: string | null): string {
  if (!iso) return "--:--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(11, 16);
  return d.toLocaleTimeString("ca-ES", { hour: "2-digit", minute: "2-digit" });
}

export default function ControlHorariPage() {
  const { rolActiu } = useGestio();
  const rolUpper = (rolActiu || "").toUpperCase();
  const tePermis = rolUpper === "BOSS" || rolUpper === "SECRETARIA" || rolUpper === "SUPERADMIN";

  const [mes, setMes] = useState<string>(getCurrentMonthISO);
  const [filtreRol, setFiltreRol] = useState<string>("TOTS");
  const [filtreUsuariId, setFiltreUsuariId] = useState<string>("");
  const [diaSeleccionat, setDiaSeleccionat] = useState<string | null>(null);

  const [dades, setDades] = useState<ControlHorariResponse | null>(null);
  const [carregant, setCarregant] = useState<boolean>(true);
  const [exportantPdf, setExportantPdf] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const carregarRegistres = useCallback(async () => {
    if (!tePermis) return;
    setCarregant(true);
    setErrorMsg(null);
    try {
      const params = new URLSearchParams({ mes });
      if (filtreRol && filtreRol !== "TOTS") params.set("rol", filtreRol);
      if (filtreUsuariId) params.set("usuari_id", filtreUsuariId);

      const res = await apiFetch<ControlHorariResponse>(
        `/gestio/control-horari/registres?${params.toString()}`
      );
      setDades(res);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof Error ? err.message : "No s'han pogut carregar els registres de control horari."
      );
      setDades(null);
    } finally {
      setCarregant(false);
    }
  }, [mes, filtreRol, filtreUsuariId, tePermis]);

  useEffect(() => {
    void carregarRegistres();
  }, [carregarRegistres]);

  // Quan canvia el rol, resetejar usuari si no pertany al rol seleccionat
  const treballadorsFiltratsPerRol = useMemo(() => {
    const tots = dades?.treballadors || [];
    if (filtreRol === "TOTS") return tots;
    return tots.filter((t) => t.rol === filtreRol);
  }, [dades?.treballadors, filtreRol]);

  useEffect(() => {
    if (
      filtreUsuariId &&
      treballadorsFiltratsPerRol.length > 0 &&
      !treballadorsFiltratsPerRol.some((t) => t.id === filtreUsuariId)
    ) {
      setFiltreUsuariId("");
    }
  }, [filtreRol, filtreUsuariId, treballadorsFiltratsPerRol]);

  const calendariMap = useMemo(() => {
    const m = new Map<string, DiaCalendari>();
    for (const item of dades?.calendari || []) {
      m.set(item.data, item);
    }
    return m;
  }, [dades?.calendari]);

  const diesDelMes = useMemo(() => {
    const [y, m] = mes.split("-").map(Number);
    const primerDia = new Date(y, m - 1, 1);
    const totalDies = new Date(y, m, 0).getDate();
    // Dilluns = 0 ... Diumenge = 6
    const offsetInici = (primerDia.getDay() + 6) % 7;
    const cells: Array<{ data: string | null; diaNum: number | null }> = [];
    for (let i = 0; i < offsetInici; i++) {
      cells.push({ data: null, diaNum: null });
    }
    for (let d = 1; d <= totalDies; d++) {
      cells.push({
        data: `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`,
        diaNum: d,
      });
    }
    return cells;
  }, [mes]);

  const registresVisibles = useMemo(() => {
    const tots = dades?.registres || [];
    if (!diaSeleccionat) return tots;
    return tots.filter((r) => r.data_jornada === diaSeleccionat);
  }, [dades?.registres, diaSeleccionat]);

  const handleExportarPdf = async () => {
    setExportantPdf(true);
    try {
      const params = new URLSearchParams({ mes });
      if (filtreRol && filtreRol !== "TOTS") params.set("rol", filtreRol);
      if (filtreUsuariId) params.set("usuari_id", filtreUsuariId);

      const token = getAuthToken();
      const tenantId = extractTenantId();
      const baseUrl = getApiBaseUrl();
      const resp = await fetch(`${baseUrl}/gestio/control-horari/export-pdf?${params.toString()}`, {
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(tenantId ? { "X-Empresa-ID": tenantId, "X-Tenant-ID": tenantId } : {}),
        },
        credentials: "include",
      });
      if (!resp.ok) {
        throw new Error(`Error exportant PDF (HTTP ${resp.status})`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `control_horari_${mes}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Error generant el PDF mensual.");
    } finally {
      setExportantPdf(false);
    }
  };

  if (!tePermis) {
    return (
      <div className="max-w-lg mx-auto my-16 p-8 rounded-2xl bg-surface-container-lowest border border-rose-200 dark:border-rose-900 text-center space-y-3">
        <ShieldAlert className="w-10 h-10 text-rose-500 mx-auto" />
        <h1 className="text-lg font-bold text-on-surface">
          Accés restringit al Control Horari
        </h1>
        <p className="text-sm text-on-surface-variant">
          Aquest registre global de jornada laboral (RDL 8/2019) està reservat exclusivament als rols de <strong>Boss</strong> i <strong>Secretaria</strong>.
        </p>
      </div>
    );
  }

  const rolsPills = ["TOTS", ...(dades?.rols_disponibles || [])];

  return (
    <div className="flex flex-col w-full gap-lg">
      {/* Capçalera i accions principals */}
      <header className="flex flex-col md:flex-row md:items-end justify-between gap-md">
        <div>
          <h1 className="font-display-lg text-2xl font-bold text-primary tracking-tight">
            Control Horari de la Plantilla
          </h1>
          <p className="text-sm text-on-surface-variant mt-1">
            Registre oficial de jornada de tots els treballadors de l&apos;empresa (oficina i camp), filtrat per rol i nom.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {/* Selector de mes */}
          <div className="inline-flex items-center rounded-lg bg-surface-container-lowest border border-outline-variant/30 p-1 shadow-sm">
            <button
              type="button"
              onClick={() => {
                setMes((prev) => shiftMonthISO(prev, -1));
                setDiaSeleccionat(null);
              }}
              aria-label="Mes anterior"
              className="p-1.5 rounded-md hover:bg-surface-container-high text-on-surface cursor-pointer"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <input
              type="month"
              value={mes}
              onChange={(e) => {
                if (e.target.value) {
                  setMes(e.target.value);
                  setDiaSeleccionat(null);
                }
              }}
              className="px-2 py-1 text-sm font-semibold bg-transparent text-on-surface outline-none cursor-pointer"
            />
            <button
              type="button"
              onClick={() => {
                setMes((prev) => shiftMonthISO(prev, 1));
                setDiaSeleccionat(null);
              }}
              aria-label="Mes següent"
              className="p-1.5 rounded-md hover:bg-surface-container-high text-on-surface cursor-pointer"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={handleExportarPdf}
            disabled={exportantPdf}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary hover:opacity-90 text-on-primary text-xs font-semibold shadow-sm transition-opacity disabled:opacity-50 cursor-pointer"
          >
            <Download className="w-4 h-4" />
            <span>{exportantPdf ? "Generant PDF..." : "Exportar PDF del mes"}</span>
          </button>
        </div>
      </header>

      {/* Filtres per Rol i Nom */}
      <section className="rounded-xl bg-surface-container-lowest border border-outline-variant/30 p-md shadow-sm flex flex-col lg:flex-row lg:items-center justify-between gap-md">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-on-surface-variant mr-1">
            <Filter className="w-3.5 h-3.5" />
            Rol:
          </span>
          {rolsPills.map((r) => {
            const active = filtreRol === r;
            return (
              <button
                key={r}
                type="button"
                onClick={() => {
                  setFiltreRol(r);
                  setDiaSeleccionat(null);
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                  active
                    ? "bg-primary text-on-primary shadow-sm"
                    : "bg-surface-container-low text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface"
                }`}
              >
                {r === "TOTS" ? "Tots els rols" : ROL_LABELS[r] || r}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <Users className="w-4 h-4 text-on-surface-variant" />
          <select
            aria-label="Filtrar per treballador"
            value={filtreUsuariId}
            onChange={(e) => {
              setFiltreUsuariId(e.target.value);
              setDiaSeleccionat(null);
            }}
            className="px-3 py-1.5 rounded-lg bg-surface-container-low border border-outline-variant/30 text-xs font-medium text-on-surface outline-none min-w-[220px]"
          >
            <option value="">
              Tots els treballadors ({treballadorsFiltratsPerRol.length})
            </option>
            {treballadorsFiltratsPerRol.map((t) => (
              <option key={t.id} value={t.id}>
                {t.nom_complet} ({ROL_LABELS[t.rol] || t.rol})
              </option>
            ))}
          </select>
        </div>
      </section>

      {errorMsg && (
        <div className="p-3 rounded-lg bg-error-container/30 border border-error text-error text-xs font-medium">
          {errorMsg}
        </div>
      )}

      {/* Resum mensual */}
      <section className="grid grid-cols-2 lg:grid-cols-5 gap-md">
        <div className="p-md rounded-xl bg-surface-container-lowest border border-outline-variant/25">
          <p className="text-xs text-on-surface-variant">Plantilla total</p>
          <p className="text-2xl font-bold text-on-surface mt-1 font-data-tabular">
            {dades?.treballadors.length ?? 0}
          </p>
        </div>
        <div className="p-md rounded-xl bg-surface-container-lowest border border-outline-variant/25">
          <p className="text-xs text-on-surface-variant">Treballadors fitxats</p>
          <p className="text-2xl font-bold text-primary mt-1 font-data-tabular">
            {dades?.resum.total_treballadors ?? 0}
          </p>
        </div>
        <div className="p-md rounded-xl bg-surface-container-lowest border border-outline-variant/25">
          <p className="text-xs text-on-surface-variant">Total fitxatges</p>
          <p className="text-2xl font-bold text-on-surface mt-1 font-data-tabular">
            {dades?.resum.total_registres ?? 0}
          </p>
        </div>
        <div className="p-md rounded-xl bg-surface-container-lowest border border-outline-variant/25">
          <p className="text-xs text-on-surface-variant">Hores ordinàries</p>
          <p className="text-2xl font-bold text-emerald-700 dark:text-emerald-400 mt-1 font-data-tabular">
            {(dades?.resum.total_hores_ordinaries ?? 0).toFixed(2)} h
          </p>
        </div>
        <div className="p-md rounded-xl bg-surface-container-lowest border border-outline-variant/25">
          <p className="text-xs text-on-surface-variant">Hores extraordinàries</p>
          <p className="text-2xl font-bold text-amber-600 dark:text-amber-400 mt-1 font-data-tabular">
            {(dades?.resum.total_hores_extraordinaries ?? 0).toFixed(2)} h
          </p>
        </div>
      </section>

      {/* Calendari mensual interactiu */}
      <section className="rounded-xl bg-surface-container-lowest border border-outline-variant/30 p-md shadow-sm space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <CalendarIcon className="w-4 h-4 text-primary" />
            <h2 className="font-body-strong text-sm text-on-surface capitalize">
              Calendari de registres — {formatMonthTitle(mes)}
            </h2>
          </div>
          {diaSeleccionat && (
            <button
              type="button"
              onClick={() => setDiaSeleccionat(null)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-primary/10 text-primary text-xs font-semibold cursor-pointer"
            >
              <span>Dia: {diaSeleccionat}</span>
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        <div className="grid grid-cols-7 gap-1.5 text-center">
          {DIES_SETMANA.map((d) => (
            <div key={d} className="text-[11px] font-semibold text-on-surface-variant py-1">
              {d}
            </div>
          ))}
          {diesDelMes.map((cell, idx) => {
            if (!cell.data) {
              return <div key={`empty-${idx}`} className="h-16 rounded-lg bg-surface-container-low/40" />;
            }
            const info = calendariMap.get(cell.data);
            const isSelected = diaSeleccionat === cell.data;
            return (
              <button
                key={cell.data}
                type="button"
                onClick={() => setDiaSeleccionat(isSelected ? null : cell.data)}
                className={`h-16 p-1.5 rounded-lg border text-left flex flex-col justify-between transition-colors cursor-pointer ${
                  isSelected
                    ? "border-primary bg-primary/10"
                    : info
                    ? "border-outline-variant/30 bg-surface-container-low/70 hover:border-primary/60"
                    : "border-outline-variant/15 bg-transparent hover:bg-surface-container-low/40"
                }`}
              >
                <div className="flex items-center justify-between w-full">
                  <span className="text-xs font-semibold text-on-surface">{cell.diaNum}</span>
                  {info && info.en_curs > 0 && (
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" title="Jornada en curs" />
                  )}
                </div>
                {info ? (
                  <div className="space-y-0.5">
                    <div className="text-[10px] font-bold text-primary truncate">
                      {info.total_registres} {info.total_registres === 1 ? "fitxatge" : "fitxatges"}
                    </div>
                    <div className="text-[10px] text-on-surface-variant font-mono">
                      {info.total_hores.toFixed(1)} h
                    </div>
                  </div>
                ) : (
                  <span className="text-[10px] text-outline/60">—</span>
                )}
              </button>
            );
          })}
        </div>
      </section>

      {/* Taula detallada de registres */}
      <section className="rounded-xl bg-surface-container-lowest border border-outline-variant/30 shadow-sm overflow-hidden">
        <div className="px-lg py-md border-b border-outline-variant/20 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Clock className="w-4 h-4 text-primary" />
            <h2 className="font-body-strong text-sm text-on-surface">
              Detall de fitxatges {diaSeleccionat ? `del ${diaSeleccionat}` : `de ${formatMonthTitle(mes)}`}
            </h2>
          </div>
          <span className="text-xs text-on-surface-variant">
            {registresVisibles.length} registres
          </span>
        </div>

        {carregant ? (
          <div className="p-10 text-center text-sm text-on-surface-variant">
            Carregant registres de control horari...
          </div>
        ) : registresVisibles.length === 0 ? (
          <div className="p-10 text-center text-sm text-on-surface-variant">
            Sense registres de jornada per al període i filtres seleccionats.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-surface-container-high/50 border-b border-outline-variant/25 text-on-surface-variant">
                  <th className="px-4 py-3 font-semibold">Data</th>
                  <th className="px-4 py-3 font-semibold">Treballador</th>
                  <th className="px-4 py-3 font-semibold">Rol</th>
                  <th className="px-4 py-3 font-semibold text-center">Entrada</th>
                  <th className="px-4 py-3 font-semibold text-center">Sortida</th>
                  <th className="px-4 py-3 font-semibold text-right">H. Ord.</th>
                  <th className="px-4 py-3 font-semibold text-right">H. Ext.</th>
                  <th className="px-4 py-3 font-semibold text-right">Total</th>
                  <th className="px-4 py-3 font-semibold text-center">Origen</th>
                  <th className="px-4 py-3 font-semibold text-center">Estat</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant/15">
                {registresVisibles.map((r) => (
                  <tr key={r.id} className="hover:bg-surface-container-low/50">
                    <td className="px-4 py-3 font-mono font-semibold text-on-surface">
                      {r.data_jornada}
                    </td>
                    <td className="px-4 py-3 font-semibold text-on-surface">
                      {r.usuari_nom}
                    </td>
                    <td className="px-4 py-3">
                      <span className="px-2 py-0.5 rounded-md bg-surface-container-high text-on-surface-variant font-medium">
                        {ROL_LABELS[r.usuari_rol] || r.usuari_rol}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-center text-on-surface">
                      {formatHoraLocal(r.hora_inici)}
                    </td>
                    <td className="px-4 py-3 font-mono text-center text-on-surface">
                      {r.hora_fi ? formatHoraLocal(r.hora_fi) : "En curs"}
                    </td>
                    <td className="px-4 py-3 font-mono text-right text-on-surface">
                      {r.hores_ordinaries.toFixed(2)} h
                    </td>
                    <td className="px-4 py-3 font-mono text-right text-amber-600 dark:text-amber-400">
                      {r.hores_extraordinaries.toFixed(2)} h
                    </td>
                    <td className="px-4 py-3 font-mono font-bold text-right text-primary">
                      {r.hores_totals.toFixed(2)} h
                    </td>
                    <td className="px-4 py-3 text-center">
                      {r.origen === "GPS_CAMP" ? (
                        <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400 font-medium">
                          <MapPin className="w-3 h-3" /> Camp GPS
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-sky-700 dark:text-sky-400 font-medium">
                          <Building2 className="w-3 h-3" /> Oficina
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-center">
                      <span
                        className={`px-2 py-0.5 rounded-full font-semibold text-[11px] ${
                          r.estat === "EN_CURS"
                            ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300"
                            : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                        }`}
                      >
                        {r.estat === "EN_CURS" ? "En curs" : "Complert"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
