"use client";

import React, { useEffect, useState } from "react";
import {
  X,
  Factory,
  CheckCircle2,
  AlertTriangle,
  Lock,
  GitMerge,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { ProveidorSummary } from "./ProveidorFitxa360Drawer";

export interface ProveidorFormInitial {
  rao_social?: string;
  nom_comercial?: string;
  nif?: string;
  telefon?: string;
  telefon_secundari?: string;
  email?: string;
  adreca_fiscal?: string;
  codi_postal?: string;
  poblacio?: string;
  provincia?: string;
  web?: string;
  persona_contacte?: string;
  dades_contacte?: string;
  especialitat?: string;
  condicions_pagament?: string;
  dies_pagament?: number;
  descompte_general_percent?: number;
  percentatge_retencio_garantia?: number;
  es_recc?: boolean;
  aplica_isp_defecte?: boolean;
  iban?: string;
  notes?: string;
  actiu?: boolean;
}

interface Props {
  open: boolean;
  mode: "create" | "edit" | "review";
  rolActiu: string;
  proveidor?: ProveidorSummary | null;
  initialData?: ProveidorFormInitial | null;
  altresProveidors?: ProveidorSummary[];
  onClose: () => void;
  onSaved: () => void;
  onDeleteClick?: (prov: ProveidorSummary) => void;
}

export default function ProveidorFormModal({
  open,
  mode,
  rolActiu,
  proveidor,
  initialData,
  altresProveidors = [],
  onClose,
  onSaved,
  onDeleteClick,
}: Props) {
  const isEnginyer = rolActiu === "ENGINYER";
  const [reviewSubMode, setReviewSubMode] = useState<"validar" | "fusionar">("validar");
  const [fusionarTargetId, setFusionarTargetId] = useState("");
  const [saving, setSaving] = useState(false);

  const [raoSocial, setRaoSocial] = useState("");
  const [nomComercial, setNomComercial] = useState("");
  const [nif, setNif] = useState("");
  const [especialitat, setEspecialitat] = useState("MATERIALS");
  const [actiu, setActiu] = useState(true);

  const [personaContacte, setPersonaContacte] = useState("");
  const [telefon, setTelefon] = useState("");
  const [telefonSecundari, setTelefonSecundari] = useState("");
  const [email, setEmail] = useState("");
  const [web, setWeb] = useState("");
  const [adrecaFiscal, setAdrecaFiscal] = useState("");
  const [codiPostal, setCodiPostal] = useState("");
  const [poblacio, setPoblacio] = useState("");
  const [provincia, setProvincia] = useState("");
  const [dadesContacte, setDadesContacte] = useState("");

  const [condicionsPagament, setCondicionsPagament] = useState("");
  const [diesPagament, setDiesPagament] = useState("30");
  const [descompteGeneral, setDescompteGeneral] = useState("0");
  const [retencioGarantia, setRetencioGarantia] = useState("0");
  const [esRecc, setEsRecc] = useState(false);
  const [aplicaIsp, setAplicaIsp] = useState(false);
  const [iban, setIban] = useState("");
  const [notes, setNotes] = useState("");

  useEffect(() => {
    if (!open) return;
    setReviewSubMode("validar");
    setFusionarTargetId("");

    if (mode === "create") {
      const d = initialData || {};
      setRaoSocial(d.rao_social || "");
      setNomComercial(d.nom_comercial || "");
      setNif(d.nif || "");
      setEspecialitat(d.especialitat || "MATERIALS");
      setActiu(true);
      setPersonaContacte(d.persona_contacte || "");
      setTelefon(d.telefon || "");
      setTelefonSecundari(d.telefon_secundari || "");
      setEmail(d.email || "");
      setWeb(d.web || "");
      setAdrecaFiscal(d.adreca_fiscal || "");
      setCodiPostal(d.codi_postal || "");
      setPoblacio(d.poblacio || "");
      setProvincia(d.provincia || "");
      setDadesContacte(d.dades_contacte || "");
      setCondicionsPagament(d.condicions_pagament || "");
      setDiesPagament(String(d.dies_pagament ?? 30));
      setDescompteGeneral(String(d.descompte_general_percent ?? 0));
      setRetencioGarantia(String(d.percentatge_retencio_garantia ?? 0));
      setEsRecc(Boolean(d.es_recc));
      setAplicaIsp(Boolean(d.aplica_isp_defecte));
      setIban(d.iban || "");
      setNotes(d.notes || "");
    } else if (proveidor) {
      setRaoSocial(proveidor.rao_social || "");
      setNomComercial(proveidor.nom_comercial || "");
      setNif(proveidor.nif || "");
      setEspecialitat(proveidor.especialitat || "MATERIALS");
      setActiu(proveidor.actiu !== false);
      setPersonaContacte(proveidor.persona_contacte || "");
      setTelefon(proveidor.telefon || "");
      setTelefonSecundari(proveidor.telefon_secundari || "");
      setEmail(proveidor.email || "");
      setWeb(proveidor.web || "");
      setAdrecaFiscal(proveidor.adreca_fiscal || "");
      setCodiPostal(proveidor.codi_postal || "");
      setPoblacio(proveidor.poblacio || "");
      setProvincia(proveidor.provincia || "");
      setDadesContacte(proveidor.dades_contacte || "");
      setCondicionsPagament(proveidor.condicions_pagament || "");
      setDiesPagament(String(proveidor.dies_pagament ?? 30));
      setDescompteGeneral(String(proveidor.descompte_general_percent ?? 0));
      setRetencioGarantia(String(proveidor.percentatge_retencio_garantia ?? 0));
      setEsRecc(Boolean(proveidor.es_recc));
      setAplicaIsp(Boolean(proveidor.aplica_isp_defecte));
      setIban("");
      setNotes(proveidor.notes || "");
    }
  }, [open, mode, proveidor, initialData]);

  if (!open) return null;

  const teIbanExistent = Boolean(proveidor?.iban_ofuscat);
  const candidatsFusio = altresProveidors.filter(
    (p) => p.id !== proveidor?.id && !p.pendent_revisio
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      if (mode === "review" && proveidor && reviewSubMode === "fusionar") {
        if (!fusionarTargetId) {
          alert("Selecciona un proveïdor destí per fusionar-hi aquest registre.");
          setSaving(false);
          return;
        }
        await apiFetch(`/gestio/proveidors/${proveidor.id}/validar-revisio`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ fusionar_amb_proveidor_id: fusionarTargetId }),
        });
        onSaved();
        onClose();
        return;
      }

      const payload: Record<string, any> = {
        rao_social: raoSocial.trim(),
        nom_comercial: nomComercial.trim() || null,
        nif: nif.trim().toUpperCase(),
        especialitat,
        actiu,
        persona_contacte: personaContacte.trim() || null,
        telefon: telefon.trim() || null,
        telefon_secundari: telefonSecundari.trim() || null,
        email: email.trim() || null,
        web: web.trim() || null,
        adreca_fiscal: adrecaFiscal.trim() || null,
        codi_postal: codiPostal.trim() || null,
        poblacio: poblacio.trim() || null,
        provincia: provincia.trim() || null,
        dades_contacte: dadesContacte.trim() || null,
        notes: notes.trim() || null,
      };

      if (!isEnginyer) {
        payload.condicions_pagament = condicionsPagament.trim() || null;
        payload.dies_pagament = parseInt(diesPagament, 10) || 0;
        payload.descompte_general_percent = parseFloat(descompteGeneral) || 0;
        payload.percentatge_retencio_garantia = parseFloat(retencioGarantia) || 0;
        payload.es_recc = esRecc;
        payload.aplica_isp_defecte = aplicaIsp;
        if (!teIbanExistent && iban.trim()) {
          payload.iban = iban.trim();
        }
      }

      if (mode === "create") {
        await apiFetch("/gestio/proveidors", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      } else if (mode === "review" && proveidor) {
        await apiFetch(`/gestio/proveidors/${proveidor.id}/validar-revisio`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      } else if (mode === "edit" && proveidor) {
        await apiFetch(`/gestio/proveidors/${proveidor.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      }

      onSaved();
      onClose();
    } catch (err: any) {
      alert(err?.message || "Error desant les dades del proveïdor");
    } finally {
      setSaving(false);
    }
  };

  const title =
    mode === "create"
      ? "Alta de nou proveïdor"
      : mode === "review"
      ? `Revisar i validar proveïdor OCR: ${proveidor?.codi || ""}`
      : `Editar fitxa de proveïdor: ${proveidor?.codi || ""}`;

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-[2px] flex items-center justify-center p-4">
      <div className="w-full max-w-3xl bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-200 dark:border-slate-800 overflow-hidden flex flex-col max-h-[92vh]">
        {/* CAPÇALERA */}
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/90 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            {mode === "review" ? (
              <AlertTriangle className="w-5 h-5 text-amber-500" />
            ) : (
              <Factory className="w-5 h-5 text-primary" />
            )}
            <h3 className="font-bold text-sm text-slate-900 dark:text-white">{title}</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-200/70 dark:hover:bg-slate-800"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* COS */}
        <div className="flex-1 overflow-y-auto p-6">
          {mode === "review" && proveidor && (
            <div className="mb-5 space-y-3">
              <div className="p-3.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-800 text-xs text-amber-900 dark:text-amber-200 space-y-1">
                <p className="font-bold">
                  Aquest proveïdor es va crear automàticament des d&apos;OCR Magatzem ({proveidor.num_albarans} albarà(ns) vinculats).
                </p>
                {proveidor.camps_incomplets.length > 0 && (
                  <p>
                    Camps pendents de completar:{" "}
                    <strong>{proveidor.camps_incomplets.join(", ")}</strong>
                  </p>
                )}
              </div>

              <div className="flex items-center gap-2 p-1 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs">
                <button
                  type="button"
                  onClick={() => setReviewSubMode("validar")}
                  className={`flex-1 py-2 px-3 rounded-lg font-semibold flex items-center justify-center gap-1.5 transition-colors ${
                    reviewSubMode === "validar"
                      ? "bg-white dark:bg-slate-900 text-slate-900 dark:text-white shadow-sm"
                      : "text-slate-600 dark:text-slate-400"
                  }`}
                >
                  <CheckCircle2 className="w-3.5 h-3.5 text-primary" />
                  Completar dades i validar fitxa
                </button>
                <button
                  type="button"
                  onClick={() => setReviewSubMode("fusionar")}
                  className={`flex-1 py-2 px-3 rounded-lg font-semibold flex items-center justify-center gap-1.5 transition-colors ${
                    reviewSubMode === "fusionar"
                      ? "bg-white dark:bg-slate-900 text-slate-900 dark:text-white shadow-sm"
                      : "text-slate-600 dark:text-slate-400"
                  }`}
                >
                  <GitMerge className="w-3.5 h-3.5 text-amber-600" />
                  Fusionar amb proveïdor existent
                </button>
              </div>
            </div>
          )}

          <form id="proveidor-full-form" onSubmit={handleSubmit} className="space-y-5 text-xs">
            {mode === "review" && reviewSubMode === "fusionar" ? (
              <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-3">
                <p className="text-slate-700 dark:text-slate-300 leading-relaxed">
                  Si aquest registre temporal d&apos;OCR correspon a un proveïdor que ja tens donat d&apos;alta, selecciona&apos;l aquí. Tots els albarans, factures, articles, devolucions, documents CAE i notes es traspassaran automàticament al proveïdor destí i aquest duplicat s&apos;eliminarà.
                </p>
                <div>
                  <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">
                    Proveïdor destí *
                  </label>
                  <select
                    required
                    value={fusionarTargetId}
                    onChange={(e) => setFusionarTargetId(e.target.value)}
                    className="w-full p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 text-xs"
                  >
                    <option value="">Selecciona un proveïdor validat...</option>
                    {candidatsFusio.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.codi} — {p.rao_social} ({p.nif})
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            ) : (
              <>
                {mode === "create" && (
                  <div className="px-3.5 py-2 rounded-xl border border-dashed border-primary/40 bg-primary/5 text-primary flex items-center gap-2">
                    <Lock className="w-3.5 h-3.5 shrink-0" />
                    <span>
                      Codi de proveïdor <strong>automàtic (PRV-XXXX)</strong> assignat en desar.
                    </span>
                  </div>
                )}

                {/* BLOC 1: IDENTIFICACIÓ FISCAL */}
                <fieldset className="p-4 rounded-xl bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 space-y-3">
                  <legend className="px-1.5 font-bold text-slate-700 dark:text-slate-200">
                    Identificació fiscal i classificació
                  </legend>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Raó social *
                      </label>
                      <input
                        type="text"
                        required
                        value={raoSocial}
                        onChange={(e) => setRaoSocial(e.target.value)}
                        placeholder="Ex: Subministraments Hidràulics Ponent SL"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Nom comercial / marca
                      </label>
                      <input
                        type="text"
                        value={nomComercial}
                        onChange={(e) => setNomComercial(e.target.value)}
                        placeholder="Ex: Hidràulics Ponent"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        NIF / CIF *
                      </label>
                      <input
                        type="text"
                        required
                        value={nif}
                        onChange={(e) => setNif(e.target.value.toUpperCase())}
                        placeholder="Ex: B25678901"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono uppercase"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Especialitat
                      </label>
                      <select
                        value={especialitat}
                        onChange={(e) => setEspecialitat(e.target.value)}
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      >
                        <option value="MATERIALS">Distribuïdor de materials</option>
                        <option value="MAQUINARIA">Lloguer i maquinària</option>
                        <option value="SUBCONTRACTA">Subcontracta d&apos;obra (CAE)</option>
                        <option value="SERVEIS">Serveis generals</option>
                      </select>
                    </div>
                    {mode !== "create" && (
                      <label className="sm:col-span-2 flex items-center gap-2 cursor-pointer font-medium text-slate-700 dark:text-slate-300 pt-1">
                        <input
                          type="checkbox"
                          checked={actiu}
                          onChange={(e) => setActiu(e.target.checked)}
                          className="rounded"
                        />
                        Proveïdor actiu al directori
                      </label>
                    )}
                  </div>
                </fieldset>

                {/* BLOC 2: CONTACTE I ADREÇA */}
                <fieldset className="p-4 rounded-xl bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 space-y-3">
                  <legend className="px-1.5 font-bold text-slate-700 dark:text-slate-200">
                    Contacte i localització
                  </legend>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Persona de contacte / comercial
                      </label>
                      <input
                        type="text"
                        value={personaContacte}
                        onChange={(e) => setPersonaContacte(e.target.value)}
                        placeholder="Ex: Jordi Soler (Comercial)"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Telèfon principal
                      </label>
                      <input
                        type="tel"
                        value={telefon}
                        onChange={(e) => setTelefon(e.target.value)}
                        placeholder="+34 973 00 00 00"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Telèfon secundari / mòbil urgències
                      </label>
                      <input
                        type="tel"
                        value={telefonSecundari}
                        onChange={(e) => setTelefonSecundari(e.target.value)}
                        placeholder="+34 600 00 00 00"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Correu electrònic
                      </label>
                      <input
                        type="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="comandes@proveidor.cat"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Pàgina web / portal de comandes
                      </label>
                      <input
                        type="text"
                        value={web}
                        onChange={(e) => setWeb(e.target.value)}
                        placeholder="https://www.proveidor.cat"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Adreça fiscal / magatzem de recollida
                      </label>
                      <input
                        type="text"
                        value={adrecaFiscal}
                        onChange={(e) => setAdrecaFiscal(e.target.value)}
                        placeholder="Pol. Ind. El Segre, Carrer A, Nau 14"
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                    <div className="grid grid-cols-3 gap-2 sm:col-span-2">
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Codi postal
                        </label>
                        <input
                          type="text"
                          value={codiPostal}
                          onChange={(e) => setCodiPostal(e.target.value)}
                          placeholder="25005"
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Població
                        </label>
                        <input
                          type="text"
                          value={poblacio}
                          onChange={(e) => setPoblacio(e.target.value)}
                          placeholder="Lleida"
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Província
                        </label>
                        <input
                          type="text"
                          value={provincia}
                          onChange={(e) => setProvincia(e.target.value)}
                          placeholder="Lleida"
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                        />
                      </div>
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                        Horaris de càrrega i altres dades de contacte
                      </label>
                      <textarea
                        rows={2}
                        value={dadesContacte}
                        onChange={(e) => setDadesContacte(e.target.value)}
                        placeholder="Ex: Horari magatzem 7:30-13:30 / 15:00-18:30. Administració: administracio@..."
                        className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                      />
                    </div>
                  </div>
                </fieldset>

                {/* BLOC 3: CONDICIONS ECONÒMIQUES I BANCÀRIES (OCULT PER ENGINYER) */}
                {!isEnginyer && (
                  <fieldset className="p-4 rounded-xl bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 space-y-3">
                    <legend className="px-1.5 font-bold text-slate-700 dark:text-slate-200">
                      Condicions comercials, fiscals i compte bancari
                    </legend>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Condicions de pagament
                        </label>
                        <input
                          type="text"
                          value={condicionsPagament}
                          onChange={(e) => setCondicionsPagament(e.target.value)}
                          placeholder="Ex: Transferència 60 dies dia 25"
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Termini venciment (dies)
                        </label>
                        <input
                          type="number"
                          min="0"
                          max="365"
                          value={diesPagament}
                          onChange={(e) => setDiesPagament(e.target.value)}
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Descompte general pactat (%)
                        </label>
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          max="100"
                          value={descompteGeneral}
                          onChange={(e) => setDescompteGeneral(e.target.value)}
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          Retenció garantia / salvaguarda (%)
                        </label>
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          max="100"
                          value={retencioGarantia}
                          onChange={(e) => setRetencioGarantia(e.target.value)}
                          className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <label className="block font-semibold text-slate-600 dark:text-slate-400 mb-1">
                          IBAN de transferència
                        </label>
                        {teIbanExistent ? (
                          <div className="p-2.5 rounded-lg bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 flex items-center justify-between gap-2 text-slate-600 dark:text-slate-300">
                            <span className="font-mono font-bold">{proveidor?.iban_visible}</span>
                            <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                              <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                              Protegit per protocol BEC (usa &quot;Canvi IBAN&quot; per modificar-lo)
                            </span>
                          </div>
                        ) : (
                          <input
                            type="text"
                            value={iban}
                            onChange={(e) => setIban(e.target.value.toUpperCase())}
                            placeholder="ES00 0000 0000 0000 0000 0000"
                            className="w-full p-2 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 font-mono"
                          />
                        )}
                      </div>
                      <div className="sm:col-span-2 flex flex-wrap items-center gap-5 pt-1">
                        <label className="flex items-center gap-2 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={esRecc}
                            onChange={(e) => setEsRecc(e.target.checked)}
                            className="rounded"
                          />
                          <span>Règim especial criteri de caixa (RECC)</span>
                        </label>
                        <label className="flex items-center gap-2 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={aplicaIsp}
                            onChange={(e) => setAplicaIsp(e.target.checked)}
                            className="rounded"
                          />
                          <span>Inversió del subjecte passiu (ISP)</span>
                        </label>
                      </div>
                    </div>
                  </fieldset>
                )}

                {/* BLOC 4: OBSERVACIONS GENERALS */}
                <fieldset className="p-4 rounded-xl bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 space-y-2">
                  <legend className="px-1.5 font-bold text-slate-700 dark:text-slate-200">
                    Observacions generals del proveïdor
                  </legend>
                  <textarea
                    rows={3}
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    placeholder="Condicions d'entrega, ports gratuïts a partir de X €, acords de ràpel o avisos importants..."
                    className="w-full p-2.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700"
                  />
                </fieldset>
              </>
            )}
          </form>
        </div>

        {/* PEU DEL MODAL */}
        <div className="px-6 py-4 border-t border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900 flex flex-wrap items-center justify-between gap-3">
          <div>
            {mode !== "create" && proveidor && !isEnginyer && onDeleteClick && (
              <button
                type="button"
                disabled={(proveidor.num_factures || 0) > 0}
                onClick={() => onDeleteClick(proveidor)}
                title={
                  (proveidor.num_factures || 0) > 0
                    ? `No es pot eliminar: té ${proveidor.num_factures} factura(es) registrada(es)`
                    : "Eliminar aquest proveïdor (i els seus albarans sense factura)"
                }
                className={`px-3.5 py-2 rounded-xl border text-xs font-semibold flex items-center gap-1.5 transition-colors ${
                  (proveidor.num_factures || 0) > 0
                    ? "border-slate-200 dark:border-slate-800 text-slate-400 cursor-not-allowed"
                    : "border-rose-300 dark:border-rose-800 bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 hover:bg-rose-100 dark:hover:bg-rose-950"
                }`}
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>
                  {(proveidor.num_factures || 0) > 0
                    ? `No eliminable (${proveidor.num_factures} fact.)`
                    : mode === "review"
                    ? "Descartar i eliminar proveïdor"
                    : "Eliminar proveïdor"}
                </span>
              </button>
            )}
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 text-xs font-semibold hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              Cancel·lar
            </button>
            <button
              type="submit"
              form="proveidor-full-form"
              disabled={saving}
              className="px-5 py-2 rounded-xl bg-primary text-primary-foreground text-xs font-semibold shadow-sm hover:opacity-90 disabled:opacity-50 flex items-center gap-1.5"
            >
              {mode === "review" && reviewSubMode === "fusionar" ? (
                <>
                  <GitMerge className="w-4 h-4" />
                  <span>{saving ? "Fusionant..." : "Fusionar i netejar duplicat"}</span>
                </>
              ) : (
                <>
                  <CheckCircle2 className="w-4 h-4" />
                  <span>
                    {saving
                      ? "Desant..."
                      : mode === "create"
                      ? "Crear proveïdor"
                      : mode === "review"
                      ? "Validar i marcar revisat"
                      : "Desar canvis"}
                  </span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
