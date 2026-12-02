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
} from "lucide-react";
import CopilotWidget from "@/components/CopilotWidget";
import NotificationCenter from "@/components/operari/NotificationCenter";
import ControlHorariBar from "@/components/operari/ControlHorariBar";
import { setAuthToken } from "@/lib/api";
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
  const isLoginPage =
    !pathname ||
    pathname === "/operari/login" ||
    pathname.startsWith("/operari/login") ||
    pathname === "/login" ||
    pathname.startsWith("/login");

  // Gestió de Dark / Light Mode (Mandat de la Constitució i el disseny de la PWA)
  const [isDark, setIsDark] = useState<boolean>(false);
  const [campanaActiva, setCampanaActiva] = useState<boolean>(false);
  const [estatGps, setEstatGps] = useState<EstatTrackingGPS>("CERCAR");
  const [ultimGps, setUltimGps] = useState<PosicioGPSCapturada | null>(null);
  const [forcantGps, setForcantGps] = useState<boolean>(false);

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

  const navItems = [
    { label: "Feines", href: "/operari/feines", icon: Briefcase, materialIcon: "assignment" },
    { label: "Càmera", href: "/operari/camera", icon: Camera, materialIcon: "photo_camera" },
    { label: "Material", href: "/operari/material", icon: Package, materialIcon: "inventory_2" },
    { label: "Vehicles", href: "/operari/vehicles", icon: Truck, materialIcon: "local_shipping" },
    { label: "Plànols", href: "/operari/planols", icon: Layers, materialIcon: "map" },
    { label: "ID/CAE", href: "/operari/identificacio", icon: QrCode, materialIcon: "qr_code_2" },
    { label: "Tiquets", href: "/operari/tiquets", icon: Receipt, materialIcon: "receipt_long" },
    { label: "SOS", href: "/operari/incidencies", icon: AlertTriangle, materialIcon: "report_problem", isSos: true },
  ];

  return (
    <div className="min-h-screen bg-surface-container-low dark:bg-slate-950 text-on-surface dark:text-slate-100 select-none font-sans transition-colors duration-200 antialiased">
      <main className="max-w-md mx-auto min-h-screen bg-surface dark:bg-slate-900 shadow-2xl flex flex-col relative pb-24">
        {/* Top Utility / App Bar Stitch Soft-Industrial (Exclòs a login) */}
        {!isLoginPage && (
          <header className="sticky top-0 z-30 bg-primary text-white px-4 py-2.5 flex items-center justify-between shadow-md border-b border-white/10">
            <div className="flex items-center gap-2.5">
              <div className="w-7 h-7 rounded-lg bg-secondary-container text-white flex items-center justify-center shadow-sm">
                <span className="material-symbols-outlined text-base" style={{ fontVariationSettings: "'FILL' 1" }}>
                  agriculture
                </span>
              </div>
              <div className="flex flex-col">
                <span className="text-xs font-extrabold tracking-tight leading-none text-white">
                  Sevalor
                </span>
                <span className="text-[9px] font-mono tracking-widest uppercase text-on-primary-container leading-none mt-0.5">
                  SEVALOR PWA v4.0
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleForcarGps}
                disabled={forcantGps}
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
                  className={`w-1.5 h-1.5 rounded-full ${
                    estatGps === "ACTIU"
                      ? "bg-emerald-300 animate-pulse"
                      : estatGps === "CERCAR" || estatGps === "OFFLINE_DESAT"
                      ? "bg-amber-300 animate-pulse"
                      : "bg-red-300"
                  }`}
                />
                <Navigation className="w-3 h-3" />
                <span>
                  {estatGps === "ACTIU"
                    ? "GPS"
                    : estatGps === "OFFLINE_DESAT"
                    ? "GPS Off"
                    : estatGps === "CERCAR"
                    ? "GPS..."
                    : "Sense GPS"}
                </span>
              </button>

              <button
                onClick={handleCampanaClick}
                className={`p-1.5 rounded-lg flex items-center gap-1 transition-colors ${
                  campanaActiva
                    ? "bg-error text-white animate-pulse shadow-sm"
                    : "bg-white/10 hover:bg-white/20 text-white/80"
                }`}
                title="Campana d'Incidències Acústica (Spec 013 RF-04 / Spec 016 RF-01)"
              >
                <Bell className="w-3.5 h-3.5" />
                <Volume2 className="w-3 h-3" />
              </button>

              <button
                onClick={toggleTheme}
                className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white/90 transition-colors flex items-center gap-1"
                title="Commutar Mode Clar / Fosc"
              >
                {isDark ? (
                  <>
                    <Sun className="w-3.5 h-3.5 text-amber-300" />
                    <span className="text-[10px] font-bold">Clar</span>
                  </>
                ) : (
                  <>
                    <Moon className="w-3.5 h-3.5 text-sky-200" />
                    <span className="text-[10px] font-bold">Fosc</span>
                  </>
                )}
              </button>
            </div>
          </header>
        )}

        {/* Notificacions Offline/Sync */}
        <NotificationCenter />

        {/* Barra de Control Horari en Viu (FR-004) */}
        {!isLoginPage && <ControlHorariBar />}

        {/* Contingut de la Pàgina */}
        <div className="flex-1 flex flex-col">{children}</div>

        {/* Barra de navegació inferior persistent Stitch Mobile Navigation Bar */}
        {!isLoginPage && (
          <nav className="fixed bottom-0 left-1/2 -translate-x-1/2 w-full max-w-md h-20 bg-surface-container-lowest/95 dark:bg-slate-900/95 backdrop-blur-md border-t border-outline-variant/25 dark:border-slate-800 px-1.5 pb-safe flex items-center justify-around z-40 shadow-[0_-4px_20px_rgba(2,36,72,0.06)]">
            {navItems.map((item) => {
              const isActive =
                pathname === item.href ||
                (item.href !== "/operari/feines" && pathname?.startsWith(item.href));

              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`flex flex-col items-center justify-center py-1.5 px-2 rounded-xl transition-all relative ${
                    item.isSos
                      ? isActive
                        ? "text-error font-extrabold scale-105"
                        : "text-error/85 hover:text-error"
                      : isActive
                      ? "text-secondary font-extrabold"
                      : "text-on-surface-variant dark:text-slate-400 hover:text-primary dark:hover:text-slate-200"
                  }`}
                >
                  {isActive && !item.isSos && (
                    <span className="w-1.5 h-1.5 rounded-full bg-secondary-container mb-0.5" />
                  )}
                  <span
                    className={`material-symbols-outlined text-[22px] leading-none ${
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
                  <span className="text-[9px] font-bold uppercase tracking-tighter mt-1">
                    {item.label}
                  </span>
                </Link>
              );
            })}
          </nav>
        )}
      </main>

      {!isLoginPage && <CopilotWidget isMobile={true} />}
    </div>
  );
}
