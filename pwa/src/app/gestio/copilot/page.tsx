"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  BookOpen,
  Bot,
  Camera,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  FileText,
  FolderUp,
  Layers,
  Pencil,
  Power,
  RefreshCw,
  Save,
  Search,
  Send,
  Settings2,
  Shield,
  Sparkles,
  Trash2,
  Upload,
  Wrench,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useGestio } from "@/lib/gestio-context";
import {
  CopilotErrorModal,
  extractCopilotPopupError,
  type CopilotPopupError,
} from "@/components/CopilotErrorModal";

type PestanyaCopilot = "XAT" | "CONFIG" | "RAG" | "GARANTIES" | "INCIDENCIES" | "RECONCILIACIO";

interface CopilotHarnessState {
  exists: boolean;
  source: string;
  version: number;
  llm_chat_model: string;
  llm_vision_model: string;
  hardware_profile: "32GB" | "16GB";
  timeout_budget_s: number;
  router_timeout_s: number;
  synthesis_max_tokens: number;
  idioma: string;
  tractament: string;
  body: string;
}

interface CopilotSkillItem {
  id: string;
  tipus: "operativa" | "context";
  allowed_roles: string[];
  trigger: string;
  anti_trigger: string;
  tools: string[];
  assets: string[];
  requires_body_before_call: boolean;
  enabled: boolean;
  body: string;
}

interface CopilotSkillsListResp {
  source: string;
  skills: CopilotSkillItem[];
}

interface CopilotSkillsUploadResp {
  uploaded_harness: boolean;
  harness_filename?: string | null;
  uploaded_skills: string[];
  uploaded_assets: string[];
  skipped: Array<{ filename: string; reason: string }>;
  errors: Array<{ filename: string; error: string }>;
}

interface IaStatusResp {
  estat: string;
  node_ia_actiu?: boolean;
  url?: string | null;
  model_actiu?: string;
  model_xat_recomanat?: string;
  model_visio_recomanat?: string;
  models_disponibles?: string[];
  models_xat?: string[];
  models_visio?: string[];
  latencia_ms?: number | null;
  error?: string;
}

interface EstatNodeResp {
  node_actiu: boolean;
  estat: string;
  url_ordinador?: string | null;
  proveidor?: string;
  sobirania_dades?: string;
  model_llm?: string;
  vertical_activa?: string;
  ai_act_compliance?: string;
  missatge?: string;
}

interface ChatMessage {
  sender: "user" | "bot";
  text: string;
  error?: boolean;
  links?: Array<{ titol: string; url: string }>;
  subagent?: string | null;
  latencyMs?: number | null;
  actionContext?: { action: string; payload: Record<string, any>; missatge?: string } | null;
}

interface RagDoc {
  id: string;
  titol: string;
  contingut: string;
  tags?: string;
}

interface ClientOpt {
  id: string;
  codi?: string;
  rao_social: string;
}

interface FeinaOpt {
  id: string;
  codi: string;
  titol: string;
  estat?: string;
}

interface MemorandumItem {
  id: string;
  ordre_treball_id?: string | null;
  dictamen_pericial: string;
  motiu_dictamen?: string | null;
  avis_soroll_sever?: boolean;
  cost_estimat_total?: number | null;
  validat_per_enginyer: boolean;
  estat: string;
  created_at: string;
}

interface AlertaCopilotItem {
  id: string;
  tipus_alerta: string;
  missatge: string;
  data_fi_garantia?: string | null;
  estat: string;
  created_at: string;
}

