"use client";

import React, { useState } from "react";
import { Receipt } from "lucide-react";
import { localDB } from "@/lib/db";
import { apiFetch } from "@/lib/api";
import CameraInput from "@/components/CameraInput";

type CategoriaTiquet = "CARBURANT" | "FERRETERIA" | "PEATGES" | "DIETES" | "ALTRES";

const CATEGORIES: { id: CategoriaTiquet; label: string }[] = [
  { id: "CARBURANT", label: "Carburant" },
  { id: "FERRETERIA", label: "Ferreteria" },
  { id: "PEATGES", label: "Peatges" },
  { id: "DIETES", label: "Dietes" },
  { id: "ALTRES", label: "Altres" },
];

export default function TiquetScanner({
  onSaved,
  ordreTreballId,
}: {
  onSaved?: () => void;
  ordreTreballId?: string;
}) {
  const [categoria, setCategoria] = useState<CategoriaTiquet>("FERRETERIA");
  const [fotoTiquet, setFotoTiquet] = useState<Blob | null>(null);
  const [fotoOdometre, setFotoOdometre] = useState<Blob | null>(null);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const handleSave = async () => {
    if (!fotoTiquet) {
      setStatusMsg("Cal capturar la foto del tiquet primer.");
      return;
    }
    if (categoria === "CARBURANT" && !fotoOdometre) {
      setStatusMsg("Per a Carburant cal la segona foto de l'odòmetre.");
      return;
    }

    setSaving(true);
    setStatusMsg(null);
    const nomFitxer = `tiquet_tmp_${Math.floor(Date.now() / 1000)}.webp`;

    try {
      if (navigator.onLine) {
        const formData = new FormData();
        formData.append("categoria", categoria);
        formData.append("foto_tiquet", fotoTiquet, nomFitxer);
        if (fotoOdometre) {
          formData.append("foto_odometre", fotoOdometre, `odo_${nomFitxer}`);
        }
        if (ordreTreballId) {
          formData.append("ordre_treball_id", ordreTreballId);
        }

        await apiFetch("/operari/tiquets/captura-rapida", {
          method: "POST",
          body: formData,
        });
        setStatusMsg(
          ordreTreballId
            ? `Enviat (${nomFitxer}) i vinculat a aquesta ordre de treball.`
            : `Enviat (${nomFitxer}) a Gestió per processament OCR.`
        );
      } else {
        let empresaId = "default";
        try {
          const u = JSON.parse(localStorage.getItem("sevalor_user") || "{}");
          if (u?.empresa_id) empresaId = u.empresa_id;
        } catch {
          /* localStorage parse fallback */
        }
        const id = crypto.randomUUID();
        await localDB.tiquets.add({
          id,
          empresa_id: empresaId,
          categoria,
          import_total: null,
          nom_fitxer: nomFitxer,
          tiquet_foto_blob: fotoTiquet,
          odometre_foto_blob: fotoOdometre || undefined,
          data_despesa: new Date().toISOString(),
          custodia_confirmada: false,
          estat_sync: "PENDENT",
        });
        await localDB.sync_queue.add({
          id: crypto.randomUUID(),
          bloc_uuid: crypto.randomUUID(),
          acció: "CREAR_TIQUET",
          payload: {
            id,
            categoria,
            nom_fitxer: nomFitxer,
            ordre_treball_id: ordreTreballId || undefined,
            data_captura: new Date().toISOString(),
          },
          timestamp: Date.now(),
          intents: 0,
        });
        setStatusMsg(`Desat offline (${nomFitxer}). Pendent de sincronització.`);
      }

      setFotoTiquet(null);
      setFotoOdometre(null);
      onSaved?.();
    } catch (err: any) {
      setStatusMsg(err.message || "Error desant el tiquet.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 p-4 rounded-2xl border border-outline-variant/30 bg-surface-container-lowest dark:bg-slate-900 shadow-sm">
      <div className="flex items-center justify-between gap-2 text-primary dark:text-slate-100">
        <div className="flex items-center gap-2">
          <Receipt className="w-5 h-5 text-secondary-container" />
          <h2 className="text-sm font-extrabold uppercase tracking-wider">Captura Ràpida Zero-Tecleig</h2>
        </div>
        {ordreTreballId && (
          <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-secondary-container/15 text-secondary border border-secondary-container/30">
            Vinculat a l&apos;OT
          </span>
        )}
      </div>

      <div className="grid grid-cols-3 gap-1.5">
        {CATEGORIES.map((cat) => (
          <button
            key={cat.id}
            type="button"
            onClick={() => {
              setCategoria(cat.id);
              setStatusMsg(null);
            }}
            className={`py-2 px-2 rounded-xl text-[11px] font-bold border transition-all ${
              categoria === cat.id
                ? "border-secondary-container bg-secondary-container text-white"
                : "border-outline-variant/30 bg-surface-container-low dark:bg-slate-800 text-on-surface dark:text-slate-200"
            }`}
          >
            {cat.label}
          </button>
        ))}
      </div>

      <CameraInput
        testId="tiquet-scanner-camera"
        captured={!!fotoTiquet}
        label="Capturar Foto del Tiquet (Càmera en viu)"
        onCapture={(blob) => {
          setFotoTiquet(blob);
          setStatusMsg(null);
        }}
      />

      {categoria === "CARBURANT" && (
        <CameraInput
          testId="tiquet-scanner-odometre-camera"
          variant="danger"
          captured={!!fotoOdometre}
          label="2a Foto Obligatòria: Odòmetre (Càmera en viu)"
          onCapture={(blob) => {
            setFotoOdometre(blob);
            setStatusMsg(null);
          }}
        />
      )}

      {statusMsg && (
        <p className="text-xs font-semibold text-primary dark:text-slate-200 bg-surface-container-low dark:bg-slate-800 p-2.5 rounded-xl">
          {statusMsg}
        </p>
      )}

      <button
        type="button"
        disabled={saving || !fotoTiquet || (categoria === "CARBURANT" && !fotoOdometre)}
        onClick={handleSave}
        className="w-full py-3 rounded-xl bg-secondary-container text-white text-xs font-bold uppercase tracking-wider disabled:opacity-50"
      >
        {saving ? "Enviant sense OCR local..." : "Desar i Enviar a Gestió"}
      </button>
    </div>
  );
}
