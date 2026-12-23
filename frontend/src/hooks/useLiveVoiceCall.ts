"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type {
  BookingConfirmation,
  GuestRequestConfirmation,
} from "@/components/ConfirmationCards";

export type LiveCallStatus =
  | "idle"
  | "connecting"
  | "listening"
  | "thinking"
  | "speaking"
  | "reconnecting"
  | "error"
  | "ended";

export type MicPermissionState = "prompt" | "granted" | "denied" | "unsupported";

export interface LiveTranscriptItem {
  id: string;
  role: "user" | "assistant";
  text: string;
  timestamp: string;
  booking?: BookingConfirmation | null;
  guestRequest?: GuestRequestConfirmation | null;
}

interface ServerEvent {
  type:
    | "ready"
    | "state"
    | "transcript"
    | "interrupted"
    | "turn_complete"
    | "tool_result"
    | "error"
    | "ended"
    | "pong";
  session_id?: string;
  model?: string;
  state?: "listening" | "thinking" | "speaking" | "reconnecting";
  role?: "user" | "assistant";
  text?: string;
  tool_name?: string;
  booking?: BookingConfirmation | null;
  guest_request?: GuestRequestConfirmation | null;
  message?: string;
  reason?: string;
}

const INPUT_SAMPLE_RATE = 16000;
const OUTPUT_SAMPLE_RATE = 24000;

