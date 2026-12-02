"use client";

import React, { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  MapPin,
  Clock,
  CheckCircle2,
  AlertTriangle,
  Briefcase,
  Users,
  Search,
  Check,
  Plus,
  Minus,
  Truck,
  Layers,
  Crosshair,
  ChevronUp,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  RotateCcw,
  Phone,
  ExternalLink,
  X,
  Filter,
  Eye,
  UserCheck,
  Navigation,
  Package,
  Wrench,
  Flag,
  Play,
  Maximize2,
  Radio,
} from "lucide-react";
import { geocodificarAdreca } from "@/lib/geocoding";
import { calcularDistanciaMetres } from "@/lib/geo";
import {
  LatLng,
  TILE_SIZE,
  computeFitBounds,
  computeVisibleTiles,
  latLngToWorldPx,
  projectLatLngToViewport,
  worldPxToLatLng,
} from "@/lib/map-projection";

export interface LiniaPickingItem {
  id?: string;
  article_id: string;
  article_nom?: string;
  referencia_inventari?: string;
  quantitat_prevista: number;
  quantitat_carregada_pick_in?: number;
  quantitat_retornada_pick_out?: number;
  quantitat_mermada?: number;
  consum_real?: number;
  origen_estoc?: "NAU" | "FURGONETA" | string;
  unitat_mesura?: string;
  preu_venda_unitari?: number;
  estoc_disponible?: number;
  magatzem_id?: string | null;
}

export interface EinaItem {
  id: string;
  nom: string;
  model?: string | null;
  numero_serie: string;
  estat: string;
}

export interface OperariAssignat {
  id: string;
  nom: string;
  cognoms?: string | null;
  rol?: string | null;
  es_cap_de_colla?: boolean;
  telefon?: string | null;
}

export interface TramTempsGestio {
  id: string;
  hora_inici: string;
  hora_fi?: string | null;
  durada_segons: number;
  gps_inici_lat?: number | null;
  gps_inici_lng?: number | null;
  gps_fi_lat?: number | null;
  gps_fi_lng?: number | null;
  desviacio_geovalla?: boolean;
  justificacio_gps?: string | null;
}

export interface DisclaimerOT {
  codi:
    | "NO_CONCLOSA"
    | "CONCLOSA_PENDENT_VALIDACIO"
    | "VALIDADA_PENDENT_FACTURAR"
    | "PREFACTURADA"
    | "FACTURADA"
    | string;
  titol: string;
  descripcio: string;
  severitat: "neutral" | "warning" | "info" | "success" | string;
  pot_validar: boolean;
  pot_prefacturar: boolean;
}

export interface Feina {
  id: string;
  codi: string;
  titol: string;
  estat: string;
  adreca: string;
  versio: number;
  latitud?: number | null;
  longitud?: number | null;
  gps_sortida_lat?: number | null;
  gps_sortida_lng?: number | null;
  hora_sortida_trajecte?: string | null;
  gps_inici_lat?: number | null;
  gps_inici_lng?: number | null;
  gps_fi_lat?: number | null;
  gps_fi_lng?: number | null;
  cap_de_colla_id?: string | null;
  cap_de_colla_nom?: string | null;
  vehicle_id?: string | null;
  vehicle_matricula?: string | null;
  vehicle_nom?: string | null;
  km_imputats?: number | null;
  import_pressupostat?: number | null;
  import_pressupostat_net?: number | null;
  pvp_materials_aplicat?: number | null;
  operaris_assignats?: OperariAssignat[];
  operaris_ids?: string[];
  client_nom?: string | null;
  descripcio?: string | null;
  data_planificacio?: string | null;
  hora_inici_prevista?: string | null;
  hora_fi_prevista?: string | null;
  hora_inici_real?: string | null;
  hora_fi_real?: string | null;
  hores_previstes?: number | null;
  hores_imputades_facturables?: number | null;
  preu_venda_hora_aplicat?: number | null;
  factura_id?: string | null;
  factura_serie?: string | null;
  factura_numero?: number | null;
  factura_estat_document?: string | null;
  validada_per_id?: string | null;
  validada_per_nom?: string | null;
  data_validacio?: string | null;
  notes_validacio_tecnica?: string | null;
  signatura_present?: boolean;
  nom_receptor?: string | null;
  dni_receptor?: string | null;
  desviacio_geovalla?: boolean;
  justificacio_geovalla?: string | null;
  disclaimer?: DisclaimerOT | null;
  te_tram_obert?: boolean;
  temps_acumulat_segons?: number;
  trams_temps?: TramTempsGestio[];
  linies_picking?: LiniaPickingItem[];
  eines?: EinaItem[];
}

export interface PosicioGpsPunt {
  latitud: number;
  longitud: number;
  timestamp?: string | null;
  origen: string;
  etiqueta: string;
  feina_codi?: string | null;
}

export interface Operari {
  id: string;
  nom: string;
  cognoms: string;
  rol: string;
  estat: string;
  estat_operatiu?: string | null;
  especialitat?: string | null;
  telefon?: string | null;
  latitud?: number | null;
  longitud?: number | null;
  posicio_actualitzada_at?: string | null;
  posicio_origen?: string | null;
  posicio_precisio_m?: number | null;
  posicio_sortida?: PosicioGpsPunt | null;
  posicio_arribada?: PosicioGpsPunt | null;
  jornada_activa?: boolean;
  jornada_inici_at?: string | null;
  vehicle_nom?: string | null;
}

export function hasValidGps(lat?: number | null, lng?: number | null): boolean {
  if (lat === null || lat === undefined || lng === null || lng === undefined) return false;
  const latN = Number(lat);
  const lngN = Number(lng);
  if (!Number.isFinite(latN) || !Number.isFinite(lngN)) return false;
  if (latN < -90 || latN > 90 || lngN < -180 || lngN > 180) return false;
  if (Math.abs(latN) < 1e-6 && Math.abs(lngN) < 1e-6) return false;
  return true;
}

export function isGpsLive(tsIso?: string | null, windowMinutes = 5): boolean {
  if (!tsIso) return false;
  const ms = new Date(tsIso).getTime();
  if (!Number.isFinite(ms)) return false;
  return Date.now() - ms <= windowMinutes * 60 * 1000;
}

export function formatOrigenGps(origen?: string | null): string {
  switch ((origen || "").toUpperCase()) {
    case "GPS_TEMPS_REAL":
      return "Tracking PWA en directe";
    case "SORTIDA_TRAJECTE":
      return "Sortida trajecte cap a obra";
    case "TRAM_FEINA":
    case "ARRIBADA_OBRA":
      return "Arribada / activitat obra";
    case "FI_FEINA":
      return "Finalització d'obra";
    case "FITXATGE_ENTRADA":
      return "Fitxatge entrada jornada";
    case "FITXATGE_SORTIDA":
      return "Retorn / Fi de jornada";
    case "FITXATGE_JORNADA":
      return "Fitxatge de jornada";
    default:
      return "GPS real";
  }
}

