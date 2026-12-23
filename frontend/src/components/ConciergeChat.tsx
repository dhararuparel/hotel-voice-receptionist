"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  BookingConfirmation,
  BookingSummaryCard,
  GuestRequestCard,
  GuestRequestConfirmation,
} from "@/components/ConfirmationCards";
import HotelInfoPanel from "@/components/HotelInfoPanel";
import VoiceControls from "@/components/VoiceControls";
import { useVoiceReceptionist } from "@/hooks/useVoiceReceptionist";

type ChatRole = "user" | "assistant";
type MessageSource = "text" | "voice";

interface ChatMessage {
  id: string;
  role: ChatRole;
  text: string;
  intent?: string;
  timestamp?: string;
  source?: MessageSource;
  booking?: BookingConfirmation | null;
  guestRequest?: GuestRequestConfirmation | null;
}

interface ChatApiSuccess {
  session_id: string;
  reply: string;
  intent: string;
  success: true;
  tools_used?: string[];
  booking?: BookingConfirmation | null;
  guest_request?: GuestRequestConfirmation | null;
}

interface ChatApiFailure {
  session_id?: string | null;
  error?: string;
  detail?: string;
  success?: false;
}

const SESSION_STORAGE_KEY = "ghr_chat_session_id";
const INITIAL_GREETING =
  "Welcome to Grand Horizon Resort! I'm your virtual receptionist. I can help you check room availability, compare rates, confirm a reservation, log guest service requests, or answer resort questions. How may I assist you today?";

const INTENT_LABELS: Record<string, string> = {
  greeting: "Greeting",
  hotel_information: "Hotel Information",
  room_availability: "Room Availability",
  room_pricing: "Room Pricing",
  booking: "Booking",
  guest_request: "Guest Request",
  complaint: "Complaint",
  general_question: "General Question",
  human_assistance: "Human Assistance",
};

