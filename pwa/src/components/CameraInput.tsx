"use client";

import React, { useState } from "react";
import { Camera, CheckCircle2 } from "lucide-react";
import CameraCapture from "./CameraCapture";

interface CameraInputProps {
  onCapture: (blob: Blob) => void;
  label?: string;
  captured?: boolean;
  variant?: "default" | "danger";
  testId?: string;
}

export default function CameraInput({
  onCapture,
  label = "Capturar Foto",
  captured = false,
  variant = "default",
  testId,
}: CameraInputProps) {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        data-testid={testId}
        onClick={() => setIsOpen(true)}
        className={`w-full flex flex-col items-center justify-center p-4 rounded-xl border-2 border-dashed transition-colors text-center ${
          captured
            ? "border-emerald-500 bg-emerald-50 dark:bg-emerald-900/20 text-emerald-600 dark:text-emerald-400"
            : variant === "danger"
            ? "border-error/40 bg-error-container/20 text-error hover:bg-error-container/30"
            : "border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 text-slate-500 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
        }`}
      >
        {captured ? <CheckCircle2 className="w-7 h-7 mb-1.5" /> : <Camera className="w-7 h-7 mb-1.5" />}
        <span className="text-xs sm:text-sm font-bold leading-snug">{captured ? "Capturat ✓" : label}</span>
      </button>

      {isOpen && (
        <CameraCapture
          onCapture={(blob) => {
            onCapture(blob);
            setIsOpen(false);
          }}
          onCancel={() => setIsOpen(false)}
        />
      )}
    </>
  );
}
