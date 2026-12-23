"use client";

import { useEffect, useRef, useState } from "react";

import {
  BookingSummaryCard,
  GuestRequestCard,
} from "@/components/ConfirmationCards";
import {
  LiveCallStatus,
  MicPermissionState,
  useLiveVoiceCall,
} from "@/hooks/useLiveVoiceCall";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://localhost:8000";

const STATUS_META: Record<
  LiveCallStatus,
  { label: string; badgeClass: string; dotClass: string; subtitle: string }
> = {
  idle: {
    label: "Idle",
    badgeClass: "border-stone bg-white text-slate",
    dotClass: "bg-slate/60",
    subtitle: "Ready when you are. Start a call to speak naturally with Alex.",
  },
  connecting: {
    label: "Connecting",
    badgeClass: "border-brass/50 bg-brass/10 text-brass-dark",
    dotClass: "bg-brass animate-pulse motion-reduce:animate-none",
    subtitle: "Establishing your real-time voice session...",
  },
  listening: {
    label: "Listening",
    badgeClass: "border-brass/60 bg-brass/10 text-brass-dark",
    dotClass: "bg-brass animate-pulse motion-reduce:animate-none",
    subtitle: "Go ahead — speak naturally. No need to press Send.",
  },
  thinking: {
    label: "Thinking",
    badgeClass: "border-charcoal/30 bg-sand/70 text-charcoal",
    dotClass: "bg-charcoal animate-pulse motion-reduce:animate-none",
    subtitle: "Checking Grand Horizon Resort details...",
  },
  speaking: {
    label: "Speaking",
    badgeClass: "border-emerald-300 bg-emerald-50 text-emerald-900",
    dotClass: "bg-emerald-600 animate-pulse motion-reduce:animate-none",
    subtitle: "Alex is speaking. Start talking anytime to interrupt.",
  },
  reconnecting: {
    label: "Reconnecting",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    dotClass: "bg-amber-600 animate-pulse motion-reduce:animate-none",
    subtitle: "Connection flickered — attempting to reconnect...",
  },
  error: {
    label: "Error",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    dotClass: "bg-amber-600",
    subtitle: "Something interrupted the call. You can start a new call below.",
  },
  ended: {
    label: "Ended",
    badgeClass: "border-stone bg-sand/60 text-slate",
    dotClass: "bg-slate/60",
    subtitle: "Call ended. Start a new call whenever you need assistance.",
  },
};

const MIC_PERMISSION_LABELS: Record<MicPermissionState, string> = {
  prompt: "Mic: Not requested",
  granted: "Mic: Allowed",
  denied: "Mic: Blocked",
  unsupported: "Mic: Unsupported",
};

