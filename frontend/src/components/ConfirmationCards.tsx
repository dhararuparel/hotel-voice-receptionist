"use client";

export interface BookingConfirmation {
  booking_reference: string;
  guest_name: string;
  masked_email: string;
  room_id: number;
  room_number: string;
  room_type: "Standard" | "Deluxe" | "Suite";
  check_in: string;
  check_out: string;
  nights: number;
  number_of_guests: number;
  price_per_night: number;
  total_price: number;
  currency: string;
  booking_status: "confirmed" | "cancelled";
  created_at: string;
}

export interface GuestRequestConfirmation {
  request_reference: string;
  guest_name: string | null;
  room_number: string | null;
  request_type:
    | "housekeeping"
    | "maintenance"
    | "room_service"
    | "general_assistance";
  description: string;
  status: "pending" | "in_progress" | "completed";
  created_at: string;
}

const REQUEST_TYPE_LABELS: Record<string, string> = {
  housekeeping: "Housekeeping",
  maintenance: "Maintenance",
  room_service: "Room Service",
  general_assistance: "General Assistance",
};

function formatCurrency(amount: number, currency = "USD"): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
    }).format(amount);
  } catch {
    return `$${amount.toFixed(2)}`;
  }
}

export function BookingSummaryCard({
  booking,
}: {
  booking: BookingConfirmation;
}) {
  const statusClasses =
    booking.booking_status === "confirmed"
      ? "bg-emerald-50 text-emerald-800 border-emerald-200"
      : "bg-amber-50 text-amber-900 border-amber-200";

  return (
    <div
      className="mt-3 rounded-xl border border-brass/50 bg-white p-3.5 text-xs text-charcoal sm:p-4"
      role="region"
      aria-label={`Booking summary for reference ${booking.booking_reference}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-stone/60 pb-2.5">
        <div className="min-w-0">
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-brass-dark">
            Booking Summary
          </p>
          <p className="mt-0.5 break-all font-mono text-sm font-semibold text-charcoal">
            {booking.booking_reference}
          </p>
        </div>
        <span
          className={`inline-flex shrink-0 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${statusClasses}`}
        >
          {booking.booking_status}
        </span>
      </div>

      <dl className="mt-3 grid grid-cols-1 gap-x-4 gap-y-2.5 sm:grid-cols-2">
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Guest Name
          </dt>
          <dd className="font-medium text-charcoal">{booking.guest_name}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Room Type
          </dt>
          <dd className="font-medium text-charcoal">
            {booking.room_type} (Room {booking.room_number})
          </dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Check-in Date
          </dt>
          <dd className="font-medium text-charcoal">{booking.check_in}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Check-out Date
          </dt>
          <dd className="font-medium text-charcoal">{booking.check_out}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Guests
          </dt>
          <dd className="font-medium text-charcoal">
            {booking.number_of_guests}{" "}
            {booking.number_of_guests === 1 ? "Guest" : "Guests"}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Stay Length
          </dt>
          <dd className="font-medium text-charcoal">
            {booking.nights} {booking.nights === 1 ? "night" : "nights"}
          </dd>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-stone/50 pt-2.5 sm:col-span-2">
          <dt className="text-[10px] font-medium uppercase tracking-wider text-slate">
            Total Price
          </dt>
          <dd className="text-sm font-semibold text-charcoal">
            {formatCurrency(booking.total_price, booking.currency)}
          </dd>
        </div>
      </dl>
    </div>
  );
}

export function GuestRequestCard({
  request,
}: {
  request: GuestRequestConfirmation;
}) {
  const statusClasses =
    request.status === "completed"
      ? "bg-emerald-50 text-emerald-800 border-emerald-200"
      : request.status === "in_progress"
        ? "bg-brass/10 text-brass-dark border-brass/30"
        : "bg-sand/80 text-charcoal border-stone";

  return (
    <div
      className="mt-3 rounded-xl border border-stone bg-white p-3.5 text-xs text-charcoal sm:p-4"
      role="region"
      aria-label={`Guest service request ${request.request_reference}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-stone/60 pb-2.5">
        <div className="min-w-0">
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-brass-dark">
            Guest Service Request
          </p>
          <p className="mt-0.5 break-all font-mono text-sm font-semibold text-charcoal">
            {request.request_reference}
          </p>
        </div>
        <span
          className={`inline-flex shrink-0 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${statusClasses}`}
        >
          {request.status.replace("_", " ")}
        </span>
      </div>

      <dl className="mt-3 grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-2">
        <div>
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Category
          </dt>
          <dd className="font-medium text-charcoal">
            {REQUEST_TYPE_LABELS[request.request_type] ?? request.request_type}
          </dd>
        </div>
        {request.room_number && (
          <div>
            <dt className="text-[10px] uppercase tracking-wider text-slate">
              Room Number
            </dt>
            <dd className="font-medium text-charcoal">{request.room_number}</dd>
          </div>
        )}
        <div className="sm:col-span-2">
          <dt className="text-[10px] uppercase tracking-wider text-slate">
            Description
          </dt>
          <dd className="mt-0.5 leading-relaxed text-charcoal">
            {request.description}
          </dd>
        </div>
      </dl>
    </div>
  );
}
