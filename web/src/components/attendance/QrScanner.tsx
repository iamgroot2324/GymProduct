"use client";

import { isGymNexusQr } from "@gymnexus/api-client";
import jsQR from "jsqr";
import { useCallback, useEffect, useRef, useState } from "react";

import { Alert, Button } from "@/components/ui";

type CameraState =
  | { kind: "idle" }
  | { kind: "starting" }
  | { kind: "scanning" }
  | { kind: "error"; message: string; denied: boolean };

const SCAN_INTERVAL_MS = 150;

function cameraErrorMessage(error: unknown): { message: string; denied: boolean } {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return {
      denied: true,
      message:
        "Camera permission was denied. Allow camera access for this site in your browser settings " +
        "(the camera icon in the address bar), then press Start camera again - or use the manual options below.",
    };
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return { denied: false, message: "No camera was found on this device. Use the manual options below." };
  }
  if (name === "NotReadableError") {
    return { denied: false, message: "The camera is being used by another application. Close it and try again." };
  }
  return { denied: false, message: "The camera could not be started. Use the manual options below." };
}

/**
 * Reads QR codes from the browser camera (decoded locally with jsQR; nothing but the decoded
 * text leaves the browser). `onCode` is called with GymNexus codes only; the parent decides
 * whether it is busy. The camera starts only after the user presses Start, so the browser's
 * permission prompt always follows a deliberate action.
 */
export function QrScanner({ onCode, paused }: { onCode: (text: string) => void; paused: boolean }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);
  const pausedRef = useRef(paused);
  const onCodeRef = useRef(onCode);
  const [state, setState] = useState<CameraState>({ kind: "idle" });
  const [foreign, setForeign] = useState(false);

  useEffect(() => {
    pausedRef.current = paused;
    onCodeRef.current = onCode;
  }, [paused, onCode]);

  const stop = useCallback(() => {
    if (timerRef.current !== null) window.clearInterval(timerRef.current);
    timerRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  useEffect(() => stop, [stop]);

  const tick = useCallback(() => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || pausedRef.current || video.readyState < 2 || video.videoWidth === 0) return;
    const width = Math.min(video.videoWidth, 640);
    const height = Math.round((video.videoHeight / video.videoWidth) * width);
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) return;
    context.drawImage(video, 0, 0, width, height);
    const image = context.getImageData(0, 0, width, height);
    const found = jsQR(image.data, width, height, { inversionAttempts: "dontInvert" });
    if (!found?.data) return;
    if (isGymNexusQr(found.data)) {
      setForeign(false);
      onCodeRef.current(found.data.trim());
    } else {
      setForeign(true);
    }
  }, []);

  async function start() {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setState({
        kind: "error",
        denied: false,
        message: "This browser cannot use the camera here (a secure HTTPS connection is required). Use the manual options below.",
      });
      return;
    }
    setState({ kind: "starting" });
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (video) {
        video.srcObject = stream;
        await video.play().catch(() => undefined);
      }
      setState({ kind: "scanning" });
      timerRef.current = window.setInterval(tick, SCAN_INTERVAL_MS);
    } catch (error) {
      stop();
      setState({ kind: "error", ...cameraErrorMessage(error) });
    }
  }

  function stopCamera() {
    stop();
    setState({ kind: "idle" });
  }

  return (
    <div className="space-y-3">
      <div className="relative aspect-video overflow-hidden rounded-lg bg-zinc-900">
        <video ref={videoRef} muted playsInline aria-label="Camera preview"
          className={state.kind === "scanning" ? "h-full w-full object-cover" : "hidden"} />
        {state.kind !== "scanning" && (
          <div className="flex h-full items-center justify-center p-6 text-center text-sm text-zinc-300">
            {state.kind === "starting" ? "Waiting for camera permission…" : "Camera is off"}
          </div>
        )}
        {state.kind === "scanning" && (
          <div aria-hidden="true" className="pointer-events-none absolute inset-[18%] rounded-xl border-4 border-emerald-400/80" />
        )}
        {state.kind === "scanning" && paused && (
          <div className="absolute inset-0 flex items-center justify-center bg-black/50 text-sm font-semibold text-white">
            Processing…
          </div>
        )}
        <canvas ref={canvasRef} className="hidden" />
      </div>
      <p className="sr-only" aria-live="polite">
        {state.kind === "scanning" ? "Camera is scanning for QR codes." : ""}
      </p>
      {state.kind === "error" && <Alert tone={state.denied ? "warning" : "error"}>{state.message}</Alert>}
      {foreign && state.kind === "scanning" && (
        <p className="text-sm text-amber-700 dark:text-amber-400">That is not a GymNexus check-in code.</p>
      )}
      <div className="flex flex-wrap gap-2">
        {state.kind === "scanning" ? (
          <Button variant="secondary" onClick={stopCamera}>Stop camera</Button>
        ) : (
          <Button onClick={() => void start()} loading={state.kind === "starting"}>
            {state.kind === "error" ? "Try camera again" : "Start camera"}
          </Button>
        )}
      </div>
    </div>
  );
}