function HorizonCrest() {
  return (
    <svg
      width="32"
      height="32"
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      className="shrink-0 text-brass"
    >
      <circle cx="16" cy="16" r="14.5" stroke="currentColor" strokeWidth="1" />
      <path
        d="M7 20H25M10 20C10 16.6863 12.6863 14 16 14C19.3137 14 22 16.6863 22 20M16 9V11.5M11 11.5L12.5 13M21 11.5L19.5 13"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

function WaveformBars({
  level,
  activeColorClass,
}: {
  level: number;
  activeColorClass: string;
}) {
  const weights = [0.45, 0.78, 1.0, 0.82, 0.52, 0.9, 0.6];
  return (
    <div
      className="flex h-10 items-center justify-center gap-1.5"
      aria-hidden="true"
    >
      {weights.map((weight, idx) => {
        const scaled = Math.max(0.16, Math.min(1, level * weight + 0.14));
        return (
          <span
            key={idx}
            className={`w-1.5 rounded-full transition-[height] duration-75 motion-reduce:transition-none ${activeColorClass}`}
            style={{ height: `${Math.round(scaled * 38)}px` }}
          />
        );
      })}
    </div>
  );
}

export default function LiveVoiceCall() {
  const call = useLiveVoiceCall(API_BASE_URL);
  const [showTranscript, setShowTranscript] = useState(false);
  const transcriptBottomRef = useRef<HTMLDivElement | null>(null);

  const isActive =
    call.status === "connecting" ||
    call.status === "listening" ||
    call.status === "thinking" ||
    call.status === "speaking" ||
    call.status === "reconnecting";

  const meta = STATUS_META[call.status];
  const dominantLevel =
    call.status === "speaking" ? call.aiLevel : isActive ? call.micLevel : 0;
  const barColor =
    call.status === "speaking"
      ? "bg-emerald-600"
      : call.status === "listening"
        ? "bg-brass"
        : "bg-stone";

  useEffect(() => {
    if (showTranscript) {
      transcriptBottomRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [call.transcript, showTranscript]);

  // Automatically reveal confirmation cards if a real booking or request was created.
  useEffect(() => {
    if (call.lastBooking || call.lastGuestRequest) {
      setShowTranscript(true);
    }
  }, [call.lastBooking, call.lastGuestRequest]);

  const orbScale = 1 + Math.min(0.14, dominantLevel * 0.16);
  const orbBorderClass =
    call.status === "speaking"
      ? "border-emerald-500/70 bg-emerald-50/70"
      : call.status === "listening"
        ? "border-brass bg-brass/10"
        : call.status === "thinking" || call.status === "connecting" || call.status === "reconnecting"
          ? "border-charcoal/30 bg-sand/60"
          : call.status === "error"
            ? "border-amber-400 bg-amber-50/60"
            : "border-stone bg-white";

  return (
    <div className="flex min-h-screen flex-col overflow-x-hidden bg-ivory text-charcoal">
      <header className="border-b border-stone/70 bg-ivory/95">
        <div className="mx-auto flex w-full max-w-4xl items-center justify-between gap-3 px-4 py-4 sm:px-8">
          <div className="flex min-w-0 items-center gap-3">
            <HorizonCrest />
            <div className="min-w-0">
              <p className="truncate font-serif text-lg font-semibold tracking-wide text-charcoal sm:text-2xl">
                Grand Horizon Resort
              </p>
              <p className="text-[10px] uppercase tracking-[0.22em] text-slate">
                AI Voice Receptionist
              </p>
            </div>
          </div>

          <span
            className="inline-flex shrink-0 items-center rounded-full border border-stone bg-white px-3 py-1 text-[11px] font-medium text-slate"
            aria-live="polite"
          >
            {MIC_PERMISSION_LABELS[call.micPermission]}
          </span>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col items-center justify-center px-4 py-10 sm:px-8 sm:py-14">
        <section
          aria-label="Real-time voice conversation with Grand Horizon Resort"
          className="w-full rounded-3xl border border-stone bg-white/95 px-6 py-8 text-center shadow-sm sm:px-10 sm:py-10"
        >
          <span
            role="status"
            aria-live="polite"
            className={`inline-flex items-center gap-2 rounded-full border px-3.5 py-1 text-xs font-semibold uppercase tracking-[0.16em] ${meta.badgeClass}`}
          >
            <span className={`h-2 w-2 rounded-full ${meta.dotClass}`} />
            {meta.label}
          </span>

          <h1 className="mt-5 font-serif text-3xl font-medium tracking-tight text-charcoal sm:text-4xl">
            Speak with Alex
          </h1>

          <p className="mx-auto mt-2.5 max-w-md text-sm leading-relaxed text-slate">
            {meta.subtitle}
          </p>

          {/* Central live voice orb & real audio waveform */}
          <div className="relative mx-auto my-8 flex h-44 w-44 items-center justify-center sm:h-48 sm:w-48">
            {(call.status === "listening" || call.status === "speaking") && (
              <span
                aria-hidden="true"
                className={`voice-pulse-ring pointer-events-none absolute inset-2 rounded-full border-2 ${
                  call.status === "speaking" ? "border-emerald-500/45" : "border-brass/50"
                }`}
              />
            )}
            <div
              className={`flex h-36 w-36 flex-col items-center justify-center rounded-full border-2 transition-transform duration-100 motion-reduce:transform-none sm:h-40 sm:w-40 ${orbBorderClass}`}
              style={{ transform: `scale(${orbScale.toFixed(3)})` }}
            >
              {call.status === "connecting" ||
              call.status === "thinking" ||
              call.status === "reconnecting" ? (
                <span
                  aria-hidden="true"
                  className="h-8 w-8 animate-spin rounded-full border-2 border-charcoal/20 border-t-brass motion-reduce:animate-none"
                />
              ) : (
                <WaveformBars
                  level={dominantLevel}
                  activeColorClass={barColor}
                />
              )}
              <span className="mt-2 text-[10px] font-medium uppercase tracking-[0.16em] text-slate">
                {call.status === "speaking"
                  ? "Alex"
                  : call.status === "listening"
                    ? call.isMicMuted
                      ? "Mic Muted"
                      : "You"
                    : call.status === "thinking"
                      ? "Working"
                      : "Live Audio"}
              </span>
            </div>
          </div>

          {/* Primary call controls */}
          <div className="flex flex-wrap items-center justify-center gap-3">
            {!isActive ? (
              <button
                type="button"
                onClick={() => void call.startCall()}
                className="inline-flex cursor-pointer items-center justify-center gap-2.5 rounded-full bg-charcoal px-8 py-3.5 text-sm font-medium tracking-wide text-ivory shadow-sm transition-colors hover:bg-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brass"
              >
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  aria-hidden="true"
                >
                  <path
                    d="M22 16.92v3a2 2 0 0 1-2.18 2 19.86 19.86 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.86 19.86 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
                <span>{call.status === "ended" || call.status === "error" ? "Start New Call" : "Start Call"}</span>
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={call.toggleMicMute}
                  aria-pressed={call.isMicMuted}
                  className={`inline-flex cursor-pointer items-center justify-center rounded-full border px-5 py-3 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass ${
                    call.isMicMuted
                      ? "border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100"
                      : "border-stone bg-white text-charcoal hover:border-brass"
                  }`}
                >
                  {call.isMicMuted ? "Unmute Mic" : "Mute Mic"}
                </button>
                <button
                  type="button"
                  onClick={call.endCall}
                  className="inline-flex cursor-pointer items-center justify-center gap-2 rounded-full bg-red-700 px-7 py-3 text-sm font-medium tracking-wide text-white shadow-sm transition-colors hover:bg-red-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-red-700"
                >
                  <span>End Call</span>
                </button>
              </>
            )}
          </div>

          {call.error && (
            <div
              role="alert"
              className="mt-6 rounded-2xl border border-amber-300 bg-amber-50 px-4 py-3 text-left text-xs leading-relaxed text-amber-900"
            >
              {call.error}
            </div>
          )}

          {/* Subtle microphone & speaker activity indicators */}
          <div className="mt-7 flex flex-wrap items-center justify-center gap-5 text-[11px] text-slate">
            <div className="flex items-center gap-2">
              <span
                className={`h-2 w-2 rounded-full ${
                  isActive && !call.isMicMuted && call.micLevel > 0.06
                    ? "bg-brass"
                    : "bg-stone"
                }`}
              />
              <span>Microphone {call.isMicMuted ? "muted" : isActive ? "live" : "standby"}</span>
            </div>
            <div className="flex items-center gap-2">
              <span
                className={`h-2 w-2 rounded-full ${
                  call.status === "speaking" ? "bg-emerald-600" : "bg-stone"
                }`}
              />
              <span>AI Receptionist {call.status === "speaking" ? "speaking" : "ready"}</span>
            </div>
          </div>

          {/* Optional live transcript toggle */}
          <div className="mt-6 border-t border-stone/60 pt-5">
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => setShowTranscript((prev) => !prev)}
                aria-expanded={showTranscript}
                className="text-xs font-medium text-slate transition-colors hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
              >
                {showTranscript ? "Hide Live Transcript" : "Show Live Transcript"}
                {call.transcript.length > 0 ? ` (${call.transcript.length})` : ""}
              </button>

              {call.transcript.length > 0 && showTranscript && (
                <button
                  type="button"
                  onClick={call.clearTranscript}
                  className="text-[11px] text-slate transition-colors hover:text-charcoal focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
                >
                  Clear
                </button>
              )}
            </div>

            {showTranscript && (
              <div
                aria-live="polite"
                className="mt-4 max-h-72 space-y-3 overflow-y-auto rounded-2xl border border-stone/70 bg-ivory/70 p-4 text-left"
              >
                {call.transcript.length === 0 ? (
                  <p className="text-center text-xs text-slate">
                    Transcript will appear here as you and Alex speak.
                  </p>
                ) : (
                  call.transcript.map((item) => (
                    <div
                      key={item.id}
                      className={`flex flex-col ${
                        item.role === "user" ? "items-end" : "items-start"
                      }`}
                    >
                      <div
                        className={`max-w-[90%] break-words rounded-2xl px-3.5 py-2 text-xs leading-relaxed ${
                          item.role === "user"
                            ? "rounded-br-sm bg-charcoal text-ivory"
                            : "rounded-bl-sm border border-stone/80 bg-white text-charcoal"
                        }`}
                      >
                        <p>{item.text}</p>
                        {item.booking && <BookingSummaryCard booking={item.booking} />}
                        {item.guestRequest && (
                          <GuestRequestCard request={item.guestRequest} />
                        )}
                      </div>
                      <span className="mt-1 px-1 text-[10px] text-slate">
                        {item.role === "user" ? "You" : "Alex"} &middot; {item.timestamp}
                      </span>
                    </div>
                  ))
                )}
                <div ref={transcriptBottomRef} />
              </div>
            )}
          </div>
        </section>

        <p className="mt-5 text-center text-[11px] text-slate">
          Real-time speech-to-speech powered by Gemini Live &middot; No audio recordings stored
        </p>
      </main>
    </div>
  );
}
