"use client";

import { useCallback, useEffect, useState } from "react";

interface TelephonyStatus {
  status: "available" | "unconfigured" | "in_call" | "degraded";
  provider: string;
  telephony_configured: boolean;
  voice_provider: string;
  voice_model: string;
  voice_live_configured: boolean;
  configured_number_masked: string | null;
  transfer_configured: boolean;
  sample_rate_hz: number;
  active_call_count: number;
  recent_call_count: number;
  setup_notes: string[];
}

interface PhoneCallRecord {
  provider_call_id: string;
  session_id: string;
  provider: string;
  caller_masked: string | null;
  called_number: string | null;
  status:
    | "connecting"
    | "in_call"
    | "processing"
    | "completed"
    | "failed"
    | "transferred";
  started_at: string;
  ended_at: string | null;
  duration_seconds: number | null;
  escalation_requested: boolean;
  transfer_status:
    | "not_requested"
    | "pending_transfer"
    | "transferred"
    | "callback_scheduled"
    | "unavailable";
  booking_references: string[];
  request_references: string[];
  tools_executed: string[];
  error_summary: string | null;
}

interface PhoneCallsResponse {
  count: number;
  active_count: number;
  calls: PhoneCallRecord[];
}

const SYSTEM_STATUS_STYLES: Record<
  TelephonyStatus["status"],
  { label: string; className: string; dotClass: string }
> = {
  available: {
    label: "Available",
    className: "border-emerald-200 bg-emerald-50 text-emerald-900",
    dotClass: "bg-emerald-600",
  },
  in_call: {
    label: "In Call",
    className: "border-brass/60 bg-brass/10 text-brass-dark",
    dotClass: "bg-brass animate-pulse motion-reduce:animate-none",
  },
  degraded: {
    label: "Partial Setup",
    className: "border-amber-300 bg-amber-50 text-amber-900",
    dotClass: "bg-amber-600",
  },
  unconfigured: {
    label: "Setup Required",
    className: "border-stone bg-sand/70 text-slate",
    dotClass: "bg-slate/60",
  },
};

const CALL_STATUS_STYLES: Record<
  PhoneCallRecord["status"],
  { label: string; className: string }