export default function CopilotIAPage() {
  const { rolActiu } = useGestio();
  const rolUpper = (rolActiu || "").toUpperCase();
  const esEnginyer = rolUpper === "ENGINYER";
  const potEditarConfig = rolUpper === "BOSS" || rolUpper === "ADMIN" || rolUpper === "SUPERADMIN";

  const [pestanya, setPestanya] = useState<PestanyaCopilot>("XAT");
  const [carregantInicial, setCarregantInicial] = useState(true);
  const [iaStatus, setIaStatus] = useState<IaStatusResp | null>(null);
  const [estatNode, setEstatNode] = useState<EstatNodeResp | null>(null);

  // ── 0. CONFIGURACIÓ SOBIRANA COPILOT v4 (`Copilot.md` + `Skills .md`) ───
  const [harness, setHarness] = useState<CopilotHarnessState>({
    exists: false,
    source: "none",
    version: 4,
    llm_chat_model: "",
    llm_vision_model: "",
    hardware_profile: "32GB",
    timeout_budget_s: 24,
    router_timeout_s: 8,
    synthesis_max_tokens: 700,
    idioma: "ca",
    tractament: "de tu",
    body: "",
  });
  const [harnessDirty, setHarnessDirty] = useState(false);
  const [refrescantModels, setRefrescantModels] = useState(false);
  const [skills, setSkills] = useState<CopilotSkillItem[]>([]);
  const [skillsSource, setSkillsSource] = useState<string>("none");
  const [selectedSkillId, setSelectedSkillId] = useState<string | null>(null);
  const [proposedSkillDraft, setProposedSkillDraft] = useState<CopilotSkillItem | null>(null);
  const [confirmDeleteSkillId, setConfirmDeleteSkillId] = useState<string | null>(null);
  const [desantConfig, setDesantConfig] = useState(false);
  const [pujantSkills, setPujantSkills] = useState(false);
  const [dragActiu, setDragActiu] = useState(false);
  const [uploadReport, setUploadReport] = useState<CopilotSkillsUploadResp | null>(null);
  const [commutantSkillId, setCommutantSkillId] = useState<string | null>(null);
  const [desantSkill, setDesantSkill] = useState(false);
  const [eliminantSkill, setEliminantSkill] = useState(false);
  const [inicialitzantSkills, setInicialitzantSkills] = useState(false);
  const [proposantSkill, setProposantSkill] = useState(false);
  const [feedbackConfig, setFeedbackConfig] = useState<{ type: "ok" | "err"; text: string } | null>(null);
  const [feedbackSkill, setFeedbackSkill] = useState<{ type: "ok" | "err"; text: string } | null>(null);
  const [discInaccessibleError, setDiscInaccessibleError] = useState<string | null>(null);
  const [harnessCarregatDelDisc, setHarnessCarregatDelDisc] = useState(false);
  const filesInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const harnessFileInputRef = useRef<HTMLInputElement | null>(null);

  // ── 1. XAT Multi-Agent ──────────────────────────────────────────────────
  const [missatgeXat, setMissatgeXat] = useState("");
  const [imatgeB64, setImatgeB64] = useState<string | null>(null);
  const [enviantXat, setEnviantXat] = useState(false);
  const [executantAccio, setExecutantAccio] = useState(false);
  const [popupError, setPopupError] = useState<CopilotPopupError | null>(null);
  const [ultimaPreguntaFallida, setUltimaPreguntaFallida] = useState<string | null>(null);
  const [conversaXat, setConversaXat] = useState<ChatMessage[]>([
    {
      sender: "bot",
      text: "Hola! Sóc l'orquestrador Copilot IA de Sevalor (8 subagents sobirans). Consulta estoc real, flota, ordres de treball, garanties o documentació tècnica del teu disc local.",
    },
  ]);

  // ── 2. RAG (Disc Sobirà — Crear / Editar / Eliminar) ────────────────────
  const [ragDocs, setRagDocs] = useState<RagDoc[]>([]);
  const [ragEditId, setRagEditId] = useState<string | null>(null);
  const [ragTitol, setRagTitol] = useState("");
  const [ragContingut, setRagContingut] = useState("");
  const [ragTags, setRagTags] = useState("");
  const [ragCerca, setRagCerca] = useState("");
  const [ragConfirmDeleteId, setRagConfirmDeleteId] = useState<string | null>(null);
  const [eliminantRagId, setEliminantRagId] = useState<string | null>(null);
  const [submittingRag, setSubmittingRag] = useState(false);
  const [feedbackRag, setFeedbackRag] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  // ── 3. GARANTIES 365 dies ───────────────────────────────────────────────
  const [clients, setClients] = useState<ClientOpt[]>([]);
  const [garantiaClientId, setGarantiaClientId] = useState("");
  const [garantiaNumSerie, setGarantiaNumSerie] = useState("");
  const [cercantGaranties, setCercantGaranties] = useState(false);
  const [garantiaResultat, setGarantiaResultat] = useState<any | null>(null);

  // ── 4. INCIDÈNCIES & MEMORÀNDUMS HITL ───────────────────────────────────
  const [feines, setFeines] = useState<FeinaOpt[]>([]);
  const [memos, setMemos] = useState<MemorandumItem[]>([]);
  const [peritOtId, setPeritOtId] = useState("");
  const [peritText, setPeritText] = useState("");
  const [peritConfianca, setPeritConfianca] = useState("0.92");
  const [generantPerit, setGenerantPerit] = useState(false);
  const [peritFeedback, setPeritFeedback] = useState<string | null>(null);

  // ── 5. ALERTES & RECONCILIACIÓ POST-OBRA ────────────────────────────────
  const [alertesCopilot, setAlertesCopilot] = useState<AlertaCopilotItem[]>([]);
  const [reconcOtId, setReconcOtId] = useState("");
  const [reconcHoresPrevistes, setReconcHoresPrevistes] = useState("4");
  const [reconcHoresReals, setReconcHoresReals] = useState("5.5");
  const [reconcKmReals, setReconcKmReals] = useState("24");
  const [reconcDespeses, setReconcDespeses] = useState("0");
  const [reconcSyncPendent, setReconcSyncPendent] = useState(false);
  const [executantReconc, setExecutantReconc] = useState(false);
  const [reconcResultat, setReconcResultat] = useState<any | null>(null);

  const carregarDades = async () => {
    setCarregantInicial(true);
    try {
      let harnessErr: string | null = null;
      const [st, node, hResp, sResp, docs, clis, ots, memoList, alList] = await Promise.all([
        apiFetch<IaStatusResp>("/gestio/copilot/ia-status").catch(() => null),
        apiFetch<EstatNodeResp>("/gestio/copilot/estat-node").catch(() => null),
        apiFetch<CopilotHarnessState>("/gestio/copilot/harness").catch((err: unknown) => {
          harnessErr =
            err instanceof Error
              ? err.message
              : "No s'ha pogut contactar amb el disc sobirà a través del túnel WSS.";
          return null;
        }),
        apiFetch<CopilotSkillsListResp>("/gestio/copilot/skills").catch(() => null),
        apiFetch<RagDoc[]>("/gestio/copilot/rag/document").catch(() => []),
        apiFetch<ClientOpt[]>("/gestio/clients?limit=200").catch(() => []),
        apiFetch<FeinaOpt[]>("/gestio/feines?limit=100").catch(() => []),
        apiFetch<MemorandumItem[]>("/gestio/copilot/memorandums").catch(() => []),
        apiFetch<AlertaCopilotItem[]>("/gestio/copilot/alertes").catch(() => []),
      ]);
      setIaStatus(st);
      setEstatNode(node);
      if (hResp) {
        setDiscInaccessibleError(null);
        setHarnessCarregatDelDisc(true);
        const hw: "32GB" | "16GB" = hResp.hardware_profile === "16GB" ? "16GB" : "32GB";
        setHarness({
          exists: Boolean(hResp.exists),
          source: hResp.source || "none",
          version: Number(hResp.version || 4),
          llm_chat_model: hResp.llm_chat_model || "",
          llm_vision_model: hResp.llm_vision_model || "",
          hardware_profile: hw,
          timeout_budget_s: Number(hResp.timeout_budget_s || (hw === "16GB" ? 30 : 24)),
          router_timeout_s: Number(hResp.router_timeout_s || (hw === "16GB" ? 12 : 8)),
          synthesis_max_tokens: Number(hResp.synthesis_max_tokens || 700),
          idioma: hResp.idioma || "ca",
          tractament: hResp.tractament || "de tu",
          body: hResp.body || "",
        });
        setHarnessDirty(false);
      } else {
        setHarnessCarregatDelDisc(false);
        setDiscInaccessibleError(
          harnessErr ||
            st?.error ||
            "El túnel WSS de l'empresa està desconnectat i no s'ha pogut llegir el disc sobirà."
        );
      }
      if (sResp) {
        const list = Array.isArray(sResp.skills) ? sResp.skills : [];
        setSkills(list);
        setSkillsSource(sResp.source || "none");
        const current = list.find((s) => s.id === selectedSkillId) || list[0] || null;
        setSelectedSkillId(current ? current.id : null);
      }
      setRagDocs(Array.isArray(docs) ? docs : []);
      setClients(Array.isArray(clis) ? clis : []);
      setFeines(Array.isArray(ots) ? ots : []);
      setMemos(Array.isArray(memoList) ? memoList : []);
      setAlertesCopilot(Array.isArray(alList) ? alList : []);
    } finally {
      setCarregantInicial(false);
    }
  };

  const refrescarModelsLMStudio = async () => {
    setRefrescantModels(true);
    try {
      const st = await apiFetch<IaStatusResp>("/gestio/copilot/ia-status");
      setIaStatus(st);
      if (st?.estat === "ONLINE") {
        setFeedbackConfig({
          type: "ok",
          text: `Models actualitzats des de LM Studio (${st.models_disponibles?.length ?? 0} detectats). Recorda prémer «Desar Copilot.md» si canvies la selecció.`,
        });
      } else {
        setFeedbackConfig({
          type: "err",
          text: st?.error || "LM Studio local no respon a través del túnel WSS.",
        });
      }
    } catch (err: any) {
      setFeedbackConfig({
        type: "err",
        text: err?.message || "No s'han pogut consultar els models de LM Studio.",
      });
    } finally {
      setRefrescantModels(false);
    }
  };

  const actualitzarHarnessCamp = (patch: Partial<CopilotHarnessState>) => {
    setHarness((prev) => ({ ...prev, ...patch }));
    setHarnessDirty(true);
  };

  const desarHarnessAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!harness.body.trim()) {
      setFeedbackConfig({
        type: "err",
        text: "El cos de Copilot.md (identitat i directrius de l'empresa) és obligatori.",
      });
      return;
    }
    setDesantConfig(true);
    setFeedbackConfig(null);
    try {
      const saved = await apiFetch<CopilotHarnessState>("/gestio/copilot/harness", {
        method: "PUT",
        body: JSON.stringify({
          exists: true,
          source: "v4_markdown",
          version: 4,
          llm_chat_model: harness.llm_chat_model.trim(),
          llm_vision_model: harness.llm_vision_model.trim(),
          hardware_profile: harness.hardware_profile,
          timeout_budget_s: harness.timeout_budget_s,
          router_timeout_s: harness.router_timeout_s,
          synthesis_max_tokens: harness.synthesis_max_tokens,
          idioma: harness.idioma || "ca",
          tractament: harness.tractament || "de tu",
          body: harness.body.trim(),
        }),
      });
      const hw: "32GB" | "16GB" = saved.hardware_profile === "16GB" ? "16GB" : "32GB";
      setHarness({
        exists: true,
        source: saved.source || "v4_markdown",
        version: Number(saved.version || 4),
        llm_chat_model: saved.llm_chat_model || "",
        llm_vision_model: saved.llm_vision_model || "",
        hardware_profile: hw,
        timeout_budget_s: Number(saved.timeout_budget_s || (hw === "16GB" ? 30 : 24)),
        router_timeout_s: Number(saved.router_timeout_s || (hw === "16GB" ? 12 : 8)),
        synthesis_max_tokens: Number(saved.synthesis_max_tokens || 700),
        idioma: saved.idioma || "ca",
        tractament: saved.tractament || "de tu",
        body: saved.body || "",
      });
      setHarnessDirty(false);
      setFeedbackConfig({
        type: "ok",
        text: "Copilot.md desat al disc dur dedicat de l'empresa (09_copilot_ia/prompt_sistema/Copilot.md).",
      });
    } catch (err: any) {
      setFeedbackConfig({
        type: "err",
        text: err?.message || "No s'ha pogut desar Copilot.md.",
      });
    } finally {
      setDesantConfig(false);
    }
  };

  const pujarFitxersMarkdown = async (fileList: FileList | File[] | null) => {
    if (!fileList || fileList.length === 0 || !potEditarConfig) return;
    const rawFiles = Array.from(fileList);
    const mdFiles = rawFiles.filter((f) => f.name.toLowerCase().endsWith(".md"));
    if (mdFiles.length === 0) {
      setFeedbackSkill({
        type: "err",
        text: "No s'ha trobat cap fitxer Markdown (.md) entre els arxius seleccionats.",
      });
      return;
    }

    const formData = new FormData();
    for (const file of mdFiles) {
      const relPath =
        (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
      formData.append("files", file, relPath);
    }

    setPujantSkills(true);
    setFeedbackSkill(null);
    setUploadReport(null);
    try {
      const res = await apiFetch<CopilotSkillsUploadResp>("/gestio/copilot/skills/upload", {
        method: "POST",
        body: formData,
      });
      setUploadReport(res);
      const resumParts: string[] = [];
      if (res.uploaded_harness) resumParts.push("Copilot.md actualitzat");
      if (res.uploaded_skills.length > 0) {
        resumParts.push(`${res.uploaded_skills.length} skill(s) instal·lades`);
      }
      if (res.uploaded_assets.length > 0) {
        resumParts.push(`${res.uploaded_assets.length} exemple(s) vinculats`);
      }
      if (resumParts.length > 0) {
        setFeedbackSkill({
          type: res.errors.length > 0 ? "err" : "ok",
          text:
            resumParts.join(" · ") +
            (res.errors.length > 0 ? ` (${res.errors.length} error(s) al lot).` : "."),
        });
      } else {
        setFeedbackSkill({
          type: "err",
          text:
            res.errors.length > 0
              ? `Cap fitxer instal·lat (${res.errors.length} error(s)). Revisa el detall sota.`
              : "Cap skill o exemple reconegut en els fitxers seleccionats.",
        });
      }
      await carregarDades();
    } catch (err: any) {
      setFeedbackSkill({
        type: "err",
        text: err?.message || "No s'han pogut pujar els fitxers .md al disc sobirà.",
      });
    } finally {
      setPujantSkills(false);
      if (filesInputRef.current) filesInputRef.current.value = "";
      if (folderInputRef.current) folderInputRef.current.value = "";
      if (harnessFileInputRef.current) harnessFileInputRef.current.value = "";
    }
  };

  const commutarEstatSkill = async (skill: CopilotSkillItem) => {
    if (!potEditarConfig) return;
    setCommutantSkillId(skill.id);
    setFeedbackSkill(null);
    try {
      const saved = await apiFetch<CopilotSkillItem>(
        `/gestio/copilot/skills/${encodeURIComponent(skill.id)}`,
        {
          method: "PUT",
          body: JSON.stringify({
            ...skill,
            enabled: !skill.enabled,
          }),
        },
      );
      setSkills((prev) => prev.map((s) => (s.id === saved.id ? saved : s)));
      setFeedbackSkill({
        type: "ok",
        text: `Skill '${saved.id}' ${saved.enabled ? "activada" : "desactivada"} al disc sobirà.`,
      });
    } catch (err: any) {
      setFeedbackSkill({
        type: "err",
        text: err?.message || "No s'ha pogut actualitzar l'estat de la skill.",
      });
    } finally {
      setCommutantSkillId(null);
    }
  };

  const publicarEsborranyProposat = async () => {
    if (!proposedSkillDraft || !potEditarConfig) return;
    const sid = proposedSkillDraft.id.trim().toLowerCase();
    setDesantSkill(true);
    setFeedbackSkill(null);
    try {
      const saved = await apiFetch<CopilotSkillItem>(
        `/gestio/copilot/skills/${encodeURIComponent(sid)}`,
        {
          method: "PUT",
          body: JSON.stringify({
            ...proposedSkillDraft,
            id: sid,
            tools: proposedSkillDraft.tipus === "context" ? [] : proposedSkillDraft.tools,
          }),
        },
      );
      setProposedSkillDraft(null);
      setSelectedSkillId(saved.id);
      setFeedbackSkill({
        type: "ok",
        text: `Esborrany HITL publicat a 09_copilot_ia/skills/${saved.id}/SKILL.md.`,
      });
      await carregarDades();
    } catch (err: any) {
      setFeedbackSkill({
        type: "err",
        text: err?.message || "No s'ha pogut publicar l'esborrany de skill.",
      });
    } finally {
      setDesantSkill(false);
    }
  };

  const descarregarEsborranyMd = (draft: CopilotSkillItem) => {
    const rolesYaml = JSON.stringify(draft.allowed_roles);
    const toolsYaml = JSON.stringify(draft.tipus === "context" ? [] : draft.tools);
    const assetsYaml = JSON.stringify(draft.assets || []);
    const md = [
      "---",
      `id: ${draft.id}`,
      `tipus: ${draft.tipus}`,
      `enabled: ${draft.enabled ? "true" : "false"}`,
      `allowed_roles: ${rolesYaml}`,
      `trigger: ${JSON.stringify(draft.trigger)}`,
      `anti_trigger: ${JSON.stringify(draft.anti_trigger || "")}`,
      `tools: ${toolsYaml}`,
      `assets: ${assetsYaml}`,
      `requires_body_before_call: ${draft.requires_body_before_call ? "true" : "false"}`,
      "---",
      "",
      (draft.body || "").trim(),
      "",
    ].join("\n");
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${draft.id || "nova_skill"}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const eliminarSkill = async (skillId: string) => {
    setEliminantSkill(true);
    setFeedbackSkill(null);
    try {
      await apiFetch(`/gestio/copilot/skills/${encodeURIComponent(skillId)}`, {
        method: "DELETE",
      });
      setConfirmDeleteSkillId(null);
      setSelectedSkillId(null);
      setFeedbackSkill({
        type: "ok",
        text: `Skill '${skillId}' eliminada del disc sobirà.`,
      });
      await carregarDades();
    } catch (err: any) {
      setFeedbackSkill({
        type: "err",
        text: err?.message || "No s'ha pogut eliminar la skill.",
      });
    } finally {
      setEliminantSkill(false);
    }
  };

  const inicialitzarSkillsBase = async () => {
    setInicialitzantSkills(true);
    setFeedbackSkill(null);
    setFeedbackConfig(null);
    try {
      const res = await apiFetch<{
        harness_written?: boolean;
        skills_written?: string[];
        skills_skipped?: string[];
      }>("/gestio/copilot/skills/bootstrap", {
        method: "POST",
      });
      const nWritten = Array.isArray(res?.skills_written) ? res.skills_written.length : 0;
      setFeedbackSkill({
        type: "ok",
        text:
          nWritten > 0
            ? `Inicialitzades ${nWritten} skills base i Copilot.md al disc sobirà.`
            : "Totes les skills base ja estaven presents al disc sobirà (cap sobreescrita).",
      });
      await carregarDades();
    } catch (err: any) {
      setFeedbackSkill({
        type: "err",
        text: err?.message || "No s'han pogut inicialitzar les skills base.",
      });
    } finally {
      setInicialitzantSkills(false);
    }
  };

  const proposarSkillDesDeConversa = async () => {
    if (!potEditarConfig || proposantSkill) return;
    const torns = conversaXat
      .filter((m) => !m.error && m.text.trim().length > 0)
      .slice(-10)
      .map((m) => ({
        role: m.sender === "user" ? "user" : "assistant",
        content: m.text,
      }));
    if (torns.length < 2) return;
    setProposantSkill(true);
    setFeedbackSkill(null);
    try {
      const res = await apiFetch<{
        draft: CopilotSkillItem;
        warnings?: string[];
        persisted?: boolean;
      }>("/gestio/copilot/skills/propose", {
        method: "POST",
        body: JSON.stringify({
          instruction: "Destil·la una skill reutilitzable a partir d'aquesta conversa.",
          conversation: torns,
        }),
      });
      if (res?.draft) {
        setProposedSkillDraft({ ...res.draft });
        setConfirmDeleteSkillId(null);
        const warnTxt =
          Array.isArray(res.warnings) && res.warnings.length > 0
            ? ` Avisos: ${res.warnings.join(" ")}`
            : "";
        setFeedbackSkill({
          type: "ok",
          text: `Esborrany HITL generat ('${res.draft.id}'). Pots descarregar-lo com a .md o publicar-lo directament al disc sobirà.${warnTxt}`,
        });
        setPestanya("CONFIG");
      }
    } catch (err: any) {
      setPopupError(extractCopilotPopupError(err));
    } finally {
      setProposantSkill(false);
    }
  };

  const iniciarEdicioRag = (doc: RagDoc) => {
    setRagEditId(doc.id);
    setRagTitol(doc.titol || "");
    setRagContingut(doc.contingut || "");
    setRagTags(doc.tags || "");
    setFeedbackRag(null);
    setRagConfirmDeleteId(null);
  };

  const cancelarEdicioRag = () => {
    setRagEditId(null);
    setRagTitol("");
    setRagContingut("");
    setRagTags("");
    setFeedbackRag(null);
  };

  const desarDocumentRag = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ragTitol.trim() || !ragContingut.trim()) return;
    setSubmittingRag(true);
    setFeedbackRag(null);
    try {
      const payload = {
        titol: ragTitol.trim(),
        contingut: ragContingut.trim(),
        tags: ragTags.trim(),
      };
      if (ragEditId) {
        await apiFetch(`/gestio/copilot/rag/document/${encodeURIComponent(ragEditId)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        setFeedbackRag({
          type: "ok",
          text: "Protocol actualitzat correctament al disc sobirà local.",
        });
      } else {
        await apiFetch("/gestio/copilot/rag/document", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setFeedbackRag({
          type: "ok",
          text: "Document afegit i indexat correctament al disc sobirà local.",
        });
      }
      setRagEditId(null);
      setRagTitol("");
      setRagContingut("");
      setRagTags("");
      await carregarDades();
    } catch (err: any) {
      setFeedbackRag({
        type: "err",
        text: `Error desant el document: ${err?.message || "Error de xarxa"}`,
      });
    } finally {
      setSubmittingRag(false);
    }
  };

  const eliminarDocumentRag = async (docId: string) => {
    setEliminantRagId(docId);
    setFeedbackRag(null);
    try {
      await apiFetch(`/gestio/copilot/rag/document/${encodeURIComponent(docId)}`, {
        method: "DELETE",
      });
      if (ragEditId === docId) {
        cancelarEdicioRag();
      }
      setRagConfirmDeleteId(null);
      setFeedbackRag({
        type: "ok",
        text: "Protocol eliminat del disc sobirà local.",
      });
      await carregarDades();
    } catch (err: any) {
      setFeedbackRag({
        type: "err",
        text: `Error eliminant el document: ${err?.message || "Error de xarxa"}`,
      });
    } finally {
      setEliminantRagId(null);
    }
  };

  useEffect(() => {
    carregarDades();
  }, []);

  const handleImageUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onloadend = () => setImatgeB64(reader.result as string);
    reader.readAsDataURL(file);
  };

  const enviarMissatgeXat = async (preguntaOpcional?: string) => {
    const preguntaFinal = (preguntaOpcional ?? missatgeXat).trim();
    if (!preguntaFinal && !imatgeB64) return;
    const promptTxt = preguntaFinal || "Analitza aquesta imatge tècnica.";
    setConversaXat((prev) => [...prev, { sender: "user", text: promptTxt }]);
    if (!preguntaOpcional) setMissatgeXat("");
    setEnviantXat(true);
    const imgEnviar = imatgeB64;
    setImatgeB64(null);

    try {
      const historial = conversaXat
        .filter((m) => !m.error && m.text)
        .slice(-6)
        .map((m) => ({
          role: m.sender === "user" ? "user" : "assistant",
          content: m.text,
        }));
      const dades = await apiFetch<any>("/gestio/copilot/xat", {
        method: "POST",
        body: JSON.stringify({ pregunta: promptTxt, imatge_b64: imgEnviar, historial }),
      });
      const toolRes = dades?.tool_resultat || dades?.metadata?.tool_resultat;
      const requiresConf = Boolean(toolRes?.requires_confirmation);
      setConversaXat((prev) => [
        ...prev,
        {
          sender: "bot",
          text: dades?.resposta || (requiresConf ? toolRes?.missatge : "Sense resposta."),
          links: Array.isArray(dades?.enllacos) ? dades.enllacos : [],
          subagent: dades?.subagent_utilitzat || null,
          latencyMs: dades?.temps_inferencia_ms ?? null,
          actionContext: requiresConf ? toolRes : null,
        },
      ]);
    } catch (err: any) {
      const structured = extractCopilotPopupError(err);
      if (structured) {
        setUltimaPreguntaFallida(promptTxt);
        setPopupError(structured);
      }
      setConversaXat((prev) => [
        ...prev,
        {
          sender: "bot",
          text: structured
            ? `${structured.titol}: ${structured.message}`
            : err?.message || "No s'ha pogut contactar amb el node IA local.",
          error: true,
        },
      ]);
    } finally {
      setEnviantXat(false);
    }
  };

  const confirmarAccio = async (actionContext: { action: string; payload: Record<string, any> }, idx: number) => {
    setExecutantAccio(true);
    try {
      const dades = await apiFetch<any>("/gestio/copilot/action/confirm", {
        method: "POST",
        body: JSON.stringify({ action: actionContext.action, payload: actionContext.payload }),
      });
      setConversaXat((prev) =>
        prev.map((m, i) =>
          i === idx
            ? {
                ...m,
                actionContext: null,
                text: `${m.text}\n\n✅ ${dades?.missatge || "Acció executada."}`,
              }
            : m
        )
      );
    } catch (err: any) {
      setConversaXat((prev) => [
        ...prev,
        { sender: "bot", text: err?.message || "Error executant acció HITL.", error: true },
      ]);
    } finally {
      setExecutantAccio(false);
    }
  };

  const executarAuditoriaGaranties = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!garantiaClientId && !garantiaNumSerie.trim()) return;
    setCercantGaranties(true);
    try {
      const qs = new URLSearchParams();
      if (garantiaClientId) qs.set("client_id", garantiaClientId);
      if (garantiaNumSerie.trim()) qs.set("numero_serie", garantiaNumSerie.trim());
      const res = await apiFetch<any>(`/gestio/copilot/garanties/auditoria?${qs.toString()}`);
      setGarantiaResultat(res);
    } catch (err: any) {
      setGarantiaResultat({ trobat: false, missatge: err?.message || "Error restaurant auditoria." });
    } finally {
      setCercantGaranties(false);
    }
  };

  const generarPeritatgeIncidencia = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!peritText.trim()) return;
    setGenerantPerit(true);
    setPeritFeedback(null);
    try {
      const res = await apiFetch<any>("/gestio/copilot/incidencies/peritatge", {
        method: "POST",
        body: JSON.stringify({
          ordre_treball_id: peritOtId || null,
          text_dictat_operari: peritText.trim(),
          confianca_acustica: Number(peritConfianca) || 0.9,
        }),
      });
      setPeritFeedback(res?.missatge || "Memoràndum tècnic creat en pendent de validació HITL.");
      setPeritText("");
      await carregarDades();
    } catch (err: any) {
      setPeritFeedback(err?.message || "Error generant peritatge.");
    } finally {
      setGenerantPerit(false);
    }
  };

  const validarMemorandum = async (memoId: string, accio: "APROVAR" | "REBUTJAR") => {
    try {
      await apiFetch(`/gestio/copilot/memorandums/${memoId}/validacio`, {
        method: "PUT",
        body: JSON.stringify({ accio }),
      });
      await carregarDades();
    } catch (err: any) {
      setPeritFeedback(err?.message || "Error validant memoràndum.");
    }
  };

  const executarReconciliacio = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reconcOtId) return;
    setExecutantReconc(true);
    setReconcResultat(null);
    try {
      const res = await apiFetch<any>("/gestio/copilot/reconciliacio/post-obra", {
        method: "POST",
        body: JSON.stringify({
          ordre_treball_id: reconcOtId,
          hores_previstes: Number(reconcHoresPrevistes) || 0,
          hores_reals: Number(reconcHoresReals) || 0,
          km_reals: Number(reconcKmReals) || 0,
          despeses_camp: Number(reconcDespeses) || 0,
          sync_pendent: reconcSyncPendent,
        }),
      });
      setReconcResultat(res);
    } catch (err: any) {
      setReconcResultat({ missatge: err?.message || "Error executant reconciliació." });
    } finally {
      setExecutantReconc(false);
    }
  };

  const aprovarPressupostReconciliacio = async (auditoriaId: string, confirmar: boolean) => {
    try {
      const res = await apiFetch<any>(`/gestio/copilot/reconciliacio/${auditoriaId}/aprovar-pressupost`, {
        method: "PUT",
        body: JSON.stringify({ confirmar }),
      });
      setReconcResultat((prev: any) =>
        prev ? { ...prev, estat: res.estat, missatge: res.missatge } : res
      );
    } catch (err: any) {
      setReconcResultat((prev: any) =>
        prev ? { ...prev, missatge: err?.message || "Error aprovant pressupost." } : null
      );
    }
  };

  const nodeOnline = iaStatus?.estat === "ONLINE";
  const copilotConfigurat = Boolean(harness.exists && harness.body.trim());
  const modelsDisponiblesTots = iaStatus?.models_disponibles || [];
  const modelsXat =
    iaStatus?.models_xat && iaStatus.models_xat.length > 0
      ? iaStatus.models_xat
      : modelsDisponiblesTots.filter(
          (m) =>
            !m.toLowerCase().includes("embed") &&
            !m.toLowerCase().includes("-vl-") &&
            !m.toLowerCase().includes("vision"),
        );
  const modelsVisio =
    iaStatus?.models_visio && iaStatus.models_visio.length > 0
      ? iaStatus.models_visio
      : modelsDisponiblesTots.filter(
          (m) => m.toLowerCase().includes("-vl-") || m.toLowerCase().includes("vision"),
        );
  const selectedSkill = skills.find((s) => s.id === selectedSkillId) || null;
  const ragDocsFiltrats = ragDocs.filter((doc) => {
    const q = ragCerca.trim().toLowerCase();
    if (!q) return true;
    return (
      (doc.titol || "").toLowerCase().includes(q) ||
      (doc.contingut || "").toLowerCase().includes(q) ||
      (doc.tags || "").toLowerCase().includes(q)
    );
  });

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-6 w-full animate-fade-in">
      {/* Capçalera + Estat en Viu del Node */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-display-lg font-bold text-primary flex items-center gap-2">
            <Sparkles className="w-6 h-6 text-secondary" />
            Centre d&apos;Intel·ligència Copilot IA Local
          </h1>
          <p className="text-sm text-on-surface-variant mt-1">
            8 subagents sobirans, memòria tècnica RAG, auditoria de garanties 365d, peritatge HITL i reconciliació.
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <span
            className={`px-3 py-1.5 rounded-full text-xs font-mono font-bold inline-flex items-center gap-1.5 border ${
              nodeOnline
                ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                : "bg-amber-50 border-amber-200 text-amber-800"
            }`}
          >
            <Cpu className="w-3.5 h-3.5" />
            {nodeOnline
              ? `ONLINE · ${iaStatus?.model_actiu || "LM Studio"}${
                  iaStatus?.latencia_ms != null ? ` (${iaStatus.latencia_ms}ms)` : ""
                }`
              : "NODE OFFLINE"}
          </span>
          <button
            type="button"
            onClick={carregarDades}
            disabled={carregantInicial}
            className="px-3 py-1.5 rounded-xl bg-surface-container-lowest border border-outline-variant/60 text-xs font-bold text-on-surface hover:border-primary inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${carregantInicial ? "animate-spin" : ""}`} />
            <span>Comprovar Node</span>
          </button>
        </div>
      </div>

      {/* Targetes d'Estat Sobirà */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="p-4 rounded-2xl bg-surface-container-lowest border border-outline-variant/40 shadow-sm">
          <div className="text-[10px] font-mono uppercase text-on-surface-variant font-bold">
            Motor Inferència Local
          </div>
          <div className="text-sm font-bold text-on-surface mt-1 truncate">
            {nodeOnline ? iaStatus?.model_actiu || estatNode?.model_llm : estatNode?.estat || "Desconnectat"}
          </div>
          <div className="text-[11px] text-on-surface-variant mt-1 truncate font-mono">
            {iaStatus?.url || estatNode?.url_ordinador || iaStatus?.error || "Sense túnel configurat"}
          </div>
        </div>
        <div className="p-4 rounded-2xl bg-surface-container-lowest border border-outline-variant/40 shadow-sm">
          <div className="text-[10px] font-mono uppercase text-on-surface-variant font-bold">
            Sobirania i Compliment
          </div>
          <div className="text-sm font-bold text-on-surface mt-1 flex items-center gap-1.5">
            <Shield className="w-4 h-4 text-primary shrink-0" />
            <span>Zero Cloud Egress</span>
          </div>
          <div className="text-[11px] text-on-surface-variant mt-1">
            {estatNode?.ai_act_compliance || "RGPD / AI Act · Disc Local de l'Empresa"}
          </div>
        </div>
        <div className="p-4 rounded-2xl bg-surface-container-lowest border border-outline-variant/40 shadow-sm">
          <div className="text-[10px] font-mono uppercase text-on-surface-variant font-bold">
            Coneixement &amp; Alertes Actives
          </div>
          <div className="text-sm font-bold text-on-surface mt-1">
            {ragDocs.length} protocols RAG · {alertesCopilot.length} alertes
          </div>
          <div className="text-[11px] text-on-surface-variant mt-1">
            {memos.filter((m) => !m.validat_per_enginyer).length} memoràndums pendents de validació HITL
          </div>
        </div>
      </div>

      {/* Avís clar quan el túnel WSS està caigut (NO confondre amb Copilot desconfigurat!) */}
      {!carregantInicial && (discInaccessibleError || estatNode?.estat === "TUNEL_OFFLINE") && (
        <div className="p-4 rounded-2xl bg-rose-50 border border-rose-300 text-rose-950 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-rose-700 shrink-0 mt-0.5" />
            <div>
              <div className="text-sm font-bold">
                Túnel WSS desconnectat — Disc sobirà i LM Studio temporalment inaccessibles
              </div>
              <p className="text-xs text-rose-900/90 mt-0.5">
                El teu <span className="font-mono font-semibold">Copilot.md</span> i les teves skills{" "}
                <span className="font-bold">NO s&apos;han perdut</span>: continuen desats al disc dur local de l&apos;empresa i es carregaran automàticament en reconnectar l&apos;agent WSS.
                {discInaccessibleError ? ` (${discInaccessibleError})` : ""}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={carregarDades}
            disabled={carregantInicial}
            className="px-4 py-2 rounded-xl bg-rose-700 text-white text-xs font-bold hover:opacity-90 shrink-0 inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${carregantInicial ? "animate-spin" : ""}`} />
            <span>Reintentar Connexió</span>
          </button>
        </div>
      )}

      {/* Avís accionable NOMÉS si el disc sobirà ha respost i realment falta Copilot.md */}
      {!carregantInicial && harnessCarregatDelDisc && !discInaccessibleError && !copilotConfigurat && (
        <div className="p-4 rounded-2xl bg-amber-50 border border-amber-300 text-amber-950 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-700 shrink-0 mt-0.5" />
            <div>
              <div className="text-sm font-bold">
                El Copilot IA encara no té configurat el prompt d&apos;aquesta empresa
              </div>
              <p className="text-xs text-amber-900/90 mt-0.5">
                Sense el Prompt del Sistema, les consultes retornaran <span className="font-mono font-semibold">COPILOT_NOT_CONFIGURED</span>. Defineix les directrius de l&apos;agent per activar-lo.
              </p>
            </div>
          </div>
          {pestanya !== "CONFIG" && (
            <button
              type="button"
              onClick={() => setPestanya("CONFIG")}
              className="px-4 py-2 rounded-xl bg-primary text-on-primary text-xs font-bold hover:opacity-90 shrink-0 inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Settings2 className="w-3.5 h-3.5" />
              <span>Configurar l&apos;Agent</span>
            </button>
          )}
        </div>
      )}

      {/* Pestanyes */}
      <div className="flex flex-wrap gap-2 border-b border-outline-variant/40 pb-3">
        {(
          [
            { id: "XAT", label: "Xat Multi-Agent", icon: Bot },
            {
              id: "CONFIG",
              label:
                harnessCarregatDelDisc && !copilotConfigurat
                  ? "Configuració Agent (Pendent)"
                  : "Configuració Agent",
              icon: Settings2,
            },
            { id: "RAG", label: `Base Coneixement RAG (${ragDocs.length})`, icon: Layers },
            { id: "GARANTIES", label: "Auditoria Garanties 365d", icon: Shield },
            { id: "INCIDENCIES", label: `Peritatge & Memoràndums (${memos.length})`, icon: Wrench },
            { id: "RECONCILIACIO", label: `Reconciliació & Alertes (${alertesCopilot.length})`, icon: AlertTriangle },
          ] as Array<{ id: PestanyaCopilot; label: string; icon: any }>
        ).map((tab) => {
          const Icon = tab.icon;
          const active = pestanya === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setPestanya(tab.id)}
              className={`px-4 py-2 rounded-xl text-xs font-bold inline-flex items-center gap-2 transition-all cursor-pointer ${
                active
                  ? "bg-primary text-on-primary shadow"
                  : "bg-surface-container-lowest border border-outline-variant/40 text-on-surface-variant hover:text-primary"
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* 1. XAT MULTI-AGENT */}
      {pestanya === "XAT" && (
        <div className="grid grid-cols-1 lg:grid-cols-4 gap-5">
          <div className="lg:col-span-1 space-y-3 bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-4 shadow-sm h-fit">
            <h3 className="text-xs font-bold uppercase tracking-wider text-on-surface-variant">
              Consultes Ràpides
            </h3>
            <div className="space-y-2">
              {[
                "Quin estoc tenim per sota del mínim?",
                "Quins operaris i ordres tenim actius avui?",
                "Revisa l'estat d'ITV i assegurances de la flota",
                ...(!esEnginyer ? ["Quins pressupostos o imports tenim pendents?"] : []),
              ].map((q) => (
                <button
                  key={q}
                  type="button"
                  disabled={enviantXat}
                  onClick={() => enviarMissatgeXat(q)}
                  className="w-full text-left p-2.5 rounded-xl bg-surface-container-low hover:bg-primary/10 border border-outline-variant/40 hover:border-primary/40 text-xs font-medium text-on-surface transition-colors cursor-pointer disabled:opacity-50"
                >
                  {q}
                </button>
              ))}
            </div>
            {iaStatus?.models_disponibles && iaStatus.models_disponibles.length > 0 && (
              <div className="pt-3 border-t border-outline-variant/30">
                <p className="text-[10px] font-mono uppercase text-on-surface-variant font-bold mb-1">
                  Models carregats al node
                </p>
                <ul className="space-y-1 text-[11px] font-mono text-on-surface-variant">
                  {iaStatus.models_disponibles.map((m) => (
                    <li key={m} className="truncate">• {m}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="lg:col-span-3 bg-surface-container-lowest rounded-2xl border border-outline-variant/40 shadow-sm flex flex-col h-[560px] overflow-hidden">
            <div className="px-4 py-3 border-b border-outline-variant/30 bg-surface-container-low flex items-center justify-between gap-2 flex-wrap">
              <div className="flex items-center gap-2">
                <Bot className="w-4 h-4 text-primary" />
                <span className="text-xs font-bold text-on-surface">
                  Copilot Sobirà v4 · Skills Declaratives + Disc Dedicat
                </span>
              </div>
              <div className="flex items-center gap-2">
                {potEditarConfig && conversaXat.length >= 2 && (
                  <button
                    type="button"
                    disabled={proposantSkill}
                    onClick={proposarSkillDesDeConversa}
                    className="px-2.5 py-1 rounded-lg border border-primary/40 bg-primary/10 text-primary text-[11px] font-bold hover:bg-primary/20 inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                  >
                    <Sparkles className="w-3 h-3" />
                    <span>
                      {proposantSkill
                        ? "Generant esborrany..."
                        : "Crear Skill des d'aquesta conversa"}
                    </span>
                  </button>
                )}
                <span className="text-[10px] font-mono text-on-surface-variant">
                  Vertical: {estatNode?.vertical_activa || "SEVALOR"}
                </span>
              </div>
            </div>

            <div className="flex-1 p-4 overflow-y-auto space-y-3">
              {conversaXat.map((m, idx) => (
                <div key={idx} className={`flex flex-col ${m.sender === "user" ? "items-end" : "items-start"}`}>
                  <div
                    className={`max-w-[82%] p-3 rounded-2xl text-xs leading-relaxed whitespace-pre-wrap ${
                      m.sender === "user"
                        ? "bg-primary text-on-primary rounded-br-none"
                        : m.error
                        ? "bg-rose-50 border border-rose-300 text-rose-900 rounded-bl-none font-medium"
                        : "bg-surface-container-low border border-outline-variant/40 text-on-surface rounded-bl-none"
                    }`}
                  >
                    {m.text}
                    {m.error && m.text.includes("COPILOT_NOT_CONFIGURED") && (
                      <div className="mt-2 pt-2 border-t border-rose-200">
                        <button
                          type="button"
                          onClick={() => setPestanya("CONFIG")}
                          className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-[11px] font-bold hover:opacity-90 inline-flex items-center gap-1.5 cursor-pointer"
                        >
                          <Settings2 className="w-3.5 h-3.5" />
                          <span>Obrir Configuració de l&apos;Agent</span>
                        </button>
                      </div>
                    )}
                  </div>
                  {m.sender === "bot" && (m.subagent || m.latencyMs != null) && (
                    <span className="text-[10px] font-mono text-on-surface-variant mt-1 pl-1">
                      {m.subagent ? `Subagent: ${m.subagent}` : ""}
                      {m.subagent && m.latencyMs != null ? " · " : ""}
                      {m.latencyMs != null ? `${m.latencyMs} ms` : ""}
                    </span>
                  )}
                  {m.actionContext && (
                    <div className="mt-2 p-3 bg-primary/10 border border-primary/30 rounded-xl max-w-md">
                      <p className="text-[11px] font-bold text-primary mb-1">Confirmació Humana Requerida:</p>
                      <pre className="text-[10px] bg-surface-container p-2 rounded mb-2 overflow-x-auto">
                        {JSON.stringify(m.actionContext.payload, null, 2)}
                      </pre>
                      <button
                        type="button"
                        disabled={executantAccio}
                        onClick={() => confirmarAccio(m.actionContext!, idx)}
                        className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-bold hover:opacity-90 disabled:opacity-50"
                      >
                        {executantAccio ? "Executant..." : "Aprovar i Executar"}
                      </button>
                    </div>
                  )}
                  {m.links && m.links.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 mt-1.5 pl-1">
                      {m.links.map((link, lIdx) => (
                        <Link
                          key={lIdx}
                          href={link.url}
                          className="text-[11px] px-2.5 py-1 rounded-lg bg-surface-container text-primary hover:bg-surface-container-high font-semibold inline-flex items-center gap-1"
                        >
                          <ExternalLink className="w-3 h-3" />
                          {link.titol}
                        </Link>
                      ))}
                    </div>
                  )}
                </div>
              ))}
              {enviantXat && (
                <div className="flex items-start">
                  <div className="bg-surface-container-low border border-outline-variant/40 text-on-surface-variant px-3 py-2 rounded-2xl text-xs">
                    Consultant subagents al node local...
                  </div>
                </div>
              )}
            </div>

            <div className="p-3 border-t border-outline-variant/30 bg-surface-container-low space-y-2">
              {imatgeB64 && (
                <div className="relative inline-block">
                  <img src={imatgeB64} alt="Previsualització" className="h-16 w-16 object-cover rounded-lg border border-outline-variant" />
                  <button
                    type="button"
                    onClick={() => setImatgeB64(null)}
                    className="absolute -top-2 -right-2 bg-rose-600 text-white rounded-full p-0.5"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              )}
              <div className="flex items-center gap-2">
                <label className="p-2.5 rounded-xl bg-surface-container hover:bg-surface-container-high text-on-surface-variant hover:text-primary cursor-pointer">
                  <Camera className="w-4 h-4" />
                  <input type="file" accept="image/*" className="hidden" onChange={handleImageUpload} />
                </label>
                <input
                  type="text"
                  value={missatgeXat}
                  onChange={(e) => setMissatgeXat(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") enviarMissatgeXat();
                  }}
                  placeholder="Pregunta sobre estoc, flota, feines, garanties o normativa..."
                  className="flex-1 bg-surface-container-lowest border border-outline-variant/60 rounded-xl px-3 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
                />
                <button
                  type="button"
                  disabled={enviantXat || (!missatgeXat.trim() && !imatgeB64)}
                  onClick={() => enviarMissatgeXat()}
                  className="px-4 py-2 rounded-xl bg-primary text-on-primary text-xs font-bold inline-flex items-center gap-1.5 hover:opacity-90 disabled:opacity-50 cursor-pointer"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span>Enviar</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 1B. CONFIGURACIÓ SOBIRANA COPILOT v4 (`Copilot.md` + `Skills .md` MULTICÀRREGA) */}
      {pestanya === "CONFIG" && (
        <div className="space-y-6">
          {!potEditarConfig && (
            <div className="p-3.5 rounded-2xl bg-surface-container-low border border-outline-variant/50 text-xs text-on-surface-variant flex items-center gap-2">
              <Shield className="w-4 h-4 text-primary shrink-0" />
              <span>
                Mode lectura: només els rols de Direcció (<span className="font-mono">BOSS</span> /{" "}
                <span className="font-mono">ADMIN</span>) poden modificar <span className="font-mono">Copilot.md</span> i pujar Skills al disc sobirà.
              </span>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            {/* COLUMNA ESQUERRA: HARNESS GLOBAL (`Copilot.md`) */}
            <form
              onSubmit={desarHarnessAgent}
              className="lg:col-span-5 bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-6 shadow-sm space-y-5"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-on-surface flex items-center gap-2">
                    <Settings2 className="w-4 h-4 text-primary" />
                    Harness Global (<span className="font-mono text-sm">Copilot.md</span>)
                  </h2>
                  <p className="text-xs text-on-surface-variant mt-1">
                    Capa 2 sempre activa al disc dur dedicat (
                    <span className="font-mono">09_copilot_ia/prompt_sistema/Copilot.md</span>). Mai es guarda a Hetzner.
                  </p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {potEditarConfig && (
                    <>
                      <input
                        ref={harnessFileInputRef}
                        type="file"
                        accept=".md"
                        className="hidden"
                        onChange={(e) => pujarFitxersMarkdown(e.target.files)}
                      />
                      <button
                        type="button"
                        disabled={pujantSkills}
                        onClick={() => harnessFileInputRef.current?.click()}
                        title="Carregar directament un fitxer Copilot.md des del teu equip"
                        className="px-2.5 py-1 rounded-lg border border-outline-variant/70 bg-surface-container-low text-[11px] font-semibold text-on-surface hover:border-primary inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        <Upload className="w-3 h-3 text-primary" />
                        <span>Carregar .md</span>
                      </button>
                    </>
                  )}
                  <span
                    className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border ${
                      copilotConfigurat
                        ? "bg-primary/10 border-primary/30 text-primary"
                        : "bg-surface-container-high border-outline-variant text-on-surface-variant"
                    }`}
                  >
                    {copilotConfigurat
                      ? harness.source === "legacy_json_fallback"
                        ? "Legacy JSON"
                        : "v4 Actiu"
                      : "Pendent"}
                  </span>
                </div>
              </div>

              {feedbackConfig && (
                <div
                  className={`p-3 rounded-xl border text-xs font-medium flex items-center gap-2 ${
                    feedbackConfig.type === "ok"
                      ? "bg-primary/10 border-primary/30 text-on-surface"
                      : "bg-error/10 border-error/30 text-error"
                  }`}
                >
                  {feedbackConfig.type === "ok" ? (
                    <CheckCircle2 className="w-4 h-4 text-primary shrink-0" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 shrink-0" />
                  )}
                  <span>{feedbackConfig.text}</span>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Perfil Mini-PC Dedicat
                  </label>
                  <select
                    disabled={!potEditarConfig}
                    value={harness.hardware_profile}
                    onChange={(e) => {
                      const hw: "32GB" | "16GB" = e.target.value === "16GB" ? "16GB" : "32GB";
                      actualitzarHarnessCamp({
                        hardware_profile: hw,
                        timeout_budget_s: hw === "16GB" ? 30 : 24,
                        router_timeout_s: hw === "16GB" ? 12 : 8,
                      });
                    }}
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs outline-none focus:border-primary disabled:opacity-70"
                  >
                    <option value="32GB">32 GB RAM (Router 8 s · Total 24 s)</option>
                    <option value="16GB">16 GB RAM (Router 12 s · Total 30 s)</option>
                  </select>
                </div>
                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Max tokens síntesi
                  </label>
                  <input
                    type="number"
                    min={250}
                    max={1500}
                    step={50}
                    disabled={!potEditarConfig}
                    value={harness.synthesis_max_tokens}
                    onChange={(e) =>
                      actualitzarHarnessCamp({
                        synthesis_max_tokens: Math.max(
                          250,
                          Math.min(1500, Number(e.target.value) || 700),
                        ),
                      })
                    }
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs font-mono outline-none focus:border-primary disabled:opacity-70"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Timeout Router (s)
                  </label>
                  <input
                    type="number"
                    min={3}
                    max={25}
                    step={1}
                    disabled={!potEditarConfig}
                    value={harness.router_timeout_s}
                    onChange={(e) =>
                      actualitzarHarnessCamp({
                        router_timeout_s: Math.max(3, Math.min(25, Number(e.target.value) || 8)),
                      })
                    }
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs font-mono outline-none focus:border-primary disabled:opacity-70"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Pressupost màxim (s)
                  </label>
                  <input
                    type="number"
                    min={8}
                    max={90}
                    step={1}
                    disabled={!potEditarConfig}
                    value={harness.timeout_budget_s}
                    onChange={(e) =>
                      actualitzarHarnessCamp({
                        timeout_budget_s: Math.max(8, Math.min(90, Number(e.target.value) || 24)),
                      })
                    }
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs font-mono outline-none focus:border-primary disabled:opacity-70"
                  />
                </div>
              </div>

              <div className="space-y-3 pt-2 border-t border-outline-variant/30">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-bold text-on-surface-variant">
                    Models carregats a LM Studio local
                  </span>
                  <button
                    type="button"
                    disabled={refrescantModels}
                    onClick={refrescarModelsLMStudio}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-outline-variant/70 bg-surface-container-low text-[11px] font-semibold text-on-surface hover:border-primary cursor-pointer disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`w-3 h-3 text-primary ${refrescantModels ? "animate-spin" : ""}`}
                    />
                    <span>{refrescantModels ? "Consultant..." : "Actualitzar models"}</span>
                  </button>
                </div>

                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Model LLM de Xat i Enrutament
                  </label>
                  <input
                    type="text"
                    disabled={!potEditarConfig}
                    value={harness.llm_chat_model}
                    onChange={(e) =>
                      actualitzarHarnessCamp({ llm_chat_model: e.target.value })
                    }
                    placeholder="Ex: qwen3-4b (buit detecta automàticament)"
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs font-mono outline-none focus:border-primary disabled:opacity-70"
                  />
                  {modelsXat.length > 0 && potEditarConfig && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {modelsXat.map((m) => {
                        const isSelected = harness.llm_chat_model === m;
                        const isRec = iaStatus?.model_xat_recomanat === m;
                        return (
                          <button
                            key={m}
                            type="button"
                            onClick={() => actualitzarHarnessCamp({ llm_chat_model: m })}
                            className={`px-2 py-1 rounded-lg text-[11px] font-mono border transition-colors cursor-pointer ${
                              isSelected
                                ? "bg-primary text-on-primary border-primary"
                                : "bg-surface-container-low text-on-surface-variant border-outline-variant/60 hover:border-primary"
                            }`}
                          >
                            {m}
                            {isRec ? " · Recomanat" : ""}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="space-y-1.5">
                  <label className="block text-xs font-bold text-on-surface">
                    Model LLM de Visió / OCR
                  </label>
                  <input
                    type="text"
                    disabled={!potEditarConfig}
                    value={harness.llm_vision_model}
                    onChange={(e) =>
                      actualitzarHarnessCamp({ llm_vision_model: e.target.value })
                    }
                    placeholder="Ex: qwen2.5-vl-7b-instruct"
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface px-3 py-2 text-xs font-mono outline-none focus:border-primary disabled:opacity-70"
                  />
                  {modelsVisio.length > 0 && potEditarConfig && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {modelsVisio.map((m) => {
                        const isSelected = harness.llm_vision_model === m;
                        const isRec = iaStatus?.model_visio_recomanat === m;
                        return (
                          <button
                            key={m}
                            type="button"
                            onClick={() => actualitzarHarnessCamp({ llm_vision_model: m })}
                            className={`px-2 py-1 rounded-lg text-[11px] font-mono border transition-colors cursor-pointer ${
                              isSelected
                                ? "bg-primary text-on-primary border-primary"
                                : "bg-surface-container-low text-on-surface-variant border-outline-variant/60 hover:border-primary"
                            }`}
                          >
                            {m}
                            {isRec ? " · Recomanat" : ""}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>

              <div className="space-y-1.5 pt-2 border-t border-outline-variant/30">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-bold text-on-surface">
                    Cos Markdown de Copilot.md *
                  </label>
                  <span className="text-[11px] font-mono text-on-surface-variant">
                    {harness.body.length} caràcters
                  </span>
                </div>
                <textarea
                  rows={12}
                  required
                  disabled={!potEditarConfig}
                  value={harness.body}
                  onChange={(e) => actualitzarHarnessCamp({ body: e.target.value })}
                  placeholder="# Copilot de l'Empresa&#10;Ets el Copilot sobirà de l'empresa..."
                  className="w-full rounded-xl border border-outline-variant bg-surface-container-low text-on-surface p-3 text-xs font-mono leading-relaxed outline-none focus:border-primary disabled:opacity-70"
                />
              </div>

              {potEditarConfig && (
                <div className="pt-1 flex flex-wrap items-center gap-2.5">
                  <button
                    type="submit"
                    disabled={desantConfig}
                    className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-primary text-on-primary text-xs font-bold hover:opacity-90 disabled:opacity-50 cursor-pointer"
                  >
                    <Save className="w-3.5 h-3.5" />
                    <span>
                      {desantConfig
                        ? "Desant..."
                        : harnessDirty
                          ? "Desar canvis a Copilot.md"
                          : "Desar Copilot.md"}
                    </span>
                  </button>
                  {harnessDirty && (
                    <span className="text-[11px] font-semibold text-primary">
                      Canvis pendents de desar
                    </span>
                  )}
                  {copilotConfigurat && (
                    <button
                      type="button"
                      onClick={() => setPestanya("XAT")}
                      className="px-3.5 py-2.5 rounded-xl border border-outline-variant/60 text-xs font-bold text-on-surface hover:border-primary cursor-pointer"
                    >
                      Anar al Xat
                    </button>
                  )}
                </div>
              )}
            </form>

            {/* COLUMNA DRETA: MULTICÀRREGA DE SKILLS DES DE FITXERS .MD / CARPETA */}
            <div className="lg:col-span-7 bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-6 shadow-sm space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-on-surface flex items-center gap-2">
                    <BookOpen className="w-4 h-4 text-primary" />
                    Skills Declaratives des de fitxers .md ({skills.length})
                  </h2>
                  <p className="text-xs text-on-surface-variant mt-1">
                    Puja múltiples arxius <span className="font-mono">.md</span> o una carpeta sencera (skills, exemples i{" "}
                    <span className="font-mono">Copilot.md</span>). Validació YAML estricta al servidor, zero codi executable al disc client.
                  </p>
                </div>
                {potEditarConfig && (
                  <button
                    type="button"
                    onClick={inicialitzarSkillsBase}
                    disabled={inicialitzantSkills}
                    className="px-3 py-2 rounded-xl border border-outline-variant/70 bg-surface-container-low text-on-surface text-xs font-semibold hover:border-primary inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                  >
                    <Sparkles className="w-3.5 h-3.5 text-primary" />
                    <span>{inicialitzantSkills ? "Inicialitzant..." : "Inicialitzar Skills base"}</span>
                  </button>
                )}
              </div>

              {/* ZONA DE MULTICÀRREGA .MD / CARPETA (DRAG & DROP + SELECTORS MÚLTIPLES) */}
              {potEditarConfig && (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragActiu(true);
                  }}
                  onDragLeave={() => setDragActiu(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragActiu(false);
                    pujarFitxersMarkdown(e.dataTransfer.files);
                  }}
                  className={`rounded-2xl border-2 border-dashed p-5 transition-colors space-y-3 ${
                    dragActiu
                      ? "border-primary bg-primary/10"
                      : "border-outline-variant/70 bg-surface-container-low/60"
                  }`}
                >
                  <input
                    ref={filesInputRef}
                    type="file"
                    multiple
                    accept=".md"
                    className="hidden"
                    onChange={(e) => pujarFitxersMarkdown(e.target.files)}
                  />
                  <input
                    ref={folderInputRef}
                    type="file"
                    multiple
                    {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
                    className="hidden"
                    onChange={(e) => pujarFitxersMarkdown(e.target.files)}
                  />

                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                    <div className="space-y-1">
                      <div className="text-xs font-bold text-on-surface flex items-center gap-2">
                        <FolderUp className="w-4 h-4 text-primary shrink-0" />
                        <span>
                          {pujantSkills
                            ? "Validant i transferint fitxers .md pel túnel WSS..."
                            : "Arrossega fitxers .md aquí o selecciona una carpeta completa"}
                        </span>
                      </div>
                      <p className="text-[11px] text-on-surface-variant">
                        Admet multicàrrega simultània (fins a 40 fitxers .md): skills (<span className="font-mono">SKILL.md</span> o{" "}
                        <span className="font-mono">REF-S*.md</span>), exemples (<span className="font-mono">exemples/*.md</span> o{" "}
                        <span className="font-mono">REF-E*.md</span>) i <span className="font-mono">Copilot.md</span>. Si una skill ja existeix, s&apos;actualitza atòmicament.
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <button
                        type="button"
                        disabled={pujantSkills}
                        onClick={() => filesInputRef.current?.click()}
                        className="px-3.5 py-2 rounded-xl bg-primary text-on-primary text-xs font-bold hover:opacity-90 inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      >
                        <Upload className="w-3.5 h-3.5" />
                        <span>Seleccionar fitxers .md</span>
                      </button>
                      <button
                        type="button"
                        disabled={pujantSkills}
                        onClick={() => folderInputRef.current?.click()}
                        className="px-3.5 py-2 rounded-xl border border-outline-variant bg-surface-container-lowest text-on-surface text-xs font-bold hover:border-primary inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      >
                        <FolderUp className="w-3.5 h-3.5 text-primary" />
                        <span>Pujar carpeta</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {feedbackSkill && (
                <div
                  className={`p-3 rounded-xl border text-xs font-medium flex items-center gap-2 ${
                    feedbackSkill.type === "ok"
                      ? "bg-primary/10 border-primary/30 text-on-surface"
                      : "bg-error/10 border-error/30 text-error"
                  }`}
                >
                  {feedbackSkill.type === "ok" ? (
                    <CheckCircle2 className="w-4 h-4 text-primary shrink-0" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 shrink-0" />
                  )}
                  <span>{feedbackSkill.text}</span>
                </div>
              )}

              {/* INFORME DETALLAT DE LA DARRERA MULTICÀRREGA */}
              {uploadReport && (
                <div className="rounded-xl border border-outline-variant/60 bg-surface-container-low/70 p-3.5 space-y-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-on-surface">Resultat de la darrera càrrega</span>
                    <button
                      type="button"
                      onClick={() => setUploadReport(null)}
                      className="text-on-surface-variant hover:text-on-surface cursor-pointer"
                      aria-label="Tancar resum"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  {uploadReport.uploaded_harness && (
                    <div className="text-[11px] text-on-surface">
                      <span className="font-semibold text-primary">Copilot.md:</span> actualitzat des de{" "}
                      <span className="font-mono">{uploadReport.harness_filename}</span>
                    </div>
                  )}
                  {uploadReport.uploaded_skills.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-[11px] font-semibold text-primary">
                        Skills instal·lades/actualitzades ({uploadReport.uploaded_skills.length}):
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {uploadReport.uploaded_skills.map((sid) => (
                          <span
                            key={sid}
                            className="px-2 py-0.5 rounded-md bg-primary/10 text-primary font-mono text-[10px]"
                          >
                            {sid}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {uploadReport.uploaded_assets.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-[11px] font-semibold text-secondary">
                        Exemples/plantilles vinculats ({uploadReport.uploaded_assets.length}):
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {uploadReport.uploaded_assets.map((ap) => (
                          <span
                            key={ap}
                            className="px-2 py-0.5 rounded-md bg-secondary/10 text-secondary font-mono text-[10px]"
                          >
                            {ap}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {uploadReport.skipped.length > 0 && (
                    <div className="text-[11px] text-on-surface-variant">
                      <span className="font-semibold">Omesos ({uploadReport.skipped.length}):</span>{" "}
                      {uploadReport.skipped.map((s) => s.filename).join(", ")}
                    </div>
                  )}
                  {uploadReport.errors.length > 0 && (
                    <div className="space-y-1 pt-1 border-t border-outline-variant/40">
                      <div className="text-[11px] font-semibold text-error">
                        Fitxers amb error ({uploadReport.errors.length}):
                      </div>
                      <ul className="space-y-0.5 text-[11px] text-error">
                        {uploadReport.errors.map((er, idx) => (
                          <li key={`${er.filename}-${idx}`}>
                            <span className="font-mono font-semibold">{er.filename}</span>: {er.error}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {/* ESBORRANY HITL DE SKILL_CREATOR (DES DEL XAT) */}
              {proposedSkillDraft && potEditarConfig && (
                <div className="rounded-2xl border border-primary/40 bg-primary/5 p-4 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-xs font-bold text-on-surface">
                        Esborrany HITL proposat: <span className="font-mono">{proposedSkillDraft.id}</span>
                      </div>
                      <p className="text-[11px] text-on-surface-variant mt-0.5">
                        {proposedSkillDraft.trigger}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setProposedSkillDraft(null)}
                      className="text-on-surface-variant hover:text-on-surface cursor-pointer"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </div>
                  <pre className="max-h-40 overflow-auto rounded-xl bg-surface-container-lowest border border-outline-variant/50 p-3 text-[11px] font-mono text-on-surface whitespace-pre-wrap">
                    {proposedSkillDraft.body}
                  </pre>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={desantSkill}
                      onClick={publicarEsborranyProposat}
                      className="px-3.5 py-2 rounded-xl bg-primary text-on-primary text-xs font-bold hover:opacity-90 inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <Save className="w-3.5 h-3.5" />
                      <span>{desantSkill ? "Publicant..." : "Publicar esborrany al disc"}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => descarregarEsborranyMd(proposedSkillDraft)}
                      className="px-3.5 py-2 rounded-xl border border-outline-variant bg-surface-container-lowest text-on-surface text-xs font-semibold hover:border-primary inline-flex items-center gap-1.5 cursor-pointer"
                    >
                      <Download className="w-3.5 h-3.5 text-primary" />
                      <span>Descarregar .md</span>
                    </button>
                  </div>
                </div>
              )}

              {/* ESTAT BUIT REAL (ZERO MOCK DATA) */}
              {skills.length === 0 ? (
                <div className="rounded-2xl border border-outline-variant/50 bg-surface-container-low/40 p-7 text-center space-y-2">
                  <BookOpen className="w-7 h-7 text-on-surface-variant/60 mx-auto" />
                  <h3 className="text-sm font-bold text-on-surface">
                    Encara no hi ha cap Skill instal·lada al disc sobirà
                  </h3>
                  <p className="text-xs text-on-surface-variant max-w-md mx-auto">
                    {skillsSource === "legacy_json_fallback"
                      ? "S'ha detectat un perfil JSON antic. Puja la carpeta de fitxers .md de l'empresa o inicialitza les skills base per migrar a Markdown modular."
                      : "Selecciona els fitxers .md o la carpeta completa de skills de l'empresa a la zona de càrrega superior."}
                  </p>
                </div>
              ) : (
                <div className="space-y-4">
                  {/* GRAELLA DE SKILLS INSTAL·LADES */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 max-h-60 overflow-y-auto pr-1">
                    {skills.map((sk) => {
                      const active = selectedSkillId === sk.id;
                      return (
                        <button
                          key={sk.id}
                          type="button"
                          onClick={() => {
                            setSelectedSkillId(sk.id);
                            setConfirmDeleteSkillId(null);
                          }}
                          className={`p-3 rounded-xl border text-left transition-all cursor-pointer ${
                            active
                              ? "bg-primary/10 border-primary shadow-xs"
                              : "bg-surface-container-low border-outline-variant/40 hover:border-primary/50"
                          } ${sk.enabled ? "" : "opacity-60"}`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-mono font-bold text-on-surface truncate">
                              {sk.id}
                            </span>
                            <div className="flex items-center gap-1 shrink-0">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                                  sk.tipus === "context"
                                    ? "bg-secondary/15 text-secondary"
                                    : "bg-primary/15 text-primary"
                                }`}
                              >
                                {sk.tipus}
                              </span>
                              {!sk.enabled && (
                                <span className="px-1.5 py-0.5 rounded bg-surface-container-high text-on-surface-variant text-[10px] font-semibold">
                                  OFF
                                </span>
                              )}
                            </div>
                          </div>
                          <p className="text-[11px] text-on-surface-variant line-clamp-2 mt-1">
                            {sk.trigger}
                          </p>
                          <div className="text-[10px] font-mono text-on-surface-variant/80 mt-1.5">
                            {sk.tipus === "context"
                              ? "Context pur (0 eines)"
                              : `${sk.tools.length} eines`}{" "}
                            · {sk.allowed_roles.length} rols
                            {sk.assets.length > 0 ? ` · ${sk.assets.length} exemple(s)` : ""}
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  {/* INSPECTOR DE LECTURA DE LA SKILL SELECCIONADA */}
                  {selectedSkill && (
                    <div className="rounded-2xl border border-outline-variant/50 bg-surface-container-low/50 p-4 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="text-xs font-bold text-on-surface flex items-center gap-2">
                            <FileText className="w-3.5 h-3.5 text-primary" />
                            <span className="font-mono">
                              09_copilot_ia/skills/{selectedSkill.id}/SKILL.md
                            </span>
                          </div>
                          <p className="text-[11px] text-on-surface-variant mt-0.5">
                            Per modificar el contingut, edita el fitxer <span className="font-mono">.md</span> i torna&apos;l a pujar a la zona superior.
                          </p>
                        </div>

                        {potEditarConfig && (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={commutantSkillId === selectedSkill.id}
                              onClick={() => commutarEstatSkill(selectedSkill)}
                              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                                selectedSkill.enabled
                                  ? "border-primary/40 bg-primary/10 text-primary"
                                  : "border-outline-variant bg-surface-container-lowest text-on-surface-variant"
                              }`}
                            >
                              <Power className="w-3.5 h-3.5" />
                              <span>
                                {commutantSkillId === selectedSkill.id
                                  ? "Actualitzant..."
                                  : selectedSkill.enabled
                                    ? "Activa"
                                    : "Desactivada"}
                              </span>
                            </button>

                            {confirmDeleteSkillId === selectedSkill.id ? (
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  disabled={eliminantSkill}
                                  onClick={() => eliminarSkill(selectedSkill.id)}
                                  className="px-2.5 py-1.5 rounded-lg bg-error text-on-error text-xs font-bold cursor-pointer disabled:opacity-50"
                                >
                                  {eliminantSkill ? "Eliminant..." : "Confirmar"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmDeleteSkillId(null)}
                                  className="px-2 py-1.5 rounded-lg border border-outline-variant text-xs text-on-surface-variant cursor-pointer"
                                >
                                  No
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteSkillId(selectedSkill.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-outline-variant/70 text-xs font-semibold text-on-surface-variant hover:border-error hover:text-error cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                                <span>Eliminar</span>
                              </button>
                            )}
                          </div>
                        )}
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[11px]">
                        <div className="rounded-xl bg-surface-container-lowest border border-outline-variant/40 p-2.5 space-y-1">
                          <div className="font-bold text-on-surface">Trigger</div>
                          <div className="text-on-surface-variant">{selectedSkill.trigger}</div>
                        </div>
                        <div className="rounded-xl bg-surface-container-lowest border border-outline-variant/40 p-2.5 space-y-1">
                          <div className="font-bold text-on-surface">Anti-trigger</div>
                          <div className="text-on-surface-variant">
                            {selectedSkill.anti_trigger || "Sense exclusió explícita"}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                        {selectedSkill.allowed_roles.map((r) => (
                          <span
                            key={r}
                            className="px-2 py-0.5 rounded-md bg-surface-container-lowest border border-outline-variant/50 text-on-surface"
                          >
                            {r}
                          </span>
                        ))}
                        {selectedSkill.tools.map((t) => (
                          <span
                            key={t}
                            className="px-2 py-0.5 rounded-md bg-primary/10 text-primary"
                          >
                            {t}
                          </span>
                        ))}
                        {selectedSkill.assets.map((a) => (
                          <span
                            key={a}
                            className="px-2 py-0.5 rounded-md bg-secondary/10 text-secondary"
                          >
                            {a}
                          </span>
                        ))}
                      </div>

                      <pre className="max-h-64 overflow-auto rounded-xl border border-outline-variant/50 bg-surface-container-lowest p-3 text-[11px] font-mono leading-relaxed text-on-surface whitespace-pre-wrap">
                        {selectedSkill.body}
                      </pre>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 2. AUDITORIA GARANTIES 365 DIES */}
      {pestanya === "GARANTIES" && (
        <div className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-6 shadow-sm space-y-5">
          <div>
            <h2 className="text-base font-bold text-on-surface flex items-center gap-2">
              <Shield className="w-4 h-4 text-primary" />
              Auditoria de Garanties (Fabricant 2 anys / Mà d&apos;Obra 90 dies)
            </h2>
            <p className="text-xs text-on-surface-variant mt-1">
              Comprova l&apos;historial dels últims 365 dies per client o el número de sèrie d&apos;una eina abans de pressupostar.
            </p>
          </div>
          <form onSubmit={executarAuditoriaGaranties} className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              value={garantiaClientId}
              onChange={(e) => setGarantiaClientId(e.target.value)}
              className="rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 text-xs"
            >
              <option value="">Selecciona Client (opcional)...</option>
              {clients.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.codi ? `${c.codi} · ` : ""}{c.rao_social}
                </option>
              ))}
            </select>
            <input
              type="text"
              value={garantiaNumSerie}
              onChange={(e) => setGarantiaNumSerie(e.target.value)}
              placeholder="Número de sèrie d'equip (opcional)..."
              className="rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 text-xs"
            />
            <button
              type="submit"
              disabled={cercantGaranties || (!garantiaClientId && !garantiaNumSerie.trim())}
              className="rounded-xl bg-primary text-on-primary text-xs font-bold px-4 py-2 hover:opacity-90 disabled:opacity-50 cursor-pointer"
            >
              {cercantGaranties ? "Auditant..." : "Auditar Garanties"}
            </button>
          </form>

          {garantiaResultat && (
            <div className="space-y-4 pt-2">
              {garantiaResultat.missatge && (
                <div className="p-3 rounded-xl bg-surface-container-low border border-outline-variant/40 text-xs text-on-surface">
                  {garantiaResultat.missatge}
                </div>
              )}
              {Array.isArray(garantiaResultat.garanties) && garantiaResultat.garanties.length > 0 && (
                <div className="space-y-2">
                  {garantiaResultat.garanties.map((g: any, i: number) => (
                    <div
                      key={i}
                      className={`p-3 rounded-xl border text-xs ${
                        g.activa
                          ? "bg-amber-50 border-amber-200 text-amber-900"
                          : "bg-surface-container-low border-outline-variant/40 text-on-surface"
                      }`}
                    >
                      <div className="font-bold">{g.tipus}</div>
                      <p className="mt-1">{g.missatge}</p>
                    </div>
                  ))}
                </div>
              )}
              {Array.isArray(garantiaResultat.intervencions_365_dies) && (
                <div>
                  <h4 className="text-xs font-bold uppercase text-on-surface-variant mb-2">
                    Intervencions darrers 365 dies ({garantiaResultat.intervencions_365_dies.length})
                  </h4>
                  {garantiaResultat.intervencions_365_dies.length === 0 ? (
                    <div className="text-xs text-on-surface-variant">Cap intervenció registrada en els darrers 365 dies.</div>
                  ) : (
                    <div className="divide-y divide-outline-variant/30 border border-outline-variant/30 rounded-xl">
                      {garantiaResultat.intervencions_365_dies.map((it: any) => (
                        <div key={it.ordre_id} className="p-3 flex items-center justify-between text-xs">
                          <div>
                            <span className="font-mono font-bold text-primary mr-2">{it.codi}</span>
                            <span className="font-medium text-on-surface">{it.titol}</span>
                          </div>
                          <span className="font-mono text-on-surface-variant">
                            {it.data} · {it.estat}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 3. PERITATGE D'INCIDÈNCIES & MEMORÀNDUMS HITL */}
      {pestanya === "INCIDENCIES" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <form
            onSubmit={generarPeritatgeIncidencia}
            className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-5 shadow-sm space-y-4 h-fit"
          >
            <h2 className="text-base font-bold text-on-surface flex items-center gap-2">
              <Wrench className="w-4 h-4 text-primary" />
              Nou Peritatge d&apos;Incidència (Memoràndum HITL)
            </h2>
            {peritFeedback && (
              <div className="p-3 rounded-xl bg-primary/10 border border-primary/30 text-xs text-primary font-medium">
                {peritFeedback}
              </div>
            )}
            <div>
              <label className="block text-[11px] font-bold uppercase text-on-surface-variant mb-1">
                Ordre de Treball (opcional)
              </label>
              <select
                value={peritOtId}
                onChange={(e) => setPeritOtId(e.target.value)}
                className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 text-xs"
              >
                <option value="">Sense vincular a OT...</option>
                {feines.map((ot) => (
                  <option key={ot.id} value={ot.id}>
                    {ot.codi} · {ot.titol}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-bold uppercase text-on-surface-variant mb-1">
                Dictat / Observació tècnica de camp *
              </label>
              <textarea
                rows={4}
                required
                value={peritText}
                onChange={(e) => setPeritText(e.target.value)}
                placeholder="Ex: En picar paret antiga apareixen canonades corroïdes no visibles a visita prèvia..."
                className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold uppercase text-on-surface-variant mb-1">
                Confiança acústica (0.0 – 1.0)
              </label>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={peritConfianca}
                onChange={(e) => setPeritConfianca(e.target.value)}
                className="w-32 rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 text-xs font-mono"
              />
            </div>
            <button
              type="submit"
              disabled={generantPerit}
              className="px-4 py-2 rounded-xl bg-primary text-on-primary text-xs font-bold hover:opacity-90 disabled:opacity-50 cursor-pointer"
            >
              {generantPerit ? "Generant..." : "Generar Proposta de Memoràndum"}
            </button>
          </form>

          <div className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-5 shadow-sm space-y-3">
            <h3 className="text-sm font-bold text-on-surface">Memoràndums Tècnics ({memos.length})</h3>
            {memos.length === 0 ? (
              <div className="p-8 text-center text-xs text-on-surface-variant border border-dashed border-outline-variant/40 rounded-xl">
                Cap memoràndum tècnic registrat.
              </div>
            ) : (
              <div className="space-y-3 max-h-[480px] overflow-y-auto">
                {memos.map((m) => (
                  <div key={m.id} className="p-3.5 rounded-xl border border-outline-variant/40 bg-surface-container-low space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-primary">{m.dictamen_pericial}</span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-bold bg-surface-container text-on-surface">
                        {m.estat}
                      </span>
                    </div>
                    {m.motiu_dictamen && <p className="text-on-surface-variant">{m.motiu_dictamen}</p>}
                    {!esEnginyer && m.cost_estimat_total != null && (
                      <div className="font-mono text-[11px] font-bold">
                        Cost estimat: {Number(m.cost_estimat_total).toFixed(2)} €
                      </div>
                    )}
                    {!m.validat_per_enginyer && (
                      <div className="flex gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() => validarMemorandum(m.id, "APROVAR")}
                          className="px-3 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-bold hover:bg-emerald-700"
                        >
                          Aprovar HITL
                        </button>
                        <button
                          type="button"
                          onClick={() => validarMemorandum(m.id, "REBUTJAR")}
                          className="px-3 py-1 rounded-lg border border-outline-variant text-on-surface text-[11px] font-bold hover:bg-surface-container"
                        >
                          Rebutjar
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 4. RECONCILIACIÓ POST-OBRA & ALERTES COPILOT */}
      {pestanya === "RECONCILIACIO" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-5 shadow-sm space-y-4">
            <h2 className="text-base font-bold text-on-surface flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-primary" />
              Reconciliació Post-Obra (4 Pilars)
            </h2>
            <form onSubmit={executarReconciliacio} className="space-y-3 text-xs">
              <div>
                <label className="block text-[11px] font-bold uppercase text-on-surface-variant mb-1">
                  Ordre de Treball *
                </label>
                <select
                  required
                  value={reconcOtId}
                  onChange={(e) => setReconcOtId(e.target.value)}
                  className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2"
                >
                  <option value="">Selecciona OT...</option>
                  {feines.map((ot) => (
                    <option key={ot.id} value={ot.id}>
                      {ot.codi} · {ot.titol}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-bold text-on-surface-variant mb-1">Hores previstes</label>
                  <input
                    type="number"
                    step="0.5"
                    value={reconcHoresPrevistes}
                    onChange={(e) => setReconcHoresPrevistes(e.target.value)}
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-bold text-on-surface-variant mb-1">Hores reals</label>
                  <input
                    type="number"
                    step="0.5"
                    value={reconcHoresReals}
                    onChange={(e) => setReconcHoresReals(e.target.value)}
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-bold text-on-surface-variant mb-1">Km reals</label>
                  <input
                    type="number"
                    step="1"
                    value={reconcKmReals}
                    onChange={(e) => setReconcKmReals(e.target.value)}
                    className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 font-mono"
                  />
                </div>
                {!esEnginyer && (
                  <div>
                    <label className="block text-[11px] font-bold text-on-surface-variant mb-1">Despeses camp (€)</label>
                    <input
                      type="number"
                      step="0.01"
                      value={reconcDespeses}
                      onChange={(e) => setReconcDespeses(e.target.value)}
                      className="w-full rounded-xl border border-outline-variant bg-surface-container-low px-3 py-2 font-mono"
                    />
                  </div>
                )}
              </div>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={reconcSyncPendent}
                  onChange={(e) => setReconcSyncPendent(e.target.checked)}
                />
                <span>Marcar sincronització offline pendent de camp</span>
              </label>
              <button
                type="submit"
                disabled={executantReconc || !reconcOtId}
                className="px-4 py-2 rounded-xl bg-primary text-on-primary font-bold hover:opacity-90 disabled:opacity-50 cursor-pointer"
              >
                {executantReconc ? "Calculant..." : "Executar Reconciliació Post-Obra"}
              </button>
            </form>

            {reconcResultat && (
              <div className="p-4 rounded-xl border border-outline-variant/50 bg-surface-container-low space-y-2 text-xs">
                <div className="font-bold text-primary">
                  Estat: {reconcResultat.estat || reconcResultat.estat_conciliacio}
                </div>
                {reconcResultat.missatge && <p>{reconcResultat.missatge}</p>}
                {reconcResultat.detall_merma && <p className="text-amber-700">{reconcResultat.detall_merma}</p>}
                {!esEnginyer && reconcResultat.marge_real_liquidat_percentatge != null && (
                  <p className="font-mono">
                    Marge previst {reconcResultat.marge_previst_percentatge}% → Marge real{" "}
                    <strong>{reconcResultat.marge_real_liquidat_percentatge}%</strong>
                  </p>
                )}
                {reconcResultat.auditoria_id && reconcResultat.estat === "PENDENT_CONFIRMACIO" && (
                  <div className="flex gap-2 pt-1">
                    <button
                      type="button"
                      onClick={() => aprovarPressupostReconciliacio(reconcResultat.auditoria_id, true)}
                      className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-bold"
                    >
                      Aprovar i Trametre a Facturació
                    </button>
                    <button
                      type="button"
                      onClick={() => aprovarPressupostReconciliacio(reconcResultat.auditoria_id, false)}
                      className="px-3 py-1.5 rounded-lg border border-outline-variant font-bold"
                    >
                      Rebutjar
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-5 shadow-sm space-y-3">
            <h3 className="text-sm font-bold text-on-surface">
              Alertes Actives de Garantia i Recompra ({alertesCopilot.length})
            </h3>
            {alertesCopilot.length === 0 ? (
              <div className="p-8 text-center text-xs text-on-surface-variant border border-dashed border-outline-variant/40 rounded-xl">
                Cap alerta activa al Copilot.
              </div>
            ) : (
              <div className="space-y-2.5 max-h-[460px] overflow-y-auto">
                {alertesCopilot.map((al) => (
                  <div key={al.id} className="p-3 rounded-xl border border-outline-variant/40 bg-surface-container-low text-xs space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-bold text-primary">{al.tipus_alerta}</span>
                      <span className="text-[10px] font-mono text-on-surface-variant">{al.estat}</span>
                    </div>
                    <p className="text-on-surface">{al.missatge}</p>
                    {al.tipus_alerta === "RECOMPRA_STOCK" && (
                      <Link
                        href="/gestio/magatzem?tab=RECOMPRA_STOCK"
                        className="inline-flex items-center gap-1 text-[11px] font-bold text-primary hover:underline pt-1"
                      >
                        Obrir safata d&apos;emails de recompra →
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 5. BASE DE CONEIXEMENT RAG (CREAR, EDITAR I ELIMINAR PROTOCOLS) */}
      {pestanya === "RAG" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-surface-container-lowest rounded-2xl shadow-sm border border-outline-variant/40 p-6 border-l-4 border-l-primary space-y-4 h-fit">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="bg-primary/10 p-2 rounded-full">
                  <Layers className="h-5 w-5 text-primary" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-on-surface">
                    {ragEditId ? "Editar Protocol al Disc Sobirà" : "Nou Protocol al Disc Sobirà"}
                  </h2>
                  <p className="text-xs text-on-surface-variant">
                    Directori <span className="font-mono">10_protocols_i_manuals/procediments_interns</span>
                  </p>
                </div>
              </div>
              {ragEditId && (
                <button
                  type="button"
                  onClick={cancelarEdicioRag}
                  className="px-2.5 py-1 rounded-lg border border-outline-variant text-xs font-semibold text-on-surface-variant hover:text-on-surface inline-flex items-center gap-1 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                  <span>Cancel·lar</span>
                </button>
              )}
            </div>

            {feedbackRag && (
              <div
                className={`p-3 rounded-xl border text-xs font-body-strong flex items-center gap-2 ${
                  feedbackRag.type === "ok"
                    ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                    : "bg-rose-50 border-rose-200 text-rose-800"
                }`}
              >
                {feedbackRag.type === "ok" ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                ) : (
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                )}
                <span>{feedbackRag.text}</span>
              </div>
            )}

            <form onSubmit={desarDocumentRag} className="space-y-4">
              <div>
                <label className="block text-xs font-bold text-on-surface-variant mb-1">
                  Títol del Protocol / Document *
                </label>
                <input
                  type="text"
                  name="titol"
                  required
                  value={ragTitol}
                  onChange={(e) => setRagTitol(e.target.value)}
                  className="block w-full rounded-xl border-outline-variant bg-surface-container-low text-on-surface p-2.5 border text-xs outline-none focus:border-primary"
                  placeholder="Ex: Protocol d'Actuació Manteniment Bomba..."
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-on-surface-variant mb-1">
                  Informació, Normativa o Procediment *
                </label>
                <textarea
                  name="contingut"
                  required
                  rows={7}
                  value={ragContingut}
                  onChange={(e) => setRagContingut(e.target.value)}
                  className="block w-full rounded-xl border-outline-variant bg-surface-container-low text-on-surface p-2.5 border text-xs leading-relaxed outline-none focus:border-primary"
                  placeholder="Descriu pas a pas el protocol o detalls tècnics..."
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-on-surface-variant mb-1">
                  Paraules Clau (Tags, separades per coma)
                </label>
                <input
                  type="text"
                  name="tags"
                  value={ragTags}
                  onChange={(e) => setRagTags(e.target.value)}
                  className="block w-full rounded-xl border-outline-variant bg-surface-container-low text-on-surface p-2.5 border text-xs outline-none focus:border-primary"
                  placeholder="ex: manteniment, bomba, hidràulic"
                />
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="submit"
                  disabled={submittingRag}
                  className="inline-flex items-center px-5 py-2.5 rounded-xl text-xs font-bold text-on-primary bg-primary hover:opacity-90 disabled:opacity-60 cursor-pointer"
                >
                  {ragEditId ? (
                    <Save className="mr-2 h-3.5 w-3.5" />
                  ) : (
                    <Send className="mr-2 h-3.5 w-3.5" />
                  )}
                  {submittingRag
                    ? "Desant al disc..."
                    : ragEditId
                    ? "Desar Canvis del Protocol"
                    : "Afegir Protocol al Disc"}
                </button>
                {ragEditId && (
                  <button
                    type="button"
                    onClick={cancelarEdicioRag}
                    className="px-4 py-2.5 rounded-xl border border-outline-variant/60 text-xs font-bold text-on-surface hover:border-primary cursor-pointer"
                  >
                    Descartar
                  </button>
                )}
              </div>
            </form>
          </div>

          <div className="bg-surface-container-lowest rounded-2xl border border-outline-variant/40 p-5 shadow-sm space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-on-surface flex items-center gap-2">
                <FileText className="w-4 h-4 text-primary" />
                Protocols i Manuals al Disc ({ragDocs.length})
              </h3>
              {ragDocs.length > 0 && (
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-on-surface-variant absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={ragCerca}
                    onChange={(e) => setRagCerca(e.target.value)}
                    placeholder="Filtrar protocols o tags..."
                    className="pl-8 pr-3 py-1.5 rounded-xl border border-outline-variant/60 bg-surface-container-low text-xs text-on-surface outline-none focus:border-primary w-full sm:w-56"
                  />
                </div>
              )}
            </div>

            {ragDocs.length === 0 ? (
              <div className="p-8 text-center text-xs text-on-surface-variant border border-dashed border-outline-variant/40 rounded-xl">
                Encara no hi ha protocols indexats al disc local de l&apos;empresa.
              </div>
            ) : ragDocsFiltrats.length === 0 ? (
              <div className="p-6 text-center text-xs text-on-surface-variant border border-dashed border-outline-variant/40 rounded-xl">
                Cap protocol coincideix amb &ldquo;{ragCerca}&rdquo;.
              </div>
            ) : (
              <div className="space-y-3 max-h-[540px] overflow-y-auto pr-1">
                {ragDocsFiltrats.map((doc) => {
                  const enEdicio = ragEditId === doc.id;
                  const confirmantEliminacio = ragConfirmDeleteId === doc.id;
                  return (
                    <div
                      key={doc.id}
                      className={`p-3.5 rounded-xl border space-y-2 transition-colors ${
                        enEdicio
                          ? "border-primary bg-primary/5"
                          : "border-outline-variant/40 bg-surface-container-low"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="text-xs font-bold text-on-surface">{doc.titol}</div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            onClick={() => iniciarEdicioRag(doc)}
                            className="px-2.5 py-1 rounded-lg border border-outline-variant/60 bg-surface-container-lowest text-[11px] font-semibold text-on-surface hover:border-primary hover:text-primary inline-flex items-center gap-1 cursor-pointer"
                          >
                            <Pencil className="w-3 h-3" />
                            <span>Editar</span>
                          </button>
                          {confirmantEliminacio ? (
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                disabled={eliminantRagId === doc.id}
                                onClick={() => eliminarDocumentRag(doc.id)}
                                className="px-2 py-1 rounded-lg bg-rose-600 text-white text-[11px] font-bold hover:bg-rose-700 disabled:opacity-50 cursor-pointer"
                              >
                                {eliminantRagId === doc.id ? "..." : "Confirmar"}
                              </button>
                              <button
                                type="button"
                                onClick={() => setRagConfirmDeleteId(null)}
                                className="px-2 py-1 rounded-lg border border-outline-variant text-[11px] text-on-surface-variant hover:text-on-surface cursor-pointer"
                              >
                                No
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setRagConfirmDeleteId(doc.id)}
                              className="p-1.5 rounded-lg border border-outline-variant/60 bg-surface-container-lowest text-on-surface-variant hover:border-rose-300 hover:text-rose-700 cursor-pointer"
                              title="Eliminar protocol"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                      <p className="text-xs text-on-surface-variant whitespace-pre-wrap line-clamp-4">
                        {doc.contingut}
                      </p>
                      {doc.tags && (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {doc.tags
                            .split(",")
                            .map((t) => t.trim())
                            .filter(Boolean)
                            .map((tag, i) => (
                              <span
                                key={`${doc.id}-tag-${i}`}
                                className="px-2 py-0.5 rounded-md bg-primary/10 text-primary text-[10px] font-mono"
                              >
                                {tag}
                              </span>
                            ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      <CopilotErrorModal
        error={popupError}
        onClose={() => setPopupError(null)}
        onOpenConfig={potEditarConfig ? () => setPestanya("CONFIG") : undefined}
        onRetry={
          ultimaPreguntaFallida
            ? () => {
                const retryPrompt = ultimaPreguntaFallida;
                setUltimaPreguntaFallida(null);
                enviarMissatgeXat(retryPrompt);
              }
            : undefined
        }
        canCheckStatus={true}
      />
    </div>
  );
}
