"use client";

import React, { useState, useEffect, useRef, Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  Factory,
  ShieldAlert,
  ShieldCheck,
  AlertTriangle,
  PhoneCall,
  PlusCircle,
  RefreshCw,
  Search,
  CreditCard,
  X,
  Eye,
  Edit3,
  CheckCircle2,
  HardHat,
  FileText,
  RotateCcw,
  MessageSquare,
  Sparkles,
  Trash2,
  ExternalLink,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useGestio } from "@/lib/gestio-context";
import ProveidorFitxa360Drawer, {
  type ProveidorSummary,
} from "@/components/gestio/ProveidorFitxa360Drawer";
import ProveidorFormModal, {
  type ProveidorFormInitial,
} from "@/components/gestio/ProveidorFormModal";

const fmtEur = (val: number | null | undefined) => {
  if (val === null || val === undefined) return "—";
  return new Intl.NumberFormat("ca-ES", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 2,
  }).format(val);
};

const fmtDate = (iso: string | null | undefined) => {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString("ca-ES", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    });
  } catch {
    return iso;
  }
};

function GestioProveidorsContent() {
  const { rolActiu } = useGestio();
  const isEnginyer = rolActiu === "ENGINYER";
  const searchParams = useSearchParams();

  const [proveidors, setProveidors] = useState<ProveidorSummary[]>([]);
  const [carregant, setCarregant] = useState<boolean>(true);
  const [cerca, setCerca] = useState<string>("");
  const [filtreEspecialitat, setFiltreEspecialitat] = useState<string>("TOTS");
  const [filtreEstat, setFiltreEstat] = useState<string>("TOTS");

  // Fitxa 360° Drawer
  const [fitxa360Id, setFitxa360Id] = useState<string | null>(null);
  const [fitxa360Tab, setFitxa360Tab] = useState<
    "resum" | "documents" | "devolucions" | "notes" | "cae"
  >("resum");

  // Modal Unificat Alta / Edició / Revisió OCR
  const [formOpen, setFormOpen] = useState<boolean>(false);
  const [formMode, setFormMode] = useState<"create" | "edit" | "review">("create");
  const [formProv, setFormProv] = useState<ProveidorSummary | null>(null);
  const [formInitial, setFormInitial] = useState<ProveidorFormInitial | null>(null);

  // OCR Alta Màgica
  const [hasCopilotIa, setHasCopilotIa] = useState<boolean>(true);
  const [ocrLoading, setOcrLoading] = useState<boolean>(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Modals Frau BEC / Canvi IBAN
  const [modalBecObert, setModalBecObert] = useState<boolean>(false);
  const [provSeleccionatBec, setProvSeleccionatBec] = useState<ProveidorSummary | null>(null);
  const [trucadaFeta, setTrucadaFeta] = useState<boolean>(false);
  const [personaContactada, setPersonaContactada] = useState<string>("");
  const [observacionsBec, setObservacionsBec] = useState<string>("");

  const [modalSolicitudBecObert, setModalSolicitudBecObert] = useState<boolean>(false);
  const [provSolicitudBec, setProvSolicitudBec] = useState<ProveidorSummary | null>(null);
  const [nouIbanInput, setNouIbanInput] = useState<string>("");

  // Modal confirmació eliminació de proveïdor (només si 0 factures)
  const [provAEliminar, setProvAEliminar] = useState<ProveidorSummary | null>(null);
  const [eliminantProv, setEliminantProv] = useState<boolean>(false);

  const fetchProveidors = async () => {
    setCarregant(true);
    try {
      const data = await apiFetch<ProveidorSummary[]>("/gestio/proveidors");
      if (data) {
        setProveidors(data);
      }
    } catch {
      // Backend offline en fase de build
    } finally {
      setCarregant(false);
    }
  };

  const processFileOcr = async (file: File) => {
    setOcrLoading(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const data = await apiFetch<any>("/gestio/proveidors/ocr-draft", {
        method: "POST",
        body: formData,
      });
      if (data) {
        setFormMode("create");
        setFormProv(null);
        setFormInitial({
          nif: data.nif || "",
          rao_social: data.rao_social || "",
          nom_comercial: data.nom_comercial || "",
          email: data.email || "",
          telefon: data.telefon || "",
          web: data.web || "",
          adreca_fiscal: data.adreca || "",
          codi_postal: data.codi_postal || "",
          poblacio: data.poblacio || "",
          provincia: data.provincia || "",
          persona_contacte: data.persona_contacte || "",
          iban: isEnginyer ? "" : data.iban || "",
        });
        setFormOpen(true);
      }
    } catch (err: any) {
      alert("Error processant OCR del Proveïdor: " + (err?.message || err));
    } finally {
      setOcrLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleOcrUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) await processFileOcr(file);
  };

  useEffect(() => {
    fetchProveidors();
    apiFetch<any>("/gestio/configuracio/empresa")
      .then((c) => {
        if (c && c.feature_copilot_ia === false) setHasCopilotIa(false);
      })
      .catch(() => {});

    const handleGlobalDragOver = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
    };
    const handleGlobalDrop = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const droppedFile = e.dataTransfer?.files?.[0];
      if (droppedFile) processFileOcr(droppedFile);
    };

    window.addEventListener("dragover", handleGlobalDragOver);
    window.addEventListener("drop", handleGlobalDrop);
    return () => {
      window.removeEventListener("dragover", handleGlobalDragOver);
      window.removeEventListener("drop", handleGlobalDrop);
    };
  }, [rolActiu]);

  // Obrir Fitxa 360° automàticament si ve `?id=<uuid>` des de Spotlight o Copilot
  useEffect(() => {
    const idParam = searchParams.get("id");
    if (idParam) {
      setFitxa360Tab("resum");
      setFitxa360Id(idParam);
    }
  }, [searchParams]);

  const handleReportarCanviIban = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!provSolicitudBec || !nouIbanInput.trim()) return;
    try {
      await apiFetch("/gestio/proveidors/canvi-iban", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          proveidor_id: provSolicitudBec.id,
          nou_iban: nouIbanInput.trim(),
          origen_deteccio: "SOL_LICITUD_CANVI_MANUAL",
        }),
      });
      setModalSolicitudBecObert(false);
      setProvSolicitudBec(null);
      setNouIbanInput("");
      await fetchProveidors();
    } catch (err: any) {
      alert(err?.message || "Error registrant sol·licitud de canvi d'IBAN");
    }
  };

  const handleAutoritzarCanviIban = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!provSeleccionatBec || !trucadaFeta) return;
    try {
      await apiFetch("/gestio/proveidors/autoritzar-canvi-iban", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          proveidor_id: provSeleccionatBec.id,
          verificacio_telefonica_feta: true,
          persona_contactada: personaContactada.trim(),
          observacions: observacionsBec.trim() || null,
        }),
      });
      setModalBecObert(false);
      setProvSeleccionatBec(null);
      setPersonaContactada("");
      setObservacionsBec("");
      await fetchProveidors();
    } catch (err: any) {
      alert(err?.message || "Error autoritzant el canvi d'IBAN");
    }
  };

  const obrirFitxa360 = (
    p: ProveidorSummary,
    tab: "resum" | "documents" | "devolucions" | "notes" | "cae" = "resum"
  ) => {
    setFitxa360Tab(tab);
    setFitxa360Id(p.id);
  };

  const obrirRevisio = (p: ProveidorSummary) => {
    setFormMode("review");
    setFormProv(p);
    setFormInitial(null);
    setFormOpen(true);
  };

  const obrirEdicio = (p: ProveidorSummary) => {
    setFormMode("edit");
    setFormProv(p);
    setFormInitial(null);
    setFormOpen(true);
  };

  const handleConfirmarEliminacio = async () => {
    if (!provAEliminar) return;
    setEliminantProv(true);
    try {
      await apiFetch(`/gestio/proveidors/${provAEliminar.id}`, {
        method: "DELETE",
      });
      if (fitxa360Id === provAEliminar.id) setFitxa360Id(null);
      if (formProv?.id === provAEliminar.id) setFormOpen(false);
      setProvAEliminar(null);
      await fetchProveidors();
    } catch (err: any) {
      alert(err?.message || "No s'ha pogut eliminar el proveïdor.");
    } finally {
      setEliminantProv(false);
    }
  };

  // Filtres
  const proveidorsFiltrats = proveidors.filter((p) => {
    if (filtreEspecialitat !== "TOTS" && p.especialitat !== filtreEspecialitat) return false;
    if (filtreEstat === "PENDENT_REVISIO" && !p.pendent_revisio) return false;
    if (filtreEstat === "BLOQUEIG_BEC" && !p.bloqueig_bec) return false;
    if (
      filtreEstat === "CADUCAT_CAE" &&
      !["CADUCAT", "CRITIC", "URGENT"].includes(p.estat_cae)
    )
      return false;
    if (filtreEstat === "INACTIUS" && p.actiu) return false;

    if (!cerca.trim()) return true;
    const q = cerca.trim().toLowerCase();
    return (
      p.codi.toLowerCase().includes(q) ||
      p.rao_social.toLowerCase().includes(q) ||
      (p.nom_comercial || "").toLowerCase().includes(q) ||
      p.nif.toLowerCase().includes(q) ||
      (p.poblacio || "").toLowerCase().includes(q) ||
      (p.persona_contacte || "").toLowerCase().includes(q) ||
      p.especialitat.toLowerCase().includes(q)
    );
  });

  // Agregats reals (Zero Mock Data)
  const proveidorsPendentsRevisio = proveidors.filter((p) => p.pendent_revisio);
  const proveidorsAmbBloqueigBec = proveidors.filter((p) => p.bloqueig_bec);
  const subcontractesCaducades = proveidors.filter(
    (p) => p.especialitat === "SUBCONTRACTA" && p.estat_cae === "CADUCAT"
  );
  const caeEnVigorCount = proveidors.filter((p) => p.estat_cae === "EN_VIGOR").length;
  const caeAlertaCount = proveidors.filter((p) =>
    ["CADUCAT", "CRITIC", "URGENT"].includes(p.estat_cae)
  ).length;

  const gastoMesGlobal = proveidors.reduce((acc, p) => acc + (p.gasto_mensual_eur || 0), 0);
  const gastoAnyGlobal = proveidors.reduce((acc, p) => acc + (p.gasto_anual_eur || 0), 0);
  const gastoTotalGlobal = proveidors.reduce((acc, p) => acc + (p.gasto_total_eur || 0), 0);
  const pendentPagamentGlobal = proveidors.reduce(
    (acc, p) => acc + (p.pendent_pagament_eur || 0),
    0
  );
  const albaransPendentsGlobal = proveidors.reduce(
    (acc, p) => acc + (p.albarans_pendents_facturar_eur || 0),
    0
  );

  return (
    <div className="flex-1 p-6 space-y-6 overflow-y-auto bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 font-sans transition-colors">
      {/* CAPÇALERA */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-slate-200 dark:border-slate-800">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900 dark:text-white flex items-center gap-2.5">
            <Factory className="w-5 h-5 text-primary" />
            <span>Proveïdors, CAE i compres</span>
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
            Directori 360° de proveïdors, revisió d&apos;altes OCR, comptabilitat de compres, devolucions, documentació CAE (RD 171/2004) i prevenció antifrau BEC
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={fetchProveidors}
            disabled={carregant}
            className="px-3 py-2 rounded-lg bg-white dark:bg-slate-900 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-200 text-xs font-semibold flex items-center gap-1.5 border border-slate-300 dark:border-slate-700 shadow-sm transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${carregant ? "animate-spin text-primary" : ""}`} />
            <span>Refrescar</span>
          </button>

          <input
            ref={fileInputRef}
            type="file"
            className="hidden"
            accept="image/*,.pdf,application/pdf"
            onChange={handleOcrUpload}
          />
          {hasCopilotIa && (
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={ocrLoading}
              className="px-3.5 py-2 rounded-lg bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 hover:opacity-90 text-xs font-semibold flex items-center gap-1.5 shadow-sm transition-opacity disabled:opacity-50"
              title="Pujar o arrossegar una targeta fiscal o factura per extreure dades amb OCR"
            >
              <Sparkles className={`w-3.5 h-3.5 ${ocrLoading ? "animate-spin" : ""}`} />
              <span>{ocrLoading ? "Llegint OCR..." : "Alta amb OCR"}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setFormMode("create");
              setFormProv(null);
              setFormInitial(null);
              setFormOpen(true);
            }}
            className="px-4 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 text-xs font-semibold flex items-center gap-1.5 shadow-sm transition-opacity"
          >
            <PlusCircle className="w-4 h-4" />
            <span>Nou proveïdor</span>
          </button>
        </div>
      </div>

      {/* BANNERS D'ALERTA REALS */}
      {proveidorsAmbBloqueigBec.length > 0 && (
        <div className="p-4 rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-300 dark:border-rose-800 flex flex-wrap items-center justify-between gap-4 text-rose-950 dark:text-rose-200 text-xs shadow-sm">
          <div className="flex items-center gap-3">
            <ShieldAlert className="w-5 h-5 text-rose-600 dark:text-rose-400 shrink-0" />
            <div>
              <p className="font-bold text-sm">
                Alerta antifrau BEC: canvi d&apos;IBAN pendent d&apos;autorització ({proveidorsAmbBloqueigBec.length} proveïdor(s))
              </p>
              <p className="text-rose-800 dark:text-rose-300 mt-0.5">
                Pagaments bloquejats de forma atòmica fins contrast telefònic i signatura SIF per Direcció.
              </p>
            </div>
          </div>
          {rolActiu === "BOSS" ? (
            <button
              type="button"
              onClick={() => {
                setProvSeleccionatBec(proveidorsAmbBloqueigBec[0]);
                setTrucadaFeta(false);
                setModalBecObert(true);
              }}
              className="px-3.5 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-semibold shadow-sm"
            >
              Auditar i desbloquejar
            </button>
          ) : (
            <span className="px-3 py-1 rounded-lg bg-rose-100 dark:bg-rose-900/50 text-rose-800 dark:text-rose-200 font-semibold">
              Resolució exclusiva Direcció (Boss)
            </span>
          )}
        </div>
      )}

      {proveidorsPendentsRevisio.length > 0 && (
        <div className="p-4 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-800 flex flex-wrap items-center justify-between gap-4 text-amber-950 dark:text-amber-100 text-xs shadow-sm">
          <div className="flex items-center gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-600 dark:text-amber-400 shrink-0" />
            <div>
              <p className="font-bold">
                {proveidorsPendentsRevisio.length} proveïdor(s) creats des d&apos;OCR Magatzem pendents de revisar
              </p>
              <p className="text-amber-800 dark:text-amber-300 mt-0.5">
                Completa les dades fiscals, de contacte i condicions de pagament o fusiona&apos;ls amb un proveïdor ja existent.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() =>
                setFiltreEstat((prev) => (prev === "PENDENT_REVISIO" ? "TOTS" : "PENDENT_REVISIO"))
              }
              className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-900 border border-amber-300 dark:border-amber-700 text-amber-900 dark:text-amber-200 font-semibold hover:bg-amber-100/60"
            >
              {filtreEstat === "PENDENT_REVISIO" ? "Mostrar tots" : `Filtrar pendents (${proveidorsPendentsRevisio.length})`}
            </button>
            <button
              type="button"
              onClick={() => obrirRevisio(proveidorsPendentsRevisio[0])}
              className="px-3.5 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold shadow-sm"
            >
              Revisar primer pendent
            </button>
          </div>
        </div>
      )}

      {subcontractesCaducades.length > 0 && (
        <div className="p-3.5 rounded-xl bg-rose-50/70 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 flex flex-wrap items-center justify-between gap-3 text-rose-900 dark:text-rose-200 text-xs">
          <div className="flex items-center gap-2.5">
            <HardHat className="w-4 h-4 text-rose-600 shrink-0" />
            <span>
              <strong>Alerta legal CAE (RD 171/2004):</strong> {subcontractesCaducades.length} subcontracta(es) tenen la pòlissa RC o certificats caducats (assignació d&apos;obra bloquejada).
            </span>
          </div>
          <button
            type="button"
            onClick={() => obrirFitxa360(subcontractesCaducades[0], "cae")}
            className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-semibold"
          >
            Veure expedient i alternatives
          </button>
        </div>
      )}

      {/* INDICADORS EXECUTIUS (NOMÉS QUAN HI HA PROVEÏDORS) */}
      {proveidors.length > 0 && (
        <div className={`grid grid-cols-2 ${isEnginyer ? "md:grid-cols-2" : "lg:grid-cols-4"} gap-3`}>
          <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
            <p className="text-xs text-slate-500 dark:text-slate-400">Directori de proveïdors</p>
            <div className="flex items-baseline justify-between mt-1">
              <span className="text-2xl font-bold font-mono tabular-nums text-slate-900 dark:text-white">
                {proveidors.length}
              </span>
              {proveidorsPendentsRevisio.length > 0 ? (
                <span className="text-xs font-semibold text-amber-600 dark:text-amber-400">
                  {proveidorsPendentsRevisio.length} per revisar
                </span>
              ) : (
                <span className="text-xs text-emerald-600 dark:text-emerald-400 font-medium">
                  Tots validats
                </span>
              )}
            </div>
          </div>

          <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
            <p className="text-xs text-slate-500 dark:text-slate-400">Compliment documental CAE</p>
            <div className="flex items-baseline justify-between mt-1">
              <span className="text-2xl font-bold font-mono tabular-nums text-slate-900 dark:text-white">
                {caeEnVigorCount}
              </span>
              <span
                className={`text-xs font-semibold ${
                  caeAlertaCount > 0 ? "text-rose-600 dark:text-rose-400" : "text-slate-500"
                }`}
              >
                {caeAlertaCount > 0 ? `${caeAlertaCount} alerta / caducat` : "Sense caducitats"}
              </span>
            </div>
          </div>

          {!isEnginyer && (
            <>
              <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
                <p className="text-xs text-slate-500 dark:text-slate-400">Despesa mes actual / anual</p>
                <p className="text-xl font-bold font-mono tabular-nums text-slate-900 dark:text-white mt-1">
                  {fmtEur(gastoMesGlobal)}
                </p>
                <p className="text-[11px] font-mono text-slate-500 mt-0.5">
                  Any en curs: {fmtEur(gastoAnyGlobal)}
                </p>
              </div>

              <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Volum total i pendent pagament
                  </p>
                  <Link
                    href="/gestio/comptabilitat?tab=PROVEIDORS"
                    className="text-[10px] font-semibold text-primary hover:underline inline-flex items-center gap-0.5 shrink-0"
                  >
                    Comptabilitat
                    <ExternalLink className="w-2.5 h-2.5" />
                  </Link>
                </div>
                <p className="text-xl font-bold font-mono tabular-nums text-primary mt-1">
                  {fmtEur(gastoTotalGlobal)}
                </p>
                <p className="text-[11px] font-mono text-slate-500 mt-0.5">
                  Pendent factures: <strong className={pendentPagamentGlobal > 0 ? "text-amber-600 dark:text-amber-400" : ""}>{fmtEur(pendentPagamentGlobal)}</strong>
                </p>
                <p className="text-[10px] font-mono text-slate-400 mt-0.5">
                  Albarans sense factura: {fmtEur(albaransPendentsGlobal)}
                </p>
              </div>
            </>
          )}
        </div>
      )}

      {/* BARRA DE CERCA I FILTRES */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
        <div className="flex items-center gap-2 flex-1 min-w-[220px] max-w-md">
          <Search className="w-4 h-4 text-slate-400 shrink-0" />
          <input
            type="text"
            disabled={proveidors.length === 0}
            placeholder={
              proveidors.length === 0
                ? "Cercador deshabilitat (sense registres)"
                : "Cercar per codi, raó social, nom comercial, NIF, població o contacte..."
            }
            value={cerca}
            onChange={(e) => setCerca(e.target.value)}
            className="w-full text-xs bg-transparent border-none focus:outline-none text-slate-900 dark:text-slate-100 placeholder:text-slate-400 disabled:opacity-50"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={filtreEspecialitat}
            onChange={(e) => setFiltreEspecialitat(e.target.value)}
            className="text-xs bg-slate-100 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-700 dark:text-slate-300 focus:outline-none"
          >
            <option value="TOTS">Totes les especialitats</option>
            <option value="MATERIALS">Materials</option>
            <option value="MAQUINARIA">Maquinària i lloguer</option>
            <option value="SUBCONTRACTA">Subcontractes (CAE)</option>
            <option value="SERVEIS">Serveis generals</option>
          </select>

          <select
            value={filtreEstat}
            onChange={(e) => setFiltreEstat(e.target.value)}
            className="text-xs bg-slate-100 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-700 dark:text-slate-300 focus:outline-none"
          >
            <option value="TOTS">Tots els estats</option>
            <option value="PENDENT_REVISIO">Pendents de revisar (OCR)</option>
            <option value="BLOQUEIG_BEC">Bloqueig antifrau BEC</option>
            <option value="CADUCAT_CAE">CAE caducat o imminent</option>
            <option value="INACTIUS">Inactius</option>
          </select>
        </div>
      </div>

      {/* TAULA GENERAL O ESTAT BUIT CANÒNIC */}
      {proveidors.length === 0 && !carregant ? (
        <div className="p-12 rounded-2xl border-2 border-dashed border-slate-300 dark:border-slate-800 text-center space-y-4 bg-white dark:bg-slate-900/60 shadow-sm">
          <div className="w-14 h-14 rounded-full bg-primary/10 text-primary flex items-center justify-center mx-auto border border-primary/20">
            <Factory className="w-7 h-7" />
          </div>
          <div className="space-y-1">
            <h3 className="text-base font-bold text-slate-800 dark:text-slate-100">
              No hi ha proveïdors registrats al directori
            </h3>
            <p className="text-xs text-slate-500 max-w-md mx-auto">
              Registra distribuïdors de materials, empreses de lloguer o subcontractes d&apos;obra manualment o mitjançant OCR per gestionar compres, albarans, devolucions i documentació CAE.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setFormMode("create");
              setFormProv(null);
              setFormInitial(null);
              setFormOpen(true);
            }}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-primary text-primary-foreground text-xs font-semibold shadow-sm hover:opacity-90"
          >
            <PlusCircle className="w-4 h-4" />
            <span>Alta manual de proveïdor</span>
          </button>
        </div>
      ) : (
        <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-slate-50 dark:bg-slate-800/80 border-b border-slate-200 dark:border-slate-800 text-[11px] font-semibold text-slate-500 dark:text-slate-400">
                  <th className="p-3.5">Proveïdor i contacte</th>
                  <th className="p-3.5">NIF i fiscal</th>
                  <th className="p-3.5 text-center">Especialitat i CAE</th>
                  <th className="p-3.5">Últim albarà i activitat</th>
                  <th className="p-3.5 text-right">Comptabilitat i IBAN</th>
                  <th className="p-3.5 text-right">Accions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {proveidorsFiltrats.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="p-8 text-center text-slate-500 text-xs">
                      Cap proveïdor coincideix amb els filtres actuals.
                    </td>
                  </tr>
                ) : (
                  proveidorsFiltrats.map((p) => (
                    <tr
                      key={p.id}
                      onClick={() => obrirFitxa360(p, "resum")}
                      className={`cursor-pointer transition-colors ${
                        p.pendent_revisio
                          ? "bg-amber-50/40 dark:bg-amber-950/15 hover:bg-amber-50/80 dark:hover:bg-amber-950/30"
                          : "hover:bg-slate-50 dark:hover:bg-slate-800/40"
                      }`}
                    >
                      {/* Proveïdor */}
                      <td className="p-3.5">
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 font-semibold text-slate-700 dark:text-slate-300">
                              {p.codi}
                            </span>
                            <span className="font-bold text-slate-900 dark:text-white">
                              {p.rao_social}
                            </span>
                            {p.pendent_revisio && (
                              <span
                                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 border border-amber-300 dark:border-amber-800"
                                title={
                                  p.camps_incomplets.length > 0
                                    ? `Falta: ${p.camps_incomplets.join(", ")}`
                                    : "Pendent de revisió OCR"
                                }
                              >
                                <AlertTriangle className="w-3 h-3" />
                                Per revisar ({p.camps_incomplets.length})
                              </span>
                            )}
                            {!p.actiu && (
                              <span className="px-1.5 py-0.5 rounded text-[10px] bg-slate-200 dark:bg-slate-800 text-slate-500 font-semibold">
                                Inactiu
                              </span>
                            )}
                          </div>
                          <p className="text-[11px] text-slate-500">
                            {[p.persona_contacte, p.telefon, p.email, p.poblacio]
                              .filter(Boolean)
                              .join(" · ") || "Sense dades de contacte"}
                          </p>
                        </div>
                      </td>

                      {/* NIF & Fiscal */}
                      <td className="p-3.5">
                        <div className="space-y-1">
                          <span className="font-mono font-semibold text-slate-800 dark:text-slate-200">
                            {p.nif}
                          </span>
                          <div className="flex items-center gap-1 text-[10px]">
                            {p.es_recc && (
                              <span className="px-1.5 py-0.2 rounded bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300 font-semibold">
                                RECC
                              </span>
                            )}
                            {p.aplica_isp_defecte && (
                              <span className="px-1.5 py-0.2 rounded bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300 font-semibold">
                                ISP
                              </span>
                            )}
                          </div>
                        </div>
                      </td>

                      {/* Especialitat & CAE */}
                      <td className="p-3.5 text-center">
                        <div className="inline-flex flex-col items-center gap-1">
                          <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            {p.especialitat}
                          </span>
                          <span
                            className={`text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                              p.estat_cae === "EN_VIGOR"
                                ? "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-400 dark:border-emerald-800"
                                : p.estat_cae === "CADUCAT" || p.estat_cae === "CRITIC"
                                ? "bg-rose-50 text-rose-700 border-rose-300 dark:bg-rose-950/60 dark:text-rose-400 dark:border-rose-800"
                                : p.estat_cae === "URGENT" || p.estat_cae === "AVIS"
                                ? "bg-amber-50 text-amber-700 border-amber-300 dark:bg-amber-950/60 dark:text-amber-400 dark:border-amber-800"
                                : "bg-slate-100 text-slate-500 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700"
                            }`}
                          >
                            {p.estat_cae === "SENSE_DOCUMENTS" ? "Sense CAE" : p.estat_cae}
                            {p.dies_restants_cae !== null
                              ? ` (${p.dies_restants_cae < 0 ? `${Math.abs(p.dies_restants_cae)}d` : `${p.dies_restants_cae}d`})`
                              : ""}
                          </span>
                        </div>
                      </td>

                      {/* Últim albarà i activitat */}
                      <td className="p-3.5">
                        <div className="space-y-1">
                          {p.ultim_albara_num ? (
                            <p className="font-mono text-[11px] font-semibold text-slate-800 dark:text-slate-200 flex items-center gap-1">
                              <FileText className="w-3 h-3 text-slate-400" />
                              #{p.ultim_albara_num}
                              <span className="font-normal text-slate-500">
                                ({fmtDate(p.ultim_albara_data)})
                              </span>
                            </p>
                          ) : (
                            <p className="text-[11px] text-slate-400">Sense albarans</p>
                          )}
                          <div className="flex items-center gap-2.5 text-[11px] text-slate-500">
                            <span>{p.num_albarans} alb.</span>
                            {p.num_devolucions > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-amber-600 dark:text-amber-400 font-medium">
                                <RotateCcw className="w-3 h-3" />
                                {p.num_devolucions} dev.
                              </span>
                            )}
                            {p.num_notes > 0 && (
                              <span className="inline-flex items-center gap-0.5">
                                <MessageSquare className="w-3 h-3" />
                                {p.num_notes}
                              </span>
                            )}
                          </div>
                        </div>
                      </td>

                      {/* Comptabilitat i IBAN */}
                      <td className="p-3.5 text-right">
                        {isEnginyer ? (
                          <span className="text-[11px] text-slate-400 italic">
                            Veto econòmic (Enginyer)
                          </span>
                        ) : (
                          <div className="space-y-1">
                            <p className="font-mono tabular-nums font-bold text-slate-900 dark:text-white">
                              {fmtEur(p.gasto_total_eur)}
                            </p>
                            <p className="text-[10px] font-mono tabular-nums text-slate-500">
                              Mes: {fmtEur(p.gasto_mensual_eur)} · Any: {fmtEur(p.gasto_anual_eur)}
                            </p>
                            <div className="flex items-center justify-end gap-1.5 text-[10px]">
                              <CreditCard className="w-3 h-3 text-slate-400" />
                              <span className="font-mono text-slate-600 dark:text-slate-300">
                                {p.iban_visible}
                              </span>
                              {p.bloqueig_bec && (
                                <span className="px-1.5 py-0.2 rounded bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300 font-bold">
                                  BEC
                                </span>
                              )}
                            </div>
                          </div>
                        )}
                      </td>

                      {/* Accions */}
                      <td
                        className="p-3.5 text-right"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="flex flex-wrap items-center justify-end gap-1.5">
                          {p.pendent_revisio && (
                            <button
                              type="button"
                              onClick={() => obrirRevisio(p)}
                              className="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-[11px] font-semibold flex items-center gap-1 shadow-sm"
                            >
                              <CheckCircle2 className="w-3 h-3" />
                              Revisar
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => obrirFitxa360(p, "resum")}
                            className="px-2.5 py-1 rounded-lg bg-primary/10 hover:bg-primary/20 text-primary text-[11px] font-semibold flex items-center gap-1"
                          >
                            <Eye className="w-3 h-3" />
                            Fitxa 360°
                          </button>
                          <button
                            type="button"
                            onClick={() => obrirEdicio(p)}
                            className="px-2 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 text-[11px] font-semibold border border-slate-200 dark:border-slate-700 flex items-center gap-1"
                          >
                            <Edit3 className="w-3 h-3" />
                            Editar
                          </button>
                          {p.bloqueig_bec && rolActiu === "BOSS" && (
                            <button
                              type="button"
                              onClick={() => {
                                setProvSeleccionatBec(p);
                                setTrucadaFeta(false);
                                setModalBecObert(true);
                              }}
                              className="px-2 py-1 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-[11px] font-semibold flex items-center gap-1"
                            >
                              <ShieldCheck className="w-3 h-3" />
                              Desbloquejar
                            </button>
                          )}
                          {!p.bloqueig_bec && !isEnginyer && (
                            <button
                              type="button"
                              onClick={() => {
                                setProvSolicitudBec(p);
                                setNouIbanInput("");
                                setModalSolicitudBecObert(true);
                              }}
                              className="px-2 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 text-[11px] font-medium border border-slate-200 dark:border-slate-700"
                              title="Sol·licitar canvi d'IBAN subjecte a doble verificació BEC"
                            >
                              Canvi IBAN
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => obrirFitxa360(p, "cae")}
                            className="px-2 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 text-[11px] font-medium border border-slate-200 dark:border-slate-700"
                          >
                            Docs CAE
                          </button>
                          {!isEnginyer && (
                            <button
                              type="button"
                              disabled={(p.num_factures || 0) > 0}
                              onClick={() => setProvAEliminar(p)}
                              title={
                                (p.num_factures || 0) > 0
                                  ? `No es pot eliminar: té ${p.num_factures} factura(es) de proveïdor registrada(es)`
                                  : "Eliminar proveïdor (sense factures registrades)"
                              }
                              className={`px-2 py-1 rounded-lg border text-[11px] font-semibold flex items-center gap-1 transition-colors ${
                                (p.num_factures || 0) > 0
                                  ? "bg-slate-50 dark:bg-slate-900 border-slate-200 dark:border-slate-800 text-slate-300 dark:text-slate-600 cursor-not-allowed"
                                  : "bg-rose-50 dark:bg-rose-950/40 hover:bg-rose-100 dark:hover:bg-rose-950 text-rose-700 dark:text-rose-300 border-rose-200 dark:border-rose-800"
                              }`}
                            >
                              <Trash2 className="w-3 h-3" />
                              {p.pendent_revisio ? "Descartar" : "Esborrar"}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* DRAWER FITXA 360° */}
      <ProveidorFitxa360Drawer
        proveidorId={fitxa360Id}
        rolActiu={rolActiu}
        initialTab={fitxa360Tab}
        onClose={() => setFitxa360Id(null)}
        onChanged={fetchProveidors}
        onEditClick={(p) => obrirEdicio(p)}
        onReviewClick={(p) => obrirRevisio(p)}
        onBecClick={(p) => {
          setProvSeleccionatBec(p);
          setTrucadaFeta(false);
          setModalBecObert(true);
        }}
        onDeleteClick={(p) => setProvAEliminar(p)}
      />

      {/* MODAL UNIFICAT: ALTA / EDICIÓ COMPLETA / REVISIÓ & FUSIÓ OCR */}
      <ProveidorFormModal
        open={formOpen}
        mode={formMode}
        rolActiu={rolActiu}
        proveidor={formProv}
        initialData={formInitial}
        altresProveidors={proveidors}
        onClose={() => setFormOpen(false)}
        onSaved={fetchProveidors}
        onDeleteClick={(p) => setProvAEliminar(p)}
      />

      {/* MODAL CONFIRMACIÓ ELIMINACIÓ PROVEÏDOR */}
      {provAEliminar && (
        <div
          className="fixed inset-0 z-[70] bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => !eliminantProv && setProvAEliminar(null)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-slate-900 rounded-2xl border border-rose-300 dark:border-rose-800 p-6 space-y-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-rose-100 dark:bg-rose-950/70 text-rose-600 dark:text-rose-400 flex items-center justify-center shrink-0">
                  <Trash2 className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                    Eliminar proveïdor?
                  </h3>
                  <p className="text-xs font-mono text-slate-500">
                    {provAEliminar.codi} · {provAEliminar.rao_social}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={eliminantProv}
                onClick={() => setProvAEliminar(null)}
                className="text-slate-400 hover:text-slate-600"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-3.5 rounded-xl bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs text-rose-900 dark:text-rose-200 space-y-1.5">
              <p>
                Aquest proveïdor no té cap factura comptable registrada (<strong>0 factures</strong>), de manera que es pot eliminar de forma segura.
              </p>
              {provAEliminar.num_albarans > 0 && (
                <p>
                  També s&apos;eliminaran els seus <strong>{provAEliminar.num_albarans} albarà(ns)</strong> associats i les fitxes del disc sobirà. Els articles del magatzem es mantindran intactes (desvinculats).
                </p>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={eliminantProv}
                onClick={() => setProvAEliminar(null)}
                className="px-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-300"
              >
                Cancel·lar
              </button>
              <button
                type="button"
                disabled={eliminantProv}
                onClick={handleConfirmarEliminacio}
                className="px-4 py-2 rounded-xl bg-rose-600 hover:bg-rose-500 disabled:opacity-50 text-white text-xs font-semibold flex items-center gap-1.5"
              >
                <Trash2 className="w-3.5 h-3.5" />
                {eliminantProv ? "Eliminant..." : "Sí, eliminar proveïdor"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* MODAL AUDITORIA I DESBLOQUEIG BEC (BOSS) */}
      {modalBecObert && provSeleccionatBec && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white dark:bg-slate-900 border-2 border-rose-500 p-6 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-rose-200 dark:border-rose-900">
              <div className="flex items-center gap-2">
                <ShieldAlert className="w-5 h-5 text-rose-600 dark:text-rose-400" />
                <div>
                  <h3 className="font-bold text-sm text-rose-600 dark:text-rose-400">
                    Protocol antifrau BEC: autorització de canvi d&apos;IBAN
                  </h3>
                  <p className="text-xs text-slate-500 font-mono">
                    {provSeleccionatBec.codi} · {provSeleccionatBec.rao_social}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setModalBecObert(false)}
                className="p-1 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-400"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-3.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 space-y-2 text-xs font-mono">
              <div className="flex items-center justify-between text-slate-600 dark:text-slate-400">
                <span>IBAN anterior acreditat:</span>
                <span className="font-bold text-slate-900 dark:text-white">
                  {provSeleccionatBec.detall_antifrau?.iban_vell || provSeleccionatBec.iban_visible}
                </span>
              </div>
              <div className="flex items-center justify-between text-rose-600 dark:text-rose-400">
                <span className="font-bold">Nou IBAN sol·licitat:</span>
                <span className="font-bold bg-rose-100 dark:bg-rose-900/60 px-2 py-0.5 rounded border border-rose-300 dark:border-rose-700">
                  {provSeleccionatBec.detall_antifrau?.iban_nou || "No informat"}
                </span>
              </div>
            </div>

            <form onSubmit={handleAutoritzarCanviIban} className="space-y-4 text-xs">
              <div className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 space-y-2 text-amber-900 dark:text-amber-200">
                <p className="font-bold flex items-center gap-1.5">
                  <PhoneCall className="w-4 h-4 text-amber-600" />
                  <span>Contrast telefònic obligatori</span>
                </p>
                <p className="leading-relaxed">
                  Truca al telèfon oficial acreditat ({provSeleccionatBec.telefon || "no informat"}) per verificar amb administració que el canvi de compte bancari és legítim.
                </p>
                <label className="flex items-center gap-2 pt-1 font-semibold cursor-pointer">
                  <input
                    type="checkbox"
                    required
                    checked={trucadaFeta}
                    onChange={(e) => setTrucadaFeta(e.target.checked)}
                    className="w-4 h-4 rounded"
                  />
                  <span>Certifico haver realitzat la verificació telefònica</span>
                </label>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Persona contactada al proveïdor *
                </label>
                <input
                  type="text"
                  required
                  placeholder="Ex: Maria Rovira (Administració)"
                  value={personaContactada}
                  onChange={(e) => setPersonaContactada(e.target.value)}
                  className="w-full p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-300 dark:border-slate-700"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Observacions d&apos;auditoria SIF
                </label>
                <textarea
                  rows={2}
                  value={observacionsBec}
                  onChange={(e) => setObservacionsBec(e.target.value)}
                  placeholder="Detalls de la comprovació..."
                  className="w-full p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-300 dark:border-slate-700"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
                <button
                  type="button"
                  onClick={() => setModalBecObert(false)}
                  className="px-3.5 py-2 rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 font-semibold"
                >
                  Cancel·lar
                </button>
                <button
                  type="submit"
                  disabled={!trucadaFeta}
                  className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold shadow-sm"
                >
                  Autoritzar i desbloquejar
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL SOL·LICITUD DE CANVI D'IBAN (BEC) */}
      {modalSolicitudBecObert && provSolicitudBec && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-200 dark:border-slate-800">
              <h3 className="font-bold text-sm text-slate-900 dark:text-white">
                Registrar canvi d&apos;IBAN (verificació BEC)
              </h3>
              <button
                type="button"
                onClick={() => {
                  setModalSolicitudBecObert(false);
                  setProvSolicitudBec(null);
                }}
                className="text-slate-400 hover:text-slate-600"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleReportarCanviIban} className="space-y-4 text-xs">
              <p className="text-slate-500">
                Proveïdor: <strong className="text-slate-800 dark:text-slate-200">{provSolicitudBec.rao_social}</strong>. El nou compte quedarà bloquejat fins verificació telefònica de Direcció (Boss).
              </p>
              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Nou IBAN *
                </label>
                <input
                  type="text"
                  required
                  placeholder="ES00 0000 0000 0000 0000 0000"
                  value={nouIbanInput}
                  onChange={(e) => setNouIbanInput(e.target.value.toUpperCase())}
                  className="w-full p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 font-mono"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setModalSolicitudBecObert(false)}
                  className="px-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 font-semibold"
                >
                  Cancel·lar
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-primary text-primary-foreground font-semibold"
                >
                  Registrar i bloquejar
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default function GestioProveidorsPage() {
  return (
    <Suspense
      fallback={
        <div className="flex-1 p-6 text-xs text-slate-500">Carregant directori de proveïdors...</div>
      }
    >
      <GestioProveidorsContent />
    </Suspense>
  );
}