> = {
  connecting: {
    label: "Connecting",
    className: "border-stone bg-sand/70 text-charcoal",
  },
  in_call: {
    label: "In Call",
    className: "border-brass/60 bg-brass/10 text-brass-dark",
  },
  processing: {
    label: "Processing",
    className: "border-brass/50 bg-ivory text-charcoal",
  },
  completed: {
    label: "Completed",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  transferred: {
    label: "Transferred",
    className: "border-sky-200 bg-sky-50 text-sky-900",
  },
  failed: {
    label: "Failed",
    className: "border-amber-300 bg-amber-50 text-amber-900",
  },
};

function formatDuration(seconds: number | null): string {
  if (seconds === null || seconds < 0) {
    return "—";
  }
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

function formatDateTime(iso: string): string {
  try {
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

interface PhoneReceptionistDashboardProps {
  apiBaseUrl: string;
}

export default function PhoneReceptionistDashboard({
  apiBaseUrl,
}: PhoneReceptionistDashboardProps) {
  const [statusData, setStatusData] = useState<TelephonyStatus | null>(null);
  const [callsData, setCallsData] = useState<PhoneCallsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [statusRes, callsRes] = await Promise.all([
        fetch(`${apiBaseUrl}/api/telephony/status`),
        fetch(`${apiBaseUrl}/api/telephony/calls?limit=25`),
      ]);
      if (!statusRes.ok || !callsRes.ok) {
        throw new Error("Unable to load phone receptionist status.");
      }
      const nextStatus = (await statusRes.json()) as TelephonyStatus;
      const nextCalls = (await callsRes.json()) as PhoneCallsResponse;
      setStatusData(nextStatus);
      setCallsData(nextCalls);
    } catch {
      setError(
        "Unable to reach the phone receptionist API. Ensure the backend is running."
      );
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const badge = statusData
    ? SYSTEM_STATUS_STYLES[statusData.status]
    : SYSTEM_STATUS_STYLES.unconfigured;

  return (
    <section
      aria-label="Phone receptionist status and call log"
      className="mx-auto mt-8 w-full max-w-6xl space-y-6 text-left"
    >
      <div className="rounded-2xl border border-stone bg-white/95 p-5 shadow-sm sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-stone/70 pb-4">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-[0.2em] text-brass-dark">
              Real-Time Telephony &middot; Exotel AgentStream
            </p>
            <h2 className="mt-1 font-serif text-2xl font-medium text-charcoal">
              AI Phone Receptionist
            </h2>
            <p className="mt-1 text-xs text-slate">
              Live inbound telephone calls powered by real-time audio streaming
              and the existing hotel database.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold uppercase tracking-[0.12em] ${badge.className}`}
              role="status"
            >
              <span className={`h-2 w-2 rounded-full ${badge.dotClass}`} />
              {badge.label}
            </span>
            <button
              type="button"
              onClick={() => void loadData()}
              disabled={loading}
              className="rounded-full border border-stone bg-white px-3.5 py-1.5 text-xs font-medium text-charcoal transition-colors hover:border-brass hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass disabled:opacity-50"
            >
              {loading ? "Refreshing..." : "Refresh"}
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900"
          >
            {error}
          </div>
        )}

        {statusData && (
          <>
            <div className="mt-5 grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-stone/70 bg-ivory/70 px-4 py-3.5">
                <p className="text-[10px] font-medium uppercase tracking-[0.16em] text-slate">
                  Telephony Line
                </p>
                <p className="mt-1 text-sm font-semibold text-charcoal">
                  {statusData.telephony_configured ? "Connected" : "Not Configured"}
                </p>
                <p className="mt-0.5 text-[11px] text-slate">
                  {statusData.configured_number_masked
                    ? `Number: ${statusData.configured_number_masked}`
                    : "No ExoPhone configured"}
                </p>
              </div>

              <div className="rounded-xl border border-stone/70 bg-ivory/70 px-4 py-3.5">
                <p className="text-[10px] font-medium uppercase tracking-[0.16em] text-slate">
                  Real-Time Voice Engine
                </p>
                <p className="mt-1 text-sm font-semibold text-charcoal">
                  {statusData.voice_live_configured ? "Ready" : "Key Required"}
                </p>
                <p className="mt-0.5 truncate text-[11px] text-slate" title={statusData.voice_model}>
                  {statusData.voice_provider} &middot; {statusData.sample_rate_hz / 1000} kHz PCM
                </p>
              </div>

              <div className="rounded-xl border border-stone/70 bg-ivory/70 px-4 py-3.5">
                <p className="text-[10px] font-medium uppercase tracking-[0.16em] text-slate">
                  Active Calls
                </p>
                <p className="mt-1 text-2xl font-semibold text-charcoal">
                  {statusData.active_call_count}
                </p>
                <p className="mt-0.5 text-[11px] text-slate">
                  Live sessions right now
                </p>
              </div>

              <div className="rounded-xl border border-stone/70 bg-ivory/70 px-4 py-3.5">
                <p className="text-[10px] font-medium uppercase tracking-[0.16em] text-slate">
                  Human Escalation
                </p>
                <p className="mt-1 text-sm font-semibold text-charcoal">
                  {statusData.transfer_configured
                    ? "Live Transfer Ready"
                    : "Callback Fallback"}
                </p>
                <p className="mt-0.5 text-[11px] text-slate">
                  {statusData.recent_call_count} total logged{" "}
                  {statusData.recent_call_count === 1 ? "call" : "calls"}
                </p>
              </div>
            </div>

            {statusData.setup_notes.length > 0 && (
              <div className="mt-4 rounded-xl border border-stone bg-sand/40 px-4 py-3 text-xs text-slate">
                <p className="font-semibold text-charcoal">Configuration Notes</p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4">
                  {statusData.setup_notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </div>

      <div className="rounded-2xl border border-stone bg-white/95 p-5 shadow-sm sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-serif text-xl font-medium text-charcoal">
            Recent Calls
          </h3>
          {callsData && (
            <p className="text-xs text-slate">
              {callsData.count} {callsData.count === 1 ? "record" : "records"} from
              database
            </p>
          )}
        </div>

        {!loading && (!callsData || callsData.calls.length === 0) ? (
          <div className="mt-4 rounded-xl border border-dashed border-stone bg-ivory/60 px-5 py-8 text-center">
            <p className="font-serif text-lg text-charcoal">
              No phone calls recorded yet
            </p>
            <p className="mt-1 text-xs text-slate">
              Real inbound calls will appear here once Exotel AgentStream is
              connected to this backend. No sample call records are shown.
            </p>
          </div>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead>
                <tr className="border-b border-stone/70 text-[10px] uppercase tracking-[0.14em] text-slate">
                  <th className="pb-2.5 pr-4 font-semibold">Started</th>
                  <th className="pb-2.5 pr-4 font-semibold">Caller</th>
                  <th className="pb-2.5 pr-4 font-semibold">Status</th>
                  <th className="pb-2.5 pr-4 font-semibold">Duration</th>
                  <th className="pb-2.5 pr-4 font-semibold">Bookings</th>
                  <th className="pb-2.5 font-semibold">Requests</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone/40">
                {(callsData?.calls ?? []).map((call) => {
                  const st = CALL_STATUS_STYLES[call.status];
                  return (
                    <tr key={call.provider_call_id} className="align-top">
                      <td className="py-3 pr-4 text-charcoal">
                        <div>{formatDateTime(call.started_at)}</div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate">
                          {call.provider_call_id}
                        </div>
                      </td>
                      <td className="py-3 pr-4 font-mono text-charcoal">
                        {call.caller_masked ?? "Unknown"}
                      </td>
                      <td className="py-3 pr-4">
                        <span
                          className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${st.className}`}
                        >
                          {st.label}
                        </span>
                      </td>
                      <td className="py-3 pr-4 font-mono text-charcoal">
                        {formatDuration(call.duration_seconds)}
                      </td>
                      <td className="py-3 pr-4 font-mono text-charcoal">
                        {call.booking_references.length > 0
                          ? call.booking_references.join(", ")
                          : "—"}
                      </td>
                      <td className="py-3 font-mono text-charcoal">
                        {call.request_references.length > 0
                          ? call.request_references.join(", ")
                          : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
