"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  X,
  Building2,
  Phone,
  Mail,
  Globe,
  MapPin,
  User,
  FileText,
  Receipt,
  RotateCcw,
  MessageSquare,
  HardHat,
  Package,
  AlertTriangle,
  CheckCircle2,
  ShieldAlert,
  Download,
  Trash2,
  Plus,
  Edit3,
  ExternalLink,
  Calendar,
  TrendingUp,
  Clock,
  Lock,
  Upload,
  Eye,
  CreditCard,
} from "lucide-react";
import { apiFetch, getApiBaseUrl, getAuthToken, extractTenantId } from "@/lib/api";

export interface ProveidorSummary {
  id: string;
  codi: string;
  rao_social: string;
  nom_comercial?: string | null;
  nif: string;
  telefon?: string | null;
  telefon_secundari?: string | null;
  email?: string | null;
  adreca_fiscal?: string | null;
  codi_postal?: string | null;
  poblacio?: string | null;
  provincia?: string | null;
  web?: string | null;
  persona_contacte?: string | null;
  dades_contacte?: string | null;
  especialitat: string;
  condicions_pagament?: string | null;
  dies_pagament?: number | null;
  descompte_general_percent?: number | null;
  percentatge_retencio_garantia?: number | null;
  es_recc: boolean;
  aplica_isp_defecte: boolean;
  actiu: boolean;
  notes?: string | null;
  pendent_revisio: boolean;
  origen_alta: string;
  camps_incomplets: string[];
  revisat_at?: string | null;
  revisat_per_nom?: string | null;
  estat_cae: "EN_VIGOR" | "PREVENTIU" | "AVIS" | "URGENT" | "CRITIC" | "CADUCAT" | "SENSE_DOCUMENTS";
  dies_restants_cae: number | null;
  alerta_cae: string;
  bloqueig_bec: boolean;
  detall_antifrau?: {
    estat: string;
    iban_vell: string;
    iban_nou: string;
    origen: string;
    data_deteccio: string;
  } | null;
  iban_ofuscat?: string | null;
  iban_visible: string;
  volum_compres_eur: number | null;
  gasto_mensual_eur: number | null;
  gasto_anual_eur: number | null;
  gasto_total_eur: number | null;
  total_facturat_eur?: number | null;
  total_pagat_eur?: number | null;
  albarans_pendents_facturar_eur?: number | null;
  pendent_pagament_eur: number | null;
  total_devolucions_eur: number | null;
  retencio_salvaguarda_percent: number | null;
  ultim_albara_num?: string | null;
  ultim_albara_data?: string | null;
  ultim_albara_estat?: string | null;
  num_albarans: number;
  num_factures: number;
  num_devolucions: number;
  num_notes: number;
  pot_eliminar?: boolean;
}

interface Fitxa360Data {
  proveidor: ProveidorSummary;
  comptabilitat: {
    mes_referencia: string;
    any_referencia: number;
    gasto_mensual_eur: number;
    gasto_anual_eur: number;
    gasto_total_eur: number;
    total_facturat_eur: number;
    total_base_imposable_eur: number;
    total_iva_eur: number;
    albarans_pendents_facturar_eur: number;
    albarans_pendents_facturar_count: number;
    total_pagat_eur: number;
    pendent_pagament_eur: number;
    factures_vencudes_count: number;
    factures_vencudes_eur: number;
    total_devolucions_eur: number;
    devolucions_abonades_eur: number;
    devolucions_pendents_eur: number;
    num_factures: number;
    num_albarans: number;
    num_devolucions: number;
    evolucio_mensual: Array<{
      mes: string;
      facturat_eur: number;
      albarans_pendents_eur: number;
      devolucions_eur: number;
      net_eur: number;
    }>;
  } | null;
  ultim_albara: {
    id: string;
    numero_albara: string;
    data_albara: string | null;
    estat: string;
    import_total: number | null;
    factura_vinculada: string | null;
  } | null;
  albarans: Array<{
    id: string;
    numero_albara: string;
    data_albara: string | null;
    estat: string;
    import_total: number | null;
    facturat: boolean;
    factura_numero: string | null;
    notes: string | null;
  }>;
  factures: Array<{
    id: string;
    numero_factura: string;
    data_factura: string | null;
    data_venciment: string | null;
    data_pagament_real?: string | null;
    base_imposable: number;
    quota_iva: number;
    total: number;
    import_pagat: number;
    import_pendent?: number;
    pagada: boolean;
    estat: string;
    estat_pagament: string;
    estat_conciliacio: string;
    albara_numero: string | null;
    vencuda: boolean;
  }>;
  devolucions: Array<{
    id: string;
    numero_devolucio: string;
    data_devolucio: string | null;
    albara_id: string | null;
    albara_numero: string | null;
    article_id: string | null;
    article_nom: string | null;
    descripcio: string;
    quantitat: number;
    import_eur: number | null;
    motiu: string;
    estat: string;
    numero_abonament: string | null;
    descomptat_estoc: boolean;
    notes: string | null;
    usuari_nom: string | null;
  }>;
  documents_cae: Array<{
    id: string;
    tipus_document: string;
    data_caducitat: string;
    dies_restants: number;
    estat: string;
    fitxer_path: string;
    created_at: string | null;
  }>;
  notes_historial: Array<{
    id: string;
    tipus: string;
    contingut: string;
    autor_nom: string | null;
    autor_rol: string | null;
    created_at: string | null;
  }>;
  articles: Array<{
    id: string;
    referencia_inventari: string;
    nom: string;
    unitat_mesura: string;
    estoc_disponible: number;
    estoc_minim: number;
    preu_cost: number | null;
    descompte_proveidor: number | null;
  }>;
}

interface DocumentLiniaDetall {
  referencia?: string | null;
  nom: string;
  tipus: string;
  quantitat: number;
  preu_unitari: number | null;
  descompte_percent: number | null;
  import_net: number | null;
}

interface AlbaraDetallData {
  id: string;
  proveidor_id: string;
  proveidor_nom: string;
  proveidor_nif: string;
  numero_albara: string;
  data_albara: string | null;
  estat: string;
  import_total: number | null;
  notes: string | null;
  facturat: boolean;
  factura_id: string | null;
  factura_numero: string | null;
  es_pagable: boolean;
  avis_comptable: string;
  linies: DocumentLiniaDetall[];
}

interface FacturaDetallData {
  id: string;
  proveidor_id: string;
  proveidor_nom: string;
  proveidor_nif?: string | null;
  numero_factura: string;
  data_factura: string;
  data_venciment?: string | null;
  data_pagament_real?: string | null;
  base_imposable: number;
  quota_iva: number;
  total: number;
  import_pagat: number;
  import_pendent: number;
  pagada: boolean;
  estat: string;
  estat_pagament: string;
  estat_conciliacio: string;
  es_recc_passiu_4729: boolean;
  albara_numero?: string | null;
  albarans_vinculats: string[];
  te_pdf: boolean;
  vencuda: boolean;
  linies: DocumentLiniaDetall[];
}

interface Props {
  proveidorId: string | null;
  rolActiu: string;
  initialTab?: "resum" | "documents" | "devolucions" | "notes" | "cae";
  onClose: () => void;
  onChanged: () => void;
  onEditClick: (prov: ProveidorSummary) => void;
  onReviewClick: (prov: ProveidorSummary) => void;
  onBecClick: (prov: ProveidorSummary) => void;
  onDeleteClick?: (prov: ProveidorSummary) => void;
}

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
    const d = new Date(iso);
    return d.toLocaleDateString("ca-ES", { day: "2-digit", month: "2-digit", year: "numeric" });
  } catch {
    return iso;
  }
};

const MOTIUS_LABEL: Record<string, string> = {
  DEFECTUOS: "Material defectuós",
  ERROR_COMANDA: "Error en comanda",
  SOBRANT_OBRA: "Sobrant d'obra",
  GARANTIA: "Garantia fabricant",
  ALTRE: "Altre motiu",
};

const ESTATS_DEV_LABEL: Record<string, string> = {
  PENDENT_ABONAMENT: "Pendent abonament",
  ABONADA: "Abonada",
  SUBSTITUIDA: "Substituïda",
  REBUTJADA: "Rebutjada",
};

const TIPUS_CAE_LABEL: Record<string, string> = {
  POLISSA_RC: "Pòlissa Responsabilitat Civil",
  CORRENT_SS: "Corrent Seguretat Social (TGSS)",
  CORRENT_AEAT: "Corrent Hisenda (AEAT)",
  PRL_ACREDITACIO: "Acreditació PRL / CAE",
};

