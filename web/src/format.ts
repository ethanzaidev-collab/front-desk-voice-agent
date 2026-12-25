import type { CallEvent, Segment, Target } from "./types";

const DAY = 86_400_000;
const parse = (iso: string) => new Date(`${iso}T00:00:00Z`);
const say = (iso: string, options: Intl.DateTimeFormatOptions) =>
  parse(iso).toLocaleDateString("en-US", { ...options, timeZone: "UTC" });

export const addDays = (iso: string, days: number) =>
  new Date(parse(iso).getTime() + days * DAY).toISOString().slice(0, 10);
export const weekday = (iso: string) => parse(iso).getUTCDay();
export const longDay = (iso: string) => say(iso, { weekday: "long", month: "long", day: "numeric" });
export const shortDay = (iso: string) => say(iso, { weekday: "short" });
export const dayNumber = (iso: string) => parse(iso).getUTCDate();

export function clock(minutes: number): string {
  const hour = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const half = hour < 12 ? "AM" : "PM";
  return `${hour % 12 || 12}${rest ? `:${String(rest).padStart(2, "0")}` : ""} ${half}`;
}

export function phone(number: string | null): string {
  const m = /^\+1(\d{3})(\d{3})(\d{4})$/.exec(number ?? "");
  return m ? `(${m[1]}) ${m[2]}-${m[3]}` : "";
}

/** The element on the right-hand side that a fact points at. */
export function anchor(target: Target | null | undefined): string | null {
  if (!target) return null;
  if (target.type === "board") return `board-${target.date}-${target.technician}-${target.start}`;
  return target.type === "price" ? `price-${target.id}` : "hours";
}

export const sentence = (segments: Segment[]) => segments.map((s) => s.text).join("");

const REASONS: Record<string, string> = {
  unknown_reference: "a time or price the system never gave",
  malformed_placeholder: "an unreadable answer",
  literal_number: "a number the model wrote itself",
  literal_date: "a date the model wrote itself",
  literal_time: "a time the model wrote itself",
  literal_price: "an amount the model wrote itself",
  price_promise: "a promise about the price",
  claims_to_be_human: "a claim to be a person",
  unverified_disclosure: "booking details for an unverified caller",
  false_completion: "a claim that something was done when it was not",
};
export const reason = (code: string) => REASONS[code] ?? code;

/** One line for the office about what the front desk just did in the system. */
export function toolLine(event: Extract<CallEvent, { type: "tool" }>): string {
  const status = String(event.result.status ?? "");
  const slots = (event.result.slots as unknown[] | undefined)?.length ?? 0;
  const line: Record<string, Record<string, string>> = {
    find_slots: {
      ok: `Checked the calendar: ${slots} ${slots === 1 ? "time" : "times"} to offer`,
      nothing_free: "Checked the calendar: nothing free",
      outside_service_area: "Checked the area: outside our service area",
      office_closed: "Office closed, so no times are offered",
    },
    book_slot: { booked: "Booked the visit", slot_taken: "That time was taken in the meantime" },
    reschedule_appointment: { moved: "Moved the visit" },
    cancel_appointment: { cancelled: "Cancelled the visit" },
    verify_caller: {
      verified: "Caller verified by number and name",
      not_verified: "Identity check failed",
      locked: "Identity check failed too often",
      more_needed: "More details needed to verify the caller",
    },
    list_appointments: { ok: "Looked up the caller's visits" },
    get_price: { ok: "Looked up the price list" },
    get_business_info: { ok: "Looked up the opening hours" },
    take_message: { recorded: "Left a message for the office" },
    transfer_to_human: { transferring: "Asked for a colleague", office_closed: "Nobody in the office to transfer to" },
    report_emergency: { handled: "Raised an emergency" },
    end_call: { ended: "Ended the call" },
  };
  return line[event.name]?.[status] ?? `${event.name.replaceAll("_", " ")}: ${status.replaceAll("_", " ")}`;
}
