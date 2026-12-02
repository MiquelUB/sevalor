"use client";

import React, { useEffect, useRef, useState } from "react";
import { Camera, X, RefreshCcw } from "lucide-react";
import { CAMERA_LIVE_INPUT_PROPS, compressImageToWebP } from "@/lib/media";

interface CameraCaptureProps {
  onCapture: (blob: Blob) => void;
  onCancel: () => void;
}

export default function CameraCapture({ onCapture, onCancel }: CameraCaptureProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const nativeInputRef = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [facingMode, setFacingMode] = useState<"environment" | "user">("environment");

  const stopTracks = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
  };

  const startCamera = async (mode: "environment" | "user") => {
    stopTracks();
    setReady(false);

    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setError("La càmera integrada del navegador no està disponible. Usa el botó de càmera nativa del mòbil.");
      return;
    }

    const constraintsList: MediaStreamConstraints[] = [
      {
        video: {
          facingMode: { ideal: mode },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
        audio: false,
      },
      {
        video: { facingMode: mode },
        audio: false,
      },
      {
        video: true,
        audio: false,
      },
    ];

    let mediaStream: MediaStream | null = null;
    let lastError: unknown = null;

    for (const constraints of constraintsList) {
      try {
        mediaStream = await navigator.mediaDevices.getUserMedia(constraints);
        break;
      } catch (err) {
        lastError = err;
      }
    }

    if (!mediaStream) {
      console.error("Error accessing camera:", lastError);
      setError("No s'ha pogut obrir la càmera integrada. Pots obrir directament la càmera nativa del mòbil.");
      return;
    }

    streamRef.current = mediaStream;
    if (videoRef.current) {
      videoRef.current.srcObject = mediaStream;
      try {
        await videoRef.current.play();
      } catch {
        // AutoPlay manejat per playsInline/muted
      }
    }
    setError(null);
    setReady(true);
  };

  useEffect(() => {
    let cancelled = false;
    startCamera(facingMode).then(() => {
      if (cancelled) stopTracks();
    });
    return () => {
      cancelled = true;
      stopTracks();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [facingMode]);

  const handleClose = () => {
    stopTracks();
    onCancel();
  };

  const handleCapture = () => {
    if (!videoRef.current || !canvasRef.current) return;

    const video = videoRef.current;
    const canvas = canvasRef.current;
    const context = canvas.getContext("2d");

    if (!context || !video.videoWidth || !video.videoHeight) return;

    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    context.drawImage(video, 0, 0, canvas.width, canvas.height);

    canvas.toBlob(
      (blob) => {
        if (blob) {
          stopTracks();
          onCapture(blob);
        }
      },
      "image/webp",
      0.82
    );
  };

  const handleNativeFallback = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const compressed = await compressImageToWebP(file);
      stopTracks();
      onCapture(compressed);
    } catch {
      stopTracks();
      onCapture(file);
    }
  };

  const toggleCamera = () => {
    setFacingMode((prev) => (prev === "environment" ? "user" : "environment"));
  };

  return (
    <div className="fixed inset-0 z-50 h-[100dvh] w-full bg-black flex flex-col">
      <div className="p-4 flex justify-between items-center bg-black/60 absolute top-0 left-0 right-0 z-10">
        <button
          type="button"
          onClick={handleClose}
          aria-label="Tancar càmera"
          className="text-white p-2.5 bg-slate-800/85 rounded-full active:scale-95 transition-transform"
        >
          <X className="w-6 h-6" />
        </button>
        <button
          type="button"
          onClick={toggleCamera}
          aria-label="Canviar càmera"
          className="text-white p-2.5 bg-slate-800/85 rounded-full active:scale-95 transition-transform"
        >
          <RefreshCcw className="w-6 h-6" />
        </button>
      </div>

      <div className="flex-1 relative flex items-center justify-center bg-black overflow-hidden min-h-0">
        {error ? (
          <div className="text-white p-6 text-center max-w-xs space-y-4">
            <p className="font-bold text-base text-amber-300">Càmera integrada no disponible</p>
            <p className="text-xs text-slate-300 leading-relaxed">{error}</p>
            <button
              type="button"
              onClick={() => nativeInputRef.current?.click()}
              className="w-full py-3.5 px-4 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs uppercase tracking-wider flex items-center justify-center gap-2 shadow-lg"
            >
              <Camera className="w-4 h-4" />
              <span>Obrir Càmera del Mòbil</span>
            </button>
          </div>
        ) : (
          <video
            ref={videoRef}
            autoPlay
            playsInline
            muted
            className="w-full h-full object-cover"
          />
        )}
      </div>

      <div className="shrink-0 bg-black pt-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] px-6 flex items-center justify-center gap-6">
        <button
          type="button"
          onClick={handleCapture}
          disabled={!!error || !ready}
          aria-label="Fer fotografia"
          className="w-20 h-20 rounded-full bg-white border-4 border-slate-300 flex items-center justify-center active:bg-slate-200 active:scale-95 transition-all disabled:opacity-40"
        >
          <Camera className="w-8 h-8 text-slate-800" />
        </button>
      </div>

      <input
        ref={nativeInputRef}
        {...CAMERA_LIVE_INPUT_PROPS}
        className="hidden"
        onChange={handleNativeFallback}
      />

      <canvas ref={canvasRef} className="hidden" />
    </div>
  );
}
