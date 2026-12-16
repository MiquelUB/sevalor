"use client";

import React, { useState, useEffect, useCallback } from "react";
import { apiFetch, extractTenantId, getWsApiBaseUrl } from "@/lib/api";
import GestioMap, {
  Feina,
  Operari,
  formatOrigenGps,
  hasValidGps,
  isGpsLive,
} from "@/components/gestio/Map";
import { QuadrillesTauler } from "@/components/gestio/QuadrillesTauler";
import { CrearOTModal } from "@/components/gestio/CrearOTModal";

function formatHora(tsIso?: string | null): string {
  if (!tsIso) return "";
  try {
    return new Date(tsIso).toLocaleTimeString("ca-ES", {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export default function GestioMapaPage() {
  const [modeVisor, setModeVisor] = useState<"SAT" | "TOPO">("SAT");
  const [feines, setFeines] = useState<Feina[]>([]);
  const [operaris, setOperaris] = useState<Operari[]>([]);
  const [selectedOperariId, setSelectedOperariId] = useState<string | null>(null);
  const [selectedFeinaId, setSelectedFeinaId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [isEmbed, setIsEmbed] = useState(false);
  const [showModalOT, setShowModalOT] = useState(false);
  const [initialOperariId, setInitialOperariId] = useState<string | null>(null);
  const [filtreEstat, setFiltreEstat] = useState<
    "TOTS" | "AMB_GPS" | "EN_CURS" | "EN_RUTA" | "PENDENT"
  >("TOTS");
  const [wsConnected, setWsConnected] = useState(false);
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null);

  const fetchData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [feinesData, operarisData] = await Promise.all([
        apiFetch<any>("/gestio/feines?limit=100").catch(() => []),
        apiFetch<any>("/gestio/operaris").catch(() => []),
      ]);
      const opsList = Array.isArray(operarisData) ? operarisData : operarisData?.operaris || [];
      setFeines(Array.isArray(feinesData) ? feinesData : feinesData?.feines || []);
      setOperaris(opsList.filter((o: any) => o.estat === "ACTIU"));
      setLastSyncAt(new Date().toISOString());
    } catch (e) {
      console.error("Error carregant dades del mapa:", e);
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchData(false);
    if (typeof window !== "undefined") {
      setIsEmbed(window.location.search.includes("embed=true"));
      const params = new URLSearchParams(window.location.search);
      const opId = params.get("operari_id");
      if (opId) {
        setInitialOperariId(opId);
        setSelectedOperariId(opId);
      }
    }

    // Polling silenciós cada 15s mentre la pestanya és visible
    const pollInterval = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void fetchData(true);
      }
    }, 15000);

    // WebSocket en temps real per a coordenades GPS, sortides i arribades de la PWA
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let disposed = false;
    let reconnectAttempts = 0;

    const connectWs = () => {
      if (disposed || typeof window === "undefined") return;
      const tenantId = extractTenantId();
      if (!tenantId) return;
      try {
        const wsOrigin = getWsApiBaseUrl();
        const socket = new WebSocket(`${wsOrigin}/gestio/ws?empresa_id=${encodeURIComponent(tenantId)}`);
        ws = socket;
        socket.onopen = () => {
          if (disposed) {
            try {
              socket.close(1000, "Page unmounted");
            } catch {
              // ignore
            }
            return;
          }
          reconnectAttempts = 0;
          setWsConnected(true);
        };
        socket.onclose = () => {
          if (!disposed) {
            setWsConnected(false);
            reconnectAttempts += 1;
            if (reconnectAttempts <= 5) {
              const delayMs = Math.min(5000 * Math.pow(2, reconnectAttempts - 1), 60000);
              reconnectTimer = window.setTimeout(connectWs, delayMs);
            }
          }
        };
        socket.onerror = () => {
          if (!disposed) setWsConnected(false);
        };
        socket.onmessage = (event) => {
          if (disposed) return;
          try {
            const msg = JSON.parse(event.data);
            if (
              msg?.type === "OPERARI_GPS" &&
              msg.operari_id &&
              msg.latitud != null &&
              msg.longitud != null
            ) {
              setOperaris((prev) =>
                prev.map((op) =>
                  op.id === msg.operari_id
                    ? {
                        ...op,
                        latitud: Number(msg.latitud),
                        longitud: Number(msg.longitud),
                        posicio_actualitzada_at:
                          msg.posicio_actualitzada_at || new Date().toISOString(),
                        posicio_origen: msg.posicio_origen || "GPS_TEMPS_REAL",
                        posicio_precisio_m:
                          msg.posicio_precisio_m != null
                            ? Number(msg.posicio_precisio_m)
                            : op.posicio_precisio_m,
                        posicio_sortida: msg.posicio_sortida ?? op.posicio_sortida,
                        posicio_arribada: msg.posicio_arribada ?? op.posicio_arribada,
                      }
                    : op
                )
              );
              setLastSyncAt(new Date().toISOString());
            }
          } catch {
            // Ignorar missatges no JSON
          }
        };
      } catch {
        setWsConnected(false);
      }
    };

    connectWs();

    return () => {
      disposed = true;
      window.clearInterval(pollInterval);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.close(1000, "Page unmounted");
        } catch {
          // ignore
        }
      }
    };
  }, [fetchData]);

  const handleDropAssignment = async (feinaId: string, versio: number, operariId: string) => {
    try {
      await apiFetch(`/gestio/feines/${feinaId}/drop-and-go`, {
        method: "PATCH",
        body: JSON.stringify({
          versio: versio,
          cap_de_colla_id: operariId,
          data_programada: new Date().toISOString().split("T")[0],
        }),
      });
      setFeines((prev) =>
        prev.map((f) =>
          f.id === feinaId
            ? { ...f, cap_de_colla_id: operariId, estat: "ASSIGNADA", versio: (f.versio || 1) + 1 }
            : f
        )
      );
    } catch (err: any) {
      alert("Error en l'assignació: " + err.message);
    }
  };

  const operarisAmbGpsCount = operaris.filter((o) => hasValidGps(o.latitud, o.longitud)).length;

  const operarisFiltrats = operaris.filter((op) => {
    if (filtreEstat === "TOTS") return true;
    if (filtreEstat === "AMB_GPS") return hasValidGps(op.latitud, op.longitud);
    const feinaOp = feines.find(
      (f) => f.cap_de_colla_id === op.id || f.operaris_ids?.includes(op.id)
    );
    if (filtreEstat === "EN_CURS") {
      return (
        op.estat_operatiu === "EN_OBRA" ||
        op.estat_operatiu === "EN_SERVEI" ||
        feinaOp?.estat === "EN_CURS" ||
        feinaOp?.estat === "ASSIGNADA"
      );
    }
    if (filtreEstat === "EN_RUTA") {
      return op.estat_operatiu === "EN_RUTA" || feinaOp?.estat === "EN_RUTA";
    }
    return !feinaOp || feinaOp.estat === "PENDENT";
  });

  const feinesActivesCount = feines.filter((f) =>
    ["PENDENT", "ASSIGNADA", "PROGRAMADA", "EN_CURS", "EN_OBRA", "EN_RUTA"].includes(f.estat)
  ).length;

  return (
    <div className="flex-1 flex flex-col space-y-lg w-full">
      {/* Split Map Container */}
      <div className="flex flex-col lg:flex-row h-[720px] rounded-xl overflow-hidden shadow-lg border border-outline-variant/30 bg-surface-container-lowest">
        {/* Left Panel: Operaris Actius, Tracking PWA, Sortida & Arribada */}
        <div className="w-full lg:w-84 xl:w-96 bg-surface-container-low border-r border-outline-variant/40 flex flex-col z-10 shadow-sm shrink-0">
          <div className="p-md border-b border-outline-variant/30 bg-surface-container-lowest">
            <div className="flex items-center justify-between gap-2 mb-xs">
              <div>
                <h1 className="font-section-title text-lg text-primary leading-tight">
                  Operaris i Mapa GIS
                </h1>
                <div className="flex items-center gap-1.5 mt-0.5 text-[10px] text-on-surface-variant font-mono">
                  <span
                    className={`w-2 h-2 rounded-full ${
                      wsConnected ? "bg-emerald-500 animate-pulse" : "bg-amber-500"
                    }`}
                  />
                  <span>{wsConnected ? "Tracking PWA Live" : "Refresc 15s"}</span>
                  {lastSyncAt && <span>· {formatHora(lastSyncAt)}</span>}
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setShowModalOT(true)}
                  className="px-2.5 py-1.5 rounded-lg bg-primary hover:bg-primary/90 text-on-primary text-xs font-body-strong flex items-center gap-1 shadow-sm cursor-pointer transition-colors"
                >
                  <span className="material-symbols-outlined text-[15px]">add_task</span>
                  <span>Nova Feina</span>
                </button>
                <button
                  type="button"
                  onClick={() => void fetchData(false)}
                  className="p-1.5 rounded-lg hover:bg-surface-container-high text-on-surface-variant cursor-pointer"
                  title="Actualitzar posicions GPS"
                >
                  <span className="material-symbols-outlined text-[18px]">refresh</span>
                </button>
              </div>
            </div>
            {/* Filter Pills */}
            <div className="flex gap-xs overflow-x-auto pb-1 mt-sm">
              {(
                [
                  { id: "TOTS", label: `Tots (${operaris.length})` },
                  { id: "AMB_GPS", label: `Amb GPS (${operarisAmbGpsCount})` },
                  { id: "EN_CURS", label: "En curs" },
                  { id: "EN_RUTA", label: "En ruta" },
                  { id: "PENDENT", label: "Disponibles" },
                ] as const
              ).map((pill) => (
                <button
                  key={pill.id}
                  onClick={() => setFiltreEstat(pill.id)}
                  className={`px-sm py-xs rounded-full text-xs font-body-strong whitespace-nowrap transition-colors ${
                    filtreEstat === pill.id
                      ? "bg-primary text-on-primary shadow-sm"
                      : "bg-surface-container-highest text-on-surface-variant hover:bg-surface-variant"
                  }`}
                >
                  {pill.label}
                </button>
              ))}
            </div>
          </div>

          {/* Scrollable List of Real Operaris with GPS Actual, Sortida & Arribada */}
          <div className="flex-1 overflow-y-auto p-sm space-y-sm custom-scrollbar">
            {operarisFiltrats.length === 0 ? (
              <div className="p-lg text-center text-xs text-on-surface-variant">
                Cap operari actiu per a aquest filtre.
              </div>
            ) : (
              operarisFiltrats.map((op) => {
                const feinaAssignada = feines.find(
                  (f) =>
                    (f.cap_de_colla_id === op.id || f.operaris_ids?.includes(op.id)) &&
                    ["ASSIGNADA", "PROGRAMADA", "EN_CURS", "EN_OBRA", "EN_RUTA"].includes(f.estat)
                );
                const isSelected = selectedOperariId === op.id;
                const teGps = hasValidGps(op.latitud, op.longitud);
                const esLive = teGps && isGpsLive(op.posicio_actualitzada_at, 5);
                const teSortida = Boolean(
                  op.posicio_sortida &&
                    hasValidGps(op.posicio_sortida.latitud, op.posicio_sortida.longitud)
                );
                const teArribada = Boolean(
                  op.posicio_arribada &&
                    hasValidGps(op.posicio_arribada.latitud, op.posicio_arribada.longitud)
                );

                return (
                  <div
                    key={op.id}
                    onClick={() => setSelectedOperariId(isSelected ? null : op.id)}
                    className={`p-md rounded-xl bg-surface-container-lowest shadow-sm transition-all cursor-pointer border-l-4 ${
                      isSelected
                        ? "border-secondary-container ring-2 ring-secondary-container/30"
                        : esLive
                        ? "border-emerald-600 hover:bg-surface-bright"
                        : teGps
                        ? "border-blue-600 hover:bg-surface-bright"
                        : "border-outline-variant hover:bg-surface-bright"
                    }`}
                  >
                    <div className="flex items-start justify-between mb-xs gap-2">
                      <div className="flex items-center gap-sm min-w-0">
                        <div className="relative shrink-0">
                          <div className="w-10 h-10 rounded-full bg-primary text-white font-bold flex items-center justify-center text-sm">
                            {(op.nom || "O").charAt(0).toUpperCase()}
                          </div>
                          <span
                            className={`absolute bottom-0 right-0 w-3 h-3 border-2 border-white rounded-full ${
                              esLive
                                ? "bg-emerald-500 animate-pulse"
                                : teGps
                                ? "bg-blue-500"
                                : "bg-slate-400"
                            }`}
                          />
                        </div>
                        <div className="min-w-0">
                          <h3 className="font-body-strong text-on-surface text-sm truncate">
                            {op.nom} {op.cognoms || ""}
                          </h3>
                          <p className="text-[11px] text-on-surface-variant truncate">
                            {feinaAssignada
                              ? `${feinaAssignada.codi} · ${feinaAssignada.client_nom || feinaAssignada.titol}`
                              : op.rol || "Operari de Camp"}
                          </p>
                        </div>
                      </div>
                      <span
                        className={`font-data-tabular text-[10px] px-1.5 py-0.5 rounded font-bold shrink-0 ${
                          esLive
                            ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                            : teGps
                            ? "bg-blue-500/15 text-blue-700 dark:text-blue-300"
                            : "bg-surface-container text-on-surface-variant"
                        }`}
                      >
                        {esLive ? "LIVE PWA" : teGps ? "GPS OK" : "SENSE GPS"}
                      </span>
                    </div>

                    {/* Posició Actual PWA */}
                    <div className="mt-xs pt-xs border-t border-surface-container text-[11px] space-y-1">
                      <div className="flex items-center justify-between gap-1 text-on-surface-variant">
                        <span className="flex items-center gap-1 min-w-0 truncate">
                          <span className="material-symbols-outlined text-[14px] text-primary shrink-0">
                            my_location
                          </span>
                          {teGps ? (
                            <span className="font-mono font-semibold text-on-surface truncate">
                              {Number(op.latitud).toFixed(4)}, {Number(op.longitud).toFixed(4)}
                            </span>
                          ) : (
                            <span className="italic">Sense posició GPS rebuda</span>
                          )}
                        </span>
                        {op.posicio_actualitzada_at && (
                          <span className="font-mono text-[10px] shrink-0">
                            {formatHora(op.posicio_actualitzada_at)}
                          </span>
                        )}
                      </div>

                      {teGps && (
                        <div className="text-[10px] text-on-surface-variant truncate pl-5">
                          {formatOrigenGps(op.posicio_origen)}
                          {op.posicio_precisio_m != null
                            ? ` · ±${Math.round(Number(op.posicio_precisio_m))}m`
                            : ""}
                        </div>
                      )}

                      {/* Resum Posició Sortida i Posició Arribada */}
                      <div className="grid grid-cols-2 gap-1.5 pt-1">
                        <div
                          className={`px-2 py-1 rounded-lg border text-[10px] ${
                            teSortida
                              ? "bg-teal-500/10 border-teal-500/30 text-teal-800 dark:text-teal-200"
                              : "bg-surface-container-high/50 border-outline-variant/20 text-on-surface-variant"
                          }`}
                        >
                          <div className="flex items-center justify-between font-bold">
                            <span>Sortida</span>
                            {teSortida && op.posicio_sortida?.timestamp && (
                              <span className="font-mono">
                                {formatHora(op.posicio_sortida.timestamp)}
                              </span>
                            )}
                          </div>
                          <div className="font-mono truncate text-[9px] mt-0.5">
                            {teSortida && op.posicio_sortida
                              ? `${Number(op.posicio_sortida.latitud).toFixed(4)}, ${Number(op.posicio_sortida.longitud).toFixed(4)}`
                              : "Pendent"}
                          </div>
                        </div>

                        <div
                          className={`px-2 py-1 rounded-lg border text-[10px] ${
                            teArribada
                              ? "bg-amber-500/10 border-amber-500/30 text-amber-800 dark:text-amber-200"
                              : "bg-surface-container-high/50 border-outline-variant/20 text-on-surface-variant"
                          }`}
                        >
                          <div className="flex items-center justify-between font-bold">
                            <span>Arribada</span>
                            {teArribada && op.posicio_arribada?.timestamp && (
                              <span className="font-mono">
                                {formatHora(op.posicio_arribada.timestamp)}
                              </span>
                            )}
                          </div>
                          <div className="font-mono truncate text-[9px] mt-0.5">
                            {teArribada && op.posicio_arribada
                              ? `${Number(op.posicio_arribada.latitud).toFixed(4)}, ${Number(op.posicio_arribada.longitud).toFixed(4)}`
                              : "Pendent"}
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Bottom Stats Summary (100% Real Data) */}
          <div className="p-md bg-surface-container-highest/50 border-t border-outline-variant/40">
            <div className="grid grid-cols-3 gap-xs text-center">
              <div>
                <p className="text-[10px] font-label-caps text-on-surface-variant uppercase">
                  Amb GPS
                </p>
                <p className="font-section-title text-primary text-lg">
                  {operarisAmbGpsCount}/{operaris.length}
                </p>
              </div>
              <div>
                <p className="text-[10px] font-label-caps text-on-surface-variant uppercase">
                  OTs Avui
                </p>
                <p className="font-section-title text-primary text-lg">{feinesActivesCount}</p>
              </div>
              <div>
                <p className="text-[10px] font-label-caps text-on-surface-variant uppercase">
                  Pendents
                </p>
                <p className="font-section-title text-secondary text-lg">
                  {feines.filter((f) => f.estat === "PENDENT").length}
                </p>
              </div>
            </div>
          </div>
        </div>

        {/* Right Map Canvas (Full-Viewport Real Web Mercator GIS Map — sense doble sidebar) */}
        <div className="flex-1 relative bg-slate-950 overflow-hidden flex flex-col min-w-0">
          {loading ? (
            <div className="w-full h-full flex items-center justify-center bg-slate-950">
              <p className="text-xs text-slate-400 animate-pulse font-mono">
                Carregant cartografia GIS i posicions GPS reals...
              </p>
            </div>
          ) : (
            <GestioMap
              feines={feines}
              operaris={operaris}
              onDropAssignment={handleDropAssignment}
              modeVisor={modeVisor}
              onModeVisorChange={setModeVisor}
              initialOperariId={initialOperariId}
              selectedOperariId={selectedOperariId}
              onSelectOperari={setSelectedOperariId}
              selectedFeinaId={selectedFeinaId}
              onSelectFeina={setSelectedFeinaId}
              isEmbed={isEmbed}
              showSidebar={false}
            />
          )}
        </div>
      </div>

      {/* Tauler de Quadrilles per a Drag & Drop */}
      {!loading && (
        <QuadrillesTauler
          operaris={operaris}
          feines={feines}
          selectedOperariId={selectedOperariId}
          onSelectOperari={(id) => setSelectedOperariId(id)}
          onSelectFeina={(id) => setSelectedFeinaId(id)}
          onDropAssignment={handleDropAssignment}
        />
      )}

      {showModalOT && (
        <CrearOTModal
          onClose={() => setShowModalOT(false)}
          onSuccess={() => {
            void fetchData(false);
          }}
        />
      )}
    </div>
  );
}
