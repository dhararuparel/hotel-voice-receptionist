"use client";

import type { VoiceStatus } from "@/hooks/useVoiceReceptionist";

interface VoiceControlsProps {
  status: VoiceStatus;
  recognitionSupported: boolean;
  synthesisSupported: boolean;
  selectedVoiceName: string | null;
  noEnglishVoiceWarning: boolean;
  isListening: boolean;
  isSpeaking: boolean;
  isMuted: boolean;
  isProcessing: boolean;
  interimTranscript: string;
  hasError: boolean;
  onStartListening: () => void;
  onStopListening: () => void;
  onStopSpeaking: () => void;
  onToggleMute: () => void;
  onRetry: () => void;
}

const STATUS_META: Record<
  VoiceStatus,
  { label: string; dotClass: string; badgeClass: string; hint: string }
> = {
  idle: {
    label: "Idle",
    dotClass: "bg-slate/60",
    badgeClass: "border-stone bg-white text-slate",
    hint: "Click the microphone to speak, or type a message below.",
  },
  listening: {
    label: "Listening",
    dotClass: "bg-brass animate-pulse",
    badgeClass: "border-brass/70 bg-brass/10 text-brass-dark",
    hint: "Speak naturally in English. Click stop when finished.",
  },
  processing: {
    label: "Processing",
    dotClass: "bg-charcoal animate-pulse",
    badgeClass: "border-charcoal/30 bg-sand/70 text-charcoal",
    hint: "Checking with our receptionist and live hotel system...",
  },
  speaking: {
    label: "Speaking",
    dotClass: "bg-emerald-600 animate-pulse",
    badgeClass: "border-emerald-300 bg-emerald-50 text-emerald-900",
    hint: "Playing response. Click the microphone to interrupt and speak.",
  },
  error: {
    label: "Error",
    dotClass: "bg-amber-600",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    hint: "Voice input hit an issue. Retry or continue using text below.",
  },
};

