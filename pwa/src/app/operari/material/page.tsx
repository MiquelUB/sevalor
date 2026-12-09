"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  Package,
  Wrench,
  CheckCircle2,
  AlertTriangle,
  Plus,
  Minus,
  Truck,
  Scissors,
  CheckSquare,
  Square,
  RefreshCw,
  Search,
  X,
  Loader2,
  ArrowDownLeft,
  ArrowUpRight,
  RotateCcw,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  getActiveOrdreId,
  isOrdreActivaEstat,
  OT_COMPLETED_EVENT,
  setActiveOrdreId,
} from "@/lib/active-ot";

interface MaterialItem {
  id: string;
  ordre_treball_id?: string | null;
  ordre_codi?: string | null;
  article_id?: string | null;
  nom: string;
  referencia: string;
  quantitat_programada: number;
  quantitat_carregada_pick_in?: number;
  unitat: string;
  es_eina: boolean;
  format_continu?: boolean;
  carregat_pick_in: boolean;
  confirmat_bd?: boolean;
  retornat_pick_out: number;
  quantitat_mermada: number;
  origen_estoc: "NAU" | "FURGONETA" | string;
  magatzem_nom?: string | null;
}

interface EstocFurgonetaItem {
  estoc_id: string;
  article_id: string;
  nom: string;
  referencia: string;
  codi_barres?: string | null;
  unitat: string;
  format_continu: boolean;
  quantitat_fisica: number;
  quantitat_disponible: number;
}

interface EstocFurgonetaResponse {
  magatzem_id: string | null;
  magatzem_nom: string | null;
  vehicle_id: string | null;
  vehicle_matricula: string | null;
  vehicle_model: string | null;
  items: EstocFurgonetaItem[];
}

interface FeinaResum {
  id: string;
  codi: string;
  titol: string;
  estat: string;
}

interface EinaPickingItem {
  id: string;
  nom: string;
  model?: string | null;
  numero_serie: string;
  referencia_fabricant?: string | null;
  estat: string;
  ordre_treball_id?: string | null;
  ordre_codi?: string | null;
  custodiat_per_operari_id?: string | null;
  magatzem_id?: string | null;
  magatzem_nom?: string | null;
  observacions?: string | null;
  incidencies?: string | null;
}

interface EinesPickingResponse {
  eines_assignades: EinaPickingItem[];
  eines_disponibles: EinaPickingItem[];
}

type FaseMaterial = "PICK_IN" | "OBRA" | "PICK_OUT" | "EINES";

function parseInitialFase(rawFase: string | null, rawTab: string | null): FaseMaterial {
  const val = (rawFase || rawTab || "").toUpperCase();
  if (val === "OBRA" || val === "FURGONETA") return "OBRA";
  if (val === "PICK_OUT" || val === "PICKOUT") return "PICK_OUT";
  if (val === "EINES" || val === "TOOLS") return "EINES";
  return "PICK_IN";
}

function parseNumericInput(raw: string): number | null {
  const cleaned = raw.trim().replace(",", ".");
  if (!cleaned) return null;
  const num = Number(cleaned);
  return Number.isFinite(num) ? num : null;
}

function sanitizeNumericDraft(raw: string, allowDecimal: boolean): string | null {
  const normalized = raw.replace(",", ".");
  const pattern = allowDecimal ? /^\d*\.?\d*$/ : /^\d*$/;
  if (!pattern.test(normalized)) return null;
  return normalized;
}

