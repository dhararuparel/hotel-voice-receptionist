"use client";

import { useEffect, useState } from "react";

interface RoomRecord {
  id: number;
  room_number: string;
  room_type: "Standard" | "Deluxe" | "Suite";
  description: string;
  capacity: number;
  price_per_night: number;
  status: "available" | "maintenance" | "out_of_service";
}

interface RoomsApiResponse {
  count: number;
  rooms: RoomRecord[];
}

interface RoomCategorySummary {
  roomType: "Standard" | "Deluxe" | "Suite";
  roomCount: number;
  maxCapacity: number;
  startingRate: number | null;
  tagline: string;
}

const ROOM_TAGLINES: Record<"Standard" | "Deluxe" | "Suite", string> = {
  Standard: "Garden & courtyard rooms for comfortable stays",
  Deluxe: "Ocean & lagoon-view rooms with private balconies",
  Suite: "Expansive suites with separate living spaces",
};

const ESSENTIALS = [
  {
    label: "Check-in / Check-out",
    value: "2:00 PM / 11:00 AM",
    detail: "Valid photo ID required at check-in",
  },
  {
    label: "Breakfast",
    value: "7:00 AM – 10:30 AM",
    detail: "Daily buffet at The Horizon Terrace",
  },
  {
    label: "Restaurant",
    value: "7:00 AM – 11:00 PM",
    detail: "All-day dining at The Horizon Terrace",
  },
  {
    label: "Swimming Pool",
    value: "6:00 AM – 9:00 PM",
    detail: "Heated outdoor infinity pool",
  },
  {
    label: "Wi-Fi",
    value: "Complimentary",
    detail: "High-speed access throughout the resort",
  },
  {
    label: "Parking",
    value: "Complimentary",
    detail: "On-site guest parking (valet on request)",
  },
];

function formatUsd(amount: number): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `$${amount.toFixed(0)}`;
  }
}

function summarizeRooms(rooms: RoomRecord[]): RoomCategorySummary[] {
  const order: Array<"Standard" | "Deluxe" | "Suite"> = [
    "Standard",
    "Deluxe",
    "Suite",
  ];
  return order.map((roomType) => {
    const matching = rooms.filter(
      (r) => r.room_type === roomType && r.status === "available"
    );
    const allOfType = rooms.filter((r) => r.room_type === roomType);
    const source = matching.length > 0 ? matching : allOfType;
    const minRate =
      source.length > 0
        ? Math.min(...source.map((r) => r.price_per_night))
        : null;
    const maxCap =
      source.length > 0 ? Math.max(...source.map((r) => r.capacity)) : 0;

    return {
      roomType,
      roomCount: matching.length,
      maxCapacity: maxCap,
      startingRate: minRate,
      tagline: ROOM_TAGLINES[roomType],
    };
  });
}

interface HotelInfoPanelProps {
  apiBaseUrl: string;
  variant: "landing" | "sidebar";
  onQuickPrompt?: (prompt: string) => void;
  sessionBookingCount?: number;
  sessionRequestCount?: number;
}