function toWebSocketUrl(apiBaseUrl: string): string {
  const cleaned = apiBaseUrl.replace(/\/$/, "");
  const wsBase = cleaned
    .replace(/^https:\/\//i, "wss://")
    .replace(/^http:\/\//i, "ws://");
  return `${wsBase}/api/voice/live`;
}

function formatTime(): string {
  try {
    return new Intl.DateTimeFormat("en-US", {
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date());
  } catch {
    return "";
  }
}

function resampleFloat32ToInt16(
  input: Float32Array,
  srcRate: number,
  dstRate: number
): { pcm: ArrayBuffer; rms: number } {
  const ratio = srcRate / dstRate;
  const outLen = Math.max(1, Math.round(input.length / ratio));
  const out = new Int16Array(outLen);
  let sumSq = 0;

  for (let i = 0; i < outLen; i += 1) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = input[idx] ?? 0;
    const s1 = input[idx + 1] ?? s0;
    let sample = s0 + (s1 - s0) * frac;
    if (sample > 1) sample = 1;
    else if (sample < -1) sample = -1;
    sumSq += sample * sample;
    out[i] = sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
  }

  return { pcm: out.buffer, rms: Math.sqrt(sumSq / outLen) };
}

function pcm16BufferToFloat32(buffer: ArrayBuffer): Float32Array {
  const byteLen = buffer.byteLength - (buffer.byteLength % 2);
  const view = new Int16Array(buffer, 0, byteLen / 2);
  const float32 = new Float32Array(view.length);
  for (let i = 0; i < view.length; i += 1) {
    float32[i] = view[i] / 0x8000;
  }
  return float32;
}

export interface UseLiveVoiceCallResult {
  status: LiveCallStatus;
  micPermission: MicPermissionState;
  isMicMuted: boolean;
  micLevel: number;
  aiLevel: number;
  error: string | null;
  sessionId: string | null;
  transcript: LiveTranscriptItem[];
  lastBooking: BookingConfirmation | null;
  lastGuestRequest: GuestRequestConfirmation | null;
  startCall: () => Promise<void>;
  endCall: () => void;
  toggleMicMute: () => void;
  clearTranscript: () => void;
}

export function useLiveVoiceCall(apiBaseUrl: string): UseLiveVoiceCallResult {
  const [status, setStatus] = useState<LiveCallStatus>("idle");
  const [micPermission, setMicPermission] = useState<MicPermissionState>("prompt");
  const [isMicMuted, setIsMicMuted] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [aiLevel, setAiLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [transcript, setTranscript] = useState<LiveTranscriptItem[]>([]);
  const [lastBooking, setLastBooking] = useState<BookingConfirmation | null>(null);
  const [lastGuestRequest, setLastGuestRequest] =
    useState<GuestRequestConfirmation | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const captureCtxRef = useRef<AudioContext | null>(null);
  const playbackCtxRef = useRef<AudioContext | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const scriptNodeRef = useRef<ScriptProcessorNode | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const nextPlayTimeRef = useRef(0);
  const rafRef = useRef<number | null>(null);
  const isEndingRef = useRef(false);
  const isMutedRef = useRef(false);
  const statusRef = useRef<LiveCallStatus>("idle");
  const mountedRef = useRef(true);

  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    isMutedRef.current = isMicMuted;
  }, [isMicMuted]);

  const stopAllPlayback = useCallback(() => {
    for (const source of activeSourcesRef.current) {
      try {
        source.onended = null;
        source.stop();
        source.disconnect();
      } catch {
        // Ignore already-stopped nodes.
      }
    }
    activeSourcesRef.current.clear();
    const ctx = playbackCtxRef.current;
    if (ctx) {
      nextPlayTimeRef.current = ctx.currentTime;
    } else {
      nextPlayTimeRef.current = 0;
    }
    if (mountedRef.current) {
      setAiLevel(0);
    }
  }, []);

  const cleanupResources = useCallback(
    (nextStatus: LiveCallStatus | null) => {
      isEndingRef.current = true;

      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }

      stopAllPlayback();

      if (workletNodeRef.current) {
        try {
          workletNodeRef.current.port.onmessage = null;
          workletNodeRef.current.disconnect();
        } catch {
          // Ignore teardown errors.
        }
        workletNodeRef.current = null;
      }

      if (scriptNodeRef.current) {
        try {
          scriptNodeRef.current.onaudioprocess = null;
          scriptNodeRef.current.disconnect();
        } catch {
          // Ignore teardown errors.
        }
        scriptNodeRef.current = null;
      }

      if (micStreamRef.current) {
        for (const track of micStreamRef.current.getTracks()) {
          track.stop();
        }
        micStreamRef.current = null;
      }

      if (captureCtxRef.current) {
        void captureCtxRef.current.close().catch(() => undefined);
        captureCtxRef.current = null;
      }

      if (playbackCtxRef.current) {
        void playbackCtxRef.current.close().catch(() => undefined);
        playbackCtxRef.current = null;
      }
      analyserRef.current = null;

      if (wsRef.current) {
        const ws = wsRef.current;
        wsRef.current = null;
        ws.onopen = null;
        ws.onmessage = null;
        ws.onerror = null;
        ws.onclose = null;
        if (ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "end" }));
          } catch {
            // Ignore send failures on closing socket.
          }
        }
        if (
          ws.readyState === WebSocket.OPEN ||
          ws.readyState === WebSocket.CONNECTING
        ) {
          try {
            ws.close(1000, "Call ended");
          } catch {
            // Ignore close errors.
          }
        }
      }

      if (mountedRef.current) {
        setMicLevel(0);
        setAiLevel(0);
        if (nextStatus !== null) {
          setStatus(nextStatus);
        }
      }
    },
    [stopAllPlayback]
  );

  const scheduleAiAudioChunk = useCallback((pcmBuffer: ArrayBuffer) => {
    const ctx = playbackCtxRef.current;
    const analyser = analyserRef.current;
    if (!ctx || !analyser || isEndingRef.current || pcmBuffer.byteLength < 2) {
      return;
    }

    if (ctx.state === "suspended") {
      void ctx.resume().catch(() => undefined);
    }

    const float32 = pcm16BufferToFloat32(pcmBuffer);
    if (float32.length === 0) {
      return;
    }

    const audioBuffer = ctx.createBuffer(1, float32.length, OUTPUT_SAMPLE_RATE);
    audioBuffer.copyToChannel(float32 as Float32Array<ArrayBuffer>, 0);

    const source = ctx.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(analyser);

    const now = ctx.currentTime;
    if (nextPlayTimeRef.current < now + 0.015) {
      nextPlayTimeRef.current = now + 0.03;
    }
    const startAt = nextPlayTimeRef.current;
    nextPlayTimeRef.current = startAt + audioBuffer.duration;

    activeSourcesRef.current.add(source);
    source.onended = () => {
      activeSourcesRef.current.delete(source);
    };

    try {
      source.start(startAt);
    } catch {
      activeSourcesRef.current.delete(source);
    }
  }, []);

  const appendTranscript = useCallback(
    (role: "user" | "assistant", text: string) => {
      if (!text || !text.trim()) {
        return;
      }
      setTranscript((prev) => {
        const last = prev[prev.length - 1];
        // Merge streamed sub-word fragments from the same contiguous speaker turn.
        if (last && last.role === role && !last.booking && !last.guestRequest) {
          const updated = [...prev];
          updated[updated.length - 1] = {
            ...last,
            text: `${last.text}${text}`,
          };
          return updated;
        }
        return [
          ...prev,
          {
            id: `${role}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            role,
            text: text.trimStart(),
            timestamp: formatTime(),
          },
        ];
      });
    },
    []
  );

  const startCall = useCallback(async () => {
    if (
      statusRef.current === "connecting" ||
      statusRef.current === "listening" ||
      statusRef.current === "thinking" ||
      statusRef.current === "speaking" ||
      statusRef.current === "reconnecting"
    ) {
      return;
    }

    if (
      typeof window === "undefined" ||
      !navigator.mediaDevices ||
      !navigator.mediaDevices.getUserMedia
    ) {
      setMicPermission("unsupported");
      setError(
        "Your browser does not support real-time microphone access. Please use a modern Chrome, Edge, or Safari browser."
      );
      setStatus("error");
      return;
    }

    isEndingRef.current = false;
    setError(null);
    setStatus("connecting");
    setSessionId(null);

    // 1. Request microphone with hardware echo cancellation for natural full-duplex barge-in.
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      setMicPermission("granted");
    } catch (err) {
      const name = err instanceof Error ? err.name : "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        setMicPermission("denied");
        setError(
          "Microphone permission was denied. Please allow microphone access in your browser and try again."
        );
      } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        setError("No microphone was found on this device.");
      } else {
        setError("Unable to access your microphone. Please check your audio settings.");
      }
      setStatus("error");
      return;
    }

    micStreamRef.current = stream;

    // 2. Prepare 24 kHz playback AudioContext + AnalyserNode for real AI waveform.
    try {
      const playbackCtx = new AudioContext({ sampleRate: OUTPUT_SAMPLE_RATE });
      const analyser = playbackCtx.createAnalyser();
      analyser.fftSize = 256;
      analyser.connect(playbackCtx.destination);
      if (playbackCtx.state === "suspended") {
        await playbackCtx.resume();
      }
      playbackCtxRef.current = playbackCtx;
      analyserRef.current = analyser;
      nextPlayTimeRef.current = playbackCtx.currentTime;

      const dataArray = new Uint8Array(analyser.frequencyBinCount);
      const tickAiMeter = () => {
        if (!mountedRef.current || isEndingRef.current) {
          return;
        }
        if (activeSourcesRef.current.size > 0 && analyserRef.current) {
          analyserRef.current.getByteTimeDomainData(dataArray);
          let sumSq = 0;
          for (let i = 0; i < dataArray.length; i += 1) {
            const norm = (dataArray[i] - 128) / 128;
            sumSq += norm * norm;
          }
          setAiLevel(Math.min(1, Math.sqrt(sumSq / dataArray.length) * 3.5));
        } else {
          setAiLevel(0);
        }
        rafRef.current = requestAnimationFrame(tickAiMeter);
      };
      rafRef.current = requestAnimationFrame(tickAiMeter);
    } catch {
      cleanupResources("error");
      setError("Unable to initialize audio playback in this browser.");
      return;
    }

    // 3. Open WebSocket to FastAPI Gemini Live bridge.
    const ws = new WebSocket(toWebSocketUrl(apiBaseUrl));
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    const sendMicChunk = (pcm: ArrayBuffer, rms: number) => {
      if (isEndingRef.current) {
        return;
      }
      if (isMutedRef.current) {
        setMicLevel(0);
        return;
      }
      setMicLevel(Math.min(1, rms * 4.5));
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(pcm);
      }
    };

    const startMicCapture = async () => {
      const captureCtx = new AudioContext();
      if (captureCtx.state === "suspended") {
        await captureCtx.resume();
      }
      captureCtxRef.current = captureCtx;
      const source = captureCtx.createMediaStreamSource(stream);

      if (captureCtx.audioWorklet) {
        try {
          await captureCtx.audioWorklet.addModule("/pcm-processor.js");
          if (isEndingRef.current) {
            return;
          }
          const workletNode = new AudioWorkletNode(
            captureCtx,
            "pcm-16k-processor"
          );
          workletNode.port.onmessage = (event: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) => {
            if (event.data?.pcm) {
              sendMicChunk(event.data.pcm, event.data.rms ?? 0);
            }
          };
          source.connect(workletNode);
          // Connect silently to keep processor running without echoing mic to speakers.
          const silentGain = captureCtx.createGain();
          silentGain.gain.value = 0;
          workletNode.connect(silentGain);
          silentGain.connect(captureCtx.destination);
          workletNodeRef.current = workletNode;
          return;
        } catch {
          // Fall back to ScriptProcessorNode below if AudioWorklet cannot load.
        }
      }

      const processor = captureCtx.createScriptProcessor(2048, 1, 1);
      processor.onaudioprocess = (ev) => {
        const input = ev.inputBuffer.getChannelData(0);
        const { pcm, rms } = resampleFloat32ToInt16(
          input,
          captureCtx.sampleRate,
          INPUT_SAMPLE_RATE
        );
        sendMicChunk(pcm, rms);
      };
      const silentGain = captureCtx.createGain();
      silentGain.gain.value = 0;
      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(captureCtx.destination);
      scriptNodeRef.current = processor;
    };

    ws.onopen = () => {
      if (isEndingRef.current) {
        return;
      }
      void startMicCapture().catch(() => {
        setError("Unable to start microphone streaming.");
        cleanupResources("error");
      });
    };

    ws.onmessage = (event: MessageEvent) => {
      if (isEndingRef.current) {
        return;
      }

      if (event.data instanceof ArrayBuffer) {
        scheduleAiAudioChunk(event.data);
        return;
      }

      if (typeof event.data !== "string") {
        return;
      }

      let payload: ServerEvent;
      try {
        payload = JSON.parse(event.data) as ServerEvent;
      } catch {
        return;
      }

      switch (payload.type) {
        case "ready":
          if (payload.session_id) {
            setSessionId(payload.session_id);
          }
          setStatus("listening");
          break;
        case "state":
          if (payload.state) {
            setStatus(payload.state);
          }
          break;
        case "interrupted":
          stopAllPlayback();
          setStatus("listening");
          break;
        case "transcript":
          if (payload.role && payload.text) {
            appendTranscript(payload.role, payload.text);
          }
          break;
        case "tool_result":
          if (payload.booking) {
            setLastBooking(payload.booking);
            setTranscript((prev) => [
              ...prev,
              {
                id: `booking-${payload.booking!.booking_reference}`,
                role: "assistant",
                text: `Reservation confirmed: ${payload.booking!.booking_reference}`,
                timestamp: formatTime(),
                booking: payload.booking,
              },
            ]);
          } else if (payload.guest_request) {
            setLastGuestRequest(payload.guest_request);
            setTranscript((prev) => [
              ...prev,
              {
                id: `request-${payload.guest_request!.request_reference}`,
                role: "assistant",
                text: `Service request logged: ${payload.guest_request!.request_reference}`,
                timestamp: formatTime(),
                guestRequest: payload.guest_request,
              },
            ]);
          }
          break;
        case "error":
          setError(
            payload.message ||
              "The live voice session encountered an issue. Please try starting a new call."
          );
          cleanupResources("error");
          break;
        case "ended":
          if (!isEndingRef.current) {
            cleanupResources(
              payload.reason === "model_error" || payload.reason === "server_error"
                ? "error"
                : "ended"
            );
          }
          break;
        default:
          break;
      }
    };

    ws.onerror = () => {
      if (!isEndingRef.current) {
        setError(
          "Could not connect to the live voice server. Please make sure the backend is running and try again."
        );
        cleanupResources("error");
      }
    };

    ws.onclose = () => {
      if (!isEndingRef.current) {
        cleanupResources("ended");
      }
    };
  }, [
    apiBaseUrl,
    appendTranscript,
    cleanupResources,
    scheduleAiAudioChunk,
    stopAllPlayback,
  ]);

  const endCall = useCallback(() => {
    cleanupResources("ended");
  }, [cleanupResources]);

  const toggleMicMute = useCallback(() => {
    setIsMicMuted((prev) => {
      const next = !prev;
      isMutedRef.current = next;
      if (next) {
        setMicLevel(0);
      }
      return next;
    });
  }, []);

  const clearTranscript = useCallback(() => {
    setTranscript([]);
    setLastBooking(null);
    setLastGuestRequest(null);
  }, []);

  useEffect(() => {
    mountedRef.current = true;

    const handleBeforeUnload = () => {
      cleanupResources(null);
    };
    window.addEventListener("beforeunload", handleBeforeUnload);

    // Query existing mic permission state when supported.
    if (navigator.permissions?.query) {
      navigator.permissions
        .query({ name: "microphone" as PermissionName })
        .then((perm) => {
          if (mountedRef.current) {
            if (perm.state === "granted" || perm.state === "denied") {
              setMicPermission(perm.state);
            }
          }
          perm.onchange = () => {
            if (mountedRef.current && (perm.state === "granted" || perm.state === "denied" || perm.state === "prompt")) {
              setMicPermission(perm.state);
            }
          };
        })
        .catch(() => undefined);
    }

    return () => {
      mountedRef.current = false;
      window.removeEventListener("beforeunload", handleBeforeUnload);
      cleanupResources(null);
    };
  }, [cleanupResources]);

  return {
    status,
    micPermission,
    isMicMuted,
    micLevel,
    aiLevel,
    error,
    sessionId,
    transcript,
    lastBooking,
    lastGuestRequest,
    startCall,
    endCall,
    toggleMicMute,
    clearTranscript,
  };
}