function MicSvg() {
  return (
    <svg
      width="28"
      height="28"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <rect
        x="9"
        y="3"
        width="6"
        height="11"
        rx="3"
        stroke="currentColor"
        strokeWidth="1.8"
      />
      <path
        d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

function StopSvg() {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
    >
      <rect x="6" y="6" width="12" height="12" rx="2.5" />
    </svg>
  );
}

function WaveformSvg() {
  return (
    <div className="flex h-7 items-center gap-1" aria-hidden="true">
      <span className="voice-wave-bar h-3.5 w-1 rounded-full bg-current [animation-delay:0ms]" />
      <span className="voice-wave-bar h-6 w-1 rounded-full bg-current [animation-delay:140ms]" />
      <span className="voice-wave-bar h-4 w-1 rounded-full bg-current [animation-delay:280ms]" />
      <span className="voice-wave-bar h-6 w-1 rounded-full bg-current [animation-delay:120ms]" />
      <span className="voice-wave-bar h-3.5 w-1 rounded-full bg-current [animation-delay:240ms]" />
    </div>
  );
}

function SpeakerOnSvg() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M11 5 6 9H3v6h3l5 4V5Z"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <path
        d="M15.5 8.5a5 5 0 0 1 0 7M18.5 6a9 9 0 0 1 0 12"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

function SpeakerMutedSvg() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M11 5 6 9H3v6h3l5 4V5Z"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <path
        d="m22 9-6 6m0-6 6 6"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

export default function VoiceControls({
  status,
  recognitionSupported,
  synthesisSupported,
  selectedVoiceName,
  noEnglishVoiceWarning,
  isListening,
  isSpeaking,
  isMuted,
  isProcessing,
  interimTranscript,
  hasError,
  onStartListening,
  onStopListening,
  onStopSpeaking,
  onToggleMute,
  onRetry,
}: VoiceControlsProps) {
  const meta = STATUS_META[status];

  function handlePrimaryMicClick() {
    if (isListening) {
      onStopListening();
      return;
    }
    if (isProcessing) {
      return;
    }
    // Also interrupts active speech synthesis inside startListening.
    onStartListening();
  }

  const micButtonAriaLabel = isListening
    ? "Stop listening"
    : isSpeaking
      ? "Interrupt response and start listening"
      : isProcessing
        ? "Processing request"
        : "Start voice listening";

  const micColorClass = isListening
    ? "bg-brass text-ivory hover:bg-brass-dark"
    : isSpeaking
      ? "bg-emerald-700 text-ivory hover:bg-charcoal"
      : isProcessing
        ? "bg-sand text-charcoal cursor-wait"
        : status === "error"
          ? "bg-charcoal text-ivory ring-2 ring-amber-400/80 hover:bg-brass-dark"
          : "bg-charcoal text-ivory hover:bg-brass-dark";

  return (
    <div className="border-b border-stone/70 bg-ivory/60 px-5 py-4 sm:px-6">
      <div className="flex flex-col items-center gap-3 sm:flex-row sm:justify-between">
        <div className="flex w-full items-center gap-3.5 sm:w-auto sm:gap-4">
          <div className="relative flex shrink-0 items-center justify-center">
            {isListening && (
              <span
                aria-hidden="true"
                className="voice-pulse-ring pointer-events-none absolute inset-0 rounded-full border-2 border-brass"
              />
            )}
            {isSpeaking && (
              <span
                aria-hidden="true"
                className="voice-pulse-ring pointer-events-none absolute inset-0 rounded-full border border-emerald-500/70"
              />
            )}
            <button
              type="button"
              onClick={handlePrimaryMicClick}
              disabled={!recognitionSupported || isProcessing}
              aria-label={micButtonAriaLabel}
              aria-pressed={isListening}
              className={`relative flex h-14 w-14 shrink-0 items-center justify-center rounded-full shadow-sm transition-colors duration-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brass disabled:cursor-not-allowed disabled:opacity-50 sm:h-16 sm:w-16 ${micColorClass}`}
            >
              {isListening ? (
                <StopSvg />
              ) : isSpeaking ? (
                <WaveformSvg />
              ) : isProcessing ? (
                <span
                  aria-hidden="true"
                  className="h-5 w-5 animate-spin rounded-full border-2 border-charcoal/25 border-t-charcoal motion-reduce:animate-none sm:h-6 sm:w-6"
                />
              ) : (
                <MicSvg />
              )}
            </button>
          </div>

          <div className="min-w-0 text-left">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.14em] ${meta.badgeClass}`}
                aria-live="polite"
              >
                <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
                {meta.label}
              </span>
              {synthesisSupported && selectedVoiceName && !isMuted && (
                <span className="hidden max-w-[180px] truncate text-[11px] text-slate md:inline">
                  {selectedVoiceName}
                </span>
              )}
            </div>
            <p className="mt-1.5 text-xs leading-snug text-slate">{meta.hint}</p>
          </div>
        </div>

        <div className="flex w-full flex-wrap items-center justify-start gap-2 sm:w-auto sm:justify-end">
          {isListening ? (
            <button
              type="button"
              onClick={onStopListening}
              className="rounded-full border border-brass bg-brass/10 px-3 py-1.5 text-xs font-medium text-brass-dark transition-colors hover:bg-brass hover:text-ivory focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
            >
              Stop Listening
            </button>
          ) : (
            <button
              type="button"
              onClick={handlePrimaryMicClick}
              disabled={!recognitionSupported || isProcessing}
              className="rounded-full border border-stone bg-white px-3 py-1.5 text-xs font-medium text-charcoal transition-colors hover:border-brass hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSpeaking ? "Interrupt & Speak" : "Start Listening"}
            </button>
          )}

          {isSpeaking && (
            <button
              type="button"
              onClick={onStopSpeaking}
              className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-900 transition-colors hover:bg-emerald-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-700"
            >
              Stop Audio
            </button>
          )}

          {synthesisSupported && (
            <button
              type="button"
              onClick={onToggleMute}
              aria-pressed={isMuted}
              aria-label={isMuted ? "Unmute spoken responses" : "Mute spoken responses"}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass ${
                isMuted
                  ? "border-stone bg-sand/70 text-slate hover:border-brass hover:text-charcoal"
                  : "border-stone bg-white text-charcoal hover:border-brass"
              }`}
            >
              {isMuted ? <SpeakerMutedSvg /> : <SpeakerOnSvg />}
              <span>{isMuted ? "Unmute" : "Mute"}</span>
            </button>
          )}

          {hasError && (
            <button
              type="button"
              onClick={onRetry}
              className="rounded-full border border-amber-400 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900 transition-colors hover:bg-amber-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-700"
            >
              Retry
            </button>
          )}
        </div>
      </div>

      {isListening && (
        <div
          className="mt-3 rounded-xl border border-brass/40 bg-white px-4 py-2.5 text-left"
          aria-live="polite"
        >
          <p className="text-[10px] font-medium uppercase tracking-[0.16em] text-brass-dark">
            Live Transcript
          </p>
          <p className="mt-0.5 text-sm text-charcoal">
            {interimTranscript || "Listening for your voice..."}
          </p>
        </div>
      )}

      {!recognitionSupported && (
        <p className="mt-3 rounded-xl border border-stone bg-sand/50 px-3.5 py-2 text-xs text-slate">
          Voice recognition is not supported in this browser. For microphone
          input, use Google Chrome or Microsoft Edge. You can continue chatting
          using the text input below.
        </p>
      )}

      {!synthesisSupported && (
        <p className="mt-2 text-xs text-slate">
          Spoken playback is unavailable in this browser; AI replies will appear
          as text.
        </p>
      )}

      {synthesisSupported && noEnglishVoiceWarning && (
        <p className="mt-2 text-xs text-slate">
          No English voice was detected on this system; using the browser&apos;s
          default voice.
        </p>
      )}
    </div>
  );
}