export default function ProveidorFitxa360Drawer({
  proveidorId,
  rolActiu,
  initialTab = "resum",
  onClose,
  onChanged,
  onEditClick,
  onReviewClick,
  onBecClick,
  onDeleteClick,
}: Props) {
  const isEnginyer = rolActiu === "ENGINYER";
  const [tab, setTab] = useState<"resum" | "documents" | "devolucions" | "notes" | "cae">(initialTab);
  const [data, setData] = useState<Fitxa360Data | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Modals de consulta de detall d'Albarà i Factura + Registre de Pagament
  const [loadingDoc, setLoadingDoc] = useState<boolean>(false);
  const [albaraDetall, setAlbaraDetall] = useState<AlbaraDetallData | null>(null);
  const [facturaDetall, setFacturaDetall] = useState<FacturaDetallData | null>(null);
  const [pagEstat, setPagEstat] = useState<"PAGADA" | "PARCIAL" | "PENDENT">("PAGADA");
  const [pagImport, setPagImport] = useState<string>("");
  const [pagData, setPagData] = useState<string>(new Date().toISOString().split("T")[0]);
  const [pagNotes, setPagNotes] = useState<string>("");
  const [savingPag, setSavingPag] = useState<boolean>(false);

  // Formulari Nova Devolució
  const [showDevForm, setShowDevForm] = useState(false);
  const [devDescripcio, setDevDescripcio] = useState("");
  const [devQuantitat, setDevQuantitat] = useState("1");
  const [devImport, setDevImport] = useState("0");
  const [devMotiu, setDevMotiu] = useState("DEFECTUOS");
  const [devAlbaraId, setDevAlbaraId] = useState("");
  const [devArticleId, setDevArticleId] = useState("");
  const [devDescomptarEstoc, setDevDescomptarEstoc] = useState(false);
  const [devNotes, setDevNotes] = useState("");
  const [savingDev, setSavingDev] = useState(false);

  // Formulari Nova Nota
  const [notaTipus, setNotaTipus] = useState("GENERAL");
  const [notaContingut, setNotaContingut] = useState("");
  const [savingNota, setSavingNota] = useState(false);

  // Formulari Pujada CAE
  const [caeTipus, setCaeTipus] = useState("POLISSA_RC");
  const [caeCaducitat, setCaeCaducitat] = useState(
    new Date(Date.now() + 365 * 86400000).toISOString().split("T")[0]
  );
  const [caeFitxer, setCaeFitxer] = useState<File | null>(null);
  const [savingCae, setSavingCae] = useState(false);
  const [alternatives, setAlternatives] = useState<any[]>([]);

  const carregarFitxa = async (pid: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch<Fitxa360Data>(`/gestio/proveidors/${pid}/fitxa-360`);
      setData(res);
      if (res?.proveidor?.estat_cae === "CADUCAT" && res.proveidor.especialitat === "SUBCONTRACTA") {
        apiFetch<any[]>(`/gestio/proveidors/subcontractes-alternatives?exclou_id=${pid}`)
          .then((alts) => setAlternatives(alts || []))
          .catch(() => {});
      } else {
        setAlternatives([]);
      }
    } catch (err: any) {
      setError(err?.message || "No s'ha pogut carregar la Fitxa 360 del proveïdor.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab, proveidorId]);

  useEffect(() => {
    if (proveidorId) {
      carregarFitxa(proveidorId);
    } else {
      setData(null);
    }
  }, [proveidorId, rolActiu]);

  if (!proveidorId) return null;

  const handleCrearDevolucio = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!devDescripcio.trim()) return;
    setSavingDev(true);
    try {
      await apiFetch(`/gestio/proveidors/${proveidorId}/devolucions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          descripcio: devDescripcio.trim(),
          quantitat: parseFloat(devQuantitat) || 1,
          import_eur: isEnginyer ? 0 : parseFloat(devImport) || 0,
          motiu: devMotiu,
          albara_id: devAlbaraId || null,
          article_id: devArticleId || null,
          descomptar_estoc: devDescomptarEstoc && Boolean(devArticleId),
          notes: devNotes.trim() || null,
        }),
      });
      setDevDescripcio("");
      setDevQuantitat("1");
      setDevImport("0");
      setDevAlbaraId("");
      setDevArticleId("");
      setDevDescomptarEstoc(false);
      setDevNotes("");
      setShowDevForm(false);
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error registrant la devolució");
    } finally {
      setSavingDev(false);
    }
  };

  const handleCanviarEstatDevolucio = async (devId: string, nouEstat: string) => {
    let numeroAbonament: string | undefined;
    if (nouEstat === "ABONADA") {
      const input = window.prompt("Número de factura rectificativa / abonament (opcional):") || "";
      numeroAbonament = input.trim() || undefined;
    }
    try {
      await apiFetch(`/gestio/proveidors/${proveidorId}/devolucions/${devId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          estat: nouEstat,
          ...(numeroAbonament ? { numero_abonament: numeroAbonament } : {}),
        }),
      });
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error actualitzant estat de devolució");
    }
  };

  const handleAfegirNota = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!notaContingut.trim()) return;
    setSavingNota(true);
    try {
      await apiFetch(`/gestio/proveidors/${proveidorId}/notes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tipus: notaTipus,
          contingut: notaContingut.trim(),
        }),
      });
      setNotaContingut("");
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error afegint comentari");
    } finally {
      setSavingNota(false);
    }
  };

  const handleEliminarNota = async (noteId: string) => {
    if (!confirm("Vols eliminar aquest comentari de la bitàcora?")) return;
    try {
      await apiFetch(`/gestio/proveidors/${proveidorId}/notes/${noteId}`, { method: "DELETE" });
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error eliminant comentari");
    }
  };

  const handlePujarCae = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!caeFitxer || !caeCaducitat) return;
    setSavingCae(true);
    try {
      const fd = new FormData();
      fd.append("tipus_document", caeTipus);
      fd.append("data_caducitat", caeCaducitat);
      fd.append("file", caeFitxer);
      await apiFetch(`/gestio/proveidors/${proveidorId}/cae`, {
        method: "POST",
        body: fd,
      });
      setCaeFitxer(null);
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error pujant document CAE");
    } finally {
      setSavingCae(false);
    }
  };

  const handleDescarregarCae = async (docId: string) => {
    try {
      const token = getAuthToken();
      const empId = extractTenantId();
      const headers: Record<string, string> = {};
      if (token) headers["Authorization"] = `Bearer ${token}`;
      if (empId) headers["X-Empresa-ID"] = empId;
      const resp = await fetch(
        `${getApiBaseUrl()}/gestio/proveidors/${proveidorId}/cae/${docId}/descarregar`,
        { headers }
      );
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (err: any) {
      alert("No s'ha pogut obrir el document CAE: " + (err?.message || err));
    }
  };

  const handleEliminarCae = async (docId: string) => {
    if (!confirm("Vols eliminar aquest document CAE?")) return;
    try {
      await apiFetch(`/gestio/proveidors/${proveidorId}/cae/${docId}`, { method: "DELETE" });
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "Error eliminant document CAE");
    }
  };

  const obrirDetallAlbara = async (albaraId: string) => {
    if (!proveidorId) return;
    setLoadingDoc(true);
    setFacturaDetall(null);
    try {
      const res = await apiFetch<AlbaraDetallData>(
        `/gestio/proveidors/${proveidorId}/albarans/${albaraId}`
      );
      if (res) setAlbaraDetall(res);
    } catch (err: any) {
      alert(err?.message || "No s'ha pogut carregar el detall de l'albarà.");
    } finally {
      setLoadingDoc(false);
    }
  };

  const obrirDetallFactura = async (facturaId: string) => {
    if (!proveidorId || isEnginyer) return;
    setLoadingDoc(true);
    setAlbaraDetall(null);
    try {
      const res = await apiFetch<FacturaDetallData>(
        `/gestio/proveidors/${proveidorId}/factures/${facturaId}`
      );
      if (res) {
        setFacturaDetall(res);
        setPagEstat(res.pagada ? "PAGADA" : res.estat_pagament === "PARCIAL" ? "PARCIAL" : "PAGADA");
        setPagImport(Number(res.pagada ? res.import_pagat : res.total).toFixed(2));
        setPagData(res.data_pagament_real || new Date().toISOString().split("T")[0]);
        setPagNotes("");
      }
    } catch (err: any) {
      alert(err?.message || "No s'ha pogut carregar el detall de la factura.");
    } finally {
      setLoadingDoc(false);
    }
  };

  const handleObrirPdfFactura = async (facturaId: string) => {
    if (!proveidorId) return;
    try {
      const token = getAuthToken();
      const empId = extractTenantId();
      const headers: Record<string, string> = {};
      if (token) headers["Authorization"] = `Bearer ${token}`;
      if (empId) headers["X-Empresa-ID"] = empId;
      const resp = await fetch(
        `${getApiBaseUrl()}/gestio/proveidors/${proveidorId}/factures/${facturaId}/pdf`,
        { headers }
      );
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (err: any) {
      alert("No s'ha pogut obrir el PDF de la factura: " + (err?.message || err));
    }
  };

  const handleRegistrarPagamentFactura = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!proveidorId || !facturaDetall) return;
    setSavingPag(true);
    try {
      const payload: Record<string, any> = {
        estat_pagament: pagEstat,
        data_pagament_real: pagEstat === "PENDENT" ? null : pagData || null,
        notes: pagNotes.trim() || null,
      };
      if (pagEstat === "PAGADA") {
        payload.import_pagat = Number(facturaDetall.total);
      } else if (pagEstat === "PARCIAL") {
        payload.import_pagat = Number(pagImport || 0);
      } else {
        payload.import_pagat = 0;
      }
      const updated = await apiFetch<FacturaDetallData>(
        `/gestio/proveidors/${proveidorId}/factures/${facturaDetall.id}/pagament`,
        {
          method: "PATCH",
          body: JSON.stringify(payload),
        }
      );
      if (updated) setFacturaDetall(updated);
      await carregarFitxa(proveidorId);
      onChanged();
    } catch (err: any) {
      alert(err?.message || "No s'ha pogut registrar el pagament de la factura.");
    } finally {
      setSavingPag(false);
    }
  };

  const prov = data?.proveidor;
  const compt = data?.comptabilitat;
  const maxBar = compt
    ? Math.max(1, ...compt.evolucio_mensual.map((m) => m.net_eur))
    : 1;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 backdrop-blur-[2px]">
      <div className="w-full max-w-4xl bg-white dark:bg-slate-900 h-full shadow-2xl border-l border-slate-200 dark:border-slate-800 flex flex-col overflow-hidden">
        {/* CAPÇALERA DRAWER */}
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-900/90 flex items-start justify-between gap-4">
          <div className="min-w-0">
            {prov ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-200/80 dark:bg-slate-800 text-slate-700 dark:text-slate-300 font-semibold">
                    {prov.codi}
                  </span>
                  <h2 className="text-lg font-bold text-slate-900 dark:text-white truncate">
                    {prov.rao_social}
                  </h2>
                  {prov.pendent_revisio && (
                    <span className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 border border-amber-300 dark:border-amber-800 font-semibold">
                      <AlertTriangle className="w-3.5 h-3.5" />
                      Pendent de revisar (OCR)
                    </span>
                  )}
                  {prov.bloqueig_bec && (
                    <span className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300 border border-rose-300 dark:border-rose-800 font-semibold">
                      <ShieldAlert className="w-3.5 h-3.5" />
                      Bloqueig BEC
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-mono">{prov.nif}</span>
                  {prov.nom_comercial && <span>Comercial: {prov.nom_comercial}</span>}
                  <span>Especialitat: {prov.especialitat}</span>
                  {prov.poblacio && (
                    <span className="inline-flex items-center gap-1">
                      <MapPin className="w-3 h-3" />
                      {prov.poblacio}
                      {prov.provincia ? ` (${prov.provincia})` : ""}
                    </span>
                  )}
                </p>
              </>
            ) : (
              <h2 className="text-base font-bold text-slate-900 dark:text-white">
                Fitxa 360° de Proveïdor
              </h2>
            )}
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {prov && prov.pendent_revisio && (
              <button
                type="button"
                onClick={() => onReviewClick(prov)}
                className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold flex items-center gap-1.5 shadow-sm transition-colors"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                Revisar i validar
              </button>
            )}
            {prov && (
              <button
                type="button"
                onClick={() => onEditClick(prov)}
                className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground hover:opacity-90 text-xs font-semibold flex items-center gap-1.5 shadow-sm transition-opacity"
              >
                <Edit3 className="w-3.5 h-3.5" />
                Editar fitxa
              </button>
            )}
            {prov && !isEnginyer && onDeleteClick && (
              <button
                type="button"
                disabled={(prov.num_factures || 0) > 0}
                onClick={() => onDeleteClick(prov)}
                title={
                  (prov.num_factures || 0) > 0
                    ? `No es pot eliminar: té ${prov.num_factures} factura(es) registrada(es)`
                    : "Eliminar proveïdor (sense factures registrades)"
                }
                className={`p-1.5 rounded-lg border text-xs transition-colors ${
                  (prov.num_factures || 0) > 0
                    ? "border-slate-200 dark:border-slate-800 text-slate-300 dark:text-slate-600 cursor-not-allowed"
                    : "border-rose-200 dark:border-rose-900 bg-rose-50 dark:bg-rose-950/40 text-rose-600 dark:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-950"
                }`}
                aria-label="Eliminar proveïdor"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg text-slate-500 hover:text-slate-800 dark:hover:text-white hover:bg-slate-200/70 dark:hover:bg-slate-800 transition-colors"
              aria-label="Tancar fitxa"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* PESTANYES DE NAVEGACIÓ */}
        <div className="px-6 border-b border-slate-200 dark:border-slate-800 flex items-center gap-1 overflow-x-auto bg-white dark:bg-slate-900">
          {[
            { id: "resum", label: isEnginyer ? "Resum operatiu" : "Resum i comptabilitat", icon: TrendingUp },
            {
              id: "documents",
              label: `Albarans${!isEnginyer ? " i factures" : ""} (${(data?.albarans.length || 0) + (!isEnginyer ? (data?.factures.length || 0) : 0)})`,
              icon: Receipt,
            },
            { id: "devolucions", label: `Devolucions (${data?.devolucions.length || 0})`, icon: RotateCcw },
            { id: "notes", label: `Notes i comentaris (${data?.notes_historial.length || 0})`, icon: MessageSquare },
            { id: "cae", label: `CAE i catàleg (${data?.documents_cae.length || 0})`, icon: HardHat },
          ].map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id as any)}
                className={`px-3.5 py-3 text-xs font-semibold border-b-2 flex items-center gap-1.5 whitespace-nowrap transition-colors ${
                  active
                    ? "border-primary text-primary"
                    : "border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {item.label}
              </button>
            );
          })}
        </div>

        {/* COS DEL DRAWER */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {loading && !data ? (
            <div className="py-16 text-center text-sm text-slate-500">Carregant Fitxa 360°...</div>
          ) : error ? (
            <div className="p-4 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-rose-800 dark:text-rose-200 text-sm">
              {error}
            </div>
          ) : prov ? (
            <>
              {/* AVÍS DE CAMPS INCOMPLETS SI VE D'OCR */}
              {prov.pendent_revisio && (
                <div className="p-4 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-800 flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-1">
                    <p className="text-xs font-bold text-amber-900 dark:text-amber-200">
                      Proveïdor creat automàticament des d&apos;OCR Magatzem — pendent de revisió
                    </p>
                    {prov.camps_incomplets.length > 0 && (
                      <p className="text-xs text-amber-800 dark:text-amber-300">
                        Camps que falten completar: <strong>{prov.camps_incomplets.join(", ")}</strong>
                      </p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => onReviewClick(prov)}
                    className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold shrink-0"
                  >
                    Completar o fusionar
                  </button>
                </div>
              )}

              {/* TAB 1: RESUM & COMPTABILITAT */}
              {tab === "resum" && (
                <div className="space-y-6">
                  {/* BLOC COMPTABILITAT (BOSS / SECRETARIA) O VETO ENGINYER */}
                  {isEnginyer ? (
                    <div className="p-4 rounded-xl bg-slate-100 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex items-center gap-3 text-xs text-slate-600 dark:text-slate-300">
                      <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                      <span>
                        Les dades comptables (gasto mensual, anual, total, factures, IBAN i condicions econòmiques) estan restringides a Direcció i Secretaria (Veto d&apos;Enginyer).
                      </span>
                    </div>
                  ) : compt ? (
                    <div className="space-y-4">
                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                        <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-800">
                          <p className="text-xs text-slate-500 dark:text-slate-400">
                            Gasto mes actual ({compt.mes_referencia})
                          </p>
                          <p className="text-xl font-bold font-mono tabular-nums text-slate-900 dark:text-white mt-1">
                            {fmtEur(compt.gasto_mensual_eur)}
                          </p>
                        </div>
                        <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-800">
                          <p className="text-xs text-slate-500 dark:text-slate-400">
                            Gasto anual ({compt.any_referencia})
                          </p>
                          <p className="text-xl font-bold font-mono tabular-nums text-slate-900 dark:text-white mt-1">
                            {fmtEur(compt.gasto_anual_eur)}
                          </p>
                        </div>
                        <div className="p-4 rounded-xl bg-primary/5 border border-primary/25">
                          <p className="text-xs text-slate-600 dark:text-slate-300 font-medium">
                            Gasto total històric net
                          </p>
                          <p className="text-xl font-bold font-mono tabular-nums text-primary mt-1">
                            {fmtEur(compt.gasto_total_eur)}
                          </p>
                        </div>
                        <div className="p-3.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                          <div className="flex items-center justify-between gap-2">
                            <p className="text-xs text-slate-500 dark:text-slate-400">
                              Pendent pagament (només factures)
                            </p>
                            <Link
                              href="/gestio/comptabilitat?tab=PROVEIDORS"
                              className="text-[10px] font-semibold text-primary hover:underline inline-flex items-center gap-0.5 shrink-0"
                            >
                              Comptabilitat
                              <ExternalLink className="w-2.5 h-2.5" />
                            </Link>
                          </div>
                          <p className={`text-base font-bold font-mono tabular-nums mt-0.5 ${compt.pendent_pagament_eur > 0 ? "text-amber-600 dark:text-amber-400" : "text-slate-900 dark:text-white"}`}>
                            {fmtEur(compt.pendent_pagament_eur)}
                          </p>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Pagat: {fmtEur(compt.total_pagat_eur)} · Facturat: {fmtEur(compt.total_facturat_eur)}
                          </p>
                          {compt.factures_vencudes_count > 0 && (
                            <p className="text-[11px] text-rose-600 dark:text-rose-400 font-medium mt-0.5">
                              {compt.factures_vencudes_count} vençuda(es): {fmtEur(compt.factures_vencudes_eur)}
                            </p>
                          )}
                        </div>
                        <div className="p-3.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                          <p className="text-xs text-slate-500 dark:text-slate-400">Albarans pendents de facturar</p>
                          <p className="text-base font-bold font-mono tabular-nums text-slate-900 dark:text-white mt-0.5">
                            {fmtEur(compt.albarans_pendents_facturar_eur)}
                          </p>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            {compt.albarans_pendents_facturar_count} albarà(ns) sense factura · No es paguen fins facturar
                          </p>
                        </div>
                        <div className="p-3.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                          <p className="text-xs text-slate-500 dark:text-slate-400">Devolucions i abonaments</p>
                          <p className="text-base font-bold font-mono tabular-nums text-slate-900 dark:text-white mt-0.5">
                            {fmtEur(compt.total_devolucions_eur)}
                          </p>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Abonades: {fmtEur(compt.devolucions_abonades_eur)} · Pendents: {fmtEur(compt.devolucions_pendents_eur)}
                          </p>
                        </div>
                      </div>

                      {/* EVOLUCIÓ MENSUAL 12 MESOS */}
                      <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                        <div className="flex items-center justify-between mb-3">
                          <h3 className="text-xs font-bold text-slate-800 dark:text-slate-200">
                            Evolució mensual de despesa (últims 12 mesos)
                          </h3>
                          <span className="text-[11px] font-mono text-slate-500">
                            Facturat: {fmtEur(compt.total_facturat_eur)} · Pagat: {fmtEur(compt.total_pagat_eur)}
                          </span>
                        </div>
                        {compt.evolucio_mensual.every((m) => m.net_eur === 0) ? (
                          <p className="text-xs text-slate-500 py-4 text-center">
                            Sense moviment econòmic registrat els darrers 12 mesos.
                          </p>
                        ) : (
                          <div className="grid grid-cols-12 gap-1.5 items-end h-28 pt-2">
                            {compt.evolucio_mensual.map((m) => {
                              const pct = Math.max(4, Math.round((m.net_eur / maxBar) * 100));
                              return (
                                <div key={m.mes} className="flex flex-col items-center gap-1 h-full justify-end group">
                                  <div className="w-full flex-1 flex items-end">
                                    <div
                                      style={{ height: m.net_eur > 0 ? `${pct}%` : "3px" }}
                                      className={`w-full rounded-t transition-all ${
                                        m.net_eur > 0
                                          ? "bg-primary/85 group-hover:bg-primary"
                                          : "bg-slate-200 dark:bg-slate-800"
                                      }`}
                                      title={`${m.mes}: ${fmtEur(m.net_eur)} (Factures: ${fmtEur(m.facturat_eur)}, Albarans pend.: ${fmtEur(m.albarans_pendents_eur)}, Devolucions: ${fmtEur(m.devolucions_eur)})`}
                                    />
                                  </div>
                                  <span className="text-[10px] font-mono text-slate-500">
                                    {m.mes.slice(5)}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  ) : null}

                  {/* ÚLTIM ALBARÀ */}
                  <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <div className="w-9 h-9 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 flex items-center justify-center text-primary">
                        <FileText className="w-4 h-4" />
                      </div>
                      <div>
                        <p className="text-xs font-bold text-slate-800 dark:text-slate-100">
                          Últim albarà registrat
                        </p>
                        {data?.ultim_albara ? (
                          <p className="text-xs text-slate-600 dark:text-slate-300 mt-0.5 font-mono">
                            #{data.ultim_albara.numero_albara} · {fmtDate(data.ultim_albara.data_albara)} · {data.ultim_albara.estat}
                            {!isEnginyer && data.ultim_albara.import_total !== null
                              ? ` · ${fmtEur(data.ultim_albara.import_total)}`
                              : ""}
                          </p>
                        ) : (
                          <p className="text-xs text-slate-500 mt-0.5">
                            Encara no hi ha cap albarà registrat per a aquest proveïdor.
                          </p>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-3">
                      {data?.ultim_albara && (
                        <button
                          type="button"
                          onClick={() => obrirDetallAlbara(data.ultim_albara!.id)}
                          className="px-2.5 py-1 rounded-lg bg-primary/10 hover:bg-primary/20 text-primary text-xs font-semibold inline-flex items-center gap-1"
                        >
                          <Eye className="w-3.5 h-3.5" />
                          Consultar
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setTab("documents")}
                        className="text-xs font-semibold text-primary hover:underline"
                      >
                        Veure tots ({data?.albarans.length || 0})
                      </button>
                    </div>
                  </div>

                  {/* FITXA D'INFORMACIÓ COMPLETA */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2.5 text-xs">
                      <h3 className="font-bold text-slate-800 dark:text-slate-100 pb-2 border-b border-slate-100 dark:border-slate-800">
                        Contacte i localització
                      </h3>
                      <div className="flex items-center gap-2 text-slate-700 dark:text-slate-300">
                        <User className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        <span>Persona contacte: <strong>{prov.persona_contacte || "No informada"}</strong></span>
                      </div>
                      <div className="flex items-center gap-2 text-slate-700 dark:text-slate-300">
                        <Phone className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        <span className="font-mono">
                          {prov.telefon || "Sense telèfon"}
                          {prov.telefon_secundari ? ` · ${prov.telefon_secundari}` : ""}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 text-slate-700 dark:text-slate-300">
                        <Mail className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        <span>{prov.email || "Sense email"}</span>
                      </div>
                      <div className="flex items-center gap-2 text-slate-700 dark:text-slate-300">
                        <Globe className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        {prov.web ? (
                          <a
                            href={prov.web.startsWith("http") ? prov.web : `https://${prov.web}`}
                            target="_blank"
                            rel="noreferrer"
                            className="text-primary hover:underline inline-flex items-center gap-1"
                          >
                            {prov.web}
                            <ExternalLink className="w-3 h-3" />
                          </a>
                        ) : (
                          <span>Sense web</span>
                        )}
                      </div>
                      <div className="flex items-start gap-2 text-slate-700 dark:text-slate-300">
                        <MapPin className="w-3.5 h-3.5 text-slate-400 shrink-0 mt-0.5" />
                        <span>
                          {prov.adreca_fiscal || "Sense adreça fiscal"}
                          {(prov.codi_postal || prov.poblacio || prov.provincia) && (
                            <span className="block text-slate-500">
                              {[prov.codi_postal, prov.poblacio, prov.provincia].filter(Boolean).join(" · ")}
                            </span>
                          )}
                        </span>
                      </div>
                      {prov.dades_contacte && (
                        <div className="pt-2 border-t border-slate-100 dark:border-slate-800 text-slate-600 dark:text-slate-400 whitespace-pre-wrap">
                          {prov.dades_contacte}
                        </div>
                      )}
                    </div>

                    <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2.5 text-xs">
                      <h3 className="font-bold text-slate-800 dark:text-slate-100 pb-2 border-b border-slate-100 dark:border-slate-800">
                        Condicions fiscals, comercials i bancàries
                      </h3>
                      <div className="flex justify-between">
                        <span className="text-slate-500">Estat activitat</span>
                        <span className={`font-semibold ${prov.actiu ? "text-emerald-600" : "text-slate-400"}`}>
                          {prov.actiu ? "Actiu" : "Inactiu"}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-slate-500">Origen d&apos;alta</span>
                        <span className="font-mono">{prov.origen_alta}</span>
                      </div>
                      {prov.revisat_at && (
                        <div className="flex justify-between">
                          <span className="text-slate-500">Revisat per</span>
                          <span>{prov.revisat_per_nom || "Gestió"} ({fmtDate(prov.revisat_at)})</span>
                        </div>
                      )}
                      {!isEnginyer && (
                        <>
                          <div className="flex justify-between">
                            <span className="text-slate-500">Condicions de pagament</span>
                            <span className="font-medium">
                              {prov.condicions_pagament || `${prov.dies_pagament ?? 30} dies`}
                            </span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-slate-500">Descompte comercial general</span>
                            <span className="font-mono font-semibold">
                              {(prov.descompte_general_percent ?? 0).toFixed(2)}%
                            </span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-slate-500">Retenció garantia / salvaguarda</span>
                            <span className="font-mono font-semibold">
                              {(prov.retencio_salvaguarda_percent ?? 0).toFixed(2)}%
                            </span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-slate-500">Règim fiscal</span>
                            <span>
                              {[prov.es_recc ? "RECC" : null, prov.aplica_isp_defecte ? "ISP" : null]
                                .filter(Boolean)
                                .join(" · ") || "Règim general IVA"}
                            </span>
                          </div>
                          <div className="flex justify-between items-center pt-2 border-t border-slate-100 dark:border-slate-800">
                            <span className="text-slate-500">IBAN acreditat</span>
                            <div className="flex items-center gap-2">
                              <span className="font-mono font-bold">{prov.iban_visible}</span>
                              {prov.bloqueig_bec && rolActiu === "BOSS" && (
                                <button
                                  type="button"
                                  onClick={() => onBecClick(prov)}
                                  className="px-2 py-0.5 rounded bg-rose-600 text-white text-[11px] font-semibold"
                                >
                                  Desbloquejar
                                </button>
                              )}
                            </div>
                          </div>
                        </>
                      )}
                    </div>
                  </div>

                  {/* OBSERVACIONS GENERALS DE LA FITXA */}
                  <div className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-xs space-y-1.5">
                    <div className="flex items-center justify-between">
                      <h3 className="font-bold text-slate-800 dark:text-slate-100">Observacions generals</h3>
                      <button
                        type="button"
                        onClick={() => setTab("notes")}
                        className="text-primary font-semibold hover:underline"
                      >
                        Obrir bitàcora de comentaris ({data?.notes_historial.length || 0})
                      </button>
                    </div>
                    <p className="text-slate-600 dark:text-slate-300 whitespace-pre-wrap">
                      {prov.notes || "Sense observacions generals registrades a la fitxa."}
                    </p>
                  </div>
                </div>
              )}

              {/* TAB 2: ALBARANS I FACTURES */}
              {tab === "documents" && (
                <div className="space-y-6">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                        Albarans relacionats ({data?.albarans.length || 0})
                      </h3>
                      <Link
                        href="/gestio/magatzem"
                        className="text-xs font-semibold text-primary hover:underline inline-flex items-center gap-1"
                      >
                        Anar a OCR Magatzem
                        <ExternalLink className="w-3 h-3" />
                      </Link>
                    </div>

                    {data?.albarans.length === 0 ? (
                      <div className="p-6 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-xs text-slate-500">
                        No hi ha albarans registrats per a aquest proveïdor.
                      </div>
                    ) : (
                      <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                        <table className="w-full text-left text-xs">
                          <thead className="bg-slate-50 dark:bg-slate-800/70 text-slate-500 border-b border-slate-200 dark:border-slate-800">
                            <tr>
                              <th className="p-3 font-semibold">Nº Albarà</th>
                              <th className="p-3 font-semibold">Data</th>
                              <th className="p-3 font-semibold">Estat</th>
                              {!isEnginyer && <th className="p-3 font-semibold text-right">Import</th>}
                              {!isEnginyer && <th className="p-3 font-semibold">Facturació</th>}
                              <th className="p-3 font-semibold text-right">Consulta</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                            {data?.albarans.map((alb) => (
                              <tr
                                key={alb.id}
                                onClick={() => obrirDetallAlbara(alb.id)}
                                className="hover:bg-slate-50 dark:hover:bg-slate-800/40 cursor-pointer transition-colors"
                              >
                                <td className="p-3 font-mono font-semibold text-primary">
                                  {alb.numero_albara}
                                </td>
                                <td className="p-3 font-mono text-slate-600 dark:text-slate-300">
                                  {fmtDate(alb.data_albara)}
                                </td>
                                <td className="p-3">
                                  <span
                                    className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                                      alb.estat === "CONSOLIDAT"
                                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                                        : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                                    }`}
                                  >
                                    {alb.estat}
                                  </span>
                                </td>
                                {!isEnginyer && (
                                  <td className="p-3 text-right font-mono tabular-nums font-semibold">
                                    {fmtEur(alb.import_total)}
                                  </td>
                                )}
                                {!isEnginyer && (
                                  <td className="p-3 text-xs">
                                    {alb.facturat ? (
                                      <span className="text-emerald-700 dark:text-emerald-400 font-mono">
                                        Factura {alb.factura_numero}
                                      </span>
                                    ) : (
                                      <span className="text-amber-600 dark:text-amber-400">
                                        Pendent de factura
                                      </span>
                                    )}
                                  </td>
                                )}
                                <td className="p-3 text-right" onClick={(e) => e.stopPropagation()}>
                                  <button
                                    type="button"
                                    onClick={() => obrirDetallAlbara(alb.id)}
                                    className="px-2.5 py-1 rounded-lg bg-primary/10 hover:bg-primary/20 text-primary text-[11px] font-semibold inline-flex items-center gap-1"
                                  >
                                    <Eye className="w-3 h-3" />
                                    Consultar
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>

                  {!isEnginyer && (
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                            Factures de proveïdor ({data?.factures.length || 0})
                          </h3>
                          <p className="text-[11px] text-slate-500">
                            Només es paguen les factures de proveïdor (mai els albarans). Clica una factura per consultar-ne les línies o registrar el pagament.
                          </p>
                        </div>
                        <Link
                          href="/gestio/comptabilitat?tab=PROVEIDORS"
                          className="text-xs font-semibold text-primary hover:underline inline-flex items-center gap-1"
                        >
                          Gestionar a Comptabilitat
                          <ExternalLink className="w-3 h-3" />
                        </Link>
                      </div>
                      {data?.factures.length === 0 ? (
                        <div className="p-6 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-xs text-slate-500">
                          No hi ha factures de proveïdor registrades.
                        </div>
                      ) : (
                        <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-slate-50 dark:bg-slate-800/70 text-slate-500 border-b border-slate-200 dark:border-slate-800">
                              <tr>
                                <th className="p-3 font-semibold">Nº Factura</th>
                                <th className="p-3 font-semibold">Data / Venciment</th>
                                <th className="p-3 font-semibold">Albarans</th>
                                <th className="p-3 font-semibold text-right">Total</th>
                                <th className="p-3 font-semibold text-center">Pagament</th>
                                <th className="p-3 font-semibold text-right">Acció</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                              {data?.factures.map((f) => {
                                const esPagada = f.pagada || f.estat_pagament === "PAGADA";
                                const esParcial = !esPagada && f.estat_pagament === "PARCIAL";
                                return (
                                  <tr
                                    key={f.id}
                                    onClick={() => obrirDetallFactura(f.id)}
                                    className="hover:bg-slate-50 dark:hover:bg-slate-800/40 cursor-pointer transition-colors"
                                  >
                                    <td className="p-3 font-mono font-semibold text-primary">
                                      {f.numero_factura}
                                    </td>
                                    <td className="p-3 font-mono text-slate-600 dark:text-slate-300">
                                      <div>{fmtDate(f.data_factura)}</div>
                                      {f.data_venciment && (
                                        <div className={`text-[11px] ${f.vencuda ? "text-rose-600 font-bold" : "text-slate-400"}`}>
                                          Venc: {fmtDate(f.data_venciment)}
                                        </div>
                                      )}
                                    </td>
                                    <td className="p-3 font-mono text-slate-500">
                                      {f.albara_numero || "—"}
                                    </td>
                                    <td className="p-3 text-right font-mono tabular-nums">
                                      <div className="font-bold text-slate-900 dark:text-white">{fmtEur(f.total)}</div>
                                      {esParcial && (
                                        <div className="text-[10px] text-amber-600 dark:text-amber-400">
                                          Pagat: {fmtEur(f.import_pagat)}
                                        </div>
                                      )}
                                    </td>
                                    <td className="p-3 text-center">
                                      <span
                                        className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                                          esPagada
                                            ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                                            : f.vencuda
                                            ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300"
                                            : esParcial
                                            ? "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300"
                                            : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                                        }`}
                                      >
                                        {esPagada
                                          ? "Pagada"
                                          : esParcial
                                          ? "Parcial"
                                          : f.vencuda
                                          ? "Vençuda"
                                          : "Pendent"}
                                      </span>
                                    </td>
                                    <td className="p-3 text-right" onClick={(e) => e.stopPropagation()}>
                                      <button
                                        type="button"
                                        onClick={() => obrirDetallFactura(f.id)}
                                        className="px-2.5 py-1 rounded-lg bg-primary/10 hover:bg-primary/20 text-primary text-[11px] font-semibold inline-flex items-center gap-1"
                                      >
                                        <CreditCard className="w-3 h-3" />
                                        {esPagada ? "Veure" : "Consultar / Pagar"}
                                      </button>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* TAB 3: DEVOLUCIONS */}
              {tab === "devolucions" && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                        Devolucions i abonaments de material
                      </h3>
                      <p className="text-xs text-slate-500">
                        Control de retorns per material defectuós, errors de comanda, garanties o sobrants.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setShowDevForm((v) => !v)}
                      className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground text-xs font-semibold flex items-center gap-1.5"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      Registrar devolució
                    </button>
                  </div>

                  {showDevForm && (
                    <form
                      onSubmit={handleCrearDevolucio}
                      className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 space-y-3 text-xs"
                    >
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div className="sm:col-span-2">
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Material / descripció de la devolució *
                          </label>
                          <input
                            type="text"
                            required
                            value={devDescripcio}
                            onChange={(e) => setDevDescripcio(e.target.value)}
                            placeholder="Ex: Bomba submergible 3CV defectuosa en fàbrica"
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                          />
                        </div>
                        <div>
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Albarà relacionat (opcional)
                          </label>
                          <select
                            value={devAlbaraId}
                            onChange={(e) => setDevAlbaraId(e.target.value)}
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                          >
                            <option value="">Sense albarà vinculat</option>
                            {data?.albarans.map((a) => (
                              <option key={a.id} value={a.id}>
                                #{a.numero_albara} ({fmtDate(a.data_albara)})
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Article de magatzem (opcional)
                          </label>
                          <select
                            value={devArticleId}
                            onChange={(e) => {
                              setDevArticleId(e.target.value);
                              const art = data?.articles.find((a) => a.id === e.target.value);
                              if (art && !devDescripcio) setDevDescripcio(art.nom);
                            }}
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                          >
                            <option value="">Sense article vinculat</option>
                            {data?.articles.map((art) => (
                              <option key={art.id} value={art.id}>
                                {art.referencia_inventari} — {art.nom}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Quantitat *
                          </label>
                          <input
                            type="number"
                            step="0.001"
                            min="0.001"
                            required
                            value={devQuantitat}
                            onChange={(e) => setDevQuantitat(e.target.value)}
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                          />
                        </div>
                        <div>
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Motiu
                          </label>
                          <select
                            value={devMotiu}
                            onChange={(e) => setDevMotiu(e.target.value)}
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                          >
                            {Object.entries(MOTIUS_LABEL).map(([k, v]) => (
                              <option key={k} value={k}>
                                {v}
                              </option>
                            ))}
                          </select>
                        </div>
                        {!isEnginyer && (
                          <div>
                            <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                              Import abonament (€)
                            </label>
                            <input
                              type="number"
                              step="0.01"
                              min="0"
                              value={devImport}
                              onChange={(e) => setDevImport(e.target.value)}
                              className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                            />
                          </div>
                        )}
                        <div className="sm:col-span-2">
                          <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                            Observacions
                          </label>
                          <textarea
                            rows={2}
                            value={devNotes}
                            onChange={(e) => setDevNotes(e.target.value)}
                            placeholder="Detalls del retorn, persona que recull el paquet, etc."
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                          />
                        </div>
                        {devArticleId && (
                          <label className="sm:col-span-2 flex items-center gap-2 cursor-pointer font-medium text-slate-700 dark:text-slate-300">
                            <input
                              type="checkbox"
                              checked={devDescomptarEstoc}
                              onChange={(e) => setDevDescomptarEstoc(e.target.checked)}
                              className="rounded"
                            />
                            Descomptar automàticament aquesta quantitat de l&apos;estoc del magatzem
                          </label>
                        )}
                      </div>
                      <div className="flex justify-end gap-2 pt-2">
                        <button
                          type="button"
                          onClick={() => setShowDevForm(false)}
                          className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 font-semibold"
                        >
                          Cancel·lar
                        </button>
                        <button
                          type="submit"
                          disabled={savingDev}
                          className="px-4 py-1.5 rounded-lg bg-primary text-primary-foreground font-semibold disabled:opacity-50"
                        >
                          {savingDev ? "Desant..." : "Desar devolució"}
                        </button>
                      </div>
                    </form>
                  )}

                  {data?.devolucions.length === 0 ? (
                    <div className="p-8 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-xs text-slate-500">
                      No hi ha devolucions registrades per a aquest proveïdor.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {data?.devolucions.map((d) => (
                        <div
                          key={d.id}
                          className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2 text-xs"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-mono font-bold text-slate-900 dark:text-white">
                                  {d.numero_devolucio}
                                </span>
                                <span className="text-slate-500 font-mono">{fmtDate(d.data_devolucio)}</span>
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                                    d.estat === "ABONADA"
                                      ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                                      : d.estat === "REBUTJADA"
                                      ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300"
                                      : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                                  }`}
                                >
                                  {ESTATS_DEV_LABEL[d.estat] || d.estat}
                                </span>
                              </div>
                              <p className="font-semibold text-slate-800 dark:text-slate-200 mt-1">
                                {d.descripcio}
                              </p>
                              <p className="text-slate-500 mt-0.5">
                                Quantitat: <strong className="font-mono">{d.quantitat}</strong> · Motiu:{" "}
                                {MOTIUS_LABEL[d.motiu] || d.motiu}
                                {d.albara_numero ? ` · Albarà #${d.albara_numero}` : ""}
                                {d.descomptat_estoc ? " · Estoc descomptat" : ""}
                                {d.numero_abonament ? ` · Abonament #${d.numero_abonament}` : ""}
                              </p>
                            </div>
                            <div className="text-right">
                              {!isEnginyer && (
                                <p className="font-mono font-bold text-sm text-slate-900 dark:text-white">
                                  {fmtEur(d.import_eur)}
                                </p>
                              )}
                              {d.estat === "PENDENT_ABONAMENT" && (
                                <div className="flex items-center gap-1.5 mt-2">
                                  <button
                                    type="button"
                                    onClick={() => handleCanviarEstatDevolucio(d.id, "ABONADA")}
                                    className="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold"
                                  >
                                    Marcar abonada
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleCanviarEstatDevolucio(d.id, "SUBSTITUIDA")}
                                    className="px-2 py-1 rounded bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 text-[11px] font-semibold"
                                  >
                                    Substituïda
                                  </button>
                                </div>
                              )}
                            </div>
                          </div>
                          {d.notes && (
                            <p className="text-slate-600 dark:text-slate-400 pt-2 border-t border-slate-100 dark:border-slate-800">
                              {d.notes}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* TAB 4: NOTES I COMENTARIS */}
              {tab === "notes" && (
                <div className="space-y-5">
                  <form
                    onSubmit={handleAfegirNota}
                    className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 space-y-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label className="font-bold text-slate-800 dark:text-slate-200">
                        Afegir comentari a la bitàcora del proveïdor
                      </label>
                      <select
                        value={notaTipus}
                        onChange={(e) => setNotaTipus(e.target.value)}
                        className="px-2.5 py-1 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 text-xs font-medium"
                      >
                        <option value="GENERAL">General</option>
                        <option value="COMERCIAL">Comercial / Preus</option>
                        <option value="INCIDENCIA">Incidència entrega / qualitat</option>
                        <option value="CAE">Documentació CAE</option>
                        {!isEnginyer && <option value="COMPTABILITAT">Comptabilitat (només Direcció/Sec.)</option>}
                      </select>
                    </div>
                    <textarea
                      rows={3}
                      required
                      value={notaContingut}
                      onChange={(e) => setNotaContingut(e.target.value)}
                      placeholder="Escriu un comentari, acord comercial, incidència d'entrega o recordatori... (accessible també pel Copilot IA)"
                      className="w-full p-2.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 text-xs"
                    />
                    <div className="flex justify-end">
                      <button
                        type="submit"
                        disabled={savingNota || !notaContingut.trim()}
                        className="px-4 py-1.5 rounded-lg bg-primary text-primary-foreground font-semibold disabled:opacity-50"
                      >
                        {savingNota ? "Desant..." : "Afegir comentari"}
                      </button>
                    </div>
                  </form>

                  {data?.notes_historial.length === 0 ? (
                    <div className="p-8 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-xs text-slate-500">
                      Encara no hi ha comentaris a la bitàcora d&apos;aquest proveïdor.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {data?.notes_historial.map((n) => (
                        <div
                          key={n.id}
                          className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 font-semibold text-[11px]">
                                {n.tipus}
                              </span>
                              <span className="font-semibold text-slate-800 dark:text-slate-200">
                                {n.autor_nom || "Equip Gestió"}
                              </span>
                              <span className="text-slate-400 font-mono text-[11px]">
                                {fmtDate(n.created_at)}
                              </span>
                            </div>
                            {!isEnginyer && (
                              <button
                                type="button"
                                onClick={() => handleEliminarNota(n.id)}
                                className="p-1 text-slate-400 hover:text-rose-600 transition-colors"
                                title="Eliminar comentari"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                          <p className="text-slate-700 dark:text-slate-300 whitespace-pre-wrap leading-relaxed">
                            {n.contingut}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* TAB 5: CAE & CATÀLEG D'ARTICLES */}
              {tab === "cae" && (
                <div className="space-y-6">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                          Expedient documental CAE &amp; Pòlisses RC (RD 171/2004)
                        </h3>
                        <p className="text-xs text-slate-500">
                          Custodiat exclusivament al disc dur sobirà de l&apos;empresa via Túnel WSS.
                        </p>
                      </div>
                      <span
                        className={`px-2.5 py-1 rounded-full text-xs font-bold ${
                          prov.estat_cae === "EN_VIGOR"
                            ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                            : prov.estat_cae === "CADUCAT" || prov.estat_cae === "CRITIC"
                            ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300"
                            : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                        }`}
                      >
                        {prov.estat_cae}
                        {prov.dies_restants_cae !== null
                          ? ` (${prov.dies_restants_cae < 0 ? `${Math.abs(prov.dies_restants_cae)}d vençut` : `${prov.dies_restants_cae}d`})`
                          : ""}
                      </span>
                    </div>

                    {data?.documents_cae.length === 0 ? (
                      <div className="p-6 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-xs text-slate-500">
                        Encara no s&apos;ha pujat cap pòlissa RC ni certificat CAE.
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {data?.documents_cae.map((doc) => (
                          <div
                            key={doc.id}
                            className="p-3.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex items-center justify-between gap-3 text-xs"
                          >
                            <div>
                              <p className="font-semibold text-slate-900 dark:text-white">
                                {TIPUS_CAE_LABEL[doc.tipus_document] || doc.tipus_document}
                              </p>
                              <p className="text-slate-500 font-mono mt-0.5">
                                Caducitat: {fmtDate(doc.data_caducitat)} ·{" "}
                                {doc.dies_restants < 0
                                  ? `Caducat fa ${Math.abs(doc.dies_restants)} dies`
                                  : `Vigent (${doc.dies_restants} dies restants)`}
                              </p>
                            </div>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => handleDescarregarCae(doc.id)}
                                className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 font-semibold flex items-center gap-1"
                              >
                                <Download className="w-3.5 h-3.5" />
                                Obrir
                              </button>
                              {!isEnginyer && (
                                <button
                                  type="button"
                                  onClick={() => handleEliminarCae(doc.id)}
                                  className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600"
                                  title="Eliminar document"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {alternatives.length > 0 && (
                      <div className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 space-y-2 text-xs">
                        <p className="font-bold text-amber-900 dark:text-amber-200">
                          Subcontractes alternatives homologades amb CAE en vigor:
                        </p>
                        <div className="space-y-1.5">
                          {alternatives.map((alt) => (
                            <div
                              key={alt.id}
                              className="p-2 rounded-lg bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-900 flex items-center justify-between"
                            >
                              <div>
                                <span className="font-semibold text-slate-900 dark:text-white">
                                  {alt.rao_social}
                                </span>
                                <span className="text-slate-500 ml-2 font-mono">{alt.telefon || ""}</span>
                              </div>
                              <span className="text-emerald-700 dark:text-emerald-400 font-mono text-[11px]">
                                {alt.dies_restants_cae}d vigència
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {!isEnginyer && (
                      <form
                        onSubmit={handlePujarCae}
                        className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 space-y-3 text-xs"
                      >
                        <p className="font-bold text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
                          <Upload className="w-3.5 h-3.5 text-primary" />
                          Pujar nou document CAE / Pòlissa RC
                        </p>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                          <div>
                            <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                              Tipus de document
                            </label>
                            <select
                              value={caeTipus}
                              onChange={(e) => setCaeTipus(e.target.value)}
                              className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                            >
                              {Object.entries(TIPUS_CAE_LABEL).map(([k, v]) => (
                                <option key={k} value={k}>
                                  {v}
                                </option>
                              ))}
                            </select>
                          </div>
                          <div>
                            <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                              Data de caducitat *
                            </label>
                            <input
                              type="date"
                              required
                              value={caeCaducitat}
                              onChange={(e) => setCaeCaducitat(e.target.value)}
                              className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                            />
                          </div>
                          <div className="sm:col-span-2">
                            <input
                              type="file"
                              required
                              accept=".pdf,image/png,image/jpeg,image/webp"
                              onChange={(e) => setCaeFitxer(e.target.files?.[0] || null)}
                              className="w-full text-xs"
                            />
                          </div>
                        </div>
                        <div className="flex justify-end">
                          <button
                            type="submit"
                            disabled={savingCae || !caeFitxer}
                            className="px-4 py-1.5 rounded-lg bg-primary text-primary-foreground font-semibold disabled:opacity-50"
                          >
                            {savingCae ? "Pujant..." : "Pujar document CAE"}
                          </button>
                        </div>
                      </form>
                    )}
                  </div>

                  {/* CATÀLEG D'ARTICLES VINCULATS */}
                  <div className="space-y-3 pt-4 border-t border-slate-200 dark:border-slate-800">
                    <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
                      <Package className="w-4 h-4 text-primary" />
                      Articles subministrats al magatzem ({data?.articles.length || 0})
                    </h3>
                    {data?.articles.length === 0 ? (
                      <p className="text-xs text-slate-500">
                        Cap article del magatzem vinculat encara a aquest proveïdor.
                      </p>
                    ) : (
                      <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                        <table className="w-full text-left text-xs">
                          <thead className="bg-slate-50 dark:bg-slate-800/70 text-slate-500 border-b border-slate-200 dark:border-slate-800">
                            <tr>
                              <th className="p-2.5 font-semibold">Ref.</th>
                              <th className="p-2.5 font-semibold">Article</th>
                              <th className="p-2.5 font-semibold text-right">Estoc disp.</th>
                              {!isEnginyer && <th className="p-2.5 font-semibold text-right">Cost PMP</th>}
                              {!isEnginyer && <th className="p-2.5 font-semibold text-right">Dte.</th>}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                            {data?.articles.map((art) => (
                              <tr key={art.id}>
                                <td className="p-2.5 font-mono text-slate-600 dark:text-slate-300">
                                  {art.referencia_inventari}
                                </td>
                                <td className="p-2.5 font-medium text-slate-900 dark:text-white">
                                  {art.nom}
                                </td>
                                <td className={`p-2.5 text-right font-mono font-semibold ${art.estoc_disponible <= art.estoc_minim ? "text-rose-600" : "text-slate-800 dark:text-slate-200"}`}>
                                  {art.estoc_disponible} {art.unitat_mesura}
                                </td>
                                {!isEnginyer && (
                                  <td className="p-2.5 text-right font-mono">{fmtEur(art.preu_cost)}</td>
                                )}
                                {!isEnginyer && (
                                  <td className="p-2.5 text-right font-mono">
                                    {(art.descompte_proveidor ?? 0).toFixed(1)}%
                                  </td>
                                )}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>

      {/* MODAL DETALL D'ALBARÀ */}
      {albaraDetall && (
        <div
          className="fixed inset-0 z-[60] bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => setAlbaraDetall(null)}
        >
          <div
            className="w-full max-w-3xl max-h-[85vh] bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-2xl flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-3 bg-slate-50 dark:bg-slate-900/90">
              <div>
                <div className="flex items-center gap-2">
                  <FileText className="w-4 h-4 text-primary" />
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white font-mono">
                    Albarà #{albaraDetall.numero_albara}
                  </h3>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                    {albaraDetall.estat}
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  {albaraDetall.proveidor_nom} ({albaraDetall.proveidor_nif}) · Data: {fmtDate(albaraDetall.data_albara)}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setAlbaraDetall(null)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-white hover:bg-slate-200/60 dark:hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
              <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-slate-500">Estat de facturació</p>
                  {albaraDetall.facturat && albaraDetall.factura_numero ? (
                    <div className="flex items-center gap-2 mt-0.5">
                      <span className="font-mono font-bold text-emerald-700 dark:text-emerald-400">
                        Vinculat a factura {albaraDetall.factura_numero}
                      </span>
                      {albaraDetall.factura_id && !isEnginyer && (
                        <button
                          type="button"
                          onClick={() => obrirDetallFactura(albaraDetall.factura_id!)}
                          className="text-primary font-semibold hover:underline"
                        >
                          Obrir factura →
                        </button>
                      )}
                    </div>
                  ) : (
                    <p className="font-semibold text-amber-600 dark:text-amber-400 mt-0.5">
                      Pendent de factura (els albarans no es paguen directament)
                    </p>
                  )}
                </div>
                {!isEnginyer && (
                  <div className="text-right">
                    <p className="text-slate-500">Import net estimat</p>
                    <p className="text-lg font-bold font-mono tabular-nums text-slate-900 dark:text-white">
                      {fmtEur(albaraDetall.import_total)}
                    </p>
                  </div>
                )}
              </div>

              {albaraDetall.linies.length === 0 ? (
                <div className="p-6 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-center text-slate-500">
                  Aquest albarà no té detall de línies registrat al disc sobirà ni moviments d&apos;estoc associats.
                </div>
              ) : (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                  <table className="w-full text-left">
                    <thead className="bg-slate-50 dark:bg-slate-800/70 text-slate-500 border-b border-slate-200 dark:border-slate-800">
                      <tr>
                        <th className="p-2.5 font-semibold">Ref.</th>
                        <th className="p-2.5 font-semibold">Descripció</th>
                        <th className="p-2.5 font-semibold text-center">Tipus</th>
                        <th className="p-2.5 font-semibold text-right">Qt.</th>
                        {!isEnginyer && <th className="p-2.5 font-semibold text-right">Preu u.</th>}
                        {!isEnginyer && <th className="p-2.5 font-semibold text-right">Dte.</th>}
                        {!isEnginyer && <th className="p-2.5 font-semibold text-right">Import net</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {albaraDetall.linies.map((l, idx) => (
                        <tr key={idx}>
                          <td className="p-2.5 font-mono text-slate-500">{l.referencia || "—"}</td>
                          <td className="p-2.5 font-medium text-slate-900 dark:text-white">{l.nom}</td>
                          <td className="p-2.5 text-center">
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                l.tipus === "EINA"
                                  ? "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300"
                                  : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                              }`}
                            >
                              {l.tipus}
                            </span>
                          </td>
                          <td className="p-2.5 text-right font-mono tabular-nums">{l.quantitat}</td>
                          {!isEnginyer && (
                            <td className="p-2.5 text-right font-mono tabular-nums">
                              {fmtEur(l.preu_unitari)}
                            </td>
                          )}
                          {!isEnginyer && (
                            <td className="p-2.5 text-right font-mono tabular-nums text-slate-500">
                              {(l.descompte_percent ?? 0).toFixed(1)}%
                            </td>
                          )}
                          {!isEnginyer && (
                            <td className="p-2.5 text-right font-mono tabular-nums font-semibold">
                              {fmtEur(l.import_net)}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {albaraDetall.notes && (
                <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-300">
                  <strong>Notes:</strong> {albaraDetall.notes}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* MODAL DETALL DE FACTURA DE PROVEÏDOR I REGISTRE DE PAGAMENT */}
      {facturaDetall && !isEnginyer && (
        <div
          className="fixed inset-0 z-[60] bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => setFacturaDetall(null)}
        >
          <div
            className="w-full max-w-3xl max-h-[88vh] bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-2xl flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-3 bg-slate-50 dark:bg-slate-900/90">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <Receipt className="w-4 h-4 text-primary" />
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white font-mono">
                    Factura #{facturaDetall.numero_factura}
                  </h3>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                      facturaDetall.pagada
                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                        : facturaDetall.vencuda
                        ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300"
                        : facturaDetall.estat_pagament === "PARCIAL"
                        ? "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300"
                        : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                    }`}
                  >
                    {facturaDetall.pagada
                      ? "Pagada"
                      : facturaDetall.estat_pagament === "PARCIAL"
                      ? "Pagament parcial"
                      : facturaDetall.vencuda
                      ? "Vençuda"
                      : "Pendent de pagament"}
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  {facturaDetall.proveidor_nom} · Data: {fmtDate(facturaDetall.data_factura)}
                  {facturaDetall.data_venciment ? ` · Venciment: ${fmtDate(facturaDetall.data_venciment)}` : ""}
                  {facturaDetall.data_pagament_real ? ` · Pagada el: ${fmtDate(facturaDetall.data_pagament_real)}` : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {facturaDetall.te_pdf && (
                  <button
                    type="button"
                    onClick={() => handleObrirPdfFactura(facturaDetall.id)}
                    className="px-2.5 py-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-xs font-semibold inline-flex items-center gap-1"
                  >
                    <Download className="w-3.5 h-3.5" />
                    PDF
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setFacturaDetall(null)}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-white hover:bg-slate-200/60 dark:hover:bg-slate-800"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800">
                  <p className="text-slate-500">Base imposable</p>
                  <p className="font-mono font-bold tabular-nums text-sm mt-0.5">
                    {fmtEur(facturaDetall.base_imposable)}
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800">
                  <p className="text-slate-500">IVA</p>
                  <p className="font-mono font-bold tabular-nums text-sm mt-0.5">
                    {fmtEur(facturaDetall.quota_iva)}
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-primary/5 border border-primary/20">
                  <p className="text-slate-600 dark:text-slate-300">Total factura</p>
                  <p className="font-mono font-bold tabular-nums text-sm text-primary mt-0.5">
                    {fmtEur(facturaDetall.total)}
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800">
                  <p className="text-slate-500">Pendent de pagament</p>
                  <p className={`font-mono font-bold tabular-nums text-sm mt-0.5 ${facturaDetall.import_pendent > 0 ? "text-amber-600 dark:text-amber-400" : "text-emerald-600 dark:text-emerald-400"}`}>
                    {fmtEur(facturaDetall.import_pendent)}
                  </p>
                </div>
              </div>

              {facturaDetall.albarans_vinculats.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-slate-500 font-semibold">Albarans vinculats:</span>
                  {facturaDetall.albarans_vinculats.map((num) => (
                    <span
                      key={num}
                      className="px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 font-mono text-slate-700 dark:text-slate-300"
                    >
                      #{num}
                    </span>
                  ))}
                </div>
              )}

              {facturaDetall.linies.length > 0 && (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                  <table className="w-full text-left">
                    <thead className="bg-slate-50 dark:bg-slate-800/70 text-slate-500 border-b border-slate-200 dark:border-slate-800">
                      <tr>
                        <th className="p-2.5 font-semibold">Ref.</th>
                        <th className="p-2.5 font-semibold">Concepte</th>
                        <th className="p-2.5 font-semibold text-right">Qt.</th>
                        <th className="p-2.5 font-semibold text-right">Preu u.</th>
                        <th className="p-2.5 font-semibold text-right">Import net</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {facturaDetall.linies.map((l, idx) => (
                        <tr key={idx}>
                          <td className="p-2.5 font-mono text-slate-500">{l.referencia || "—"}</td>
                          <td className="p-2.5 font-medium text-slate-900 dark:text-white">{l.nom}</td>
                          <td className="p-2.5 text-right font-mono tabular-nums">{l.quantitat}</td>
                          <td className="p-2.5 text-right font-mono tabular-nums">{fmtEur(l.preu_unitari)}</td>
                          <td className="p-2.5 text-right font-mono tabular-nums font-semibold">
                            {fmtEur(l.import_net)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {/* FORMULARI REGISTRE DE PAGAMENT */}
              <form
                onSubmit={handleRegistrarPagamentFactura}
                className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 space-y-3"
              >
                <p className="font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
                  <CreditCard className="w-4 h-4 text-primary" />
                  Actualitzar estat de pagament de la factura
                </p>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div>
                    <label className="block font-semibold text-slate-600 dark:text-slate-300 mb-1">
                      Estat pagament
                    </label>
                    <select
                      value={pagEstat}
                      onChange={(e) => {
                        const v = e.target.value as "PAGADA" | "PARCIAL" | "PENDENT";
                        setPagEstat(v);
                        if (v === "PAGADA") setPagImport(Number(facturaDetall.total).toFixed(2));
                        if (v === "PENDENT") setPagImport("0.00");
                      }}
                      className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                    >
                      <option value="PAGADA">Pagada (100%)</option>
                      <option value="PARCIAL">Pagament parcial</option>
                      <option value="PENDENT">Pendent (0 €)</option>
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-600 dark:text-slate-300 mb-1">
                      Import pagat (€)
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      max={Number(facturaDetall.total)}
                      disabled={pagEstat !== "PARCIAL"}
                      value={pagImport}
                      onChange={(e) => setPagImport(e.target.value)}
                      className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono disabled:opacity-60"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-600 dark:text-slate-300 mb-1">
                      Data de pagament
                    </label>
                    <input
                      type="date"
                      disabled={pagEstat === "PENDENT"}
                      value={pagData}
                      onChange={(e) => setPagData(e.target.value)}
                      className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 disabled:opacity-60"
                    />
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <input
                    type="text"
                    value={pagNotes}
                    onChange={(e) => setPagNotes(e.target.value)}
                    placeholder="Referència de transferència o observació (opcional)..."
                    className="flex-1 min-w-[200px] p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                  />
                  <button
                    type="submit"
                    disabled={savingPag}
                    className="px-4 py-2 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 disabled:opacity-50"
                  >
                    {savingPag ? "Desant..." : "Guardar pagament"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      )}

      {loadingDoc && (
        <div className="fixed inset-0 z-[70] bg-slate-950/30 flex items-center justify-center">
          <div className="px-4 py-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-xs font-semibold shadow-xl">
            Carregant detall del document...
          </div>
        </div>
      )}
    </div>
  );
}