function OperariMaterialContent() {
  const searchParams = useSearchParams();
  const paramOrdreId = searchParams.get("ordre_id") || "";
  const paramFase = searchParams.get("fase");
  const paramTab = searchParams.get("tab");

  const [ordreActivaId, setOrdreActivaId] = useState<string>(
    () => paramOrdreId || getActiveOrdreId()
  );
  const [feinesActives, setFeinesActives] = useState<FeinaResum[]>([]);
  const [feinesCarregades, setFeinesCarregades] = useState<boolean>(false);
  const [fase, setFase] = useState<FaseMaterial>(() =>
    parseInitialFase(paramFase, paramTab)
  );

  useEffect(() => {
    if (paramFase || paramTab) {
      setFase(parseInitialFase(paramFase, paramTab));
    }
  }, [paramFase, paramTab]);

  useEffect(() => {
    if (paramOrdreId && paramOrdreId !== ordreActivaId) {
      setOrdreActivaId(paramOrdreId);
      setActiveOrdreId(paramOrdreId);
    }
  }, [paramOrdreId, ordreActivaId]);

  const [materials, setMaterials] = useState<MaterialItem[]>([]);
  const [pickOutDrafts, setPickOutDrafts] = useState<
    Record<string, { retorn: string; merma: string }>
  >({});
  const [loading, setLoading] = useState<boolean>(true);
  const [desant, setDesant] = useState<boolean>(false);
  const [retornantVanId, setRetornantVanId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tipus: "ok" | "error"; text: string } | null>(null);

  // Eines en custòdia (Pick-In / Pick-Out d'eines)
  const [einesAssignades, setEinesAssignades] = useState<EinaPickingItem[]>([]);
  const [einesDisponibles, setEinesDisponibles] = useState<EinaPickingItem[]>([]);
  const [loadingEines, setLoadingEines] = useState<boolean>(false);
  const [einaProcessantId, setEinaProcessantId] = useState<string | null>(null);
  const [showEinesDispModal, setShowEinesDispModal] = useState<boolean>(false);
  const [cercaEinaDisp, setCercaEinaDisp] = useState<string>("");
  const [destiPickInEina, setDestiPickInEina] = useState<"CUSTODIADA" | "EN_VEHICLE">("CUSTODIADA");
  const [einaPickOutAvaria, setEinaPickOutAvaria] = useState<EinaPickingItem | null>(null);
  const [avariaEinaText, setAvariaEinaText] = useState<string>("");

  // Magatzem del vehicle (Furgoneta)
  const [vanStock, setVanStock] = useState<EstocFurgonetaResponse | null>(null);
  const [loadingVan, setLoadingVan] = useState<boolean>(false);
  const [showVanModal, setShowVanModal] = useState<boolean>(false);
  const [cercaVan, setCercaVan] = useState<string>("");
  const [vanItemSel, setVanItemSel] = useState<EstocFurgonetaItem | null>(null);
  const [vanQuantitat, setVanQuantitat] = useState<string>("1");
  const [vanMerma, setVanMerma] = useState<string>("0");
  const [vanNotes, setVanNotes] = useState<string>("");
  const [enviantVan, setEnviantVan] = useState<boolean>(false);

  // Incidència real de magatzem (desquadrament real a nau)
  const [showIncModal, setShowIncModal] = useState<boolean>(false);
  const [incText, setIncText] = useState<string>("");
  const [enviantInc, setEnviantInc] = useState<boolean>(false);

  const carregarFeines = useCallback(async () => {
    try {
      const data = await apiFetch<FeinaResum[]>("/operari/feines");
      const list = (Array.isArray(data) ? data : []).filter((f) =>
        isOrdreActivaEstat(f.estat)
      );
      setFeinesActives(list);
      const candidate = paramOrdreId || ordreActivaId || getActiveOrdreId();
      const existsInActives = candidate && list.some((f) => f.id === candidate);
      if (existsInActives) {
        if (candidate !== ordreActivaId) setOrdreActivaId(candidate);
        setActiveOrdreId(candidate);
      } else if (list.length > 0) {
        const activa = list.find((f) =>
          ["EN_CURS", "EN_RUTA", "EN_OBRA", "ASSIGNADA", "PROGRAMADA", "PENDENT", "PAUSADA"].includes(
            (f.estat || "").toUpperCase()
          )
        );
        const nextId = (activa || list[0]).id;
        setOrdreActivaId(nextId);
        setActiveOrdreId(nextId);
      } else {
        setOrdreActivaId("");
      }
    } catch {
      // mode offline silenciós
    } finally {
      setFeinesCarregades(true);
    }
  }, [paramOrdreId, ordreActivaId]);

  const carregarMaterials = useCallback(async (targetOrdreId?: string) => {
    const otParam = targetOrdreId !== undefined ? targetOrdreId : ordreActivaId;
    if (!otParam) {
      setMaterials([]);
      setPickOutDrafts({});
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const url = `/operari/materials?ordre_treball_id=${encodeURIComponent(otParam)}`;
      const data = await apiFetch<MaterialItem[]>(url);
      const items = Array.isArray(data) ? data : [];
      const mapped = items.map((m) => {
        const confirmatServidor = Boolean(m.carregat_pick_in);
        return {
          ...m,
          carregat_pick_in: confirmatServidor,
          confirmat_bd: confirmatServidor,
          retornat_pick_out: Number(m.retornat_pick_out ?? 0),
          quantitat_mermada: Number(m.quantitat_mermada ?? 0),
          origen_estoc: (m.origen_estoc || "NAU").toUpperCase(),
        };
      });
      setMaterials(mapped);
      const drafts: Record<string, { retorn: string; merma: string }> = {};
      for (const m of mapped) {
        drafts[m.id] = {
          retorn: String(m.retornat_pick_out ?? 0),
          merma: String(m.quantitat_mermada ?? 0),
        };
      }
      setPickOutDrafts(drafts);
    } catch {
      setMaterials([]);
      setPickOutDrafts({});
    } finally {
      setLoading(false);
    }
  }, [ordreActivaId]);

  const carregarEstocFurgoneta = useCallback(async (targetOrdreId?: string) => {
    const otParam = targetOrdreId !== undefined ? targetOrdreId : ordreActivaId;
    if (!otParam) {
      setVanStock(null);
      setLoadingVan(false);
      return;
    }
    setLoadingVan(true);
    try {
      const url = `/operari/picking/vehicle-stock?ordre_treball_id=${encodeURIComponent(otParam)}`;
      const data = await apiFetch<EstocFurgonetaResponse>(url);
      setVanStock(data || null);
    } catch {
      setVanStock(null);
    } finally {
      setLoadingVan(false);
    }
  }, [ordreActivaId]);

  const carregarEines = useCallback(async (targetOrdreId?: string) => {
    const otParam = targetOrdreId !== undefined ? targetOrdreId : ordreActivaId;
    if (!otParam) {
      setEinesAssignades([]);
      setEinesDisponibles([]);
      setLoadingEines(false);
      return;
    }
    setLoadingEines(true);
    try {
      const url = `/operari/picking/eines?ordre_treball_id=${encodeURIComponent(otParam)}&incloure_disponibles=true`;
      const data = await apiFetch<EinesPickingResponse>(url);
      setEinesAssignades(Array.isArray(data?.eines_assignades) ? data.eines_assignades : []);
      setEinesDisponibles(Array.isArray(data?.eines_disponibles) ? data.eines_disponibles : []);
    } catch {
      setEinesAssignades([]);
      setEinesDisponibles([]);
    } finally {
      setLoadingEines(false);
    }
  }, [ordreActivaId]);

  useEffect(() => {
    void carregarFeines();
    const handleCompleted = () => {
      void carregarFeines();
    };
    window.addEventListener(OT_COMPLETED_EVENT, handleCompleted);
    return () => window.removeEventListener(OT_COMPLETED_EVENT, handleCompleted);
  }, [carregarFeines]);

  useEffect(() => {
    if (!feinesCarregades && !paramOrdreId) return;
    // En canviar d'OT, esborrar immediatament dades anteriors abans de carregar la nova OT
    setMaterials([]);
    setPickOutDrafts({});
    setVanStock(null);
    setEinesAssignades([]);
    setVanItemSel(null);
    setShowVanModal(false);
    setFeedback(null);
    void carregarMaterials(ordreActivaId);
    void carregarEstocFurgoneta(ordreActivaId);
    void carregarEines(ordreActivaId);
  }, [ordreActivaId, feinesCarregades, paramOrdreId, carregarMaterials, carregarEstocFurgoneta, carregarEines]);

  // Refresc automàtic de l'estoc de la furgoneta en recuperar el focus de la pestanya
  useEffect(() => {
    const handleRefresh = () => {
      if (document.visibilityState === "visible" && ordreActivaId) {
        void carregarEstocFurgoneta(ordreActivaId);
      }
    };
    window.addEventListener("focus", handleRefresh);
    document.addEventListener("visibilitychange", handleRefresh);
    return () => {
      window.removeEventListener("focus", handleRefresh);
      document.removeEventListener("visibilitychange", handleRefresh);
    };
  }, [ordreActivaId, carregarEstocFurgoneta]);

  const handlePickInEina = async (
    eina: EinaPickingItem,
    desti: "CUSTODIADA" | "EN_VEHICLE" = destiPickInEina
  ) => {
    setEinaProcessantId(eina.id);
    setFeedback(null);
    try {
      await apiFetch(`/operari/picking/eines/${eina.id}/pick-in`, {
        method: "POST",
        body: JSON.stringify({
          ordre_treball_id: ordreActivaId || null,
          desti,
        }),
      });
      setFeedback({
        tipus: "ok",
        text:
          desti === "EN_VEHICLE"
            ? `Pick-In confirmat: ${eina.nom} carregada a la furgoneta.`
            : `Pick-In confirmat: ${eina.nom} assignada en custòdia.`,
      });
      setShowEinesDispModal(false);
      await carregarEines(ordreActivaId);
    } catch (err: unknown) {
      setFeedback({
        tipus: "error",
        text: err instanceof Error ? err.message : "Error en fer Pick-In de l'eina.",
      });
    } finally {
      setEinaProcessantId(null);
    }
  };

  const handlePickOutEina = async (
    eina: EinaPickingItem,
    estatRetorn: "DISPONIBLE" | "AVARIADA",
    incidencia?: string
  ) => {
    setEinaProcessantId(eina.id);
    setFeedback(null);
    try {
      await apiFetch(`/operari/picking/eines/${eina.id}/pick-out`, {
        method: "POST",
        body: JSON.stringify({
          ordre_treball_id: ordreActivaId || eina.ordre_treball_id || null,
          estat_retorn: estatRetorn,
          incidencia: incidencia?.trim() || undefined,
        }),
      });
      setFeedback({
        tipus: "ok",
        text:
          estatRetorn === "AVARIADA"
            ? `Pick-Out amb avaria registrat per a ${eina.nom}. Oficina avisada.`
            : `Pick-Out completat: ${eina.nom} retornada disponible al magatzem.`,
      });
      setEinaPickOutAvaria(null);
      setAvariaEinaText("");
      await carregarEines(ordreActivaId);
    } catch (err: unknown) {
      setFeedback({
        tipus: "error",
        text: err instanceof Error ? err.message : "Error en fer Pick-Out de l'eina.",
      });
    } finally {
      setEinaProcessantId(null);
    }
  };

  const einesDispFiltrades = useMemo(() => {
    const q = cercaEinaDisp.trim().toLowerCase();
    if (!q) return einesDisponibles;
    return einesDisponibles.filter(
      (e) =>
        e.nom.toLowerCase().includes(q) ||
        e.numero_serie.toLowerCase().includes(q) ||
        (e.model || "").toLowerCase().includes(q) ||
        (e.referencia_fabricant || "").toLowerCase().includes(q)
    );
  }, [einesDisponibles, cercaEinaDisp]);

  const materialsNau = useMemo(
    () => materials.filter((m) => m.origen_estoc !== "FURGONETA"),
    [materials]
  );
  const materialsFurgoneta = useMemo(
    () => materials.filter((m) => m.origen_estoc === "FURGONETA"),
    [materials]
  );

  const marcatsCount = materialsNau.filter((m) => m.carregat_pick_in).length;
  const confirmatsBdCount = materialsNau.filter((m) => m.confirmat_bd).length;
  const totalNauCount = materialsNau.length;
  const percentPickIn =
    totalNauCount > 0 ? Math.round((marcatsCount / totalNauCount) * 100) : 0;
  const totsMarcats = totalNauCount > 0 && marcatsCount === totalNauCount;
  const totsConfirmatsBd = totalNauCount > 0 && confirmatsBdCount === totalNauCount;

  const handleToggleCheck = (id: string) => {
    setMaterials((prev) =>
      prev.map((m) =>
        m.id === id ? { ...m, carregat_pick_in: !m.carregat_pick_in } : m
      )
    );
  };

  const handleMarcarTots = () => {
    setMaterials((prev) =>
      prev.map((m) =>
        m.origen_estoc !== "FURGONETA" ? { ...m, carregat_pick_in: true } : m
      )
    );
  };

  const handleConfirmarPickIn = async () => {
    const aConfirmar = materialsNau.filter((m) => m.carregat_pick_in);
    if (aConfirmar.length === 0) return;

    setDesant(true);
    setFeedback(null);
    try {
      await apiFetch("/operari/picking/linies/batch", {
        method: "PUT",
        body: JSON.stringify({
          items: aConfirmar.map((m) => ({
            linia_id: m.id,
            quantitat_carregada_pick_in: m.quantitat_programada,
          })),
        }),
      });
      await carregarMaterials(ordreActivaId);
      setFeedback({
        tipus: "ok",
        text: `Pick-In confirmat al magatzem (${aConfirmar.length} de ${totalNauCount} línies desades).`,
      });
      setFase("OBRA");
    } catch (err: unknown) {
      await carregarMaterials(ordreActivaId);
      setFeedback({
        tipus: "error",
        text: err instanceof Error ? err.message : "Error en confirmar el Pick-In. Cap canvi parcial no s'ha desat.",
      });
    } finally {
      setDesant(false);
    }
  };

  const handleRetornCanvi = (id: string, valor: number, syncDraft = true) => {
    let clampedVal = 0;
    setMaterials((prev) =>
      prev.map((m) => {
        if (m.id !== id) return m;
        const base = m.quantitat_carregada_pick_in || m.quantitat_programada;
        const maxRetorn = Math.max(0, +(base - (m.quantitat_mermada || 0)).toFixed(3));
        clampedVal = +Math.max(0, Math.min(maxRetorn, valor)).toFixed(3);
        return {
          ...m,
          retornat_pick_out: clampedVal,
        };
      })
    );
    if (syncDraft) {
      setPickOutDrafts((prev) => ({
        ...prev,
        [id]: {
          retorn: String(clampedVal),
          merma: prev[id]?.merma ?? "0",
        },
      }));
    }
  };

  const handleMermaCanvi = (id: string, valor: number, syncDraft = true) => {
    let clampedVal = 0;
    setMaterials((prev) =>
      prev.map((m) => {
        if (m.id !== id) return m;
        const base = m.quantitat_carregada_pick_in || m.quantitat_programada;
        const maxMerma = Math.max(0, +(base - (m.retornat_pick_out || 0)).toFixed(3));
        clampedVal = +Math.max(0, Math.min(maxMerma, valor)).toFixed(3);
        return {
          ...m,
          quantitat_mermada: clampedVal,
        };
      })
    );
    if (syncDraft) {
      setPickOutDrafts((prev) => ({
        ...prev,
        [id]: {
          retorn: prev[id]?.retorn ?? "0",
          merma: String(clampedVal),
        },
      }));
    }
  };

  const handlePickOutDraftInput = (
    m: MaterialItem,
    field: "retorn" | "merma",
    rawValue: string
  ) => {
    const sanitized = sanitizeNumericDraft(rawValue, Boolean(m.format_continu));
    if (sanitized === null) return;
    setPickOutDrafts((prev) => ({
      ...prev,
      [m.id]: {
        retorn: field === "retorn" ? sanitized : (prev[m.id]?.retorn ?? String(m.retornat_pick_out ?? 0)),
        merma: field === "merma" ? sanitized : (prev[m.id]?.merma ?? String(m.quantitat_mermada ?? 0)),
      },
    }));
    const parsed = parseNumericInput(sanitized);
    if (parsed !== null) {
      if (field === "retorn") {
        handleRetornCanvi(m.id, parsed, false);
      } else {
        handleMermaCanvi(m.id, parsed, false);
      }
    } else if (sanitized === "") {
      if (field === "retorn") {
        handleRetornCanvi(m.id, 0, false);
      } else {
        handleMermaCanvi(m.id, 0, false);
      }
    }
  };

  const handlePickOutDraftBlur = (m: MaterialItem, field: "retorn" | "merma") => {
    const currentDraft =
      field === "retorn"
        ? (pickOutDrafts[m.id]?.retorn ?? String(m.retornat_pick_out ?? 0))
        : (pickOutDrafts[m.id]?.merma ?? String(m.quantitat_mermada ?? 0));
    const parsed = parseNumericInput(currentDraft) ?? 0;
    const base = m.quantitat_carregada_pick_in || m.quantitat_programada;
    const maxVal =
      field === "retorn"
        ? Math.max(0, +(base - (m.quantitat_mermada || 0)).toFixed(3))
        : Math.max(0, +(base - (m.retornat_pick_out || 0)).toFixed(3));
    const clamped = +Math.max(0, Math.min(maxVal, parsed)).toFixed(3);
    if (field === "retorn") {
      handleRetornCanvi(m.id, clamped, false);
    } else {
      handleMermaCanvi(m.id, clamped, false);
    }
    setPickOutDrafts((prev) => ({
      ...prev,
      [m.id]: {
        retorn: field === "retorn" ? String(clamped) : (prev[m.id]?.retorn ?? String(m.retornat_pick_out ?? 0)),
        merma: field === "merma" ? String(clamped) : (prev[m.id]?.merma ?? String(m.quantitat_mermada ?? 0)),
      },
    }));
  };

  const handleRetornarFurgoneta = async (m: MaterialItem) => {
    const carregat = Number(m.quantitat_carregada_pick_in || 0);
    const jaRetornat = Number(m.retornat_pick_out || 0);
    const merma = Number(m.quantitat_mermada || 0);
    const maxRetornable = Math.max(0, +(carregat - merma).toFixed(3));
    if (maxRetornable <= jaRetornat) return;

    setRetornantVanId(m.id);
    setFeedback(null);
    try {
      await apiFetch(`/operari/picking/linies/${m.id}`, {
        method: "PUT",
        body: JSON.stringify({
          quantitat_carregada_pick_in: carregat,
          quantitat_retornada_pick_out: maxRetornable,
          quantitat_mermada: merma,
        }),
      });
      await Promise.all([
        carregarMaterials(ordreActivaId),
        carregarEstocFurgoneta(ordreActivaId),
      ]);
      setFeedback({
        tipus: "ok",
        text: `Retornat ${+(maxRetornable - jaRetornat).toFixed(3)} ${m.unitat} de ${m.nom} al magatzem de la furgoneta.`,
      });
    } catch (err: unknown) {
      setFeedback({
        tipus: "error",
        text: err instanceof Error ? err.message : "No s'ha pogut retornar el material a la furgoneta.",
      });
    } finally {
      setRetornantVanId(null);
    }
  };

  const handleConfirmarPickOut = async () => {
    if (materialsNau.length === 0) return;

    setDesant(true);
    setFeedback(null);
    try {
      await apiFetch("/operari/picking/linies/batch", {
        method: "PUT",
        body: JSON.stringify({
          items: materialsNau.map((m) => ({
            linia_id: m.id,
            quantitat_carregada_pick_in:
              m.quantitat_carregada_pick_in && m.quantitat_carregada_pick_in > 0
                ? m.quantitat_carregada_pick_in
                : m.quantitat_programada,
            quantitat_retornada_pick_out: m.retornat_pick_out ?? 0,
            quantitat_mermada: m.quantitat_mermada ?? 0,
          })),
        }),
      });
      await carregarMaterials(ordreActivaId);
      setFeedback({
        tipus: "ok",
        text: "Pick-Out consolidat. Estoc del magatzem i balanç de l'ordre actualitzats.",
      });
    } catch (err: unknown) {
      await carregarMaterials(ordreActivaId);
      setFeedback({
        tipus: "error",
        text: err instanceof Error ? err.message : "Error en consolidar el Pick-Out.",
      });
    } finally {
      setDesant(false);
    }
  };

  const handleConsumirDeFurgoneta = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!vanItemSel) return;
    const otTarget = ordreActivaId || materials[0]?.ordre_treball_id || "";
    if (!otTarget) {
      setFeedback({
        tipus: "error",
        text: "Selecciona primer una ordre de treball activa per imputar el material de la furgoneta.",
      });
      return;
    }

    const qty = parseNumericInput(vanQuantitat) ?? 0;
    const merma = parseNumericInput(vanMerma) ?? 0;
    if (qty <= 0 || qty > vanItemSel.quantitat_disponible) {
      setFeedback({
        tipus: "error",
        text: `Quantitat invàlida. Disponible a la furgoneta: ${vanItemSel.quantitat_disponible} ${vanItemSel.unitat}.`,
      });
      return;
    }
    if (merma < 0 || merma > qty) {
      setFeedback({
        tipus: "error",
        text: "La merma no pot superar la quantitat consumida.",
      });
      return;
    }

    setEnviantVan(true);
    setFeedback(null);
    try {
      if (typeof navigator !== "undefined" && navigator.onLine) {
        await apiFetch("/operari/picking/consum-vehicle", {
          method: "POST",
          body: JSON.stringify({
            ordre_treball_id: otTarget,
            article_id: vanItemSel.article_id,
            quantitat: qty,
            quantitat_mermada: merma,
            magatzem_id: vanStock?.magatzem_id || undefined,
            notes: vanNotes.trim() || undefined,
          }),
        });
        setFeedback({
          tipus: "ok",
          text: `Imputats ${qty} ${vanItemSel.unitat} de ${vanItemSel.nom} des de ${vanStock?.magatzem_nom || "furgoneta"}.`,
        });
        await Promise.all([
          carregarMaterials(otTarget),
          carregarEstocFurgoneta(otTarget),
        ]);
      } else {
        const { addToSyncQueue } = await import("@/lib/offline/sync");
        await addToSyncQueue("USE_MATERIAL_FROM_VAN", {
          ordre_treball_id: otTarget,
          article_id: vanItemSel.article_id,
          quantitat: qty,
          quantitat_mermada: merma,
          magatzem_id: vanStock?.magatzem_id || null,
          notes: vanNotes.trim() || null,
          timestamp: Date.now(),
        });
        setFeedback({
          tipus: "ok",
          text: `Registrat offline (${qty} ${vanItemSel.unitat} de ${vanItemSel.nom}). Es descomptarà de la furgoneta en recuperar connexió.`,
        });
      }
      setShowVanModal(false);
      setVanItemSel(null);
      setVanQuantitat("1");
      setVanMerma("0");
      setVanNotes("");
    } catch (err: unknown) {
      setFeedback({
        tipus: "error",
        text:
          err instanceof Error
            ? err.message
            : "Error registrant el material de la furgoneta.",
      });
    } finally {
      setEnviantVan(false);
    }
  };

  const handleReportarIncidenciaMagatzem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!incText.trim()) return;
    setEnviantInc(true);
    setFeedback(null);
    try {
      await apiFetch("/operari/incidencies", {
        method: "POST",
        body: JSON.stringify({
          ordre_treball_id: ordreActivaId || null,
          ambit: "MAGATZEM",
          tipus: "DESQUADRAMENT_ESTOC",
          gravetat: "ALTA",
          estat: "VERMELL",
          text_observacions: incText.trim(),
        }),
      });
      setShowIncModal(false);
      setIncText("");
      setFeedback({
        tipus: "ok",
        text: "Incidència de magatzem enviada a l'oficina tècnica.",
      });
    } catch (err: unknown) {
      setFeedback({
        tipus: "error",
        text:
          err instanceof Error
            ? err.message
            : "Error enviant la incidència de magatzem.",
      });
    } finally {
      setEnviantInc(false);
    }
  };

  const vanItemsFiltrats = useMemo(() => {
    const items = vanStock?.items || [];
    const q = cercaVan.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (it) =>
        it.nom.toLowerCase().includes(q) ||
        it.referencia.toLowerCase().includes(q) ||
        (it.codi_barres || "").toLowerCase().includes(q)
    );
  }, [vanStock, cercaVan]);

  return (
    <div className="flex-1 flex flex-col bg-surface dark:bg-slate-950 text-on-surface dark:text-slate-100 transition-colors">
      {/* Capçalera */}
      <header className="bg-surface-container-lowest dark:bg-slate-900 text-primary dark:text-white p-4 border-b border-outline-variant/25 dark:border-slate-800 flex items-center justify-between gap-2">
        <div className="flex items-center gap-3 min-w-0">
          <Link
            href={ordreActivaId ? `/operari/feines/${ordreActivaId}` : "/operari/feines"}
            className="w-9 h-9 rounded-lg bg-surface-container-low dark:bg-slate-800 hover:bg-surface-container flex items-center justify-center text-primary dark:text-white transition-colors shrink-0"
          >
            <ArrowLeft className="w-4 h-4" />
          </Link>
          <div className="min-w-0">
            <h1 className="text-base font-extrabold leading-tight text-primary dark:text-white truncate">
              Materials i magatzem
            </h1>
            <p className="text-xs text-on-surface-variant dark:text-slate-400 truncate">
              {fase === "PICK_IN"
                ? "Càrrega matinal (Nau)"
                : fase === "OBRA"
                ? "Execució a camp i furgoneta"
                : fase === "PICK_OUT"
                ? "Retorn a nau, mermes i balanç"
                : "Custòdia d'eines: Pick-In i Pick-Out"}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setShowIncModal(true)}
          className="px-2.5 py-1.5 rounded-lg text-xs font-bold bg-error-container/30 text-error border border-error/30 flex items-center gap-1 shrink-0 cursor-pointer"
          title="Notificar manca o desquadrament real d'estoc a nau"
        >
          <AlertTriangle className="w-3.5 h-3.5" />
          <span className="hidden xs:inline">Incidència</span>
        </button>
      </header>

      {/* Selector d'ordre de treball si l'operari en té diverses */}
      {feinesActives.length > 0 && (
        <div className="bg-surface-container-low/70 dark:bg-slate-900/70 px-3 sm:px-4 py-2 border-b border-outline-variant/20 flex items-center justify-between gap-2 min-w-0">
          <label className="text-xs font-semibold text-on-surface-variant shrink-0">
            Ordre activa
          </label>
          <select
            data-testid="select-material-ordre-activa"
            value={ordreActivaId}
            onChange={(e) => {
              const nextId = e.target.value;
              setOrdreActivaId(nextId);
              setActiveOrdreId(nextId);
            }}
            className="flex-1 min-w-0 max-w-xs px-2.5 py-1.5 rounded-lg bg-surface-container-lowest dark:bg-slate-800 border border-outline-variant/40 text-xs font-semibold text-primary dark:text-white truncate"
          >
            {feinesActives.map((f) => (
              <option key={f.id} value={f.id}>
                {f.codi} — {f.titol}
              </option>
            ))}
          </select>
        </div>
      )}

      {/* Pestanyes de Fase */}
      <div className="bg-surface-container-lowest dark:bg-slate-900 border-b border-outline-variant/25 dark:border-slate-800 grid grid-cols-4 text-[10px] sm:text-[11px] font-bold">
        {[
          { id: "PICK_IN" as const, label: "1. Pick In" },
          { id: "OBRA" as const, label: "2. Furgoneta" },
          { id: "PICK_OUT" as const, label: "3. Pick Out" },
          { id: "EINES" as const, label: `4. Eines (${einesAssignades.length})` },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            data-testid={`tab-material-${tab.id.toLowerCase()}`}
            onClick={() => setFase(tab.id)}
            className={`py-3 px-1 text-center border-b-2 transition-colors cursor-pointer truncate ${
              fase === tab.id
                ? "border-secondary-container text-secondary dark:text-emerald-400 bg-secondary-container/5"
                : "border-transparent text-on-surface-variant hover:text-primary dark:text-slate-400"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Missatge de feedback */}
      {feedback && (
        <div
          className={`mx-4 mt-3 px-3.5 py-2.5 rounded-xl text-xs font-semibold flex items-center justify-between gap-2 border ${
            feedback.tipus === "ok"
              ? "bg-secondary-container/15 border-secondary/30 text-secondary"
              : "bg-error-container/30 border-error/40 text-error"
          }`}
        >
          <span>{feedback.text}</span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            className="p-0.5 opacity-70 hover:opacity-100 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Contingut principal */}
      <div className="flex-1 p-4 flex flex-col space-y-4 overflow-y-auto">
        {loading && materials.length === 0 && (
          <div className="flex-1 flex items-center justify-center text-on-surface-variant text-xs font-semibold">
            Carregant materials...
          </div>
        )}

        {/* Estat buit real + accés directe al magatzem de la furgoneta */}
        {!loading && materials.length === 0 && fase !== "OBRA" && fase !== "EINES" && (
          <div className="flex-1 flex flex-col items-center justify-center p-7 text-center bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border-2 border-dashed border-outline-variant/40 dark:border-slate-800 my-auto shadow-sm space-y-3">
            <div className="w-14 h-14 rounded-2xl bg-secondary-container/10 text-secondary flex items-center justify-center">
              <Package className="w-7 h-7" />
            </div>
            <h3 className="text-base font-extrabold text-primary dark:text-slate-100">
              Aquesta tasca no té materials ni eines programades
            </h3>
            <p className="text-xs text-on-surface-variant dark:text-slate-400 max-w-xs">
              Si necessites peces a camp, pots imputar material directament des del magatzem de la furgoneta assignada.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setFase("OBRA");
                  setShowVanModal(true);
                }}
                className="px-4 py-2.5 rounded-xl bg-primary hover:bg-primary-container text-white text-xs font-bold shadow-sm flex items-center gap-1.5 cursor-pointer"
              >
                <Truck className="w-4 h-4" />
                <span>Agafar de la furgoneta</span>
              </button>
              <button
                type="button"
                onClick={() => carregarMaterials(ordreActivaId)}
                disabled={loading}
                className="px-4 py-2.5 rounded-xl bg-surface-container-high text-on-surface text-xs font-bold flex items-center gap-1.5 cursor-pointer"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
                <span>Actualitzar</span>
              </button>
            </div>
          </div>
        )}

        {/* FASE 1: PICK IN */}
        {materialsNau.length > 0 && fase === "PICK_IN" && (
          <div className="space-y-4">
            <div className="bg-surface-container-low dark:bg-slate-900 rounded-xl p-4 border border-outline-variant/25 dark:border-slate-800 space-y-2.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="text-xs text-on-surface-variant block">
                    {totsConfirmatsBd
                      ? "Càrrega a nau confirmada al magatzem"
                      : `Confirmats a magatzem: ${confirmatsBdCount} de ${totalNauCount}`}
                  </span>
                  <h2 className="text-lg font-extrabold text-primary dark:text-white">
                    {totsConfirmatsBd
                      ? `${confirmatsBdCount} de ${totalNauCount} ítems confirmats`
                      : `${marcatsCount} de ${totalNauCount} ítems seleccionats`}
                  </h2>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {!totsMarcats && (
                    <button
                      type="button"
                      onClick={handleMarcarTots}
                      className="px-2.5 py-1 rounded-lg bg-surface-container-lowest dark:bg-slate-800 border border-outline-variant/40 text-[11px] font-bold text-primary dark:text-slate-200 hover:border-primary/50 transition-colors cursor-pointer"
                    >
                      Marcar tots
                    </button>
                  )}
                  <span className="text-sm font-mono font-extrabold text-secondary">
                    {percentPickIn}%
                  </span>
                </div>
              </div>
              <div className="w-full h-2 bg-surface-container-highest dark:bg-slate-800 rounded-full overflow-hidden">
                <div
                  className="h-full bg-secondary-container rounded-full transition-all duration-300"
                  style={{ width: `${percentPickIn}%` }}
                />
              </div>
              {!totsConfirmatsBd && marcatsCount > confirmatsBdCount && (
                <p className="text-[11px] text-amber-700 dark:text-amber-300 font-medium">
                  Els ítems marcats encara no s&apos;han desat. Prem el botó de confirmació inferior per registrar la càrrega.
                </p>
              )}
            </div>

            <div className="space-y-2.5">
              {materialsNau.map((m) => (
                <div
                  key={m.id}
                  onClick={() => handleToggleCheck(m.id)}
                  className={`p-3.5 rounded-xl border transition-all cursor-pointer flex items-center justify-between ${
                    m.confirmat_bd
                      ? "bg-secondary-container/12 border-secondary-container text-primary dark:text-emerald-200"
                      : m.carregat_pick_in
                      ? "bg-amber-500/8 border-amber-500/50 text-primary dark:text-amber-100"
                      : "bg-surface-container-lowest dark:bg-slate-900 border-outline-variant/30 dark:border-slate-800 hover:border-primary/40"
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div className={m.confirmat_bd ? "text-secondary-container shrink-0" : "text-amber-600 dark:text-amber-400 shrink-0"}>
                      {m.carregat_pick_in ? (
                        <CheckSquare className="w-6 h-6" />
                      ) : (
                        <Square className="w-6 h-6 text-outline-variant dark:text-slate-600" />
                      )}
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-[11px] font-mono font-bold px-1.5 py-0.5 rounded bg-surface-container-low dark:bg-slate-800 text-primary dark:text-slate-300">
                          {m.referencia}
                        </span>
                        {m.magatzem_nom && (
                          <span className="text-[11px] text-on-surface-variant">
                            {m.magatzem_nom}
                          </span>
                        )}
                        {m.confirmat_bd ? (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-secondary-container/20 text-secondary">
                            Confirmat
                          </span>
                        ) : m.carregat_pick_in ? (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300">
                            Pendent de desar
                          </span>
                        ) : null}
                        {m.es_eina && (
                          <span className="text-[11px] font-bold px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300 inline-flex items-center gap-1">
                            <Wrench className="w-3 h-3" /> Eina
                          </span>
                        )}
                      </div>
                      <h4
                        className={`text-sm font-bold mt-1 truncate ${
                          m.confirmat_bd
                            ? "line-through opacity-75 text-on-surface-variant"
                            : "text-primary dark:text-slate-100"
                        }`}
                      >
                        {m.nom}
                      </h4>
                    </div>
                  </div>

                  <div className="text-right font-mono font-extrabold text-sm text-primary dark:text-white shrink-0 ml-2">
                    {m.quantitat_programada} {m.unitat}
                  </div>
                </div>
              ))}
            </div>

            <button
              type="button"
              data-testid="btn-confirmar-pick-in"
              onClick={handleConfirmarPickIn}
              disabled={!totsMarcats || desant}
              className={`w-full py-3.5 rounded-xl font-bold text-xs flex items-center justify-center gap-2 shadow-md transition-all cursor-pointer ${
                totsMarcats && !desant
                  ? "bg-secondary-container hover:brightness-110 text-white active:scale-[0.98]"
                  : "bg-surface-container-high dark:bg-slate-800 text-outline dark:text-slate-500 cursor-not-allowed"
              }`}
            >
              {desant ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <CheckCircle2 className="w-4 h-4" />
              )}
              <span>
                {desant
                  ? "Desant Pick-In al magatzem..."
                  : totsConfirmatsBd
                  ? "Pick-In confirmat · Reconfirmar i passar a Furgoneta"
                  : `Confirmar Pick In (${marcatsCount} de ${totalNauCount})`}
              </span>
            </button>
          </div>
        )}

        {/* FASE 2: EXECUCIÓ A CAMP I ESTOC DE FURGONETA */}
        {fase === "OBRA" && (
          <div className="space-y-4">
            <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/25 dark:border-slate-800 shadow-sm space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-extrabold text-primary dark:text-white">
                    Magatzem del vehicle
                  </h3>
                  <p className="text-xs text-on-surface-variant">
                    {vanStock?.magatzem_nom
                      ? `${vanStock.magatzem_nom}${vanStock.vehicle_matricula ? ` (${vanStock.vehicle_matricula})` : ""} · ${vanStock.items.length} articles amb estoc`
                      : "Cap magatzem de furgoneta vinculat a aquesta ordre"}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => carregarEstocFurgoneta(ordreActivaId)}
                  disabled={loadingVan}
                  className="p-2 rounded-lg bg-surface-container-low text-primary hover:bg-surface-container cursor-pointer"
                  title="Actualitzar estoc de furgoneta"
                >
                  <RefreshCw className={`w-4 h-4 ${loadingVan ? "animate-spin" : ""}`} />
                </button>
              </div>

              <button
                type="button"
                data-testid="btn-obrir-magatzem-furgoneta"
                onClick={() => setShowVanModal(true)}
                className="w-full py-3 px-3.5 rounded-xl bg-primary hover:bg-primary-container text-white text-xs font-bold flex items-center justify-between shadow-sm transition-colors cursor-pointer"
              >
                <div className="flex items-center gap-2">
                  <Truck className="w-4 h-4" />
                  <span>Agafar peça del magatzem de la furgoneta</span>
                </div>
                <Plus className="w-4 h-4" />
              </button>

              <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-900 dark:text-amber-200 flex items-start gap-2.5">
                <Scissors className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                <p className="leading-relaxed">
                  En materials continus (tubs, cables), esgota primer el retall de furgoneta abans de tallar bobina nova.
                </p>
              </div>
            </div>

            {/* Inventari en temps real dins el magatzem de la furgoneta */}
            <div className="space-y-2">
              <div className="flex items-center justify-between px-1">
                <h4 className="text-xs font-bold text-on-surface-variant">
                  Estoc actual a bord ({vanStock?.items?.length || 0})
                </h4>
                {vanStock?.vehicle_matricula && (
                  <span className="text-[11px] font-mono font-bold text-primary dark:text-slate-300">
                    {vanStock.vehicle_matricula}
                  </span>
                )}
              </div>
              {loadingVan && !vanStock ? (
                <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/25 text-center text-xs text-on-surface-variant">
                  Consultant estoc real de la furgoneta...
                </div>
              ) : !vanStock?.magatzem_id ? (
                <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-dashed border-outline-variant/40 text-center text-xs text-on-surface-variant">
                  Cap vehicle amb magatzem mòbil vinculat a aquesta ordre.
                </div>
              ) : vanStock.items.length === 0 ? (
                <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-dashed border-outline-variant/40 text-center text-xs text-on-surface-variant">
                  La furgoneta no té articles amb estoc positiu. Dota la furgoneta des de Gestió → Magatzem.
                </div>
              ) : (
                <div className="space-y-2">
                  {vanStock.items.map((item) => (
                    <div
                      key={item.estoc_id}
                      data-testid={`van-stock-item-${item.article_id}`}
                      className="p-3 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/30 dark:border-slate-800 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0 flex-1">
                        <span className="text-[10px] font-mono font-bold text-secondary block">
                          {item.referencia}
                        </span>
                        <p className="text-xs font-bold text-primary dark:text-white truncate">
                          {item.nom}
                        </p>
                        <p className="text-[11px] font-mono text-on-surface-variant">
                          Disponible: <strong className="text-primary dark:text-emerald-400">{item.quantitat_disponible} {item.unitat}</strong>
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setVanItemSel(item);
                          setVanQuantitat("1");
                          setVanMerma("0");
                          setVanNotes("");
                          setShowVanModal(true);
                        }}
                        className="px-3 py-2 rounded-lg bg-primary text-white text-[11px] font-bold shrink-0 active:scale-95 transition-transform cursor-pointer"
                      >
                        Usar
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Materials imputats des de la furgoneta a aquesta OT */}
            <div className="space-y-2">
              <h4 className="text-xs font-bold text-on-surface-variant px-1">
                Material agafat de furgoneta en aquesta ordre ({materialsFurgoneta.length})
              </h4>
              {materialsFurgoneta.length === 0 ? (
                <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-dashed border-outline-variant/40 text-center text-xs text-on-surface-variant">
                  Encara no s&apos;ha imputat cap peça de l&apos;estoc del vehicle en aquesta ordre.
                </div>
              ) : (
                materialsFurgoneta.map((m) => {
                  const carregat = Number(m.quantitat_carregada_pick_in || 0);
                  const retornat = Number(m.retornat_pick_out || 0);
                  const consumNet = Math.max(0, +(carregat - retornat).toFixed(3));
                  const potRetornar = Math.max(0, +(carregat - (m.quantitat_mermada || 0) - retornat).toFixed(3)) > 0;
                  return (
                    <div
                      key={m.id}
                      className="p-3.5 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-secondary/30 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="text-[11px] font-mono font-bold px-1.5 py-0.5 rounded bg-secondary-container/15 text-secondary">
                            Furgoneta
                          </span>
                          <span className="text-[11px] font-mono text-on-surface-variant">
                            {m.referencia}
                          </span>
                        </div>
                        <p className="text-sm font-bold text-primary dark:text-white mt-1 truncate">
                          {m.nom}
                        </p>
                        {retornat > 0 && (
                          <p className="text-[11px] text-secondary">
                            Retornat a furgoneta: {retornat} {m.unitat}
                          </p>
                        )}
                        {m.quantitat_mermada > 0 && (
                          <p className="text-[11px] text-amber-700 dark:text-amber-300">
                            Merma declarada: {m.quantitat_mermada} {m.unitat}
                          </p>
                        )}
                      </div>
                      <div className="flex flex-col items-end gap-1.5 shrink-0 ml-2">
                        <span className="font-mono font-extrabold text-sm text-secondary">
                          {consumNet} {m.unitat}
                        </span>
                        {potRetornar && (
                          <button
                            type="button"
                            disabled={retornantVanId === m.id}
                            onClick={() => handleRetornarFurgoneta(m)}
                            className="px-2 py-1 rounded-lg bg-surface-container-low dark:bg-slate-800 border border-outline-variant/40 text-[10px] font-bold text-primary dark:text-slate-200 flex items-center gap-1 disabled:opacity-50 cursor-pointer"
                            title="Retornar aquest material al magatzem de la furgoneta"
                          >
                            <RotateCcw className="w-3 h-3" />
                            <span>{retornantVanId === m.id ? "..." : "Retornar"}</span>
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {materialsNau.length > 0 && (
              <button
                type="button"
                onClick={() => setFase("PICK_OUT")}
                className="w-full py-3.5 rounded-xl bg-secondary-container hover:brightness-110 text-white text-xs font-bold flex items-center justify-center gap-2 shadow-md transition-all cursor-pointer"
              >
                <span>Arribada a nau: iniciar devolució Pick Out</span>
              </button>
            )}
          </div>
        )}

        {/* FASE 3: PICK OUT (DEVOLUCIÓ I MERMES) */}
        {materialsNau.length > 0 && fase === "PICK_OUT" && (
          <div className="space-y-4">
            <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/25 dark:border-slate-800 shadow-sm space-y-3">
              <div>
                <h3 className="text-sm font-extrabold text-primary dark:text-white">
                  Devolució de sobrants i mermes a nau
                </h3>
                <p className="text-xs text-on-surface-variant mt-0.5">
                  Indica el material intacte que torna al magatzem i la merma (retalls/trencaments). L&apos;estoc físic i la reserva s&apos;actualitzen automàticament.
                </p>
              </div>

              <div className="space-y-3 pt-1">
                {materialsNau.map((m) => {
                  const base = m.quantitat_carregada_pick_in || m.quantitat_programada;
                  const retornat = m.retornat_pick_out ?? 0;
                  const merma = m.quantitat_mermada ?? 0;
                  const consumInstallat = Math.max(0, +(base - retornat - merma).toFixed(3));

                  return (
                    <div
                      key={m.id}
                      className="p-3.5 rounded-xl bg-surface-container-low dark:bg-slate-800/70 border border-outline-variant/30 space-y-2.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-sm font-bold text-primary dark:text-slate-100 truncate">
                            {m.nom}
                          </p>
                          <p className="text-xs font-mono text-on-surface-variant">
                            Carregat: {base} {m.unitat}
                          </p>
                        </div>
                        <div className="text-right shrink-0">
                          <span className="text-[11px] text-on-surface-variant block">
                            Consum net
                          </span>
                          <span className="text-sm font-mono font-extrabold text-secondary dark:text-emerald-400">
                            {consumInstallat} {m.unitat}
                          </span>
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-2.5 pt-1 border-t border-outline-variant/20">
                        <div>
                          <label
                            htmlFor={`pickout-retorn-${m.id}`}
                            className="block text-[11px] font-semibold text-on-surface-variant mb-1"
                          >
                            Retorn intacte ({m.unitat})
                          </label>
                          <div className="flex items-center gap-1">
                            <button
                              type="button"
                              aria-label="Restar retorn"
                              onClick={() =>
                                handleRetornCanvi(
                                  m.id,
                                  Math.max(0, +(retornat - (m.format_continu ? 0.5 : 1)).toFixed(3))
                                )
                              }
                              className="w-9 h-11 rounded-lg bg-surface-container-high dark:bg-slate-700 text-primary dark:text-white flex items-center justify-center shrink-0 active:scale-95"
                            >
                              <Minus className="w-3.5 h-3.5" />
                            </button>
                            <input
                              id={`pickout-retorn-${m.id}`}
                              data-testid={`input-pickout-retorn-${m.id}`}
                              type="text"
                              inputMode={m.format_continu ? "decimal" : "numeric"}
                              pattern={m.format_continu ? "[0-9]*[.,]?[0-9]*" : "[0-9]*"}
                              autoComplete="off"
                              autoCorrect="off"
                              spellCheck={false}
                              enterKeyHint="done"
                              value={pickOutDrafts[m.id]?.retorn ?? String(retornat)}
                              onFocus={(e) => {
                                if (e.currentTarget.value === "0") {
                                  e.currentTarget.select();
                                }
                              }}
                              onChange={(e) =>
                                handlePickOutDraftInput(m, "retorn", e.target.value)
                              }
                              onBlur={() => handlePickOutDraftBlur(m, "retorn")}
                              className="w-full min-w-0 min-h-[44px] px-2 py-2 rounded-lg border border-outline-variant dark:border-slate-700 bg-surface-container-lowest dark:bg-slate-900 text-center text-base sm:text-sm font-mono font-bold text-primary dark:text-white select-text focus:outline-none focus:ring-2 focus:ring-secondary-container"
                            />
                            <button
                              type="button"
                              aria-label="Sumar retorn"
                              onClick={() =>
                                handleRetornCanvi(
                                  m.id,
                                  +(retornat + (m.format_continu ? 0.5 : 1)).toFixed(3)
                                )
                              }
                              className="w-9 h-11 rounded-lg bg-surface-container-high dark:bg-slate-700 text-primary dark:text-white flex items-center justify-center shrink-0 active:scale-95"
                            >
                              <Plus className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                        <div>
                          <label
                            htmlFor={`pickout-merma-${m.id}`}
                            className="block text-[11px] font-semibold text-on-surface-variant mb-1"
                          >
                            Merma / residu ({m.unitat})
                          </label>
                          <div className="flex items-center gap-1">
                            <button
                              type="button"
                              aria-label="Restar merma"
                              onClick={() =>
                                handleMermaCanvi(
                                  m.id,
                                  Math.max(0, +(merma - (m.format_continu ? 0.5 : 1)).toFixed(3))
                                )
                              }
                              className="w-9 h-11 rounded-lg bg-surface-container-high dark:bg-slate-700 text-amber-700 dark:text-amber-300 flex items-center justify-center shrink-0 active:scale-95"
                            >
                              <Minus className="w-3.5 h-3.5" />
                            </button>
                            <input
                              id={`pickout-merma-${m.id}`}
                              data-testid={`input-pickout-merma-${m.id}`}
                              type="text"
                              inputMode={m.format_continu ? "decimal" : "numeric"}
                              pattern={m.format_continu ? "[0-9]*[.,]?[0-9]*" : "[0-9]*"}
                              autoComplete="off"
                              autoCorrect="off"
                              spellCheck={false}
                              enterKeyHint="done"
                              value={pickOutDrafts[m.id]?.merma ?? String(merma)}
                              onFocus={(e) => {
                                if (e.currentTarget.value === "0") {
                                  e.currentTarget.select();
                                }
                              }}
                              onChange={(e) =>
                                handlePickOutDraftInput(m, "merma", e.target.value)
                              }
                              onBlur={() => handlePickOutDraftBlur(m, "merma")}
                              className="w-full min-w-0 min-h-[44px] px-2 py-2 rounded-lg border border-outline-variant dark:border-slate-700 bg-surface-container-lowest dark:bg-slate-900 text-center text-base sm:text-sm font-mono font-bold text-amber-700 dark:text-amber-300 select-text focus:outline-none focus:ring-2 focus:ring-amber-500"
                            />
                            <button
                              type="button"
                              aria-label="Sumar merma"
                              onClick={() =>
                                handleMermaCanvi(
                                  m.id,
                                  +(merma + (m.format_continu ? 0.5 : 1)).toFixed(3)
                                )
                              }
                              className="w-9 h-11 rounded-lg bg-surface-container-high dark:bg-slate-700 text-amber-700 dark:text-amber-300 flex items-center justify-center shrink-0 active:scale-95"
                            >
                              <Plus className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <button
              type="button"
              disabled={desant}
              onClick={handleConfirmarPickOut}
              className="w-full py-3.5 rounded-xl bg-secondary-container hover:brightness-110 text-white text-xs font-bold flex items-center justify-center gap-2 shadow-md transition-all disabled:opacity-50 cursor-pointer"
            >
              {desant ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <CheckCircle2 className="w-4 h-4" />
              )}
              <span>Confirmar devolució i actualitzar magatzem</span>
            </button>
          </div>
        )}

        {/* FASE 4: BOX EINES (PICK-IN I PICK-OUT D'EINES EN CUSTÒDIA) */}
        {fase === "EINES" && (
          <div data-testid="box-eines-picking" className="space-y-4">
            <div className="p-4 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/25 dark:border-slate-800 shadow-sm space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-extrabold text-primary dark:text-white flex items-center gap-1.5">
                    <Wrench className="w-4 h-4 text-amber-500" />
                    <span>Eines en custòdia (Pick-In / Pick-Out)</span>
                  </h3>
                  <p className="text-xs text-on-surface-variant">
                    {einesAssignades.length} eina(es) activa(es) · {einesDisponibles.length} disponible(s) a nau
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => carregarEines(ordreActivaId)}
                  disabled={loadingEines}
                  className="p-2 rounded-lg bg-surface-container-low text-primary hover:bg-surface-container cursor-pointer"
                  title="Actualitzar eines"
                >
                  <RefreshCw className={`w-4 h-4 ${loadingEines ? "animate-spin" : ""}`} />
                </button>
              </div>

              <button
                type="button"
                data-testid="btn-obrir-eines-disponibles"
                onClick={() => setShowEinesDispModal(true)}
                className="w-full py-3 px-3.5 rounded-xl bg-primary hover:bg-primary-container text-white text-xs font-bold flex items-center justify-between shadow-sm transition-colors cursor-pointer"
              >
                <span className="flex items-center gap-2">
                  <ArrowDownLeft className="w-4 h-4 text-secondary-container" />
                  <span>Fer Pick-In d&apos;una eina disponible de nau</span>
                </span>
                <Plus className="w-4 h-4" />
              </button>
            </div>

            {loadingEines && einesAssignades.length === 0 ? (
              <div className="p-6 text-center text-xs text-on-surface-variant">
                Carregant eines assignades...
              </div>
            ) : einesAssignades.length === 0 ? (
              <div className="p-7 text-center bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border-2 border-dashed border-outline-variant/40 dark:border-slate-800 space-y-2.5">
                <div className="w-12 h-12 rounded-2xl bg-amber-500/10 text-amber-600 flex items-center justify-center mx-auto">
                  <Wrench className="w-6 h-6" />
                </div>
                <h4 className="text-sm font-extrabold text-primary dark:text-white">
                  Cap eina en custòdia per a aquesta ordre
                </h4>
                <p className="text-xs text-on-surface-variant dark:text-slate-400">
                  Selecciona una eina disponible a nau per registrar el seu Pick-In.
                </p>
              </div>
            ) : (
              <div className="space-y-2.5">
                {einesAssignades.map((eina) => {
                  const busy = einaProcessantId === eina.id;
                  const enFurgoneta = eina.estat === "EN_VEHICLE";
                  return (
                    <div
                      key={eina.id}
                      data-testid={`eina-card-${eina.id}`}
                      className="p-3.5 rounded-xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/30 dark:border-slate-800 shadow-sm space-y-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="text-[11px] font-mono font-bold px-1.5 py-0.5 rounded bg-surface-container-low dark:bg-slate-800 text-primary dark:text-slate-200">
                              SN: {eina.numero_serie}
                            </span>
                            {eina.ordre_codi && (
                              <span className="text-[10px] font-mono font-bold text-secondary">
                                {eina.ordre_codi}
                              </span>
                            )}
                          </div>
                          <h4 className="text-sm font-bold text-primary dark:text-white mt-1">
                            {eina.nom}
                          </h4>
                          <p className="text-xs text-on-surface-variant dark:text-slate-400">
                            {eina.model || "Model estàndard"}
                            {eina.magatzem_nom ? ` · ${eina.magatzem_nom}` : ""}
                          </p>
                        </div>

                        <span
                          className={`text-[10px] font-extrabold px-2.5 py-1 rounded-full border shrink-0 ${
                            enFurgoneta
                              ? "bg-primary/10 text-primary dark:text-sky-300 border-primary/25"
                              : "bg-secondary-container/15 text-secondary border-secondary-container/30"
                          }`}
                        >
                          {enFurgoneta ? "En Furgoneta" : eina.estat}
                        </span>
                      </div>

                      <div className="grid grid-cols-3 gap-1.5 pt-2 border-t border-outline-variant/20">
                        <button
                          type="button"
                          disabled={busy}
                          data-testid={`btn-eina-pickin-${eina.id}`}
                          onClick={() =>
                            handlePickInEina(eina, enFurgoneta ? "CUSTODIADA" : "EN_VEHICLE")
                          }
                          className="py-2 px-2 rounded-lg bg-surface-container-low dark:bg-slate-800 hover:bg-surface-container text-primary dark:text-slate-200 text-[11px] font-bold flex items-center justify-center gap-1 disabled:opacity-50 cursor-pointer"
                        >
                          <Truck className="w-3.5 h-3.5 text-secondary shrink-0" />
                          <span>{enFurgoneta ? "A Operari" : "A Furgoneta"}</span>
                        </button>

                        <button
                          type="button"
                          disabled={busy}
                          data-testid={`btn-eina-pickout-${eina.id}`}
                          onClick={() => handlePickOutEina(eina, "DISPONIBLE")}
                          className="py-2 px-2 rounded-lg bg-secondary-container hover:brightness-110 text-white text-[11px] font-bold flex items-center justify-center gap-1 disabled:opacity-50 cursor-pointer"
                        >
                          {busy ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
                          )}
                          <span>Pick-Out OK</span>
                        </button>

                        <button
                          type="button"
                          disabled={busy}
                          data-testid={`btn-eina-avaria-${eina.id}`}
                          onClick={() => {
                            setEinaPickOutAvaria(eina);
                            setAvariaEinaText("");
                          }}
                          className="py-2 px-2 rounded-lg bg-error-container/30 hover:bg-error-container/50 text-error border border-error/30 text-[11px] font-bold flex items-center justify-center gap-1 disabled:opacity-50 cursor-pointer"
                        >
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                          <span>Avaria</span>
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Modal Real: Pick-In d'Eines Disponibles de Nau */}
      {showEinesDispModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-3">
          <div className="w-full max-w-md bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border border-outline-variant/30 shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="p-4 border-b border-outline-variant/20 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-extrabold text-primary dark:text-white flex items-center gap-2">
                  <Wrench className="w-4 h-4 text-amber-500" />
                  <span>Pick-In d&apos;eina disponible</span>
                </h3>
                <p className="text-xs text-on-surface-variant">
                  Selecciona el destí i l&apos;eina a retirar del magatzem
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowEinesDispModal(false)}
                className="p-1.5 rounded-lg hover:bg-surface-container text-on-surface-variant cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-4 space-y-3 overflow-y-auto flex-1">
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setDestiPickInEina("CUSTODIADA")}
                  className={`py-2 px-3 rounded-xl text-xs font-bold border transition-colors cursor-pointer ${
                    destiPickInEina === "CUSTODIADA"
                      ? "bg-secondary-container text-white border-secondary-container"
                      : "bg-surface-container-low dark:bg-slate-800 text-on-surface border-outline-variant/40"
                  }`}
                >
                  Custòdia operari
                </button>
                <button
                  type="button"
                  onClick={() => setDestiPickInEina("EN_VEHICLE")}
                  className={`py-2 px-3 rounded-xl text-xs font-bold border transition-colors cursor-pointer ${
                    destiPickInEina === "EN_VEHICLE"
                      ? "bg-secondary-container text-white border-secondary-container"
                      : "bg-surface-container-low dark:bg-slate-800 text-on-surface border-outline-variant/40"
                  }`}
                >
                  Carregar a furgoneta
                </button>
              </div>

              <div className="relative">
                <Search className="w-4 h-4 text-on-surface-variant absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={cercaEinaDisp}
                  onChange={(e) => setCercaEinaDisp(e.target.value)}
                  placeholder="Cerca per nom, model o número de sèrie..."
                  className="w-full pl-9 pr-3 py-2 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/40 text-xs"
                />
              </div>

              {einesDispFiltrades.length === 0 ? (
                <div className="p-6 text-center rounded-xl border border-dashed border-outline-variant/40 text-xs text-on-surface-variant">
                  No hi ha eines disponibles al magatzem que coincideixin amb la cerca.
                </div>
              ) : (
                <div className="space-y-2">
                  {einesDispFiltrades.map((eina) => (
                    <button
                      key={eina.id}
                      type="button"
                      disabled={einaProcessantId === eina.id}
                      onClick={() => handlePickInEina(eina, destiPickInEina)}
                      className="w-full text-left p-3 rounded-xl bg-surface-container-low dark:bg-slate-800/70 hover:border-primary border border-outline-variant/30 flex items-center justify-between gap-2 cursor-pointer disabled:opacity-50"
                    >
                      <div className="min-w-0">
                        <span className="text-[11px] font-mono text-secondary font-bold">
                          SN: {eina.numero_serie}
                        </span>
                        <p className="text-xs font-bold text-primary dark:text-white truncate">
                          {eina.nom}
                        </p>
                        {eina.model && (
                          <p className="text-[11px] text-on-surface-variant truncate">
                            {eina.model}
                          </p>
                        )}
                      </div>
                      <span className="px-2.5 py-1 rounded-lg bg-primary text-white text-[11px] font-bold shrink-0">
                        Pick-In
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Modal Real: Pick-Out d'Eina amb Avaria */}
      {einaPickOutAvaria && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-3">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handlePickOutEina(einaPickOutAvaria, "AVARIADA", avariaEinaText);
            }}
            className="w-full max-w-md bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border border-outline-variant/30 shadow-2xl p-4 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold text-error flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4" />
                <span>Pick-Out amb avaria d&apos;eina</span>
              </h3>
              <button
                type="button"
                onClick={() => setEinaPickOutAvaria(null)}
                className="p-1 text-on-surface-variant cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-on-surface-variant">
              <strong>{einaPickOutAvaria.nom}</strong> (SN: {einaPickOutAvaria.numero_serie}) quedarà bloquejada com a <strong>AVARIADA</strong> i s&apos;obrirà una incidència a oficina.
            </p>
            <textarea
              required
              rows={3}
              value={avariaEinaText}
              onChange={(e) => setAvariaEinaText(e.target.value)}
              placeholder="Descriu l'avaria o desperfecte detectat..."
              className="w-full p-2.5 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/50 text-xs"
            />
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setEinaPickOutAvaria(null)}
                className="flex-1 py-2.5 rounded-xl bg-surface-container text-on-surface text-xs font-bold cursor-pointer"
              >
                Cancel·lar
              </button>
              <button
                type="submit"
                disabled={einaProcessantId === einaPickOutAvaria.id || !avariaEinaText.trim()}
                className="flex-1 py-2.5 rounded-xl bg-error text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
              >
                {einaProcessantId === einaPickOutAvaria.id ? "Registrant..." : "Confirmar avaria"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Modal Real: Agafar Material de la Furgoneta */}
      {showVanModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-3">
          <div className="w-full max-w-md bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border border-outline-variant/30 shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="p-4 border-b border-outline-variant/20 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-extrabold text-primary dark:text-white flex items-center gap-2">
                  <Truck className="w-4 h-4 text-secondary" />
                  <span>Estoc de furgoneta</span>
                </h3>
                <p className="text-xs text-on-surface-variant">
                  {vanStock?.magatzem_nom || "Sense magatzem de vehicle assignat"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setShowVanModal(false);
                  setVanItemSel(null);
                }}
                className="p-1.5 rounded-lg hover:bg-surface-container text-on-surface-variant cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-4 space-y-3 overflow-y-auto flex-1">
              {!vanItemSel ? (
                <>
                  <div className="relative">
                    <Search className="w-4 h-4 text-on-surface-variant absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={cercaVan}
                      onChange={(e) => setCercaVan(e.target.value)}
                      placeholder="Cerca per nom o referència..."
                      className="w-full pl-9 pr-3 py-2 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/40 text-xs"
                    />
                  </div>

                  {loadingVan ? (
                    <p className="text-center text-xs text-on-surface-variant py-6">
                      Consultant estoc real de la furgoneta...
                    </p>
                  ) : vanItemsFiltrats.length === 0 ? (
                    <div className="p-6 text-center rounded-xl border border-dashed border-outline-variant/40 text-xs text-on-surface-variant">
                      {vanStock?.magatzem_id
                        ? "No hi ha articles disponibles amb estoc positiu en aquesta furgoneta."
                        : "Aquesta ordre no té cap vehicle amb magatzem mòbil configurat."}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {vanItemsFiltrats.map((item) => (
                        <button
                          key={item.estoc_id}
                          type="button"
                          onClick={() => {
                            setVanItemSel(item);
                            setVanQuantitat("1");
                            setVanMerma("0");
                          }}
                          className="w-full text-left p-3 rounded-xl bg-surface-container-low dark:bg-slate-800/70 hover:border-primary border border-outline-variant/30 flex items-center justify-between gap-2 cursor-pointer"
                        >
                          <div className="min-w-0">
                            <span className="text-[11px] font-mono text-secondary font-bold">
                              {item.referencia}
                            </span>
                            <p className="text-xs font-bold text-primary dark:text-white truncate">
                              {item.nom}
                            </p>
                          </div>
                          <span className="text-xs font-mono font-extrabold text-primary dark:text-emerald-400 shrink-0">
                            {item.quantitat_disponible} {item.unitat}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <form onSubmit={handleConsumirDeFurgoneta} className="space-y-3">
                  <div className="p-3 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/30">
                    <span className="text-[11px] font-mono text-secondary font-bold">
                      {vanItemSel.referencia}
                    </span>
                    <p className="text-sm font-bold text-primary dark:text-white">
                      {vanItemSel.nom}
                    </p>
                    <p className="text-xs text-on-surface-variant mt-0.5">
                      Disponible al vehicle: <strong>{vanItemSel.quantitat_disponible} {vanItemSel.unitat}</strong>
                    </p>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div>
                      <label className="block text-xs font-semibold text-on-surface-variant mb-1">
                        Quantitat usada ({vanItemSel.unitat})
                      </label>
                      <input
                        type="text"
                        inputMode={vanItemSel.format_continu ? "decimal" : "numeric"}
                        pattern={vanItemSel.format_continu ? "[0-9]*[.,]?[0-9]*" : "[0-9]*"}
                        autoComplete="off"
                        required
                        value={vanQuantitat}
                        onFocus={(e) => {
                          if (e.currentTarget.value === "0") e.currentTarget.select();
                        }}
                        onChange={(e) => {
                          const s = sanitizeNumericDraft(e.target.value, Boolean(vanItemSel.format_continu));
                          if (s !== null) setVanQuantitat(s);
                        }}
                        className="w-full p-2.5 min-h-[44px] rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/50 text-base sm:text-sm font-mono font-bold select-text"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-on-surface-variant mb-1">
                        Merma ({vanItemSel.unitat})
                      </label>
                      <input
                        type="text"
                        inputMode={vanItemSel.format_continu ? "decimal" : "numeric"}
                        pattern={vanItemSel.format_continu ? "[0-9]*[.,]?[0-9]*" : "[0-9]*"}
                        autoComplete="off"
                        value={vanMerma}
                        onFocus={(e) => {
                          if (e.currentTarget.value === "0") e.currentTarget.select();
                        }}
                        onChange={(e) => {
                          const s = sanitizeNumericDraft(e.target.value, Boolean(vanItemSel.format_continu));
                          if (s !== null) setVanMerma(s);
                        }}
                        className="w-full p-2.5 min-h-[44px] rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/50 text-base sm:text-sm font-mono font-bold select-text"
                      />
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-on-surface-variant mb-1">
                      Nota tècnica (opcional)
                    </label>
                    <input
                      type="text"
                      value={vanNotes}
                      onChange={(e) => setVanNotes(e.target.value)}
                      placeholder="Ex: substitució maneguet trencat a arqueta 2"
                      className="w-full p-2.5 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/50 text-xs"
                    />
                  </div>

                  <div className="flex gap-2 pt-2">
                    <button
                      type="button"
                      onClick={() => setVanItemSel(null)}
                      className="flex-1 py-2.5 rounded-xl bg-surface-container text-on-surface text-xs font-bold cursor-pointer"
                    >
                      Tornar
                    </button>
                    <button
                      type="submit"
                      disabled={enviantVan}
                      className="flex-1 py-2.5 rounded-xl bg-secondary-container text-white text-xs font-bold flex items-center justify-center gap-1.5 disabled:opacity-50 cursor-pointer"
                    >
                      {enviantVan && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      <span>Imputar a l&apos;ordre</span>
                    </button>
                  </div>
                </form>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Modal Real: Incidència de Magatzem */}
      {showIncModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-3">
          <form
            onSubmit={handleReportarIncidenciaMagatzem}
            className="w-full max-w-md bg-surface-container-lowest dark:bg-slate-900 rounded-2xl border border-outline-variant/30 shadow-2xl p-4 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold text-error flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4" />
                <span>Reportar desquadrament d&apos;estoc</span>
              </h3>
              <button
                type="button"
                onClick={() => setShowIncModal(false)}
                className="p-1 text-on-surface-variant cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-on-surface-variant">
              Aquesta incidència queda registrada a l&apos;ordre activa i avisa l&apos;enginyer i magatzem.
            </p>
            <textarea
              required
              rows={3}
              value={incText}
              onChange={(e) => setIncText(e.target.value)}
              placeholder="Indica quin article falta o està danyat al magatzem..."
              className="w-full p-2.5 rounded-xl bg-surface-container-low dark:bg-slate-800 border border-outline-variant/50 text-xs"
            />
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setShowIncModal(false)}
                className="flex-1 py-2.5 rounded-xl bg-surface-container text-on-surface text-xs font-bold cursor-pointer"
              >
                Cancel·lar
              </button>
              <button
                type="submit"
                disabled={enviantInc || !incText.trim()}
                className="flex-1 py-2.5 rounded-xl bg-error text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
              >
                {enviantInc ? "Enviant..." : "Enviar incidència"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export default function OperariMaterialPage() {
  return (
    <Suspense
      fallback={
        <div className="flex-1 flex items-center justify-center text-xs text-on-surface-variant">
          Inicialitzant picking...
        </div>
      }
    >
      <OperariMaterialContent />
    </Suspense>
  );
}