function formatHoraCurta(tsIso?: string | null): string {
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

function formatDataHoraCurta(tsIso?: string | null): string {
  if (!tsIso) return "";
  try {
    return new Date(tsIso).toLocaleString("ca-ES", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

interface MapProps {
  feines: Feina[];
  operaris: Operari[];
  onDropAssignment: (feinaId: string, versio: number, operariId: string) => Promise<void>;
  modeVisor?: "SAT" | "TOPO";
  onModeVisorChange?: (mode: "SAT" | "TOPO") => void;
  initialOperariId?: string | null;
  selectedOperariId?: string | null;
  onSelectOperari?: (id: string | null) => void;
  selectedFeinaId?: string | null;
  onSelectFeina?: (id: string | null) => void;
  isEmbed?: boolean;
  showSidebar?: boolean;
  onOpenFulla360?: (feina: Feina) => void;
  onEditFeina?: (feinaId: string) => void;
}

export default function GestioMap({
  feines,
  operaris,
  onDropAssignment,
  modeVisor = "SAT",
  onModeVisorChange,
  initialOperariId = null,
  selectedOperariId: externalSelectedOperariId,
  onSelectOperari,
  selectedFeinaId: externalSelectedFeinaId,
  onSelectFeina,
  isEmbed = false,
  showSidebar = false,
  onOpenFulla360,
  onEditFeina,
}: MapProps) {
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(showSidebar);

  // Pestanyes del panell lateral: "FEINES" o "OPERARIS"
  const [sidebarMode, setSidebarMode] = useState<"FEINES" | "OPERARIS">("FEINES");
  const [tabSidebarFeines, setTabSidebarFeines] = useState<"PENDENTS" | "TOTES" | "ASSIGNADES">("PENDENTS");
  const [filtreOperariId, setFiltreOperariId] = useState<string | null>(null);

  // Seleccions actives
  const [selectedFeinaId, setSelectedFeinaId] = useState<string | null>(null);
  const [selectedOperariId, setSelectedOperariId] = useState<string | null>(null);

  // Dimensions reals del viewport cartogràfic (ResizeObserver — zero retall 768x768)
  const mapViewportRef = useRef<HTMLDivElement | null>(null);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({
    width: 920,
    height: 640,
  });

  useEffect(() => {
    const el = mapViewportRef.current;
    if (!el) return;
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 50 && rect.height > 50) {
        setViewportSize({
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        });
      }
    };
    updateSize();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => updateSize());
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", updateSize);
    return () => window.removeEventListener("resize", updateSize);
  }, []);

  // Centre continu exacte (WGS84) i zoom real (6..18)
  const [centerCoord, setCenterCoord] = useState<LatLng>({
    lat: 41.3879,
    lng: 2.1699,
  });
  const [zoom, setZoom] = useState<number>(13);
  const [autoCenterSource, setAutoCenterSource] = useState<"NONE" | "FALLBACK" | "GPS">("NONE");

  // Arrossegament interactiu (Pan natiu amb ratolí / tàctil)
  const [isPanning, setIsPanning] = useState<boolean>(false);
  const panStartRef = useRef<{
    pointerX: number;
    pointerY: number;
    originWorldX: number;
    originWorldY: number;
    moved: boolean;
  } | null>(null);

  // Capes GIS del mapa
  const [showMenuCapes, setShowMenuCapes] = useState<boolean>(false);
  const [capes, setCapes] = useState({
    feines: true,
    operaris: true,
    trajectes: true,
    rutes: true,
    cobertura: false,
  });

  const currentCenterLat = centerCoord.lat;
  const currentCenterLng = centerCoord.lng;

  // Projecció exacta sub-píxel de (lat, lng) sobre el viewport complet
  const projectCoords = useCallback(
    (lat: number, lng: number) => {
      const pt = projectLatLngToViewport(
        { lat, lng },
        centerCoord,
        zoom,
        viewportSize.width,
        viewportSize.height
      );
      return {
        top: `${pt.y.toFixed(1)}px`,
        left: `${pt.x.toFixed(1)}px`,
        xPx: pt.x,
        yPx: pt.y,
        visible: pt.visible,
      };
    },
    [centerCoord, zoom, viewportSize.width, viewportSize.height]
  );

  // Rajoles visibles que cobreixen el 100% del viewport actual
  const visibleTiles = useMemo(
    () => computeVisibleTiles(centerCoord, zoom, viewportSize.width, viewportSize.height),
    [centerCoord, zoom, viewportSize.width, viewportSize.height]
  );

  const getFeinaCoords = useCallback((f: Feina, idx: number) => {
    let lat = f.latitud ?? null;
    let lng = f.longitud ?? null;

    if (lat !== null && lng !== null && !isNaN(lat) && !isNaN(lng)) {
      return { lat: Number(lat), lng: Number(lng) };
    }

    // Geocodificació territorial intel·ligent (Barcelona, carrer industria, Lleida, etc.)
    const geo = geocodificarAdreca(f.adreca, lat, lng);
    if (geo.font !== "default") {
      return { lat: geo.lat, lng: geo.lng };
    }

    // Si és default, usem la posició base amb petit decalatge determinista
    const charCode = (f.id ? f.id.charCodeAt(0) : idx * 7) % 15;
    const charCode2 = (f.codi ? f.codi.charCodeAt(f.codi.length - 1) : idx * 11) % 15;
    lat = geo.lat + (charCode - 7) * 0.004;
    lng = geo.lng + (charCode2 - 7) * 0.004;

    return { lat, lng };
  }, []);

  const fitViewportToPoints = useCallback(
    (points: LatLng[], maxZoomOverride = 16) => {
      const fitted = computeFitBounds(
        points,
        viewportSize.width,
        viewportSize.height,
        84,
        6,
        maxZoomOverride
      );
      if (fitted) {
        setCenterCoord(fitted.center);
        setZoom(fitted.zoom);
      }
    },
    [viewportSize.width, viewportSize.height]
  );

  const panByScreenPixels = useCallback(
    (dxPx: number, dyPx: number) => {
      const cWorld = latLngToWorldPx(centerCoord.lat, centerCoord.lng, zoom);
      const next = worldPxToLatLng(cWorld.x + dxPx, cWorld.y + dyPx, zoom);
      setCenterCoord(next);
    },
    [centerCoord.lat, centerCoord.lng, zoom]
  );

  // Auto-enquadrament inicial intel·ligent sobre posicions GPS reals dels operaris (i sortida/arribada)
  useEffect(() => {
    if (initialOperariId || externalSelectedOperariId || externalSelectedFeinaId) {
      if (autoCenterSource === "NONE") setAutoCenterSource("GPS");
      return;
    }

    const gpsPoints: LatLng[] = [];
    for (const o of operaris) {
      if (o.estat !== "ACTIU") continue;
      if (hasValidGps(o.latitud, o.longitud)) {
        gpsPoints.push({ lat: Number(o.latitud), lng: Number(o.longitud) });
      }
      if (o.posicio_sortida && hasValidGps(o.posicio_sortida.latitud, o.posicio_sortida.longitud)) {
        gpsPoints.push({
          lat: Number(o.posicio_sortida.latitud),
          lng: Number(o.posicio_sortida.longitud),
        });
      }
      if (o.posicio_arribada && hasValidGps(o.posicio_arribada.latitud, o.posicio_arribada.longitud)) {
        gpsPoints.push({
          lat: Number(o.posicio_arribada.latitud),
          lng: Number(o.posicio_arribada.longitud),
        });
      }
    }

    if (gpsPoints.length > 0 && autoCenterSource !== "GPS") {
      fitViewportToPoints(gpsPoints, 15);
      setAutoCenterSource("GPS");
      return;
    }

    if (autoCenterSource === "NONE" && feines && feines.length > 0) {
      const feinaPts = feines.slice(0, 15).map((f, idx) => getFeinaCoords(f, idx));
      fitViewportToPoints(feinaPts, 14);
      setAutoCenterSource("FALLBACK");
    }
  }, [
    operaris,
    feines,
    initialOperariId,
    externalSelectedOperariId,
    externalSelectedFeinaId,
    autoCenterSource,
    fitViewportToPoints,
    getFeinaCoords,
  ]);

  const getStatusColor = (estat: string) => {
    switch (estat) {
      case "PENDENT":
        return "bg-amber-500 border-amber-300";
      case "ASSIGNADA":
      case "PROGRAMADA":
        return "bg-blue-500 border-blue-300";
      case "EN_CURS":
      case "EN_OBRA":
      case "EN_RUTA":
        return "bg-emerald-500 border-emerald-300";
      case "BLOQUEJADA":
      case "INCIDENCIA":
        return "bg-red-500 border-red-300";
      default:
        return "bg-slate-600 border-slate-400";
    }
  };

  // Pins de les feines amb dades i coordenades completes
  const pinsFeines = feines.map((f, idx) => {
    const coords = getFeinaCoords(f, idx);
    const pos = projectCoords(coords.lat, coords.lng);
    const assignedOp = operaris.find((op) => op.id === f.cap_de_colla_id);
    const isSelected = selectedFeinaId === f.id;
    const isLinkedToSelectedOperari = Boolean(
      selectedOperariId &&
        (f.cap_de_colla_id === selectedOperariId || f.operaris_ids?.includes(selectedOperariId))
    );

    return {
      feina: f,
      id: f.id,
      codi: f.codi,
      titol: f.titol,
      adreca: f.adreca,
      estat: f.estat,
      cap_de_colla_id: f.cap_de_colla_id,
      cap_de_colla_nom: assignedOp ? `${assignedOp.nom} ${assignedOp.cognoms || ""}`.trim() : f.cap_de_colla_nom,
      lat: coords.lat,
      lng: coords.lng,
      pos,
      color: getStatusColor(f.estat),
      isSelected,
      isLinkedToSelectedOperari,
    };
  });

  // Pins de les quadrilles d'operaris actius NOMÉS amb posició GPS REAL (Zero Mock Data)
  const pinsQuadrilles = operaris
    .filter((o) => o.estat === "ACTIU" && hasValidGps(o.latitud, o.longitud))
    .map((op) => {
      const assignedJobs = feines.filter(
        (f) => f.cap_de_colla_id === op.id || f.operaris_ids?.includes(op.id)
      );
      const lat = Number(op.latitud);
      const lng = Number(op.longitud);
      const pos = projectCoords(lat, lng);
      const isSelected = selectedOperariId === op.id;
      const live = isGpsLive(op.posicio_actualitzada_at, 5);

      const sortida =
        op.posicio_sortida && hasValidGps(op.posicio_sortida.latitud, op.posicio_sortida.longitud)
          ? {
              ...op.posicio_sortida,
              lat: Number(op.posicio_sortida.latitud),
              lng: Number(op.posicio_sortida.longitud),
              pos: projectCoords(Number(op.posicio_sortida.latitud), Number(op.posicio_sortida.longitud)),
            }
          : null;

      const arribada =
        op.posicio_arribada && hasValidGps(op.posicio_arribada.latitud, op.posicio_arribada.longitud)
          ? {
              ...op.posicio_arribada,
              lat: Number(op.posicio_arribada.latitud),
              lng: Number(op.posicio_arribada.longitud),
              pos: projectCoords(
                Number(op.posicio_arribada.latitud),
                Number(op.posicio_arribada.longitud)
              ),
            }
          : null;

      return {
        operari: op,
        id: op.id,
        nom: `${op.nom} ${op.cognoms || ""}`.trim(),
        telefon: op.telefon,
        assignedJobs,
        lat,
        lng,
        live,
        precisioM: op.posicio_precisio_m ?? null,
        posicioActualitzadaAt: op.posicio_actualitzada_at || null,
        posicioOrigen: op.posicio_origen || null,
        sortida,
        arribada,
        pos,
        isSelected,
      };
    });

  // Marcadors independents de Sortida i Arribada (fins i tot per operaris que només tenen sortida o arribada)
  const trajectesOperaris = operaris
    .filter((o) => o.estat === "ACTIU")
    .map((op) => {
      const actual = hasValidGps(op.latitud, op.longitud)
        ? {
            lat: Number(op.latitud),
            lng: Number(op.longitud),
            pos: projectCoords(Number(op.latitud), Number(op.longitud)),
          }
        : null;
      const sortida =
        op.posicio_sortida && hasValidGps(op.posicio_sortida.latitud, op.posicio_sortida.longitud)
          ? {
              ...op.posicio_sortida,
              lat: Number(op.posicio_sortida.latitud),
              lng: Number(op.posicio_sortida.longitud),
              pos: projectCoords(
                Number(op.posicio_sortida.latitud),
                Number(op.posicio_sortida.longitud)
              ),
            }
          : null;
      const arribada =
        op.posicio_arribada && hasValidGps(op.posicio_arribada.latitud, op.posicio_arribada.longitud)
          ? {
              ...op.posicio_arribada,
              lat: Number(op.posicio_arribada.latitud),
              lng: Number(op.posicio_arribada.longitud),
              pos: projectCoords(
                Number(op.posicio_arribada.latitud),
                Number(op.posicio_arribada.longitud)
              ),
            }
          : null;

      return {
        operariId: op.id,
        nom: `${op.nom} ${op.cognoms || ""}`.trim(),
        isSelected: selectedOperariId === op.id || filtreOperariId === op.id,
        actual,
        sortida,
        arribada,
      };
    })
    .filter((t) => t.sortida || t.arribada);

  // Centrar el mapa en un punt concret (ex: posició sortida o arribada)
  const focusPoint = (lat: number, lng: number, targetZoom = 15) => {
    setCenterCoord({ lat, lng });
    setZoom((z) => Math.max(z, targetZoom));
  };

  // Centrar el mapa i enfocar un operari (enquadrant sortida + actual + arribada si n'hi ha)
  const focusOperari = (operariId: string) => {
    setSelectedOperariId(operariId);
    setSelectedFeinaId(null);
    if (onSelectOperari) onSelectOperari(operariId);
    if (onSelectFeina) onSelectFeina(null);

    const op = operaris.find((o) => o.id === operariId);
    if (!op) return;
    const pts: LatLng[] = [];
    if (hasValidGps(op.latitud, op.longitud)) {
      pts.push({ lat: Number(op.latitud), lng: Number(op.longitud) });
    }
    if (op.posicio_sortida && hasValidGps(op.posicio_sortida.latitud, op.posicio_sortida.longitud)) {
      pts.push({
        lat: Number(op.posicio_sortida.latitud),
        lng: Number(op.posicio_sortida.longitud),
      });
    }
    if (op.posicio_arribada && hasValidGps(op.posicio_arribada.latitud, op.posicio_arribada.longitud)) {
      pts.push({
        lat: Number(op.posicio_arribada.latitud),
        lng: Number(op.posicio_arribada.longitud),
      });
    }

    if (pts.length === 1) {
      setCenterCoord(pts[0]);
      setZoom((z) => Math.max(z, 15));
    } else if (pts.length > 1) {
      fitViewportToPoints(pts, 16);
    }
  };

  // Centrar el mapa i enfocar una feina
  const focusFeina = (feinaId: string) => {
    setSelectedFeinaId(feinaId);
    if (onSelectFeina) onSelectFeina(feinaId);
    const fPin = pinsFeines.find((p) => p.id === feinaId);
    if (fPin) {
      setCenterCoord({ lat: fPin.lat, lng: fPin.lng });
      setZoom((z) => Math.max(z, 14));
      if (fPin.cap_de_colla_id) {
        setSelectedOperariId(fPin.cap_de_colla_id);
        if (onSelectOperari) onSelectOperari(fPin.cap_de_colla_id);
      }
    }
  };

  // Resposta a canvis en les props externes de selecció (inclosa deselecció)
  useEffect(() => {
    if (externalSelectedOperariId === undefined) return;
    if (externalSelectedOperariId === null) {
      setSelectedOperariId(null);
    } else if (externalSelectedOperariId !== selectedOperariId) {
      focusOperari(externalSelectedOperariId);
    }
  }, [externalSelectedOperariId]);

  useEffect(() => {
    if (externalSelectedFeinaId === undefined) return;
    if (externalSelectedFeinaId === null) {
      setSelectedFeinaId(null);
    } else if (externalSelectedFeinaId !== selectedFeinaId) {
      focusFeina(externalSelectedFeinaId);
    }
  }, [externalSelectedFeinaId]);

  // Suport per carregar operari inicial per paràmetre URL
  useEffect(() => {
    if (initialOperariId) {
      focusOperari(initialOperariId);
    }
  }, [initialOperariId, operaris.length]);

  const handleDragStart = (e: React.DragEvent, feina: Feina) => {
    e.dataTransfer.setData("feinaId", feina.id);
    e.dataTransfer.setData("versio", feina.versio.toString());
    setDraggingId(feina.id);
  };

  const handleDragEnd = () => {
    setDraggingId(null);
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
  };

  const handleDrop = async (e: React.DragEvent, operariId: string) => {
    e.preventDefault();
    const feinaId = e.dataTransfer.getData("feinaId");
    const versioStr = e.dataTransfer.getData("versio");
    if (!feinaId || !versioStr) return;
    await onDropAssignment(feinaId, parseInt(versioStr, 10), operariId);
    focusOperari(operariId);
  };

  const handleZoomIn = () => {
    setZoom((z) => Math.min(18, z + 1));
  };

  const handleZoomOut = () => {
    setZoom((z) => Math.max(6, z - 1));
  };

  const handlePointerDownMap = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const target = e.target as HTMLElement | null;
    if (target?.closest("[data-map-pin='true']")) return;
    const cWorld = latLngToWorldPx(centerCoord.lat, centerCoord.lng, zoom);
    panStartRef.current = {
      pointerX: e.clientX,
      pointerY: e.clientY,
      originWorldX: cWorld.x,
      originWorldY: cWorld.y,
      moved: false,
    };
    setIsPanning(true);
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMoveMap = (e: React.PointerEvent<HTMLDivElement>) => {
    const start = panStartRef.current;
    if (!start) return;
    const dx = e.clientX - start.pointerX;
    const dy = e.clientY - start.pointerY;
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      start.moved = true;
    }
    const next = worldPxToLatLng(start.originWorldX - dx, start.originWorldY - dy, zoom);
    setCenterCoord(next);
  };

  const handlePointerUpMap = (e: React.PointerEvent<HTMLDivElement>) => {
    if (panStartRef.current) {
      panStartRef.current = null;
      setIsPanning(false);
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
    }
  };

  const handleWheelMap = (e: React.WheelEvent<HTMLDivElement>) => {
    e.preventDefault();
    if (e.deltaY < 0) {
      setZoom((z) => Math.min(18, z + 1));
    } else if (e.deltaY > 0) {
      setZoom((z) => Math.max(6, z - 1));
    }
  };

  const handleRecenter = () => {
    const allPoints: LatLng[] = [];
    for (const p of pinsQuadrilles) {
      allPoints.push({ lat: p.lat, lng: p.lng });
      if (p.sortida) allPoints.push({ lat: p.sortida.lat, lng: p.sortida.lng });
      if (p.arribada) allPoints.push({ lat: p.arribada.lat, lng: p.arribada.lng });
    }
    if (allPoints.length === 0) {
      for (const f of pinsFeines) {
        allPoints.push({ lat: f.lat, lng: f.lng });
      }
    }
    if (allPoints.length > 0) {
      fitViewportToPoints(allPoints, 15);
    } else {
      setCenterCoord({ lat: 41.3879, lng: 2.1699 });
      setZoom(12);
    }
    setSelectedFeinaId(null);
    setSelectedOperariId(null);
    if (onSelectOperari) onSelectOperari(null);
    if (onSelectFeina) onSelectFeina(null);
  };

  // Llistat filtrat de feines
  const isOperariAssignedToFeina = (f: Feina, opId: string) =>
    f.cap_de_colla_id === opId || Boolean(f.operaris_ids?.includes(opId));

  const feinesFiltrades = feines.filter((f) => {
    if (filtreOperariId && !isOperariAssignedToFeina(f, filtreOperariId)) {
      return false;
    }
    const hasColla = Boolean(f.cap_de_colla_id || (f.operaris_ids && f.operaris_ids.length > 0));
    if (tabSidebarFeines === "PENDENTS") return !hasColla;
    if (tabSidebarFeines === "ASSIGNADES") return hasColla;
    return true; // "TOTES"
  });

  const selectedFeina = feines.find((f) => f.id === selectedFeinaId);
  const selectedOperari = operaris.find((o) => o.id === selectedOperariId);

  // Component intern de panell lateral (reutilitzable com a drawer o columna)
  const renderSidebarContent = () => (
    <div className="flex-1 flex flex-col h-full overflow-hidden">
      {/* Selector de Mode Lateral: FEINES vs OPERARIS */}
      <div className="grid grid-cols-2 gap-1.5 bg-slate-100 dark:bg-slate-800 p-1 rounded-xl mb-3 shrink-0">
        <button
          type="button"
          onClick={() => setSidebarMode("FEINES")}
          className={`py-1.5 text-xs font-bold rounded-lg flex items-center justify-center gap-1.5 transition-all ${
            sidebarMode === "FEINES"
              ? "bg-white dark:bg-slate-900 text-emerald-600 dark:text-emerald-400 shadow-sm"
              : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
          }`}
        >
          <Briefcase className="w-3.5 h-3.5" />
          <span>Feines ({feines.length})</span>
        </button>
        <button
          type="button"
          onClick={() => setSidebarMode("OPERARIS")}
          className={`py-1.5 text-xs font-bold rounded-lg flex items-center justify-center gap-1.5 transition-all ${
            sidebarMode === "OPERARIS"
              ? "bg-white dark:bg-slate-900 text-blue-600 dark:text-blue-400 shadow-sm"
              : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
          }`}
        >
          <Users className="w-3.5 h-3.5" />
          <span>Operaris ({operaris.length})</span>
        </button>
      </div>

      {/* CONTINGUT: MODE OPERARIS */}
      {sidebarMode === "OPERARIS" && (
        <div className="flex-1 flex flex-col overflow-hidden">
          <div className="flex items-center justify-between mb-2 shrink-0">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
              Colles Actives de Camp
            </span>
            <span className="text-xs text-blue-500 font-mono font-bold">
              {pinsQuadrilles.length} al mapa
            </span>
          </div>

          <div className="flex-1 overflow-y-auto space-y-2 pr-1">
            {operaris.map((op) => {
              const assigned = feines.filter((f) => isOperariAssignedToFeina(f, op.id));
              const isSelected = selectedOperariId === op.id;

              return (
                <div
                  key={op.id}
                  onClick={() => {
                    focusOperari(op.id);
                  }}
                  className={`p-2.5 rounded-xl border transition-all cursor-pointer ${
                    isSelected
                      ? "border-blue-500 bg-blue-50/60 dark:bg-blue-950/30 ring-2 ring-blue-500/20"
                      : "border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/60 hover:border-blue-400"
                  }`}
                >
                  <div className="flex items-center justify-between mb-1.5">
                    <div className="flex items-center gap-2">
                      <div className="w-7 h-7 rounded-full bg-blue-500/20 text-blue-500 font-bold text-xs flex items-center justify-center border border-blue-500/30">
                        {op.nom[0]}
                        {op.cognoms ? op.cognoms[0] : ""}
                      </div>
                      <div>
                        <h4 className="text-xs font-bold text-slate-900 dark:text-white leading-tight">
                          {op.nom} {op.cognoms || ""}
                        </h4>
                        <span className="text-[10px] text-slate-500 font-mono">
                          {op.rol} • {op.estat}
                        </span>
                      </div>
                    </div>
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-mono font-bold bg-blue-100 dark:bg-blue-900/50 text-blue-600 dark:text-blue-300">
                      {assigned.length} OT
                    </span>
                  </div>

                  <div className="flex items-center justify-between pt-1 border-t border-slate-200 dark:border-slate-700/60 text-[10px]">
                    {hasValidGps(op.latitud, op.longitud) ? (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          focusOperari(op.id);
                        }}
                        className="text-blue-600 dark:text-blue-400 font-bold hover:underline flex items-center gap-1"
                      >
                        <Navigation className="w-3 h-3" />
                        <span>
                          {Number(op.latitud).toFixed(4)}, {Number(op.longitud).toFixed(4)}
                        </span>
                      </button>
                    ) : (
                      <span className="text-slate-400 italic flex items-center gap-1">
                        <MapPin className="w-3 h-3 opacity-60" />
                        <span>Sense senyal GPS</span>
                      </span>
                    )}

                    {op.telefon && (
                      <a
                        href={`tel:${op.telefon}`}
                        onClick={(e) => e.stopPropagation()}
                        className="text-slate-500 hover:text-emerald-500 flex items-center gap-1"
                      >
                        <Phone className="w-3 h-3" />
                        <span>{op.telefon}</span>
                      </a>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* CONTINGUT: MODE FEINES */}
      {sidebarMode === "FEINES" && (
        <div className="flex-1 flex flex-col overflow-hidden">
          {/* Filtre per Cap de Colla / Operari */}
          <div className="mb-2 shrink-0">
            <select
              value={filtreOperariId || ""}
              onChange={(e) => {
                const val = e.target.value || null;
                setFiltreOperariId(val);
                if (val) focusOperari(val);
              }}
              className="w-full text-xs bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-800 dark:text-slate-200 font-medium focus:ring-2 focus:ring-emerald-500 outline-none transition-all cursor-pointer"
            >
              <option value="">Tots els operaris ({operaris.length})</option>
              {operaris.map((op) => {
                const count = feines.filter((f) => isOperariAssignedToFeina(f, op.id)).length;
                return (
                  <option key={op.id} value={op.id}>
                    {op.nom} {op.cognoms || ""} ({count} feines)
                  </option>
                );
              })}
            </select>
          </div>

          {/* Pestanyes d'Estat */}
          <div className="grid grid-cols-3 gap-1 bg-slate-100 dark:bg-slate-800/80 p-1 rounded-lg mb-2 shrink-0">
            <button
              type="button"
              onClick={() => setTabSidebarFeines("PENDENTS")}
              className={`py-1 text-[11px] font-bold rounded-md transition-colors ${
                tabSidebarFeines === "PENDENTS"
                  ? "bg-white dark:bg-slate-900 text-emerald-600 dark:text-emerald-400 shadow-sm"
                  : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              }`}
            >
              Pend. ({feines.filter((f) => !f.cap_de_colla_id && (!f.operaris_ids || f.operaris_ids.length === 0)).length})
            </button>
            <button
              type="button"
              onClick={() => setTabSidebarFeines("ASSIGNADES")}
              className={`py-1 text-[11px] font-bold rounded-md transition-colors ${
                tabSidebarFeines === "ASSIGNADES"
                  ? "bg-white dark:bg-slate-900 text-emerald-600 dark:text-emerald-400 shadow-sm"
                  : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              }`}
            >
              Assig. ({feines.filter((f) => !!f.cap_de_colla_id || (f.operaris_ids && f.operaris_ids.length > 0)).length})
            </button>
            <button
              type="button"
              onClick={() => setTabSidebarFeines("TOTES")}
              className={`py-1 text-[11px] font-bold rounded-md transition-colors ${
                tabSidebarFeines === "TOTES"
                  ? "bg-white dark:bg-slate-900 text-emerald-600 dark:text-emerald-400 shadow-sm"
                  : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              }`}
            >
              Totes ({feines.length})
            </button>
          </div>

          {/* Llistat Arrossegable (Drop & Go) */}
          <div className="flex-1 overflow-y-auto space-y-2 pr-1">
            {feinesFiltrades.map((feina) => {
              const isSelected = selectedFeinaId === feina.id;
              const assignedOp = operaris.find((o) => o.id === feina.cap_de_colla_id);

              return (
                <div
                  key={feina.id}
                  draggable
                  onDragStart={(e) => handleDragStart(e, feina)}
                  onDragEnd={handleDragEnd}
                  onClick={() => {
                    focusFeina(feina.id);
                  }}
                  className={`p-2.5 bg-slate-50 dark:bg-slate-800/60 border rounded-lg cursor-grab active:cursor-grabbing hover:border-emerald-500 transition-all shadow-sm ${
                    isSelected
                      ? "border-emerald-500 ring-2 ring-emerald-500/20 bg-emerald-50/40 dark:bg-emerald-950/20"
                      : "border-slate-200 dark:border-slate-700/60"
                  } ${draggingId === feina.id ? "opacity-50 border-emerald-500 ring-2 ring-emerald-500/20" : ""}`}
                >
                  <div className="flex justify-between items-start mb-1">
                    <span className="text-xs font-bold text-slate-800 dark:text-slate-100 font-mono">
                      {feina.codi}
                    </span>
                    <span
                      className={`text-[10px] px-1.5 py-0.5 rounded font-medium border ${
                        feina.estat === "PENDENT"
                          ? "bg-amber-500/10 text-amber-600 border-amber-500/20"
                          : feina.estat === "ASSIGNADA" || feina.estat === "PROGRAMADA"
                          ? "bg-blue-500/10 text-blue-600 border-blue-500/20"
                          : "bg-emerald-500/10 text-emerald-600 border-emerald-500/20"
                      }`}
                    >
                      {feina.estat}
                    </span>
                  </div>
                  <p className="text-xs font-medium text-slate-600 dark:text-slate-300 line-clamp-1">
                    {feina.titol}
                  </p>

                  {assignedOp ? (
                    <div
                      onClick={(e) => {
                        e.stopPropagation();
                        focusOperari(assignedOp.id);
                      }}
                      className="mt-1 flex items-center gap-1.5 text-[10px] text-blue-600 dark:text-blue-400 font-medium hover:underline cursor-pointer"
                    >
                      <Truck className="w-3 h-3 shrink-0" />
                      <span className="truncate">Colla: {assignedOp.nom} {assignedOp.cognoms || ""}</span>
                    </div>
                  ) : (
                    <div className="mt-1 flex items-center gap-1 text-[10px] text-amber-600 dark:text-amber-400">
                      <Clock className="w-3 h-3 shrink-0" />
                      <span>Pendent d'assignar</span>
                    </div>
                  )}

                  <div className="flex items-center gap-1 mt-1 text-[10px] text-slate-400 truncate">
                    <MapPin className="w-3 h-3 text-emerald-500 shrink-0" />
                    <span className="truncate">{feina.adreca}</span>
                  </div>
                </div>
              );
            })}
            {feinesFiltrades.length === 0 && (
              <div className="p-4 text-center text-slate-400 text-xs">
                No hi ha feines amb aquests filtres.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );

  return (
    <div className="flex-1 flex flex-col md:flex-row gap-4 relative w-full h-full min-w-0 overflow-hidden">
      
      {/* 1. Panell Lateral Plegable d'Ordres de Treball i Colles */}
      {sidebarOpen && (
        <div className="w-full md:w-80 shrink-0 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 flex flex-col shadow-sm max-h-full overflow-hidden animate-in slide-in-from-left duration-200">
          <div className="flex items-center justify-between pb-2 mb-2 border-b border-slate-100 dark:border-slate-800 md:hidden">
            <span className="text-xs font-bold text-slate-700 dark:text-slate-300 font-mono">Panell d'Ordres</span>
            <button
              type="button"
              onClick={() => setSidebarOpen(false)}
              className="p-1 text-slate-400 hover:text-slate-600 dark:hover:text-white"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          {renderSidebarContent()}
        </div>
      )}

      {/* 2. Visor Cartogràfic GIS Principal (Finestra Única Gran) */}
      <div className="flex-1 min-w-0 bg-slate-950 border border-slate-200 dark:border-slate-800 rounded-2xl relative overflow-hidden flex flex-col h-full shadow-sm select-none">
        
        {/* Barra superior esquerra: Selector de Base, Capes i Botó desplegable d'Ordres */}
        <div className="absolute top-3 left-3 z-30 flex items-center gap-2 flex-wrap max-w-[80%]">
          
          {/* Botó per plegar / desplegar Panell d'Ordres */}
          <button
            type="button"
            onClick={() => setSidebarOpen((s) => !s)}
            className={`px-3 py-1.5 text-xs font-bold rounded-lg border shadow-md backdrop-blur flex items-center gap-1.5 transition-all ${
              sidebarOpen
                ? "bg-emerald-600 text-white border-emerald-400 ring-2 ring-emerald-500/20"
                : "bg-white/95 dark:bg-slate-900/95 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-800 hover:border-slate-400"
            }`}
            title="Plegar / desplegar panell d'Ordres de Treball"
          >
            <Briefcase className="w-3.5 h-3.5 text-emerald-500" />
            <span>Ordres ({feines.length})</span>
          </button>

          {/* Selector de Cartografia Base */}
          <div className="flex bg-white/95 dark:bg-slate-900/95 backdrop-blur rounded-lg border border-slate-200 dark:border-slate-800 p-0.5 shadow-md">
            <button
              type="button"
              onClick={() => onModeVisorChange && onModeVisorChange("SAT")}
              className={`px-3 py-1.5 text-xs font-bold rounded-md transition-all flex items-center gap-1.5 ${
                modeVisor === "SAT"
                  ? "bg-emerald-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
              }`}
            >
              <span>🛰️ Ortofoto ESRI</span>
            </button>
            <button
              type="button"
              onClick={() => onModeVisorChange && onModeVisorChange("TOPO")}
              className={`px-3 py-1.5 text-xs font-bold rounded-md transition-all flex items-center gap-1.5 ${
                modeVisor === "TOPO"
                  ? "bg-emerald-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
              }`}
            >
              <span>🗺️ Carrers Topo</span>
            </button>
          </div>

          {/* Menú Desplegable de Capes de Dades */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowMenuCapes((prev) => !prev)}
              className={`px-3 py-1.5 text-xs font-bold rounded-lg border shadow-md backdrop-blur flex items-center gap-1.5 transition-colors ${
                showMenuCapes
                  ? "bg-slate-800 text-white border-emerald-500 ring-2 ring-emerald-500/20"
                  : "bg-white/95 dark:bg-slate-900/95 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-800 hover:border-slate-400"
              }`}
            >
              <Layers className="w-3.5 h-3.5 text-emerald-500" />
              <span>Capes ({Object.values(capes).filter(Boolean).length})</span>
            </button>

            {showMenuCapes && (
              <div className="absolute top-full left-0 mt-2 w-56 bg-slate-900/95 backdrop-blur border border-slate-700 rounded-xl p-3 shadow-2xl z-40 space-y-2.5 text-xs">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 pb-1 border-b border-slate-800">
                  Visibilitat de Capes GIS
                </div>
                
                <label className="flex items-center gap-2 text-slate-200 cursor-pointer hover:text-white">
                  <input
                    type="checkbox"
                    checked={capes.feines}
                    onChange={(e) => setCapes({ ...capes, feines: e.target.checked })}
                    className="rounded border-slate-700 text-emerald-500 focus:ring-emerald-500"
                  />
                  <span>📍 Feines / Ordres ({pinsFeines.length})</span>
                </label>

                <label className="flex items-center gap-2 text-slate-200 cursor-pointer hover:text-white">
                  <input
                    type="checkbox"
                    checked={capes.operaris}
                    onChange={(e) => setCapes({ ...capes, operaris: e.target.checked })}
                    className="rounded border-slate-700 text-emerald-500 focus:ring-emerald-500"
                  />
                  <span>👷 Operaris / Tracking PWA ({pinsQuadrilles.length})</span>
                </label>

                <label className="flex items-center gap-2 text-slate-200 cursor-pointer hover:text-white">
                  <input
                    type="checkbox"
                    checked={capes.trajectes}
                    onChange={(e) => setCapes({ ...capes, trajectes: e.target.checked })}
                    className="rounded border-slate-700 text-emerald-500 focus:ring-emerald-500"
                  />
                  <span>🚩 Sortida i Arribada ({trajectesOperaris.length})</span>
                </label>

                <label className="flex items-center gap-2 text-slate-200 cursor-pointer hover:text-white">
                  <input
                    type="checkbox"
                    checked={capes.rutes}
                    onChange={(e) => setCapes({ ...capes, rutes: e.target.checked })}
                    className="rounded border-slate-700 text-emerald-500 focus:ring-emerald-500"
                  />
                  <span>↔️ Rutes d&apos;Assignació</span>
                </label>

                <label className="flex items-center gap-2 text-slate-200 cursor-pointer hover:text-white">
                  <input
                    type="checkbox"
                    checked={capes.cobertura}
                    onChange={(e) => setCapes({ ...capes, cobertura: e.target.checked })}
                    className="rounded border-slate-700 text-emerald-500 focus:ring-emerald-500"
                  />
                  <span>⭕ Radi de Cobertura</span>
                </label>
              </div>
            )}
          </div>
        </div>

        {/* Barra superior dreta: HUD Coordenades, Enquadrar tot i Zoom */}
        <div className="absolute top-3 right-3 z-30 flex items-center gap-2">
          {/* Indicador de Coordenades Reals i Operaris GPS */}
          <div className="bg-slate-900/90 text-white px-2.5 py-1.5 rounded-lg border border-slate-700 text-[11px] font-mono shadow-md backdrop-blur flex items-center gap-2">
            <span className="flex items-center gap-1">
              <Users className="w-3.5 h-3.5 text-blue-400" />
              <span>{pinsQuadrilles.length}/{operaris.length} GPS</span>
            </span>
            <span className="text-slate-600">|</span>
            <span className="flex items-center gap-1">
              <Crosshair className="w-3.5 h-3.5 text-emerald-400" />
              <span>{currentCenterLat.toFixed(4)}°N, {currentCenterLng.toFixed(4)}°E</span>
            </span>
            <span className="text-slate-600 hidden sm:inline">|</span>
            <span className="text-slate-400 hidden sm:inline">z{zoom}</span>
          </div>

          {/* Botó Enquadrar tots els operaris i punts reals */}
          <button
            type="button"
            onClick={handleRecenter}
            className="p-1.5 bg-white/95 dark:bg-slate-900/95 rounded-lg border border-slate-200 dark:border-slate-800 shadow-md backdrop-blur text-slate-700 dark:text-slate-300 hover:text-emerald-500 transition-colors"
            title="Enquadrar tots els operaris i feines al mapa"
          >
            <Maximize2 className="w-4 h-4" />
          </button>

          {/* Controls de Zoom */}
          <div className="flex flex-col bg-white/95 dark:bg-slate-900/95 rounded-lg border border-slate-200 dark:border-slate-800 shadow-md backdrop-blur overflow-hidden">
            <button
              type="button"
              onClick={handleZoomIn}
              disabled={zoom >= 18}
              className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300 disabled:opacity-30 border-b border-slate-200 dark:border-slate-800"
              title="Apropar mapa"
            >
              <Plus className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={handleZoomOut}
              disabled={zoom <= 6}
              className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300 disabled:opacity-30"
              title="Allunyar mapa"
            >
              <Minus className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Controls de Desplaçament (Pan N, S, E, O) */}
        <div className="absolute bottom-14 right-3 z-30 flex flex-col items-center bg-slate-900/90 border border-slate-700 rounded-xl p-1 shadow-xl backdrop-blur">
          <button
            type="button"
            onClick={() => panByScreenPixels(0, -180)}
            className="p-1 text-slate-300 hover:text-emerald-400 hover:bg-slate-800 rounded transition-colors"
            title="Desplaçar al Nord"
          >
            <ChevronUp className="w-4 h-4" />
          </button>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => panByScreenPixels(-180, 0)}
              className="p-1 text-slate-300 hover:text-emerald-400 hover:bg-slate-800 rounded transition-colors"
              title="Desplaçar a l'Oest"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={handleRecenter}
              className="w-4 h-4 rounded-full bg-emerald-500/20 text-emerald-400 flex items-center justify-center text-[9px] font-bold hover:bg-emerald-500/40"
              title="Enquadrar tots"
            >
              •
            </button>
            <button
              type="button"
              onClick={() => panByScreenPixels(180, 0)}
              className="p-1 text-slate-300 hover:text-emerald-400 hover:bg-slate-800 rounded transition-colors"
              title="Desplaçar a l'Est"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
          <button
            type="button"
            onClick={() => panByScreenPixels(0, 180)}
            className="p-1 text-slate-300 hover:text-emerald-400 hover:bg-slate-800 rounded transition-colors"
            title="Desplaçar al Sud"
          >
            <ChevronDown className="w-4 h-4" />
          </button>
        </div>

        {/* Llegenda compacta (Sortida, Arribada, Tracking PWA, Feina) */}
        <div className="absolute bottom-2 left-3 z-30 flex items-center gap-2.5 bg-slate-900/90 backdrop-blur border border-slate-700/80 rounded-lg px-2.5 py-1 text-[10px] text-slate-200 shadow-lg">
          <span className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full bg-blue-500 border border-white inline-block" />
            <span>PWA Live</span>
          </span>
          <span className="flex items-center gap-1">
            <span className="w-3.5 h-3.5 rounded-full bg-teal-500 text-slate-950 font-black text-[8px] inline-flex items-center justify-center">
              S
            </span>
            <span>Sortida</span>
          </span>
          <span className="flex items-center gap-1">
            <span className="w-3.5 h-3.5 rounded-full bg-amber-500 text-slate-950 font-black text-[8px] inline-flex items-center justify-center">
              A
            </span>
            <span>Arribada</span>
          </span>
          <span className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 border border-white inline-block" />
            <span>Obra</span>
          </span>
        </div>

        {/* CONTENIDOR DEL MAPA FULL-VIEWPORT WEB MERCATOR (EXACTE SUB-PÍXEL + DRAG PAN + WHEEL ZOOM) */}
        <div
          ref={mapViewportRef}
          onPointerDown={handlePointerDownMap}
          onPointerMove={handlePointerMoveMap}
          onPointerUp={handlePointerUpMap}
          onPointerCancel={handlePointerUpMap}
          onWheel={handleWheelMap}
          className={`absolute inset-0 overflow-hidden bg-slate-950 touch-none ${
            isPanning ? "cursor-grabbing" : "cursor-grab"
          }`}
        >
          {/* 1. Rajoles Cartogràfiques Reals cobrint el 100% del viewport */}
          <div className="absolute inset-0 pointer-events-none select-none">
            {visibleTiles.map((tile) => {
              const tileUrl =
                modeVisor === "SAT"
                  ? `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${zoom}/${tile.ty}/${tile.wrappedTx}`
                  : `https://tile.openstreetmap.org/${zoom}/${tile.wrappedTx}/${tile.ty}.png`;

              return (
                <img
                  key={`${tile.key}-${modeVisor}`}
                  src={tileUrl}
                  alt=""
                  draggable={false}
                  style={{
                    position: "absolute",
                    width: `${TILE_SIZE}px`,
                    height: `${TILE_SIZE}px`,
                    left: `${tile.left.toFixed(1)}px`,
                    top: `${tile.top.toFixed(1)}px`,
                  }}
                  className="block max-w-none select-none"
                  loading="lazy"
                />
              );
            })}
          </div>

          {/* 2. Capa Vectorial SVG (Trajectes Sortida→Actual→Arribada, Rutes OT i Radi Cobertura) */}
          <svg
            width={viewportSize.width}
            height={viewportSize.height}
            viewBox={`0 0 ${viewportSize.width} ${viewportSize.height}`}
            className="absolute inset-0 w-full h-full pointer-events-none z-10"
          >
            {/* Radi de Cobertura */}
            {capes.cobertura &&
              pinsQuadrilles.map((op) => (
                <circle
                  key={`cobertura-${op.id}`}
                  cx={op.pos.xPx}
                  cy={op.pos.yPx}
                  r={90}
                  fill="rgba(16, 185, 129, 0.08)"
                  stroke="rgba(16, 185, 129, 0.35)"
                  strokeWidth="1.5"
                  strokeDasharray="4 4"
                />
              ))}

            {/* Trajectes GPS reals de cada operari: Sortida -> Posició Actual PWA -> Arribada */}
            {capes.trajectes &&
              trajectesOperaris.map((tr) => {
                const segs: Array<{
                  key: string;
                  x1: number;
                  y1: number;
                  x2: number;
                  y2: number;
                  color: string;
                  dashed: boolean;
                  distM: number;
                }> = [];

                if (tr.sortida && tr.actual) {
                  const d = calcularDistanciaMetres(
                    tr.sortida.lat,
                    tr.sortida.lng,
                    tr.actual.lat,
                    tr.actual.lng
                  );
                  if (d > 15) {
                    segs.push({
                      key: `tr-sa-${tr.operariId}`,
                      x1: tr.sortida.pos.xPx,
                      y1: tr.sortida.pos.yPx,
                      x2: tr.actual.pos.xPx,
                      y2: tr.actual.pos.yPx,
                      color: "#14b8a6",
                      dashed: false,
                      distM: d,
                    });
                  }
                }
                if (tr.arribada) {
                  const origin = tr.actual || tr.sortida;
                  if (origin) {
                    const d = calcularDistanciaMetres(
                      origin.lat,
                      origin.lng,
                      tr.arribada.lat,
                      tr.arribada.lng
                    );
                    if (d > 15) {
                      segs.push({
                        key: `tr-arr-${tr.operariId}`,
                        x1: origin.pos.xPx,
                        y1: origin.pos.yPx,
                        x2: tr.arribada.pos.xPx,
                        y2: tr.arribada.pos.yPx,
                        color: "#f59e0b",
                        dashed: true,
                        distM: d,
                      });
                    }
                  }
                }

                return (
                  <g key={`trajecte-${tr.operariId}`}>
                    {segs.map((s) => {
                      const midX = (s.x1 + s.x2) / 2;
                      const midY = (s.y1 + s.y2) / 2;
                      const distLabel =
                        s.distM >= 1000
                          ? `${(s.distM / 1000).toFixed(1)} km`
                          : `${Math.round(s.distM)} m`;
                      return (
                        <g key={s.key}>
                          <line
                            x1={s.x1}
                            y1={s.y1}
                            x2={s.x2}
                            y2={s.y2}
                            stroke={s.color}
                            strokeWidth={tr.isSelected ? 4 : 2.5}
                            strokeDasharray={s.dashed ? "6 4" : undefined}
                            strokeLinecap="round"
                            opacity={tr.isSelected ? 0.95 : 0.72}
                          />
                          {tr.isSelected && s.distM > 50 && (
                            <g transform={`translate(${midX}, ${midY})`}>
                              <rect
                                x={-26}
                                y={-9}
                                width={52}
                                height={18}
                                rx={6}
                                fill="rgba(15, 23, 42, 0.9)"
                                stroke={s.color}
                                strokeWidth="1"
                              />
                              <text
                                x={0}
                                y={3.5}
                                textAnchor="middle"
                                fill="#f8fafc"
                                fontSize="9.5"
                                fontFamily="monospace"
                                fontWeight="700"
                              >
                                {distLabel}
                              </text>
                            </g>
                          )}
                        </g>
                      );
                    })}
                  </g>
                );
              })}

            {/* Línies de Ruta Connectant Operari -> Feina Assignada */}
            {capes.rutes &&
              pinsQuadrilles.map((op) =>
                op.assignedJobs.map((f) => {
                  const fPin = pinsFeines.find((p) => p.id === f.id);
                  if (!fPin) return null;

                  const isHighlight =
                    op.isSelected ||
                    selectedFeinaId === f.id ||
                    filtreOperariId === op.id;

                  const midX = (op.pos.xPx + fPin.pos.xPx) / 2;
                  const midY = (op.pos.yPx + fPin.pos.yPx) / 2 - 20;

                  return (
                    <g key={`route-${op.id}-${f.id}`}>
                      <path
                        d={`M ${op.pos.xPx} ${op.pos.yPx} Q ${midX} ${midY} ${fPin.pos.xPx} ${fPin.pos.yPx}`}
                        stroke={isHighlight ? "#10b981" : "#38bdf8"}
                        strokeWidth={isHighlight ? "3" : "1.8"}
                        strokeDasharray={isHighlight ? "6 3" : "4 4"}
                        fill="none"
                        opacity={isHighlight ? "0.9" : "0.45"}
                      />
                      <circle
                        cx={midX}
                        cy={midY}
                        r={isHighlight ? "3.5" : "2"}
                        fill={isHighlight ? "#10b981" : "#38bdf8"}
                      />
                    </g>
                  );
                })
              )}
          </svg>

          {/* 3. Pins de Feines Georeferenciades */}
          {capes.feines &&
            pinsFeines
              .filter((pin) => pin.pos.visible)
              .map((pin) => {
                const isSelected = pin.isSelected;
                const isLinked = pin.isLinkedToSelectedOperari;

                return (
                  <div
                    key={pin.id}
                    data-map-pin="true"
                    style={{ top: pin.pos.top, left: pin.pos.left }}
                    onClick={(e) => {
                      e.stopPropagation();
                      focusFeina(pin.id);
                    }}
                    className={`absolute z-20 -translate-x-1/2 -translate-y-1/2 pointer-events-auto cursor-pointer group transition-transform ${
                      isSelected ? "scale-125 z-30" : "hover:scale-110"
                    }`}
                  >
                    <div className="relative flex items-center justify-center">
                      {(isSelected || isLinked) && (
                        <span className="animate-ping absolute inline-flex h-8 w-8 rounded-full bg-emerald-400 opacity-60" />
                      )}
                      <div
                        className={`w-7 h-7 rounded-full ${pin.color} text-white flex items-center justify-center shadow-lg border-2 ${
                          isSelected
                            ? "border-emerald-300 ring-2 ring-emerald-400"
                            : isLinked
                            ? "border-yellow-300 ring-2 ring-yellow-400/50"
                            : "border-white dark:border-slate-900"
                        }`}
                      >
                        <MapPin className="w-4 h-4" />
                      </div>
                    </div>

                    {/* Etiqueta compacta */}
                    <div
                      className={`mt-1 rounded-md px-2 py-0.5 text-[10px] shadow-xl whitespace-nowrap backdrop-blur border ${
                        isSelected
                          ? "bg-emerald-950/90 text-white border-emerald-500 font-bold"
                          : "bg-slate-900/90 text-slate-200 border-slate-700"
                      }`}
                    >
                      <span className="font-mono text-emerald-400">{pin.codi}</span>
                      {pin.cap_de_colla_nom && (
                        <span className="ml-1 text-slate-300 text-[9px]">
                          • {pin.cap_de_colla_nom.split(" ")[0]}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}

          {/* 4. Pins de Posició Sortida (S) i Posició Arribada (A) */}
          {capes.trajectes &&
            trajectesOperaris.map((tr) => (
              <React.Fragment key={`pins-tr-${tr.operariId}`}>
                {tr.sortida && tr.sortida.pos.visible && (
                  <div
                    data-map-pin="true"
                    style={{ top: tr.sortida.pos.top, left: tr.sortida.pos.left }}
                    onClick={(e) => {
                      e.stopPropagation();
                      focusOperari(tr.operariId);
                    }}
                    title={`${tr.nom} · ${tr.sortida.etiqueta}${tr.sortida.timestamp ? ` (${formatDataHoraCurta(tr.sortida.timestamp)})` : ""}`}
                    className={`absolute z-25 -translate-x-1/2 -translate-y-1/2 pointer-events-auto cursor-pointer transition-transform ${
                      tr.isSelected ? "scale-115 z-35" : "hover:scale-110"
                    }`}
                  >
                    <div className="flex flex-col items-center">
                      <div className="w-6 h-6 rounded-full bg-teal-500 text-slate-950 font-black text-[10px] flex items-center justify-center border-2 border-white shadow-lg">
                        S
                      </div>
                      <div className="mt-0.5 px-1.5 py-0.2 rounded bg-teal-950/95 border border-teal-400/60 text-teal-200 text-[9px] font-mono whitespace-nowrap shadow">
                        Sortida{tr.sortida.timestamp ? ` ${formatHoraCurta(tr.sortida.timestamp)}` : ""}
                      </div>
                    </div>
                  </div>
                )}

                {tr.arribada && tr.arribada.pos.visible && (
                  <div
                    data-map-pin="true"
                    style={{ top: tr.arribada.pos.top, left: tr.arribada.pos.left }}
                    onClick={(e) => {
                      e.stopPropagation();
                      focusOperari(tr.operariId);
                    }}
                    title={`${tr.nom} · ${tr.arribada.etiqueta}${tr.arribada.timestamp ? ` (${formatDataHoraCurta(tr.arribada.timestamp)})` : ""}`}
                    className={`absolute z-25 -translate-x-1/2 -translate-y-1/2 pointer-events-auto cursor-pointer transition-transform ${
                      tr.isSelected ? "scale-115 z-35" : "hover:scale-110"
                    }`}
                  >
                    <div className="flex flex-col items-center">
                      <div className="w-6 h-6 rounded-full bg-amber-500 text-slate-950 font-black text-[10px] flex items-center justify-center border-2 border-white shadow-lg">
                        A
                      </div>
                      <div className="mt-0.5 px-1.5 py-0.2 rounded bg-amber-950/95 border border-amber-400/60 text-amber-200 text-[9px] font-mono whitespace-nowrap shadow">
                        Arribada{tr.arribada.timestamp ? ` ${formatHoraCurta(tr.arribada.timestamp)}` : ""}
                      </div>
                    </div>
                  </div>
                )}
              </React.Fragment>
            ))}

          {/* 5. Pins de Vehicles / Operaris de Camp (Posició Real PWA) */}
          {capes.operaris &&
            pinsQuadrilles
              .filter((v) => v.pos.visible)
              .map((v) => {
                const isSelected = v.isSelected || filtreOperariId === v.id;

                return (
                  <div
                    key={v.id}
                    data-map-pin="true"
                    style={{ top: v.pos.top, left: v.pos.left }}
                    onClick={(e) => {
                      e.stopPropagation();
                      focusOperari(v.id);
                    }}
                    className={`absolute z-30 -translate-x-1/2 -translate-y-1/2 pointer-events-auto cursor-pointer transition-transform ${
                      isSelected ? "scale-115 z-40" : "hover:scale-105"
                    }`}
                  >
                    <div className="relative flex flex-col items-center">
                      {(isSelected || v.live) && (
                        <span
                          className={`animate-ping absolute inline-flex h-10 w-10 rounded-full opacity-45 ${
                            v.live ? "bg-emerald-400" : "bg-blue-400"
                          }`}
                        />
                      )}
                      <div
                        className={`relative flex items-center gap-1.5 backdrop-blur border text-white rounded-full px-2.5 py-1 text-[11px] shadow-2xl transition-all ${
                          isSelected
                            ? "bg-blue-600 border-white ring-4 ring-blue-500/50 font-bold shadow-blue-500/30"
                            : v.live
                            ? "bg-slate-900/95 border-emerald-400 hover:border-emerald-300"
                            : "bg-slate-900/95 border-blue-500/60 hover:border-blue-400"
                        }`}
                      >
                        <span
                          className={`w-2 h-2 rounded-full shrink-0 ${
                            v.live ? "bg-emerald-400 animate-pulse" : "bg-blue-400"
                          }`}
                        />
                        <Truck className="w-3.5 h-3.5 text-blue-300 shrink-0" />
                        <span className="truncate max-w-[120px] font-medium">{v.nom}</span>
                        {v.assignedJobs.length > 0 && (
                          <span className="bg-emerald-500 text-white text-[9px] px-1.5 py-0.2 rounded-full font-mono font-bold">
                            {v.assignedJobs.length}
                          </span>
                        )}
                      </div>
                      <div className="w-2.5 h-2.5 rotate-45 -mt-1.5 bg-slate-900 border-r border-b border-blue-400/70" />
                    </div>
                  </div>
                );
              })}
        </div>

        {/* 3. Popover Flotant de Detall de Feina Seleccionada */}
        {selectedFeina && (
          <div className="absolute top-16 right-3 z-40 w-80 max-h-[calc(100%-80px)] overflow-y-auto bg-slate-900/95 backdrop-blur border border-slate-700 rounded-xl p-4 shadow-2xl text-white">
            <div className="flex items-start justify-between pb-2 mb-2 border-b border-slate-800">
              <div>
                <span className="text-xs font-mono font-bold text-emerald-400">
                  {selectedFeina.codi}
                </span>
                <h3 className="text-sm font-bold leading-tight mt-0.5">
                  {selectedFeina.titol}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSelectedFeinaId(null)}
                className="p-1 text-slate-400 hover:text-white rounded"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2 text-xs">
              <div className="flex items-center gap-1.5 text-slate-300">
                <MapPin className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                <span className="truncate">{selectedFeina.adreca}</span>
              </div>

              <div className="flex items-center justify-between pt-1">
                <span className="text-slate-400">Estat actual:</span>
                <span
                  className={`px-2 py-0.5 rounded text-[10px] font-bold border ${getStatusColor(
                    selectedFeina.estat
                  )}`}
                >
                  {selectedFeina.estat}
                </span>
              </div>

              {/* Informació de l'operari assignat */}
              <div className="p-2.5 bg-slate-800/80 rounded-lg border border-slate-700 mt-2">
                <div className="text-[10px] text-slate-400 uppercase font-bold mb-1">
                  Cap de Colla Assignat
                </div>
                {selectedFeina.cap_de_colla_id ? (
                  (() => {
                    const op = operaris.find((o) => o.id === selectedFeina.cap_de_colla_id);
                    return op ? (
                      <div className="flex items-center justify-between">
                        <div
                          onClick={() => focusOperari(op.id)}
                          className="flex items-center gap-2 cursor-pointer group"
                        >
                          <div className="w-6 h-6 rounded-full bg-blue-500/20 text-blue-400 flex items-center justify-center font-bold text-xs group-hover:bg-blue-500 group-hover:text-white transition-colors">
                            {op.nom[0]}
                          </div>
                          <div>
                            <div className="font-bold text-xs group-hover:text-blue-400 transition-colors">
                              {op.nom} {op.cognoms || ""}
                            </div>
                            <div className="text-[10px] text-slate-400">{op.rol}</div>
                          </div>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => focusOperari(op.id)}
                            className="p-1 text-blue-400 hover:text-blue-300"
                            title="Centrar en l'operari al mapa"
                          >
                            <Navigation className="w-3.5 h-3.5" />
                          </button>
                          {op.telefon && (
                            <a
                              href={`tel:${op.telefon}`}
                              className="p-1 text-emerald-400 hover:text-emerald-300"
                              title="Trucar"
                            >
                              <Phone className="w-3.5 h-3.5" />
                            </a>
                          )}
                        </div>
                      </div>
                    ) : (
                      <span className="text-slate-400 text-xs">ID: {selectedFeina.cap_de_colla_id}</span>
                    );
                  })()
                ) : (
                  <div className="text-amber-400 text-xs flex items-center gap-1">
                    <AlertTriangle className="w-3.5 h-3.5" />
                    <span>Sense assignar (Pendent d'adjudicar)</span>
                  </div>
                )}

                {selectedFeina.operaris_assignats && selectedFeina.operaris_assignats.filter((op) => !op.es_cap_de_colla).length > 0 && (
                  <div className="mt-2 pt-2 border-t border-slate-700/60">
                    <div className="text-[10px] text-slate-400 uppercase font-bold mb-1 flex items-center justify-between">
                      <span>Operaris de Colla ({selectedFeina.operaris_assignats.filter((op) => !op.es_cap_de_colla).length})</span>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {selectedFeina.operaris_assignats.filter((op) => !op.es_cap_de_colla).map((m) => (
                        <span key={m.id} className="text-[10px] px-2 py-0.5 rounded bg-slate-700 text-slate-200">
                          {m.nom} {m.cognoms ? m.cognoms[0] + "." : ""}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* Informació de Materials de Picking i Eines */}
              {selectedFeina.linies_picking && selectedFeina.linies_picking.length > 0 && (
                <div className="p-2.5 bg-slate-800/80 rounded-lg border border-slate-700 mt-2">
                  <div className="text-[10px] text-slate-400 uppercase font-bold flex items-center justify-between mb-1">
                    <span className="flex items-center gap-1">
                      <Package className="w-3 h-3 text-emerald-400" />
                      <span>Material Assignat (Picking)</span>
                    </span>
                    <span className="text-emerald-400 font-mono font-bold">
                      {selectedFeina.linies_picking.length} {selectedFeina.linies_picking.length === 1 ? "art." : "arts."}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-300 space-y-0.5">
                    {selectedFeina.linies_picking.slice(0, 3).map((l, i) => (
                      <div key={i} className="truncate">
                        • <span className="text-emerald-300 font-mono">[{l.referencia_inventari || "REF"}]</span> {l.article_nom} ({l.quantitat_prevista} {l.unitat_mesura})
                      </div>
                    ))}
                    {selectedFeina.linies_picking.length > 3 && (
                      <div className="text-[10px] text-slate-400 italic">
                        +{selectedFeina.linies_picking.length - 3} més a la fulla 360°...
                      </div>
                    )}
                  </div>
                </div>
              )}

              {selectedFeina.eines && selectedFeina.eines.length > 0 && (
                <div className="p-2.5 bg-slate-800/80 rounded-lg border border-slate-700 mt-2">
                  <div className="text-[10px] text-slate-400 uppercase font-bold flex items-center justify-between mb-1">
                    <span className="flex items-center gap-1">
                      <Wrench className="w-3 h-3 text-blue-400" />
                      <span>Eines en Custòdia</span>
                    </span>
                    <span className="text-blue-400 font-mono font-bold">
                      {selectedFeina.eines.length} {selectedFeina.eines.length === 1 ? "eina" : "eines"}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-300 space-y-0.5">
                    {selectedFeina.eines.slice(0, 3).map((e, i) => (
                      <div key={i} className="truncate">
                        • {e.nom} <span className="text-slate-400 font-mono">({e.numero_serie})</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Botons d'acció ràpida: Fulla 360 i Editar */}
              {(onOpenFulla360 || onEditFeina) && (
                <div className="flex gap-2 pt-2 border-t border-slate-800">
                  {onOpenFulla360 && (
                    <button
                      type="button"
                      onClick={() => onOpenFulla360(selectedFeina)}
                      className="flex-1 py-1.5 px-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold text-center transition-colors flex items-center justify-center gap-1 cursor-pointer"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      <span>Fulla 360°</span>
                    </button>
                  )}
                  {onEditFeina && (
                    <button
                      type="button"
                      onClick={() => onEditFeina(selectedFeina.id)}
                      className="flex-1 py-1.5 px-2 rounded-lg bg-slate-700 hover:bg-slate-600 text-white text-[11px] font-bold text-center transition-colors flex items-center justify-center gap-1 cursor-pointer"
                    >
                      <span>Editar OT</span>
                    </button>
                  )}
                </div>
              )}

              {/* Reassignació Ràpida Drop & Go des del Popover */}
              <div className="pt-2 border-t border-slate-800">
                <label className="text-[10px] text-slate-400 uppercase font-bold block mb-1">
                  Reassignar Feina a un altre Operari:
                </label>
                <select
                  defaultValue=""
                  onChange={async (e) => {
                    const newOpId = e.target.value;
                    if (newOpId) {
                      await onDropAssignment(selectedFeina.id, selectedFeina.versio, newOpId);
                      focusOperari(newOpId);
                    }
                  }}
                  className="w-full text-xs bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-white font-medium focus:ring-2 focus:ring-emerald-500 outline-none cursor-pointer"
                >
                  <option value="" disabled>
                    Tria una colla d'operaris...
                  </option>
                  {operaris.map((op) => (
                    <option key={op.id} value={op.id}>
                      {op.nom} {op.cognoms || ""} ({op.rol})
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}

        {/* 4. Popover Flotant d'Operari Seleccionat (Actual PWA + Sortida + Arribada) */}
        {selectedOperari && !selectedFeina && (
          <div className="absolute top-16 right-3 z-40 w-80 max-h-[calc(100%-80px)] overflow-y-auto bg-slate-900/95 backdrop-blur border border-slate-700 rounded-xl p-4 shadow-2xl text-white">
            <div className="flex items-start justify-between pb-2 mb-2.5 border-b border-slate-800">
              <div className="flex items-center gap-2">
                <div className="w-8 h-8 rounded-full bg-blue-500/20 text-blue-400 font-bold text-sm flex items-center justify-center border border-blue-500/30">
                  {selectedOperari.nom[0]}
                  {selectedOperari.cognoms ? selectedOperari.cognoms[0] : ""}
                </div>
                <div>
                  <h3 className="text-xs font-bold leading-tight">
                    {selectedOperari.nom} {selectedOperari.cognoms}
                  </h3>
                  <span className="text-[10px] text-blue-400 font-mono">
                    {selectedOperari.rol} • {selectedOperari.jornada_activa ? "Torn Actiu" : selectedOperari.estat}
                  </span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedOperariId(null);
                  if (onSelectOperari) onSelectOperari(null);
                }}
                className="p-1 text-slate-400 hover:text-white rounded"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2 text-xs">
              {/* 1. Posició Actual (Tracking PWA) */}
              <div className="p-2.5 rounded-lg bg-slate-800/85 border border-slate-700">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[10px] text-slate-300 uppercase font-bold flex items-center gap-1">
                    <Radio
                      className={`w-3 h-3 ${
                        isGpsLive(selectedOperari.posicio_actualitzada_at, 5)
                          ? "text-emerald-400 animate-pulse"
                          : "text-blue-400"
                      }`}
                    />
                    <span>Posició Actual (PWA)</span>
                  </span>
                  {isGpsLive(selectedOperari.posicio_actualitzada_at, 5) && (
                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[9px] font-bold">
                      EN DIRECTE
                    </span>
                  )}
                </div>
                {hasValidGps(selectedOperari.latitud, selectedOperari.longitud) ? (
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          focusPoint(Number(selectedOperari.latitud), Number(selectedOperari.longitud), 16)
                        }
                        className="font-mono text-[11px] text-emerald-400 font-bold hover:underline"
                      >
                        {Number(selectedOperari.latitud).toFixed(5)}°N,{" "}
                        {Number(selectedOperari.longitud).toFixed(5)}°E
                      </button>
                      <a
                        href={`https://www.openstreetmap.org/?mlat=${Number(selectedOperari.latitud)}&mlon=${Number(selectedOperari.longitud)}#map=16/${Number(selectedOperari.latitud)}/${Number(selectedOperari.longitud)}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-slate-400 hover:text-white"
                        title="Obrir a OpenStreetMap"
                      >
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {formatOrigenGps(selectedOperari.posicio_origen)}
                      {selectedOperari.posicio_precisio_m != null
                        ? ` · ±${Math.round(Number(selectedOperari.posicio_precisio_m))}m`
                        : ""}
                      {selectedOperari.posicio_actualitzada_at
                        ? ` · ${formatDataHoraCurta(selectedOperari.posicio_actualitzada_at)}`
                        : ""}
                    </div>
                  </div>
                ) : (
                  <div className="text-[11px] text-amber-400">
                    Sense senyal GPS encara (pendent de connexió PWA o fitxatge).
                  </div>
                )}
              </div>

              {/* 2. Posició Sortida */}
              <div className="p-2.5 rounded-lg bg-teal-950/40 border border-teal-700/50">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[10px] text-teal-300 uppercase font-bold flex items-center gap-1">
                    <Play className="w-3 h-3" />
                    <span>Posició Sortida</span>
                  </span>
                  {selectedOperari.posicio_sortida?.timestamp && (
                    <span className="text-[10px] font-mono text-teal-200/80">
                      {formatHoraCurta(selectedOperari.posicio_sortida.timestamp)}
                    </span>
                  )}
                </div>
                {selectedOperari.posicio_sortida &&
                hasValidGps(
                  selectedOperari.posicio_sortida.latitud,
                  selectedOperari.posicio_sortida.longitud
                ) ? (
                  <div className="space-y-0.5">
                    <button
                      type="button"
                      onClick={() =>
                        focusPoint(
                          Number(selectedOperari.posicio_sortida!.latitud),
                          Number(selectedOperari.posicio_sortida!.longitud),
                          16
                        )
                      }
                      className="font-mono text-[11px] text-teal-300 font-bold hover:underline"
                    >
                      {Number(selectedOperari.posicio_sortida.latitud).toFixed(5)}°N,{" "}
                      {Number(selectedOperari.posicio_sortida.longitud).toFixed(5)}°E
                    </button>
                    <div className="text-[10px] text-slate-300">
                      {selectedOperari.posicio_sortida.etiqueta}
                    </div>
                  </div>
                ) : (
                  <div className="text-[11px] text-slate-400">
                    Sense registre de sortida (pendent de fitxatge d&apos;entrada o iniciar trajecte).
                  </div>
                )}
              </div>

              {/* 3. Posició Arribada */}
              <div className="p-2.5 rounded-lg bg-amber-950/35 border border-amber-700/50">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[10px] text-amber-300 uppercase font-bold flex items-center gap-1">
                    <Flag className="w-3 h-3" />
                    <span>Posició Arribada</span>
                  </span>
                  {selectedOperari.posicio_arribada?.timestamp && (
                    <span className="text-[10px] font-mono text-amber-200/80">
                      {formatHoraCurta(selectedOperari.posicio_arribada.timestamp)}
                    </span>
                  )}
                </div>
                {selectedOperari.posicio_arribada &&
                hasValidGps(
                  selectedOperari.posicio_arribada.latitud,
                  selectedOperari.posicio_arribada.longitud
                ) ? (
                  <div className="space-y-0.5">
                    <button
                      type="button"
                      onClick={() =>
                        focusPoint(
                          Number(selectedOperari.posicio_arribada!.latitud),
                          Number(selectedOperari.posicio_arribada!.longitud),
                          16
                        )
                      }
                      className="font-mono text-[11px] text-amber-300 font-bold hover:underline"
                    >
                      {Number(selectedOperari.posicio_arribada.latitud).toFixed(5)}°N,{" "}
                      {Number(selectedOperari.posicio_arribada.longitud).toFixed(5)}°E
                    </button>
                    <div className="text-[10px] text-slate-300">
                      {selectedOperari.posicio_arribada.etiqueta}
                    </div>
                  </div>
                ) : (
                  <div className="text-[11px] text-slate-400">
                    Sense registre d&apos;arribada (pendent d&apos;arribar a obra o tancar torn).
                  </div>
                )}
              </div>

              {selectedOperari.telefon && (
                <div className="flex items-center gap-2 text-slate-300 pt-1">
                  <Phone className="w-3.5 h-3.5 text-emerald-400" />
                  <a href={`tel:${selectedOperari.telefon}`} className="hover:underline">
                    {selectedOperari.telefon}
                  </a>
                </div>
              )}

              <div className="pt-2 border-t border-slate-800">
                <div className="flex items-center justify-between text-[11px] mb-1">
                  <span className="text-slate-400 font-bold">Feines Actives Assignades:</span>
                  <span className="font-mono text-emerald-400 font-bold">
                    {feines.filter((f) => isOperariAssignedToFeina(f, selectedOperari.id)).length}
                  </span>
                </div>
                <div className="max-h-32 overflow-y-auto space-y-1 pr-1">
                  {feines
                    .filter((f) => isOperariAssignedToFeina(f, selectedOperari.id))
                    .map((af) => (
                      <div
                        key={af.id}
                        onClick={() => focusFeina(af.id)}
                        className="p-1.5 bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700 rounded text-[11px] flex items-center justify-between cursor-pointer transition-colors"
                      >
                        <span className="font-mono text-emerald-400 font-bold">{af.codi}</span>
                        <span className="truncate max-w-[140px] text-slate-300">{af.titol}</span>
                        <span className="text-[9px] font-mono px-1 py-0.2 rounded bg-slate-700 text-slate-300">
                          {af.cap_de_colla_id === selectedOperari.id ? "CAP" : "COLLA"}
                        </span>
                      </div>
                    ))}
                  {feines.filter((f) => isOperariAssignedToFeina(f, selectedOperari.id)).length === 0 && (
                    <div className="text-[10px] text-slate-500 py-1 text-center">
                      Cap feina assignada actualment.
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Atribució cartogràfica discreta a la cantonada inferior */}
        <div className="absolute bottom-2 right-3 z-20 text-[9px] text-slate-400/70 bg-slate-950/70 px-2 py-0.5 rounded backdrop-blur pointer-events-none border border-slate-800/40">
          {modeVisor === "SAT" ? "© ESRI World Imagery" : "© OpenStreetMap contributors"}
        </div>
      </div>
    </div>
  );
}