export default function HotelInfoPanel({
  apiBaseUrl,
  variant,
  onQuickPrompt,
  sessionBookingCount = 0,
  sessionRequestCount = 0,
}: HotelInfoPanelProps) {
  const [rooms, setRooms] = useState<RoomRecord[] | null>(null);
  const [roomsError, setRoomsError] = useState(false);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function loadRooms() {
      try {
        const res = await fetch(`${apiBaseUrl}/api/rooms`, {
          signal: controller.signal,
        });
        if (!res.ok) {
          throw new Error(`Rooms request failed: ${res.status}`);
        }
        const data = (await res.json()) as RoomsApiResponse;
        if (active && Array.isArray(data.rooms)) {
          setRooms(data.rooms);
          setRoomsError(false);
        }
      } catch {
        if (active && !controller.signal.aborted) {
          setRoomsError(true);
        }
      }
    }

    void loadRooms();

    return () => {
      active = false;
      controller.abort();
    };
  }, [apiBaseUrl]);

  const categories = summarizeRooms(rooms ?? []);

  if (variant === "landing") {
    return (
      <section
        aria-label="Grand Horizon Resort information"
        className="mt-12 space-y-8 border-t border-stone/80 pt-10 sm:mt-14"
      >
        <div>
          <h2 className="text-center font-serif text-2xl font-medium text-charcoal sm:text-left">
            Resort Essentials
          </h2>
          <div className="mt-5 grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
            {ESSENTIALS.map((item) => (
              <div
                key={item.label}
                className="rounded-xl border border-stone/80 bg-white/80 px-4 py-3.5 text-left"
              >
                <p className="text-[11px] font-medium uppercase tracking-[0.16em] text-brass-dark">
                  {item.label}
                </p>
                <p className="mt-1 text-sm font-semibold text-charcoal">
                  {item.value}
                </p>
                <p className="mt-0.5 text-xs text-slate">{item.detail}</p>
              </div>
            ))}
          </div>
        </div>

        <div>
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="font-serif text-2xl font-medium text-charcoal">
              Room Categories
            </h2>
            {rooms && (
              <p className="text-xs text-slate">
                {rooms.filter((r) => r.status === "available").length} rooms in
                active inventory
              </p>
            )}
          </div>
          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
            {categories.map((cat) => (
              <div
                key={cat.roomType}
                className="flex flex-col justify-between rounded-xl border border-stone/80 bg-white/85 px-4 py-4 text-left"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-serif text-xl font-medium text-charcoal">
                      {cat.roomType}
                    </h3>
                    {cat.startingRate !== null && (
                      <span className="text-xs font-semibold text-brass-dark">
                        From {formatUsd(cat.startingRate)}/night
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-slate">
                    {cat.tagline}
                  </p>
                </div>
                {cat.maxCapacity > 0 && (
                  <p className="mt-3 border-t border-stone/50 pt-2 text-[11px] text-slate">
                    Up to {cat.maxCapacity} guests &middot; {cat.roomCount}{" "}
                    {cat.roomCount === 1 ? "room" : "rooms"} listed
                  </p>
                )}
              </div>
            ))}
          </div>
          {roomsError && (
            <p className="mt-2.5 text-xs text-slate">
              Live room rates are shown when the concierge service is online.
            </p>
          )}
        </div>
      </section>
    );
  }

  const quickPrompts = [
    "Check Deluxe room availability for 2 guests.",
    "What are breakfast and pool hours?",
    "I need extra towels sent to my room.",
  ];

  return (
    <aside
      aria-label="Resort guide and quick actions"
      className="space-y-4 text-left"
    >
      {(sessionBookingCount > 0 || sessionRequestCount > 0) && (
        <div className="rounded-2xl border border-brass/50 bg-white/95 p-4 shadow-sm">
          <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-brass-dark">
            Current Session Activity
          </p>
          <div className="mt-2.5 grid grid-cols-2 gap-2.5">
            <div className="rounded-xl bg-ivory px-3 py-2">
              <p className="text-lg font-semibold text-charcoal">
                {sessionBookingCount}
              </p>
              <p className="text-[11px] text-slate">
                {sessionBookingCount === 1 ? "Booking" : "Bookings"}
              </p>
            </div>
            <div className="rounded-xl bg-ivory px-3 py-2">
              <p className="text-lg font-semibold text-charcoal">
                {sessionRequestCount}
              </p>
              <p className="text-[11px] text-slate">
                {sessionRequestCount === 1 ? "Request" : "Requests"}
              </p>
            </div>
          </div>
        </div>
      )}

      <div className="rounded-2xl border border-stone bg-white/95 p-4 shadow-sm sm:p-5">
        <h3 className="font-serif text-lg font-medium text-charcoal">
          Resort Essentials
        </h3>
        <dl className="mt-3 space-y-2.5 text-xs">
          {ESSENTIALS.map((item) => (
            <div
              key={item.label}
              className="flex items-start justify-between gap-3 border-b border-stone/40 pb-2 last:border-b-0 last:pb-0"
            >
              <dt className="text-slate">{item.label}</dt>
              <dd className="text-right font-medium text-charcoal">
                {item.value}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="rounded-2xl border border-stone bg-white/95 p-4 shadow-sm sm:p-5">
        <h3 className="font-serif text-lg font-medium text-charcoal">
          Room Categories
        </h3>
        <ul className="mt-3 space-y-2.5 text-xs">
          {categories.map((cat) => (
            <li
              key={cat.roomType}
              className="rounded-xl border border-stone/60 bg-ivory/70 px-3 py-2.5"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-charcoal">
                  {cat.roomType}
                </span>
                {cat.startingRate !== null ? (
                  <span className="font-medium text-brass-dark">
                    From {formatUsd(cat.startingRate)}/nt
                  </span>
                ) : (
                  <span className="text-[11px] text-slate">Ask for rates</span>
                )}
              </div>
              <p className="mt-0.5 text-[11px] text-slate">
                {cat.maxCapacity > 0
                  ? `Up to ${cat.maxCapacity} guests · ${cat.roomCount} listed`
                  : cat.tagline}
              </p>
            </li>
          ))}
        </ul>
      </div>

      {onQuickPrompt && (
        <div className="rounded-2xl border border-stone bg-sand/40 p-4 sm:p-5">
          <h3 className="font-serif text-lg font-medium text-charcoal">
            Quick Enquiries
          </h3>
          <p className="mt-1 text-[11px] text-slate">
            Tap to send a message to the receptionist:
          </p>
          <div className="mt-3 flex flex-col gap-2">
            {quickPrompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => onQuickPrompt(prompt)}
                className="rounded-xl border border-stone bg-white px-3 py-2 text-left text-xs text-charcoal transition-colors hover:border-brass hover:text-brass-dark focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brass"
              >
                {prompt}
              </button>
            ))}
          </div>
        </div>
      )}
    </aside>
  );
}