function formatCurrentTime(): string {
  try {
    return new Intl.DateTimeFormat("en-US", {
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date());
  } catch {
    return "";
  }
}

function generateId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function getOrCreateSessionId(): string {
  if (typeof window === "undefined") {
    return "pending-session";
  }
  try {
    const existing = window.sessionStorage.getItem(SESSION_STORAGE_KEY);
    if (existing && existing.trim().length > 0) {
      return existing;
    }
    const fresh = generateId("ghr");
    window.sessionStorage.setItem(SESSION_STORAGE_KEY, fresh);
    return fresh;
  } catch {
    return generateId("ghr");
  }
}

function sanitizeGuestErrorMessage(status: number, rawMessage?: string | null): string {
  if (rawMessage && !/traceback|exception|sqlite|sqlalchemy|api_key|key=/i.test(rawMessage)) {
    return rawMessage;
  }
  if (status === 429) {
    return "Our receptionist is briefly busy. Please wait a moment and try again.";
  }
  if (status === 503) {
    return "The concierge service is temporarily unavailable. Please try again shortly.";
  }
  return "We could not complete your request just now. Please try again or reach out to the front desk.";
}

interface ConciergeChatProps {
  apiBaseUrl: string;
  onClose: () => void;
}

export default function ConciergeChat({
  apiBaseUrl,
  onClose,
}: ConciergeChatProps) {
  const [sessionId, setSessionId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "initial-greeting",
      role: "assistant",
      text: INITIAL_GREETING,
      intent: "greeting",
    },
  ]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastFailedMessage, setLastFailedMessage] = useState<{
    text: string;
    source: MessageSource;
  } | null>(null);

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const sessionIdRef = useRef<string>("");
  const inFlightRef = useRef<boolean>(false);
  const speakResponseRef = useRef<
    ((id: string, text: string, force?: boolean) => void) | null
  >(null);

  const sendMessage = useCallback(
    async (
      rawText: string,
      source: MessageSource,
      options?: { skipAppendUser?: boolean }
    ) => {
      const trimmed = rawText.trim();
      if (!trimmed || inFlightRef.current) {
        return;
      }

      const activeSessionId = sessionIdRef.current || getOrCreateSessionId();
      if (!sessionIdRef.current) {
        sessionIdRef.current = activeSessionId;
        setSessionId(activeSessionId);
      }

      if (!options?.skipAppendUser) {
        const userMessage: ChatMessage = {
          id: generateId("user"),
          role: "user",
          text: trimmed,
          timestamp: formatCurrentTime(),
          source,
        };
        setMessages((prev) => [...prev, userMessage]);
      }

      inFlightRef.current = true;
      setInput("");
      setError(null);
      setLastFailedMessage(null);
      setIsLoading(true);

      try {
        const response = await fetch(`${apiBaseUrl}/api/chat`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            session_id: activeSessionId,
            message: trimmed,
          }),
        });

        let data: ChatApiSuccess | ChatApiFailure;
        try {
          data = (await response.json()) as ChatApiSuccess | ChatApiFailure;
        } catch {
          throw new Error(sanitizeGuestErrorMessage(response.status));
        }

        if (!response.ok || !("success" in data) || !data.success) {
          const failure = data as ChatApiFailure;
          const rawMsg =
            failure.error ||
            (typeof failure.detail === "string" ? failure.detail : null);
          throw new Error(sanitizeGuestErrorMessage(response.status, rawMsg));
        }

        const okData = data as ChatApiSuccess;
        const replyId = generateId("assistant");
        setMessages((prev) => [
          ...prev,
          {
            id: replyId,
            role: "assistant",
            text: okData.reply,
            intent: okData.intent,
            timestamp: formatCurrentTime(),
            booking: okData.booking ?? null,
            guestRequest: okData.guest_request ?? null,
          },
        ]);

        // Speak the actual backend response once (deduplicated & skipped if muted).
        speakResponseRef.current?.(replyId, okData.reply);
      } catch (err) {
        const fallback =
          "Unable to reach the concierge service right now. Please check your connection and try again.";
        const message =
          err instanceof Error && err.message && !/failed to fetch/i.test(err.message)
            ? err.message
            : fallback;
        setError(message);
        setLastFailedMessage({ text: trimmed, source });
      } finally {
        inFlightRef.current = false;
        setIsLoading(false);
        if (source === "text") {
          inputRef.current?.focus();
        }
      }
    },
    [apiBaseUrl]
  );

  const handleVoiceTranscript = useCallback(
    (transcript: string) => {
      void sendMessage(transcript, "voice");
    },
    [sendMessage]
  );

  const voice = useVoiceReceptionist({
    isProcessing: isLoading,
    onFinalTranscript: handleVoiceTranscript,
  });

  useEffect(() => {
    speakResponseRef.current = voice.speakResponse;
  }, [voice.speakResponse]);

  useEffect(() => {
    const active = getOrCreateSessionId();
    sessionIdRef.current = active;
    setSessionId(active);
    setMessages((prev) =>
      prev.map((m) =>
        m.id === "initial-greeting" && !m.timestamp
          ? { ...m, timestamp: formatCurrentTime() }
          : m
      )
    );
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading, voice.interimTranscript]);

  function handleNewSession() {
    voice.resetSpeechState();
    const fresh = generateId("ghr");
    try {
      window.sessionStorage.setItem(SESSION_STORAGE_KEY, fresh);
    } catch {
      // Ignore storage errors in restricted contexts.
    }
    sessionIdRef.current = fresh;
    setSessionId(fresh);
    setMessages([
      {
        id: generateId("greeting"),
        role: "assistant",
        text: INITIAL_GREETING,
        intent: "greeting",
        timestamp: formatCurrentTime(),
      },
    ]);
    setError(null);
    setLastFailedMessage(null);
    setInput("");
    inputRef.current?.focus();
  }

  function handleClose() {
    voice.resetSpeechState();
    onClose();
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || inFlightRef.current) {
      return;
    }
    voice.stopSpeaking();
    voice.clearVoiceError();
    void sendMessage(trimmed, "text");
  }

  function handleQuickPrompt(prompt: string) {
    if (inFlightRef.current) {
      return;
    }
    voice.stopSpeaking();
    voice.clearVoiceError();
    void sendMessage(prompt, "text");
  }

  function handleRetry() {
    if (lastFailedMessage) {
      void sendMessage(lastFailedMessage.text, lastFailedMessage.source, {
        skipAppendUser: true,
      });
      return;
    }
    if (voice.voiceError) {
      voice.clearVoiceError();
      if (voice.recognitionSupported) {
        voice.startListening();
      }
    }
  }

  const sessionBookingCount = messages.filter((m) => Boolean(m.booking)).length;
  const sessionRequestCount = messages.filter((m) => Boolean(m.guestRequest)).length;

  const combinedError = error || voice.voiceError;
  const effectiveStatus =
    error && !voice.isListening && !isLoading ? "error" : voice.status;

  return (
    <div className="mx-auto mt-8 grid w-full max-w-6xl grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start">
      <section
        aria-label="Grand Horizon Resort receptionist conversation"
        className="min-w-0 overflow-hidden rounded-2xl border border-stone bg-white/95 text-left shadow-sm lg:col-span-8"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-stone/70 bg-sand/50 px-4 py-3.5 sm:px-6">
          <div className="min-w-0">
            <h2 className="font-serif text-xl font-medium text-charcoal">
              Virtual Front Desk
            </h2>
            <p className="text-[11px] uppercase tracking-[0.16em] text-slate">
              Voice &amp; Text Concierge &middot; Live Resort System
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleNewSession}
              className="rounded-full border border-stone bg-white px-3 py-1.5 text-xs font-medium text-slate transition-colors hover:border-brass hover:text-charcoal focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
            >
              Clear Conversation
            </button>
            <button
              type="button"
              onClick={handleClose}
              className="rounded-full px-2.5 py-1.5 text-xs font-medium text-slate transition-colors hover:bg-stone/40 hover:text-charcoal focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
              aria-label="Return to resort overview"
            >
              Overview
            </button>
          </div>
        </div>

        <VoiceControls
          status={effectiveStatus}
          recognitionSupported={voice.recognitionSupported}
          synthesisSupported={voice.synthesisSupported}
          selectedVoiceName={voice.selectedVoiceName}
          noEnglishVoiceWarning={voice.noEnglishVoiceWarning}
          isListening={voice.isListening}
          isSpeaking={voice.isSpeaking}
          isMuted={voice.isMuted}
          isProcessing={isLoading}
          interimTranscript={voice.interimTranscript}
          hasError={Boolean(combinedError)}
          onStartListening={() => {
            setError(null);
            voice.startListening();
          }}
          onStopListening={voice.stopListening}
          onStopSpeaking={voice.stopSpeaking}
          onToggleMute={voice.toggleMute}
          onRetry={handleRetry}
        />

        <div
          className="max-h-[430px] min-h-[260px] space-y-4 overflow-y-auto px-4 py-5 sm:px-6"
          aria-live="polite"
          aria-label="Conversation messages"
        >
          {messages.length === 0 ? (
            <div className="flex h-48 flex-col items-center justify-center rounded-xl border border-dashed border-stone bg-ivory/60 px-4 text-center">
              <p className="font-serif text-lg text-charcoal">
                Ready when you are
              </p>
              <p className="mt-1 text-xs text-slate">
                Click the microphone or type a message below to begin.
              </p>
            </div>
          ) : (
            messages.map((msg) => {
              const isUser = msg.role === "user";
              const intentLabel = msg.intent ? INTENT_LABELS[msg.intent] : undefined;

              return (
                <div
                  key={msg.id}
                  className={`flex ${isUser ? "justify-end" : "justify-start"}`}
                >
                  <div
                    className={`min-w-0 max-w-[92%] break-words rounded-2xl px-4 py-3 text-sm leading-relaxed sm:max-w-[82%] ${
                      isUser
                        ? "rounded-br-sm bg-charcoal text-ivory"
                        : "rounded-bl-sm border border-stone/80 bg-ivory text-charcoal"
                    }`}
                  >
                    <p className="whitespace-pre-wrap">{msg.text}</p>

                    {!isUser && msg.booking && (
                      <BookingSummaryCard booking={msg.booking} />
                    )}

                    {!isUser && msg.guestRequest && (
                      <GuestRequestCard request={msg.guestRequest} />
                    )}

                    <div
                      className={`mt-2 flex flex-wrap items-center justify-between gap-3 text-[10px] ${
                        isUser ? "text-ivory/75" : "text-slate"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        {!isUser && intentLabel && (
                          <span className="font-medium uppercase tracking-[0.14em] text-brass-dark">
                            {intentLabel}
                          </span>
                        )}
                        {isUser && msg.source && (
                          <span className="uppercase tracking-[0.14em]">
                            {msg.source}
                          </span>
                        )}
                        {msg.timestamp && <span>{msg.timestamp}</span>}
                      </div>

                      {!isUser && voice.synthesisSupported && (
                        <button
                          type="button"
                          onClick={() => voice.speakResponse(msg.id, msg.text, true)}
                          className="rounded px-1 py-0.5 font-medium uppercase tracking-[0.12em] text-slate transition-colors hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
                          aria-label="Play this response aloud"
                        >
                          Play
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}

          {isLoading && (
            <div className="flex justify-start" role="status" aria-live="polite">
              <div className="inline-flex items-center gap-2 rounded-2xl rounded-bl-sm border border-stone/80 bg-ivory px-4 py-3 text-xs text-slate">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brass motion-reduce:animate-none" />
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brass [animation-delay:150ms] motion-reduce:animate-none" />
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brass [animation-delay:300ms] motion-reduce:animate-none" />
                <span className="ml-1">Receptionist is responding...</span>
              </div>
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        {combinedError && (
          <div
            role="alert"
            className="mx-4 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300/80 bg-amber-50 px-4 py-2.5 text-xs text-amber-900 sm:mx-6"
          >
            <span className="min-w-0 flex-1">{combinedError}</span>
            <button
              type="button"
              onClick={handleRetry}
              className="shrink-0 rounded-full border border-amber-400 bg-white px-3 py-1 font-medium text-amber-900 transition-colors hover:bg-amber-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-700"
            >
              Retry
            </button>
          </div>
        )}

        <form
          onSubmit={handleSubmit}
          className="border-t border-stone/70 bg-ivory/80 px-4 py-3.5 sm:px-6"
        >
          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
            <input
              ref={inputRef}
              type="text"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              placeholder="Type a message (availability, pricing, bookings, requests)..."
              maxLength={2000}
              disabled={isLoading}
              className="min-w-0 flex-1 rounded-full border border-stone bg-white px-4 py-2.5 text-sm text-charcoal placeholder:text-slate/75 focus:border-brass focus:outline-none focus-visible:ring-2 focus-visible:ring-brass/30 disabled:opacity-60"
              aria-label="Message to the receptionist"
            />
            <button
              type="submit"
              disabled={isLoading || !input.trim()}
              className="inline-flex shrink-0 items-center justify-center rounded-full bg-charcoal px-5 py-2.5 text-sm font-medium text-ivory transition-colors hover:bg-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isLoading ? "Sending..." : "Send"}
            </button>
          </div>
          <p className="mt-2 truncate px-1 text-[11px] text-slate">
            Voice &amp; text share one continuous session &middot; Session:{" "}
            <span className="font-mono">{sessionId || "initializing..."}</span>
          </p>
        </form>
      </section>

      <div className="min-w-0 lg:col-span-4">
        <HotelInfoPanel
          apiBaseUrl={apiBaseUrl}
          variant="sidebar"
          onQuickPrompt={handleQuickPrompt}
          sessionBookingCount={sessionBookingCount}
          sessionRequestCount={sessionRequestCount}
        />
      </div>
    </div>
  );
}
