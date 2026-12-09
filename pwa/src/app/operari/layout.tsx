"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Briefcase,
  Package,
  Truck,
  Layers,
  Receipt,
  AlertTriangle,
  Sun,
  Moon,
  Bell,
  Volume2,
  QrCode,
  Camera,
  Navigation,
  LogOut,
  Clock,
} from "lucide-react";
import CopilotWidget from "@/components/CopilotWidget";
import NotificationCenter from "@/components/operari/NotificationCenter";
import ControlHorariBar from "@/components/operari/ControlHorariBar";
import { apiFetch, setAuthToken } from "@/lib/api";
import { ACTIVE_OT_EVENT, getActiveOrdreId } from "@/lib/active-ot";
import { calcularDistanciaMetres } from "@/lib/geo";
import {
  EstatTrackingGPS,
  PosicioGPSCapturada,
  drenarPosicioPendentOffline,
  enviarPosicioGpsAlServidor,
  esCoordenadaGPSValida,
  obtenirPosicioGPSResilient,
} from "@/lib/gps-tracking";

export default function OperariLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const normalizedPathname = (pathname || "").replace(/\/+$/, "") || "/";
  const isLoginPage =
    !pathname ||
    normalizedPathname === "/operari/login" ||
    normalizedPathname.startsWith("/operari/login/") ||
    normalizedPathname === "/login" ||
    normalizedPathname.startsWith("/login/");
  const isIdentificacioPage =
    normalizedPathname === "/operari/identificacio" ||
    normalizedPathname.startsWith("/operari/identificacio/");

  // Gestió de Dark / Light Mode (Mandat de la Constitució i el disseny de la PWA)
  const [isDark, setIsDark] = useState<boolean>(false);
  const [campanaActiva, setCampanaActiva] = useState<boolean>(false);
  const [estatGps, setEstatGps] = useState<EstatTrackingGPS>("CERCAR");
  const [ultimGps, setUltimGps] = useState<PosicioGPSCapturada | null>(null);
  const [forcantGps, setForcantGps] = useState<boolean>(false);
  const [nomOperari, setNomOperari] = useState<string>("");
  const [pwaMode, setPwaMode] = useState<"LOADING" | "FULL" | "FITXATGE_ONLY" | "DENIED">("LOADING");
  const [accesDenegatMotiu, setAccesDenegatMotiu] = useState<string | null>(null);
  const [activeOrdreId, setActiveOrdreIdState] = useState<string>("");

  // Sincronitzar l'OT activa per als enllaços de la barra inferior
  useEffect(() => {
    if (isLoginPage || typeof window === "undefined") return;
    const syncActiveOt = () => setActiveOrdreIdState(getActiveOrdreId());
    syncActiveOt();
    window.addEventListener(ACTIVE_OT_EVENT, syncActiveOt);
    return () => window.removeEventListener(ACTIVE_OT_EVENT, syncActiveOt);
  }, [isLoginPage, pathname]);

  // Carregar nom real i mode d'accés PWA (FULL vs FITXATGE_ONLY vs DENIED)
  useEffect(() => {
    if (isLoginPage || typeof window === "undefined") {
      setPwaMode("FULL");
      return;
    }
    let resolvedLocally = false;
    try {
      const rawUser = localStorage.getItem("sevalor_user");
      if (rawUser) {
        const parsed = JSON.parse(rawUser);
        const nomLocal = `${parsed?.nom || ""} ${parsed?.cognoms || ""}`.trim();
        if (nomLocal) setNomOperari(nomLocal);
        const rolLocal = String(parsed?.rol || "").toUpperCase();
        if (["SECRETARIA", "COMPTABILITAT"].includes(rolLocal)) {
          setPwaMode("DENIED");
          setAccesDenegatMotiu("El teu rol d'oficina no té accés a la PWA de camp (/operari).");
          return;
        }
        if (parsed?.pwa_mode === "FITXATGE_ONLY") {
          setPwaMode("FITXATGE_ONLY");
          resolvedLocally = true;
        } else if (parsed?.pwa_mode === "FULL") {
          setPwaMode("FULL");
          resolvedLocally = true;
        } else if (rolLocal === "OPERARI") {
          setPwaMode("FITXATGE_ONLY");
          resolvedLocally = true;
        } else if (rolLocal === "CAP_DE_COLLA") {
          setPwaMode("FULL");
          resolvedLocally = true;
        }
      }
    } catch {
      // Ignorar errors de parseig
    }

    if (navigator.onLine) {
      apiFetch<{
        nom?: string;
        cognoms?: string;
        nom_complet?: string;
        nif?: string;
        rol?: string;
        operari_id?: string;
        pwa_mode?: "FULL" | "FITXATGE_ONLY";
        effective_role?: string;
      }>("/operari/identificacio")
        .then((info) => {
          const mode = info?.pwa_mode === "FITXATGE_ONLY" ? "FITXATGE_ONLY" : "FULL";
          setPwaMode(mode);
          setAccesDenegatMotiu(null);
          const nomComplet =
            (info?.nom_complet || `${info?.nom || ""} ${info?.cognoms || ""}`).trim();
          if (nomComplet) {
            setNomOperari(nomComplet);
            try {
              const prev = JSON.parse(localStorage.getItem("sevalor_user") || "{}");
              localStorage.setItem(
                "sevalor_user",
                JSON.stringify({
                  ...prev,
                  id: info?.operari_id || prev?.id,
                  nom: info?.nom || prev?.nom,
                  cognoms: info?.cognoms ?? prev?.cognoms,
                  nif: info?.nif || prev?.nif,
                  rol: info?.rol || prev?.rol,
                  pwa_mode: mode,
                  effective_role: info?.effective_role || prev?.effective_role,
                })
              );
            } catch {
              // Ignorar
            }
          }
        })
        .catch((err: unknown) => {
          const msg = err instanceof Error ? err.message : "";
          if (msg.includes("403") || msg.toLowerCase().includes("denegat") || msg.toLowerCase().includes("ordre de treball")) {
            setPwaMode("DENIED");
            setAccesDenegatMotiu(msg || "No tens permís per accedir a la PWA de camp.");
          } else if (!resolvedLocally) {
            setPwaMode("FULL");
          }
        });
    } else if (!resolvedLocally) {
      setPwaMode("FULL");
    }
  }, [isLoginPage]);

  useEffect(() => {
    const savedTheme = localStorage.getItem("sevalor_theme");
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    if (savedTheme === "dark" || (!savedTheme && prefersDark)) {
      setIsDark(true);
      document.documentElement.classList.add("dark");
    } else {
      setIsDark(false);
      document.documentElement.classList.remove("dark");
    }
  }, []);

  // Spec 019: Autolock per inactivitat (30 min) o segon pla (>5 min)
  useEffect(() => {
    if (isLoginPage || typeof window === "undefined") return;

    const INACTIVITY_MS = 30 * 60 * 1000;
    const BACKGROUND_MS = 5 * 60 * 1000;
    let hiddenTimestamp: number | null = null;

    const triggerLock = () => {
      try {
        sessionStorage.removeItem("sevalor_session_pin");
        setAuthToken("");
        document.cookie = "sevalor_access_token=; path=/; max-age=0; SameSite=Lax";
      } catch {
        // Ignorar errors de neteja
      }
      router.replace("/operari/login?locked=1");
    };

    let inactivityTimer = window.setTimeout(triggerLock, INACTIVITY_MS);
    const resetInactivity = () => {
      window.clearTimeout(inactivityTimer);
      inactivityTimer = window.setTimeout(triggerLock, INACTIVITY_MS);
    };

    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        hiddenTimestamp = Date.now();
      } else if (document.visibilityState === "visible") {
        if (hiddenTimestamp && Date.now() - hiddenTimestamp >= BACKGROUND_MS) {
          triggerLock();
          return;
        }
        hiddenTimestamp = null;
        resetInactivity();
      }
    };

    const events = ["pointerdown", "keydown", "touchstart", "scroll"] as const;
    events.forEach((ev) => window.addEventListener(ev, resetInactivity, { passive: true }));
    document.addEventListener("visibilitychange", handleVisibility);

    return () => {
      window.clearTimeout(inactivityTimer);
      events.forEach((ev) => window.removeEventListener(ev, resetInactivity));
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [isLoginPage, router]);

  // Telemetria GPS real contínua de l'operari (watchPosition + fallback + buffer offline)
  useEffect(() => {
    if (isLoginPage || typeof window === "undefined") return;
    if (!navigator.geolocation) {
      setEstatGps("NO_SUPORTAT");
      return;
    }

    let cancelled = false;
    let watchId: number | null = null;
    let lastSentPos: PosicioGPSCapturada | null = null;
    let lastSentAt = 0;

    const MIN_INTERVAL_MS = 25000;
    const MIN_DISTANCE_M = 20;

    const processarPosicio = async (pos: PosicioGPSCapturada, force = false) => {
      if (cancelled) return;
      if (!esCoordenadaGPSValida(pos.latitud, pos.longitud)) return;

      const now = Date.now();
      const elapsed = now - lastSentAt;
      const dist = lastSentPos
        ? calcularDistanciaMetres(
            lastSentPos.latitud,
            lastSentPos.longitud,
            pos.latitud,
            pos.longitud
          )
        : Infinity;

      setUltimGps(pos);

      if (!force && lastSentPos && elapsed < MIN_INTERVAL_MS && dist < MIN_DISTANCE_M) {
        return;
      }

      lastSentPos = pos;
      lastSentAt = now;
      const ok = await enviarPosicioGpsAlServidor(pos);
      if (!cancelled) {
        setEstatGps(ok ? "ACTIU" : navigator.onLine ? "SENSE_SENYAL" : "OFFLINE_DESAT");
      }
    };

    const capturarIEnviarResilient = async (force = false) => {
      if (cancelled || document.visibilityState !== "visible") return;
      try {
        const pos = await obtenirPosicioGPSResilient({ maximumAgeMs: force ? 0 : 15000 });
        await processarPosicio(pos, force);
      } catch (err: unknown) {
        if (cancelled) return;
        const msg = err instanceof Error ? err.message : "";
        setEstatGps(msg.toLowerCase().includes("denegat") ? "DENEGAT" : "SENSE_SENYAL");
      }
    };

    const iniciarWatch = (highAccuracy: boolean) => {
      if (watchId !== null) {
        navigator.geolocation.clearWatch(watchId);
        watchId = null;
      }
      watchId = navigator.geolocation.watchPosition(
        (geo) => {
          const lat = geo.coords.latitude;
          const lng = geo.coords.longitude;
          if (!esCoordenadaGPSValida(lat, lng)) return;
          const acc =
            typeof geo.coords.accuracy === "number" && Number.isFinite(geo.coords.accuracy)
              ? Math.round(geo.coords.accuracy * 100) / 100
              : undefined;
          void processarPosicio({
            latitud: Math.round(lat * 1e6) / 1e6,
            longitud: Math.round(lng * 1e6) / 1e6,
            precisio_m: acc,
            timestamp: geo.timestamp || Date.now(),
          });
        },
        (err) => {
          if (cancelled) return;
          if (err.code === 1) {
            setEstatGps("DENEGAT");
            return;
          }
          if (highAccuracy) {
            iniciarWatch(false);
          } else {
            setEstatGps("SENSE_SENYAL");
          }
        },
        {
          enableHighAccuracy: highAccuracy,
          timeout: highAccuracy ? 12000 : 15000,
          maximumAge: highAccuracy ? 10000 : 30000,
        }
      );
    };

    void drenarPosicioPendentOffline();
    void capturarIEnviarResilient(true);
    iniciarWatch(true);

    const heartbeat = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void capturarIEnviarResilient(false);
      }
    }, 30000);

    const handleOnline = () => {
      void drenarPosicioPendentOffline().then(() => capturarIEnviarResilient(true));
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void capturarIEnviarResilient(true);
      }
    };

    window.addEventListener("online", handleOnline);
    document.addEventListener("visibilitychange", handleVisibility);

    return () => {
      cancelled = true;
      window.clearInterval(heartbeat);
      if (watchId !== null) {
        navigator.geolocation.clearWatch(watchId);
      }
      window.removeEventListener("online", handleOnline);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [isLoginPage]);

  const handleForcarGps = async () => {
    if (forcantGps) return;
    setForcantGps(true);
    setEstatGps("CERCAR");
    try {
      const pos = await obtenirPosicioGPSResilient({ maximumAgeMs: 0 });
      setUltimGps(pos);
      const ok = await enviarPosicioGpsAlServidor(pos);
      setEstatGps(ok ? "ACTIU" : navigator.onLine ? "SENSE_SENYAL" : "OFFLINE_DESAT");
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "";
      setEstatGps(msg.toLowerCase().includes("denegat") ? "DENEGAT" : "SENSE_SENYAL");
    } finally {
      setForcantGps(false);
    }
  };

  // Evitar que arrossegar fitxers al navegador provoqui navegació a file:/// (Error de seguretat navegador)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleGlobalDragOver = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
    };
    const handleGlobalDrop = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("dragover", handleGlobalDragOver);
    window.addEventListener("drop", handleGlobalDrop);
    return () => {
      window.removeEventListener("dragover", handleGlobalDragOver);
      window.removeEventListener("drop", handleGlobalDrop);
    };
  }, []);

  const toggleTheme = () => {
    if (isDark) {
      document.documentElement.classList.remove("dark");
      localStorage.setItem("sevalor_theme", "light");
      setIsDark(false);
    } else {
      document.documentElement.classList.add("dark");
      localStorage.setItem("sevalor_theme", "dark");
      setIsDark(true);
    }
  };

  // So acústic de la campana (Spec 013 RF-04 / Spec 016 RF-01)
  const handleCampanaClick = () => {
    setCampanaActiva(!campanaActiva);
    try {
      const ctx = new (window.AudioContext || (window as any).webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(880, ctx.currentTime); // 880 Hz
      gain.gain.setValueAtTime(0.3, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.4);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.4);
    } catch {
      // Ignorar si el navegador bloqueja l'àudio context
    }
  };

  const otSuffix = activeOrdreId ? `?ordre_id=${encodeURIComponent(activeOrdreId)}` : "";

  const navItems = [
    { label: "Feines", href: "/operari/feines", matchHref: "/operari/feines", icon: Briefcase, materialIcon: "assignment" },
    { label: "Càmera", href: "/operari/camera", matchHref: "/operari/camera", icon: Camera, materialIcon: "photo_camera" },
    { label: "Material", href: `/operari/material${otSuffix}`, matchHref: "/operari/material", icon: Package, materialIcon: "inventory_2" },
    { label: "Vehicles", href: `/operari/vehicles${otSuffix}`, matchHref: "/operari/vehicles", icon: Truck, materialIcon: "local_shipping" },
    { label: "Plànols", href: `/operari/planols${otSuffix}`, matchHref: "/operari/planols", icon: Layers, materialIcon: "map" },
    { label: "ID/CAE", href: "/operari/identificacio", matchHref: "/operari/identificacio", icon: QrCode, materialIcon: "qr_code_2" },
    { label: "Tiquets", href: `/operari/tiquets${otSuffix}`, matchHref: "/operari/tiquets", icon: Receipt, materialIcon: "receipt_long" },
    { label: "SOS", href: `/operari/incidencies${otSuffix}`, matchHref: "/operari/incidencies", icon: AlertTriangle, materialIcon: "report_problem", isSos: true },
  ];

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-surface-container-low dark:bg-slate-950 text-on-surface dark:text-slate-100 font-sans transition-colors duration-200 antialiased">
      <main className="w-full max-w-md mx-auto min-h-screen overflow-x-hidden bg-surface dark:bg-slate-900 shadow-2xl flex flex-col relative pb-20">
        {/* Top Utility / App Bar Stitch Soft-Industrial (Exclòs a login) */}
        {!isLoginPage && (
          <header className="sticky top-0 z-30 bg-primary text-white px-3 py-2 flex items-center justify-between gap-2 shadow-md border-b border-white/10">
            <div className="flex items-center gap-2 min-w-0 flex-1">
              <div className="w-7 h-7 rounded-lg bg-secondary-container text-white flex items-center justify-center shadow-sm shrink-0">
                <span className="material-symbols-outlined text-base" style={{ fontVariationSettings: "'FILL' 1" }}>
                  agriculture
                </span>
              </div>
              <div className="flex flex-col min-w-0">
                <span
                  data-testid="header-operari-nom"
                  className="text-xs font-extrabold tracking-tight leading-tight text-white truncate"
                >
                  {nomOperari || "Sevalor"}
                </span>
                <span className="text-[9px] font-mono tracking-wider uppercase text-on-primary-container/90 leading-none mt-0.5 truncate">
                  {nomOperari ? "Sevalor PWA" : "SEVALOR PWA v4.0"}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={handleForcarGps}
                disabled={forcantGps}
                aria-label="Estat del tracking GPS"
                className={`px-2 py-1 rounded-lg flex items-center gap-1 text-[10px] font-bold transition-colors border ${
                  estatGps === "ACTIU"
                    ? "bg-emerald-500/20 border-emerald-300/40 text-emerald-100 hover:bg-emerald-500/30"
                    : estatGps === "OFFLINE_DESAT" || estatGps === "CERCAR"
                    ? "bg-amber-500/25 border-amber-300/40 text-amber-100 hover:bg-amber-500/35"
                    : "bg-red-500/25 border-red-300/50 text-red-100 hover:bg-red-500/35"
                }`}
                title={
                  ultimGps
                    ? `Tracking GPS actiu (${ultimGps.latitud.toFixed(4)}, ${ultimGps.longitud.toFixed(4)}${ultimGps.precisio_m ? ` ±${Math.round(ultimGps.precisio_m)}m` : ""}) · Prem per actualitzar`
                    : estatGps === "DENEGAT"
                    ? "Permís GPS denegat al navegador · Prem per reintentar"
                    : "Cercant posició GPS real · Prem per actualitzar"
                }
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                    estatGps === "ACTIU"
                      ? "bg-emerald-300 animate-pulse"
                      : estatGps === "CERCAR" || estatGps === "OFFLINE_DESAT"
                      ? "bg-amber-300 animate-pulse"
                      : "bg-red-300"
                  }`}
                />
                <Navigation className="w-3 h-3 shrink-0" />
                <span className="hidden xs:inline">
                  {estatGps === "ACTIU"
                    ? "GPS"
                    : estatGps === "OFFLINE_DESAT"
                    ? "Off"
                    : estatGps === "CERCAR"
                    ? "..."
                    : "No GPS"}
                </span>
              </button>

              {pwaMode === "FULL" && (
                <button
                  onClick={handleCampanaClick}
                  aria-label="Campana acústica d'incidències"
                  className={`p-1.5 rounded-lg flex items-center gap-0.5 transition-colors ${
                    campanaActiva
                      ? "bg-error text-white animate-pulse shadow-sm"
                      : "bg-white/10 hover:bg-white/20 text-white/80"
                  }`}
                  title="Campana d'Incidències Acústica (Spec 013 RF-04 / Spec 016 RF-01)"
                >
                  <Bell className="w-3.5 h-3.5" />
                  <Volume2 className="w-3 h-3 hidden sm:inline" />
                </button>
              )}

              <button
                onClick={toggleTheme}
                aria-label={isDark ? "Canviar a mode clar" : "Canviar a mode fosc"}
                className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white/90 transition-colors flex items-center gap-1"
                title="Commutar Mode Clar / Fosc"
              >
                {isDark ? (
                  <Sun className="w-4 h-4 text-amber-300" />
                ) : (
                  <Moon className="w-4 h-4 text-sky-200" />
                )}
              </button>
            </div>
          </header>
        )}

        {/* Notificacions Offline/Sync */}
        <NotificationCenter />

        {/* Barra de Control Horari en Viu (FR-004) */}
        {!isLoginPage && pwaMode !== "DENIED" && pwaMode !== "LOADING" && (
          <ControlHorariBar fitxatgeOnly={pwaMode === "FITXATGE_ONLY"} />
        )}

        {/* Contingut de la Pàgina amb control de rol/accés PWA */}
        <div className="flex-1 flex flex-col min-w-0 w-full">
          {!isLoginPage && pwaMode === "LOADING" ? (
            <div className="flex-1 flex flex-col items-center justify-center p-6 text-center gap-2 text-xs text-on-surface-variant">
              <Clock className="w-6 h-6 animate-pulse text-primary" />
              <span>Comprovant permisos d&apos;accés...</span>
            </div>
          ) : !isLoginPage && pwaMode === "DENIED" ? (
            <div className="flex-1 flex flex-col items-center justify-center p-6 text-center gap-4">
              <div className="w-12 h-12 rounded-2xl bg-error/10 text-error flex items-center justify-center font-bold text-lg">
                403
              </div>
              <div className="space-y-1 max-w-xs">
                <h2 className="text-base font-bold text-on-surface">
                  Accés restringit a la PWA de camp
                </h2>
                <p className="text-xs text-on-surface-variant">
                  {accesDenegatMotiu ||
                    "Només els operaris, caps de colla o usuaris amb una Ordre de Treball activa assignada poden accedir-hi."}
                </p>
              </div>
              <Link
                href="/operari/login"
                className="px-4 py-2 rounded-lg bg-primary text-on-primary text-xs font-bold"
              >
                Tornar a l&apos;inici de sessió
              </Link>
            </div>
          ) : !isLoginPage &&
            pwaMode === "FITXATGE_ONLY" &&
            !isIdentificacioPage ? (
            <div className="flex-1 flex flex-col items-center justify-center p-6 text-center gap-4">
              <div className="p-5 rounded-2xl bg-surface-container-lowest dark:bg-slate-900 border border-outline-variant/25 dark:border-slate-800 shadow-sm max-w-sm w-full space-y-3">
                <div className="w-11 h-11 rounded-2xl bg-primary/10 text-primary mx-auto flex items-center justify-center">
                  <Clock className="w-5 h-5" />
                </div>
                <h2 className="text-base font-bold text-on-surface dark:text-white">
                  Mode Fitxatge de Jornada
                </h2>
                <p className="text-xs text-on-surface-variant dark:text-slate-400 leading-relaxed">
                  Amb el rol d&apos;operari (dins d&apos;una quadrilla o sense tasca assignada directament) tens accés exclusiu a registrar l&apos;hora d&apos;inici i final de la teva jornada laboral amb la barra superior i a mostrar el teu Carnet CAE (QR).
                </p>
                <div className="pt-1 flex flex-wrap justify-center gap-2">
                  <Link
                    href="/operari/identificacio"
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-primary text-on-primary text-xs font-semibold shadow-sm hover:opacity-90 transition-opacity"
                  >
                    <QrCode className="w-3.5 h-3.5" />
                    <span>Carnet CAE (QR)</span>
                  </Link>
                  <Link
                    href="/operari/login"
                    onClick={() => {
                      try {
                        sessionStorage.removeItem("sevalor_session_pin");
                        localStorage.removeItem("sevalor_jornada_activa");
                        localStorage.removeItem("sevalor_cae_cache");
                        setAuthToken("");
                        document.cookie = "sevalor_access_token=; path=/; max-age=0; SameSite=Lax";
                      } catch {
                        // Ignorar
                      }
                    }}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-outline-variant/40 text-on-surface-variant dark:text-slate-300 text-xs font-semibold"
                  >
                    <LogOut className="w-3.5 h-3.5" />
                    <span>Sortir</span>
                  </Link>
                </div>
              </div>
            </div>
          ) : (
            children
          )}
        </div>

        {/* Barra de navegació inferior mòbil — mode FITXATGE_ONLY (Fitxatge + Carnet CAE QR) */}
        {!isLoginPage && pwaMode === "FITXATGE_ONLY" && (
          <nav
            aria-label="Navegació de fitxatge i identificació"
            className="fixed bottom-0 left-1/2 -translate-x-1/2 w-full max-w-md h-16 bg-surface-container-lowest/95 dark:bg-slate-900/95 backdrop-blur-md border-t border-outline-variant/25 dark:border-slate-800 px-4 pb-safe grid grid-cols-2 gap-2 items-center z-40 shadow-[0_-4px_20px_rgba(2,36,72,0.06)]"
          >
            <Link
              href="/operari/feines"
              data-testid="footer-nav-fitxatge"
              className={`flex items-center justify-center gap-2 h-11 rounded-xl text-xs font-bold transition-all ${
                !isIdentificacioPage
                  ? "bg-primary/10 text-primary dark:text-sky-300"
                  : "text-on-surface-variant dark:text-slate-400 hover:text-primary"
              }`}
            >
              <Clock className="w-4 h-4 shrink-0" />
              <span>Fitxatge</span>
            </Link>
            <Link
              href="/operari/identificacio"
              data-testid="footer-nav-identificacio"
              className={`flex items-center justify-center gap-2 h-11 rounded-xl text-xs font-bold transition-all ${
                isIdentificacioPage
                  ? "bg-primary/10 text-primary dark:text-sky-300"
                  : "text-on-surface-variant dark:text-slate-400 hover:text-primary"
              }`}
            >
              <QrCode className="w-4 h-4 shrink-0" />
              <span>Carnet QR</span>
            </Link>
          </nav>
        )}

        {/* Barra de navegació inferior mòbil — només en mode FULL (Cap de Colla / Operari sol / OT activa) */}
        {!isLoginPage && pwaMode === "FULL" && (
          <nav
            aria-label="Navegació principal de l'operari"
            className="fixed bottom-0 left-1/2 -translate-x-1/2 w-full max-w-md h-16 bg-surface-container-lowest/95 dark:bg-slate-900/95 backdrop-blur-md border-t border-outline-variant/25 dark:border-slate-800 px-1 pb-safe grid grid-cols-8 items-center z-40 shadow-[0_-4px_20px_rgba(2,36,72,0.06)]"
          >
            {navItems.map((item) => {
              const isActive =
                normalizedPathname === item.matchHref ||
                (item.matchHref !== "/operari/feines" && normalizedPathname.startsWith(item.matchHref));

              return (
                <Link
                  key={item.matchHref}
                  href={item.href}
                  aria-label={item.label}
                  title={item.label}
                  data-testid={`footer-nav-${item.matchHref.split("/").pop()}`}
                  className={`flex flex-col items-center justify-center h-12 rounded-xl transition-all relative ${
                    item.isSos
                      ? isActive
                        ? "text-error bg-error/10 scale-105"
                        : "text-error/85 hover:text-error hover:bg-error/5"
                      : isActive
                      ? "text-secondary bg-secondary-container/15"
                      : "text-on-surface-variant dark:text-slate-400 hover:text-primary dark:hover:text-slate-200"
                  }`}
                >
                  <span
                    className={`material-symbols-outlined text-[24px] leading-none ${
                      item.isSos ? "animate-pulse" : ""
                    }`}
                    style={
                      isActive || item.isSos
                        ? { fontVariationSettings: "'FILL' 1" }
                        : undefined
                    }
                  >
                    {item.materialIcon}
                  </span>
                  {isActive && !item.isSos && (
                    <span className="w-1.5 h-1.5 rounded-full bg-secondary-container mt-1" />
                  )}
                </Link>
              );
            })}
          </nav>
        )}
      </main>

      {!isLoginPage && pwaMode === "FULL" && <CopilotWidget isMobile={true} />}
    </div>
  );
}
