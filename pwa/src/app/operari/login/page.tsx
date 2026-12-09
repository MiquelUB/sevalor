"use client";

import React, { useState, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import { Delete, ShieldAlert, Sun, Moon, User, ArrowRight, Settings, Globe, Smartphone, KeyRound, Send } from "lucide-react";
import {
  createSentinelBlock,
  verifySentinelBlock,
} from "@/lib/crypto";
import { apiFetch, setAuthToken, getApiBaseUrl } from "@/lib/api";
import { useChameleon } from "@/lib/chameleon";

const NIF_STORAGE_KEY = "sevalor_operari_nif";
const DEVICE_TOKEN_KEY = "sevalor_device_token";
const DISPOSITIU_REF_KEY = "sevalor_dispositiu_ref";
const SENTINEL_SALT_KEY = "sevalor_sentinel_salt";
const SENTINEL_CIPHER_KEY = "sevalor_sentinel_cipher";
const SENTINEL_IV_KEY = "sevalor_sentinel_iv";

export default function OperariLoginPage() {
  const { brand } = useChameleon();
  const [pin, setPin] = useState<string>("");
  const [nif, setNif] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [showConfig, setShowConfig] = useState(false);
  const [apiUrl, setApiUrl] = useState("");
  const [isOffline, setIsOffline] = useState(false);
  const [deviceEnrolled, setDeviceEnrolled] = useState<boolean>(false);
  const [showEnrollPanel, setShowEnrollPanel] = useState<boolean>(false);
  const [otpRequested, setOtpRequested] = useState<boolean>(false);
  const [otpCode, setOtpCode] = useState<string>("");
  const [enrollLoading, setEnrollLoading] = useState<boolean>(false);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [failedAttempts, setFailedAttempts] = useState<number>(0);
  const [lockSeconds, setLockSeconds] = useState<number>(0);
  const [logoError, setLogoError] = useState<boolean>(false);
  const router = useRouter();

  // Mode Clar / Fosc
  const [isDark, setIsDark] = useState<boolean>(true);

  useEffect(() => {
    const savedTheme = localStorage.getItem("sevalor_theme");
    if (savedTheme === "light") {
      setIsDark(false);
      document.documentElement.classList.remove("dark");
    } else {
      setIsDark(true);
      document.documentElement.classList.add("dark");
    }

    const savedNif = localStorage.getItem(NIF_STORAGE_KEY);
    if (savedNif) {
      setNif(savedNif);
    }
    const existingToken = localStorage.getItem(DEVICE_TOKEN_KEY);
    setDeviceEnrolled(Boolean(existingToken));

    setApiUrl(getApiBaseUrl());
    setIsOffline(typeof navigator !== "undefined" && !navigator.onLine);

    const handleOnline = () => setIsOffline(false);
    const handleOffline = () => setIsOffline(true);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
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

  const handleNifChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = e.target.value.toUpperCase().trim();
    setNif(val);
    localStorage.setItem(NIF_STORAGE_KEY, val);
    setError(null);
  };

  useEffect(() => {
    if (lockSeconds <= 0) return;
    const timer = setInterval(() => {
      setLockSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [lockSeconds]);

  const handleDigit = (digit: string) => {
    if (lockSeconds > 0 || loading) return;
    if (pin.length < 4) {
      const nouPin = pin + digit;
      setPin(nouPin);
      setError(null);
      setInfoMessage(null);
    }
  };

  const handleClear = () => {
    setPin("");
    setError(null);
  };

  const handleDelete = () => {
    setPin((prev) => prev.slice(0, -1));
    setError(null);
  };

  // En completar el 4t dígit, commuta automàticament el flux si tenim NIF
  useEffect(() => {
    if (pin.length === 4) {
      if (!nif.trim()) {
        setError("Si us plau, escriu el teu DNI/NIF primer.");
        setPin("");
        return;
      }
      submitLogin(pin);
    }
  }, [pin]);

  const submitLogin = async (codiPin: string) => {
    const operariNif = nif.trim().toUpperCase();
    if (!operariNif) {
      setError("Cal introduir el DNI/NIF per accedir.");
      setPin("");
      return;
    }

    setLoading(true);
    setError(null);

    try {
      localStorage.setItem(NIF_STORAGE_KEY, operariNif);

      // Autenticació contra backend amb identificació de tenant (anti col·lisió PIN entre empreses)
      const tenantId =
        (typeof sessionStorage !== "undefined" ? sessionStorage.getItem("sevalor_tenant_id") : null) ||
        (typeof localStorage !== "undefined" ? localStorage.getItem("sevalor_tenant_id") : null);

      const response = await apiFetch<{
        access_token: string;
        pwa_mode?: "FULL" | "FITXATGE_ONLY";
        effective_role?: string;
        requereix_rexifrat_idb?: boolean;
        dispositiu_referencia?: string | null;
        usuari: { id: string; nom: string; rol: string; pwa_mode?: string; effective_role?: string };
      }>("/operari_auth/login", {
        method: "POST",
        headers: {
          ...(tenantId ? { "X-Tenant-ID": tenantId, "X-Empresa-ID": tenantId } : {}),
        },
        body: JSON.stringify({
          nif: operariNif,
          pin: codiPin,
        }),
      });

      if (response && response.access_token) {
        setFailedAttempts(0);
        setAuthToken(response.access_token);
        const pwaMode = response.pwa_mode || response.usuari?.pwa_mode || "FITXATGE_ONLY";
        const effectiveRole = response.effective_role || response.usuari?.effective_role || "OPERARI_FITXATGE";
        if (response.usuari) {
          localStorage.setItem(
            "sevalor_user",
            JSON.stringify({
              ...response.usuari,
              pwa_mode: pwaMode,
              effective_role: effectiveRole,
            })
          );
        }
        // Netejar estat de torn, CAE i OT activa d'una sessió anterior perquè el nou usuari carregui dades pròpies
        localStorage.removeItem("sevalor_jornada_activa");
        localStorage.removeItem("sevalor_cae_cache");
        localStorage.removeItem("sevalor_active_ordre_id");
        sessionStorage.removeItem("sevalor_active_ordre_id");
        if (response.dispositiu_referencia) {
          localStorage.setItem(DISPOSITIU_REF_KEY, response.dispositiu_referencia);
        }
        const isHttps = typeof window !== "undefined" && window.location.protocol === "https:";
        const secureFlag = isHttps ? "; Secure" : "";
        document.cookie = `sevalor_access_token=${response.access_token}; path=/; max-age=86400; SameSite=Strict${secureFlag}`;

        // Sentinel offline handling + re-xifrat obligatori post-recuperació de PIN
        if (response.requereix_rexifrat_idb) {
          localStorage.removeItem(SENTINEL_CIPHER_KEY);
          localStorage.removeItem(SENTINEL_IV_KEY);
          localStorage.removeItem(SENTINEL_SALT_KEY);
        } else {
          const saltHex = localStorage.getItem(SENTINEL_SALT_KEY);
          if (saltHex) {
            const cipher = localStorage.getItem(SENTINEL_CIPHER_KEY);
            const iv = localStorage.getItem(SENTINEL_IV_KEY);
            if (cipher && iv) {
              try {
                const saltBytes = new Uint8Array(saltHex.split(",").map(Number));
                const valid = await verifySentinelBlock(codiPin, saltBytes, cipher, iv);
                if (!valid) {
                  localStorage.removeItem(SENTINEL_CIPHER_KEY);
                  localStorage.removeItem(SENTINEL_IV_KEY);
                  localStorage.removeItem(SENTINEL_SALT_KEY);
                }
              } catch {
                localStorage.removeItem(SENTINEL_CIPHER_KEY);
                localStorage.removeItem(SENTINEL_IV_KEY);
                localStorage.removeItem(SENTINEL_SALT_KEY);
              }
            }
          }
        }

        if (!localStorage.getItem(SENTINEL_SALT_KEY)) {
          const saltBytes = crypto.getRandomValues(new Uint8Array(32));
          localStorage.setItem(SENTINEL_SALT_KEY, Array.from(saltBytes).join(","));
          const { cipherTextHex, ivHex } = await createSentinelBlock(codiPin, saltBytes);
          localStorage.setItem(SENTINEL_CIPHER_KEY, cipherTextHex);
          localStorage.setItem(SENTINEL_IV_KEY, ivHex);
        }

        sessionStorage.setItem("sevalor_session_pin", codiPin);
        window.location.href = pwaMode === "FULL" ? "/operari/feines" : "/operari";
      } else {
        await registerFailedAttempt(operariNif, "PIN incorrecte. Torna a intentar-ho.");
      }
    } catch (err: any) {
      // Intentar validació offline via sentinel si falla la xarxa
      if (isOffline) {
        const saltHex = localStorage.getItem(SENTINEL_SALT_KEY);
        if (saltHex) {
          const cipher = localStorage.getItem(SENTINEL_CIPHER_KEY);
          const iv = localStorage.getItem(SENTINEL_IV_KEY);
          if (cipher && iv) {
            try {
              const saltBytes = new Uint8Array(saltHex.split(",").map(Number));
              const valid = await verifySentinelBlock(codiPin, saltBytes, cipher, iv);
              if (valid) {
                setFailedAttempts(0);
                sessionStorage.setItem("sevalor_session_pin", codiPin);
                window.location.href = "/operari/feines";
                setLoading(false);
                return;
              }
            } catch {
              // Ignorar
            }
          }
        }
      }

      await registerFailedAttempt(operariNif, err.message || "Error al connectar amb el servidor.");
    } finally {
      setLoading(false);
    }
  };

  const registerFailedAttempt = useCallback(
    async (operariNif: string, baseMessage: string) => {
      const nextCount = failedAttempts + 1;
      setFailedAttempts(nextCount);
      setPin("");

      if (nextCount >= 3) {
        setLockSeconds(30);
        setError("Massa intents fallits. Terminal bloquejat 30 segons per seguretat.");
        try {
          await apiFetch("/operari/alerta-forca-bruta", {
            method: "POST",
            body: JSON.stringify({
              telefon_o_nif: operariNif,
              intents_fallits: nextCount,
              device_token:
                localStorage.getItem(DEVICE_TOKEN_KEY) ||
                localStorage.getItem(DISPOSITIU_REF_KEY) ||
                navigator.userAgent.slice(0, 60),
            }),
          });
        } catch {
          // Si falla xarxa no impedim el bloqueig local de 30s
        }
        return;
      }

      setError(baseMessage);
    },
    [failedAttempts]
  );

  const handleRequestOtp = async () => {
    const operariNif = nif.trim().toUpperCase();
    if (!operariNif) {
      setError("Escriu el teu DNI/NIF abans de sol·licitar l'OTP per Telegram.");
      return;
    }
    setEnrollLoading(true);
    setError(null);
    setInfoMessage(null);
    try {
      await apiFetch<{ status: string }>("/operari/enrolar/solicitar-otp", {
        method: "POST",
        body: JSON.stringify({ telefon_o_nif: operariNif }),
      });
      setOtpRequested(true);
      setInfoMessage("Codi OTP enviat al teu Telegram.");
    } catch (err: any) {
      setError(err.message || "No s'ha pogut enviar el codi OTP per Telegram.");
    } finally {
      setEnrollLoading(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    const operariNif = nif.trim().toUpperCase();
    if (!operariNif || !otpCode.trim()) return;
    setEnrollLoading(true);
    setError(null);
    try {
      const res = await apiFetch<{ device_token: string; status: string }>(
        "/operari/enrolar/verificar-otp",
        {
          method: "POST",
          body: JSON.stringify({
            telefon_o_nif: operariNif,
            otp_code: otpCode.trim(),
            device_fingerprint: navigator.userAgent.slice(0, 80),
          }),
        }
      );
      localStorage.setItem(DEVICE_TOKEN_KEY, res.device_token);
      localStorage.setItem(DISPOSITIU_REF_KEY, `${res.device_token}:${navigator.userAgent.slice(0, 32)}`);
      setDeviceEnrolled(true);
      setShowEnrollPanel(false);
      setOtpRequested(false);
      setOtpCode("");
      setInfoMessage("Terminal enrolat correctament amb Telegram. Ara introdueix el teu PIN.");
    } catch (err: any) {
      setError(err.message || "Codi OTP invàlid o caducat.");
    } finally {
      setEnrollLoading(false);
    }
  };

  const handleRecoverPin = async () => {
    const operariNif = nif.trim().toUpperCase();
    if (!operariNif) {
      setError("Introdueix el teu DNI/NIF per recuperar el PIN via Telegram.");
      return;
    }
    setEnrollLoading(true);
    setError(null);
    setInfoMessage(null);
    try {
      await apiFetch<{ status: string }>("/operari/recuperar-pin", {
        method: "POST",
        body: JSON.stringify({ telefon_o_nif: operariNif }),
      });
      setInfoMessage("Nou PIN temporal enviat al teu Telegram.");
    } catch (err: any) {
      setError(err.message || "Error sol·licitant recuperació de PIN.");
    } finally {
      setEnrollLoading(false);
    }
  };

  const handleSaveApiUrl = (e: React.FormEvent) => {
    e.preventDefault();
    if (apiUrl) {
      localStorage.setItem("sevalor_api_url", apiUrl.trim().replace(/\/+$/, ""));
      setShowConfig(false);
      setError(null);
    }
  };

  return (
    <div className="min-h-screen flex flex-col justify-between p-5 bg-gradient-to-b from-primary to-slate-950 text-white select-none relative overflow-hidden">
      {/* Decorative Background Elements */}
      <div className="fixed -bottom-24 -left-24 w-64 h-64 bg-secondary-container/10 rounded-full blur-3xl pointer-events-none" />
      <div className="fixed -top-24 -right-24 w-64 h-64 bg-primary-container/20 rounded-full blur-3xl pointer-events-none" />

      {/* Top Status Bar & Branding (Stitch Screen 1cd4053a312544f2a66347703d5d6945) */}
      <header className="w-full flex flex-col items-center pt-2 relative z-10">
        <div className="w-full flex items-center justify-between mb-4">
          {/* Status Indicator Badge */}
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-amber-500/15 border border-amber-500/30">
            <span className="material-symbols-outlined text-amber-400 text-[16px]">
              {isOffline ? "cloud_off" : "verified_user"}
            </span>
            <span className="text-[11px] font-bold uppercase tracking-wider text-amber-400">
              {isOffline ? "Mode fora de línia actiu" : "Terminal Segur Zero-Trust"}
            </span>
          </div>

          <button
            onClick={toggleTheme}
            className="p-2 rounded-xl bg-white/10 hover:bg-white/20 text-white/80 transition-colors"
            title="Commutar Tema"
          >
            {isDark ? <Sun className="w-4 h-4 text-amber-400" /> : <Moon className="w-4 h-4 text-sky-300" />}
          </button>
        </div>

        {/* Logo & Brand Name */}
        <div className="flex flex-col items-center gap-1.5">
          <div className="w-16 h-16 rounded-2xl bg-white/10 backdrop-blur-md flex items-center justify-center border border-white/15 shadow-xl p-1.5 overflow-hidden">
            {brand?.logotip_path && !logoError ? (
              <img
                src={brand.logotip_path}
                alt={brand.empresa_nom || "Logo Empresa"}
                className="w-full h-full object-contain rounded-xl"
                onError={() => setLogoError(true)}
              />
            ) : (
              <span
                className="material-symbols-outlined text-secondary-container text-[32px]"
                style={{ fontVariationSettings: "'FILL' 1" }}
              >
                agriculture
              </span>
            )}
          </div>
          <div className="text-center">
            <h1 className="text-2xl font-extrabold tracking-tight text-white">
              {brand?.empresa_nom || "Sevalor"} <span className="text-secondary-container">Suite</span>
            </h1>
            <p className="text-slate-400 text-xs font-medium mt-0.5">
              Introdueix el teu DNI/NIF i PIN d&apos;operari
            </p>
          </div>
        </div>
      </header>

      {/* Main Content: NIF + PIN Indicators & Tactile Keypad */}
      <div className="w-full max-w-[320px] mx-auto flex flex-col items-center gap-4 my-auto py-3 relative z-10">
        {/* Error & Info Alerts */}
        {error && (
          <div className="w-full p-3 bg-rose-500/20 border border-rose-400/40 rounded-xl text-rose-200 text-xs font-medium flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        )}
        {infoMessage && (
          <div className="w-full p-3 bg-secondary-container/20 border border-secondary-container/40 rounded-xl text-white text-xs font-medium flex items-center gap-2">
            <Send className="w-4 h-4 shrink-0 text-secondary-container" />
            <span>{infoMessage}</span>
          </div>
        )}
        {lockSeconds > 0 && (
          <div className="w-full p-2.5 bg-amber-500/20 border border-amber-400/40 rounded-xl text-amber-200 text-xs font-bold text-center">
            Bloqueig temporal de seguretat: {lockSeconds}s
          </div>
        )}

        {/* Enrolament de Terminal via Telegram OTP */}
        <div className="w-full flex items-center justify-between text-[11px] bg-white/5 border border-white/10 rounded-xl px-3 py-2">
          <span className="text-slate-300 flex items-center gap-1.5 font-medium">
            <Smartphone className="w-3.5 h-3.5 text-secondary-container" />
            {deviceEnrolled ? "Terminal enrolat" : "Nou terminal sense token"}
          </span>
          <button
            type="button"
            onClick={() => setShowEnrollPanel(!showEnrollPanel)}
            className="text-secondary-container font-bold hover:underline"
          >
            {showEnrollPanel ? "Tancar OTP" : "Enrolar per Telegram"}
          </button>
        </div>

        {showEnrollPanel && (
          <form onSubmit={handleVerifyOtp} className="w-full p-3 bg-slate-900/85 border border-white/15 rounded-xl space-y-2.5">
            <p className="text-[11px] text-slate-300">
              Pas 1: Sol·licita el codi OTP al teu bot de Telegram vinculat.
            </p>
            <button
              type="button"
              disabled={enrollLoading}
              onClick={handleRequestOtp}
              className="w-full py-2 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold text-white transition-colors"
            >
              {enrollLoading ? "Enviant..." : "Sol·licitar OTP per Telegram"}
            </button>
            {otpRequested && (
              <div className="flex gap-2 pt-1">
                <input
                  type="text"
                  inputMode="numeric"
                  maxLength={6}
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ""))}
                  placeholder="OTP 6 dígits"
                  className="flex-1 px-3 py-2 rounded-lg bg-slate-800 border border-white/15 text-white text-xs font-mono tracking-widest"
                />
                <button
                  type="submit"
                  disabled={enrollLoading || otpCode.length < 6}
                  className="px-3 py-2 rounded-lg bg-secondary-container text-white text-xs font-bold disabled:opacity-50"
                >
                  Verificar
                </button>
              </div>
            )}
          </form>
        )}

        {/* Camp NIF / DNI editable */}
        <div className="w-full">
          <label className="block text-[10px] font-bold uppercase tracking-widest text-slate-300 mb-1.5">
            DNI / NIF de l&apos;Operari
          </label>
          <div className="relative">
            <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
              <User className="w-4 h-4" />
            </div>
            <input
              type="text"
              required
              value={nif}
              onChange={handleNifChange}
              placeholder="ex: 12345678A"
              className="block w-full pl-10 pr-3 py-2.5 text-sm font-mono font-bold uppercase tracking-wider rounded-xl border border-white/15 bg-white/10 backdrop-blur-md text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-secondary-container shadow-inner"
            />
          </div>
        </div>

        {/* 4-Dot & Box PIN Display */}
        <div className="flex flex-col items-center gap-2 py-1">
          <span className="text-[10px] font-bold uppercase tracking-widest text-slate-400">
            PIN de 4 dígits
          </span>
          <div className="flex items-center justify-center gap-4" role="status" aria-label="PIN progress">
            {[0, 1, 2, 3].map((idx) => {
              const filled = pin.length > idx;
              return (
                <div
                  key={idx}
                  className={`w-11 h-12 rounded-2xl border-2 flex items-center justify-center text-xl font-bold transition-all ${
                    filled
                      ? "border-secondary-container bg-secondary-container/20 text-secondary-container shadow-[0_0_12px_rgba(30,132,73,0.4)]"
                      : "border-white/20 bg-white/5 text-white/30"
                  }`}
                >
                  {filled ? "•" : ""}
                </div>
              );
            })}
          </div>
        </div>

        {/* Numeric Keypad (3x4 Grid Stitch Circular Tactile Buttons) */}
        <div className="grid grid-cols-3 gap-x-5 gap-y-3 w-full justify-items-center">
          {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((num) => (
            <button
              key={num}
              type="button"
              disabled={loading || lockSeconds > 0}
              onClick={() => handleDigit(num)}
              className="w-[68px] h-[68px] rounded-full bg-white/10 hover:bg-white/15 active:bg-secondary-container active:scale-95 disabled:opacity-40 transition-all flex items-center justify-center text-2xl font-bold text-white border border-white/10 shadow-lg touch-manipulation"
            >
              {num}
            </button>
          ))}

          <button
            type="button"
            disabled={lockSeconds > 0}
            onClick={handleClear}
            className="w-[68px] h-[68px] rounded-full bg-white/5 hover:bg-white/10 active:bg-white/20 active:scale-95 disabled:opacity-40 transition-all flex items-center justify-center text-sm font-bold text-slate-300 border border-white/5 touch-manipulation"
            title="Netejar PIN"
          >
            C
          </button>

          <button
            type="button"
            disabled={loading || lockSeconds > 0}
            onClick={() => handleDigit("0")}
            className="w-[68px] h-[68px] rounded-full bg-white/10 hover:bg-white/15 active:bg-secondary-container active:scale-95 disabled:opacity-40 transition-all flex items-center justify-center text-2xl font-bold text-white border border-white/10 shadow-lg touch-manipulation"
          >
            0
          </button>

          <button
            type="button"
            disabled={lockSeconds > 0}
            onClick={handleDelete}
            aria-label="Esborrar"
            className="w-[68px] h-[68px] rounded-full bg-transparent hover:bg-white/5 active:bg-white/15 active:scale-95 disabled:opacity-40 transition-all flex items-center justify-center text-slate-300 touch-manipulation"
          >
            <Delete className="w-6 h-6" />
          </button>
        </div>

        {/* Primary Action Button (Stitch Green CTA) */}
        <button
          type="button"
          disabled={loading || lockSeconds > 0 || pin.length !== 4 || !nif.trim()}
          onClick={() => submitLogin(pin)}
          className="w-full h-13 py-3.5 mt-1 rounded-xl bg-secondary-container hover:brightness-110 active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed transition-all shadow-xl shadow-black/20 flex items-center justify-center gap-2 text-white font-bold text-sm tracking-wide uppercase"
        >
          <span>{loading ? "Comprovant accés..." : "Entrar al Terminal"}</span>
          {!loading && <ArrowRight className="w-4 h-4" />}
        </button>

        <button
          type="button"
          disabled={enrollLoading}
          onClick={handleRecoverPin}
          className="text-xs font-semibold text-slate-300 hover:text-white flex items-center gap-1.5 py-1 transition-colors"
        >
          <KeyRound className="w-3.5 h-3.5 text-secondary-container" />
          <span>Has oblidat el teu PIN? Recuperar per Telegram</span>
        </button>
      </div>

      {/* Footer Metadata & Server Config */}
      <footer className="w-full flex flex-col items-center gap-2 pb-1 relative z-10 max-w-xs mx-auto">
        <button
          type="button"
          onClick={() => setShowConfig(!showConfig)}
          className="text-slate-400 hover:text-white text-xs font-medium transition-colors py-1 px-3 rounded-lg flex items-center gap-1.5"
        >
          <Settings className="w-3.5 h-3.5" />
          <span>Configuració del servidor API</span>
        </button>

        {showConfig && (
          <form onSubmit={handleSaveApiUrl} className="w-full space-y-2 text-xs bg-slate-900/90 p-3 rounded-xl border border-white/10">
            <label className="block font-medium text-slate-300 text-left">
              URL de l&apos;API:
            </label>
            <div className="flex gap-2">
              <div className="relative flex-1">
                <Globe className="w-3.5 h-3.5 absolute left-2.5 top-2.5 text-slate-400" />
                <input
                  type="text"
                  value={apiUrl}
                  onChange={(e) => setApiUrl(e.target.value)}
                  placeholder="https://api.domini.com/api/v1"
                  className="w-full pl-8 pr-2 py-1.5 border border-white/15 rounded-lg bg-slate-800 text-white"
                />
              </div>
              <button
                type="submit"
                className="px-3 py-1.5 bg-secondary-container text-white rounded-lg font-bold hover:brightness-110"
              >
                Desar
              </button>
            </div>
          </form>
        )}

        <div className="flex items-center gap-2 opacity-40">
          <span className="text-[10px] font-bold tracking-widest uppercase text-slate-400">
            v4.0 • AES-GCM 256 Offline Ready
          </span>
        </div>
      </footer>
    </div>
  );
}