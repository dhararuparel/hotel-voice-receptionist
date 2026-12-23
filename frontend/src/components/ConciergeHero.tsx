"use client";

import { useEffect, useState } from "react";

import ConciergeChat from "@/components/ConciergeChat";
import HotelInfoPanel from "@/components/HotelInfoPanel";
import PhoneReceptionistDashboard from "@/components/PhoneReceptionistDashboard";

type ServiceStatus = "checking" | "connected" | "offline";
type ActiveView = "overview" | "concierge" | "phone";

interface HealthPayload {
  status: string;
  service: string;
}

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://localhost:8000";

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

function MicrophoneIcon() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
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

export default function ConciergeHero() {
  const [status, setStatus] = useState<ServiceStatus>("checking");
  const [activeView, setActiveView] = useState<ActiveView>("overview");
  const chatOpen = activeView === "concierge";

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function checkBackend() {
      try {
        const response = await fetch(`${API_BASE_URL}/api/health`, {
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new Error(`Health check failed: ${response.status}`);
        }
        const data = (await response.json()) as HealthPayload;
        if (active) {
          setStatus(data.status === "ok" ? "connected" : "offline");
        }
      } catch {
        if (active && !controller.signal.aborted) {
          setStatus("offline");
        }
      }
    }

    void checkBackend();

    return () => {
      active = false;
      controller.abort();
    };
  }, []);

  const statusLabel =
    status === "connected"
      ? "Concierge Online"
      : status === "checking"
        ? "Connecting"
        : "Service Offline";

  const statusDotClass =
    status === "connected"
      ? "bg-emerald-600"
      : status === "checking"
        ? "bg-brass animate-pulse motion-reduce:animate-none"
        : "bg-stone";

  return (
    <div className="flex min-h-screen flex-col overflow-x-hidden bg-ivory">
      <header className="border-b border-stone/70 bg-ivory/95">
        <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3 px-4 py-4 sm:px-8 sm:py-5">
          <div className="flex min-w-0 items-center gap-3">
            <HorizonCrest />
            <div className="min-w-0">
              <p className="truncate font-serif text-lg font-semibold tracking-wide text-charcoal sm:text-2xl">
                Grand Horizon Resort
              </p>
              <p className="text-[10px] uppercase tracking-[0.2em] text-slate sm:text-[11px]">
                Digital Concierge
              </p>
            </div>
          </div>

          <div
            className="inline-flex shrink-0 items-center gap-2 rounded-full border border-stone bg-white/80 px-3 py-1.5 text-xs font-medium text-slate"
            aria-live="polite"
            role="status"
          >
            <span className={`h-2 w-2 rounded-full ${statusDotClass}`} />
            <span className="hidden sm:inline">{statusLabel}</span>
            <span className="sm:hidden">
              {status === "connected"
                ? "Online"
                : status === "checking"
                  ? "Checking"
                  : "Offline"}
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col justify-center px-4 py-8 sm:px-8 sm:py-12">
        <section
          aria-label="Welcome to Grand Horizon Resort AI receptionist"
          className={`mx-auto max-w-2xl text-center ${activeView !== "overview" ? "mb-2" : ""}`}
        >
          <p className="text-[11px] font-medium uppercase tracking-[0.26em] text-brass-dark">
            24/7 AI Receptionist &middot; Voice, Text &amp; Phone
          </p>

          <h1
            className={`mt-4 font-serif font-medium leading-tight tracking-tight text-charcoal ${
              activeView !== "overview"
                ? "text-3xl sm:text-4xl"
                : "text-4xl sm:text-5xl lg:text-6xl"
            }`}
          >
            {activeView === "concierge"
              ? "Grand Horizon Concierge Desk"
              : activeView === "phone"
                ? "Grand Horizon Phone System"
                : "Effortless Hospitality, Day or Night"}
          </h1>

          <div className="mx-auto mt-5 h-px w-14 bg-brass/75" />

          {activeView === "overview" ? (
            <>
              <p className="mx-auto mt-5 max-w-xl text-sm leading-relaxed text-slate sm:text-base">
                Speak naturally or chat with our virtual receptionist to check
                live room availability, compare nightly rates, confirm
                reservations, request guest services, and explore resort
                amenities.
              </p>

              <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                <button
                  type="button"
                  onClick={() => setActiveView("concierge")}
                  className="inline-flex cursor-pointer items-center justify-center gap-2.5 rounded-full bg-charcoal px-8 py-3.5 text-sm font-medium tracking-wide text-ivory shadow-sm transition-colors duration-200 hover:bg-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brass"
                >
                  <MicrophoneIcon />
                  <span>Start Conversation</span>
                </button>
                <button
                  type="button"
                  onClick={() => setActiveView("phone")}
                  className="inline-flex cursor-pointer items-center justify-center rounded-full border border-stone bg-white px-6 py-3.5 text-sm font-medium tracking-wide text-charcoal transition-colors duration-200 hover:border-brass hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brass"
                >
                  Phone Receptionist
                </button>
              </div>

              <p className="mt-3.5 text-xs text-slate">
                Supports browser voice (en-US), text fallback &amp; Exotel phone streaming
              </p>
            </>
          ) : (
            <div
              className="mt-5 inline-flex flex-wrap items-center justify-center gap-1 rounded-full border border-stone bg-white p-1"
              role="tablist"
              aria-label="Receptionist mode"
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeView === "concierge"}
                onClick={() => setActiveView("concierge")}
                className={`rounded-full px-4 py-1.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass ${
                  activeView === "concierge"
                    ? "bg-charcoal text-ivory"
                    : "text-slate hover:text-charcoal"
                }`}
              >
                Concierge Desk
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeView === "phone"}
                onClick={() => setActiveView("phone")}
                className={`rounded-full px-4 py-1.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass ${
                  activeView === "phone"
                    ? "bg-charcoal text-ivory"
                    : "text-slate hover:text-charcoal"
                }`}
              >
                Phone System
              </button>
              <button
                type="button"
                onClick={() => setActiveView("overview")}
                className="rounded-full px-3.5 py-1.5 text-xs font-medium text-slate transition-colors hover:text-charcoal focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
              >
                Overview
              </button>
            </div>
          )}
        </section>

        {chatOpen ? (
          <ConciergeChat
            apiBaseUrl={API_BASE_URL}
            onClose={() => setActiveView("overview")}
          />
        ) : activeView === "phone" ? (
          <PhoneReceptionistDashboard apiBaseUrl={API_BASE_URL} />
        ) : (
          <HotelInfoPanel apiBaseUrl={API_BASE_URL} variant="landing" />
        )}
      </main>

      <footer className="border-t border-stone/70 bg-sand/40">
        <div className="mx-auto flex w-full max-w-6xl flex-col items-center justify-between gap-1.5 px-4 py-4 text-xs text-slate sm:flex-row sm:px-8 sm:py-5">
          <p className="font-medium text-charcoal">Grand Horizon Resort</p>
          <p>AI Voice &amp; Text Receptionist</p>
        </div>
      </footer>
    </div>
  );
}
