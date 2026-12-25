import type { CallEvent, Segment, Target } from "./types";

const DAY = 86_400_000;
const parse = (iso: string) => new Date(`${iso}T00:00:00Z`);
const say = (iso: string, options: Intl.DateTimeFormatOptions) =>
  parse(iso).toLocaleDateString("en-US", { ...options, timeZone: "UTC" });

export const addDays = (iso: string, days: number) => new Date(parse(iso).getTime() + days * DAY).toISOString().slice(0, 10);
export const weekday = (iso: string) => parse(iso).getUTCDay();
export const longDay = (iso: string) => say(iso, { weekday: "long", month: "long", day: "numeric" });
export const shortDay = (iso: string) => say(iso, { weekday: "short" });
export const dayNumber = (iso: string) => parse(iso).getUTCDate();

export function clock(minutes: number): string {
  const hour = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return `${hour % 12 || 12}${rest ? `:${String(rest).padStart(2, "0")}` : ""}\u00a0${hour < 12 ? "AM" : "PM"}`;
}

export function phone(number: string | null): string {
  const m = /^\+1(\d{3})(\d{3})(\d{4})$/.exec(number ?? "");
  return m ? `(${m[1]})\u00a0${m[2]}\u2011${m[3]}` : "";
}

/** Keeps "2:30 PM" and "12th" from being torn apart at the end of a line. */
export const unbroken = (text: string) =>
  text.replace(/(\d) (AM|PM)\b/g, "$1\u00a0$2").replace(/([a-y]) (\d+(?:st|nd|rd|th))/g, "$1\u00a0$2");

/** Keeps "tune-up" in one piece: a word joiner after the hyphen takes away the place where a line could end. */
export const whole = (text: string) => text.replaceAll("-", "-\u2060");

export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** The element on the right-hand side that a fact points at. */
export function anchor(target: Target | null | undefined): string | null {
  if (!target) return null;
  if (target.type === "board") return `board-${target.date}-${target.technician}-${target.start}`;
  return target.type === "price" ? `price-${target.id}` : "hours";
}

export const wordCount = (event: CallEvent): number => {
  if (event.type === "caller") return event.text.split(/\s+/).length;
  if (event.type === "agent")
    return event.segments
      .map((s) => s.text)
      .join("")
      .split(/\s+/).length;
  return 0;
};

const REASONS: Record<string, string> = {
  unknown_reference: "A time or price the system never gave",
  malformed_placeholder: "An unreadable answer",
  literal_number: "A number the model wrote itself",
  literal_date: "A date the model wrote itself",
  literal_time: "A time the model wrote itself",
  literal_price: "An amount the model wrote itself",
  price_promise: "A promise about money",
  claims_to_be_human: "A claim to be a person",
  unverified_disclosure: "Booking details for an unverified caller",
  false_completion: "A claim that something was done when it was not",
  nothing_passed_on: "A message that was never taken down",
  unspeakable: "A word the voice cannot pronounce",
  too_long: "A speech instead of an answer",
  link: "A web or email address",
  asks_for_secret: "A request for card or password details",
};
export const reason = (code: string) => REASONS[code] ?? code;

/** Splits a held-back sentence so that the offending words can be marked. */
export function marked(text: string, details: string[]): { text: string; bad: boolean }[] {
  const words = [...new Set(details)].filter((d) => d.trim()).map((d) => d.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return [{ text, bad: false }];
  return text
    .split(new RegExp(`(${words.join("|")})`, "gi"))
    .filter(Boolean)
    .map((part) => ({ text: part, bad: details.some((d) => d.toLowerCase() === part.toLowerCase()) }));
}

type ToolEvent = Extract<CallEvent, { type: "tool" }>;

/** One line for the office about what the front desk just did in the system. */
export function toolLine(event: ToolEvent, chat = false): string {
  const status = String(event.result.status ?? "");
  const slots = (event.result.slots as unknown[] | undefined)?.length ?? 0;
  const line: Record<string, Record<string, string>> = {
    find_slots: {
      ok: `Calendar: ${slots} ${slots === 1 ? "time" : "times"} to offer`,
      nothing_free: "Calendar: nothing free",
      outside_service_area: "Outside our service area",
      office_closed: "Office closed, no times offered",
    },
    book_slot: {
      booked: "Visit booked",
      slot_taken: "Time taken in the meantime",
      confirm_address: "Matched the address, asks if it is right",
      address_unclear: "Address not understood",
      not_offered_yet: "Refused: the caller has not heard that time",
    },
    reschedule_appointment: { moved: "Visit moved" },
    cancel_appointment: { cancelled: "Visit cancelled" },
    verify_caller: {
      verified: "Caller verified",
      not_verified: "Identity check failed",
      locked: "Identity check failed too often",
      more_needed: "More details needed to verify",
    },
    list_appointments: { ok: "Looked up the caller\u2019s visits" },
    get_price: { ok: "Looked up the price list" },
    get_business_info: { ok: "Looked up the opening hours" },
    take_message: { recorded: "Message left for the office" },
    transfer_to_human: { transferring: "Asked for a colleague", office_closed: "Nobody in the office" },
    report_emergency: { handled: "Emergency raised" },
    end_call: { ended: chat ? "Chat ended" : "Call ended" },
  };
  return line[event.name]?.[status] ?? `${event.name.replaceAll("_", " ")}: ${status.replaceAll("_", " ")}`;
}

interface Doing {
  phase: string;
  waiting: boolean;
  speaking: boolean;
  talking: boolean;
  caption: string;
}

/** What it says under the caller's name while the call runs. */
export function doing({ phase, waiting, speaking, talking, caption }: Doing, end: CallEvent | undefined, chat = false): string {
  if (phase === "connecting") return "Connecting";
  if (talking || caption) return "Caller is speaking";
  if (speaking) return "Front desk is speaking";
  if (phase === "closed" && end?.type === "status" && end.state === "transferred") return "Handed to a person";
  if (phase === "closed") return chat ? "Chat ended" : "Call ended";
  if (waiting) return "Front desk is checking";
  return chat ? "Waiting for the visitor" : "Listening";
}

export const facts = (segments: Segment[]) => segments.filter((s) => s.target);

/** Where each piece of an answer starts, and whether the caller missed the end of it. */
export function laid(segments: Segment[], cut?: number): { segment: Segment; from: number; lost: boolean }[] {
  let at = 0;
  return segments.map((segment) => {
    const from = at;
    at += segment.text.length;
    return { segment, from, lost: cut !== undefined && at > cut };
  });
}

/** After how many characters the caller interrupted this answer, if they did. */
export function cutAt(events: CallEvent[], index: number): number | undefined {
  if (events[index]?.type !== "agent") return undefined;
  for (const event of events.slice(index + 1)) {
    if (event.type === "interrupted") return event.heard;
    if (event.type === "agent") return undefined;
  }
  return undefined;
}

/** What an interruption means for the answer before it. */
export function missedAt(events: CallEvent[], index: number): string | undefined {
  const event = events[index];
  if (event?.type !== "interrupted") return undefined;
  if (event.heard === 0) return "The caller went on talking, so this was not said.";
  const answer = events.slice(0, index).findLast((e) => e.type === "agent");
  const lost = answer && laid(answer.segments, event.heard).some((piece) => piece.lost && piece.segment.ref);
  return lost ? "The caller cut in. What they did not hear does not count as offered." : "The caller cut in.";
}

/** How long the caller waited for this answer. */
export function timingOf(events: CallEvent[], index: number): Extract<CallEvent, { type: "timing" }> | undefined {
  if (events[index]?.type !== "agent") return undefined;
  for (const event of events.slice(index + 1)) {
    if (event.type === "timing") return event;
    if (event.type === "agent") return undefined;
  }
  return undefined;
}

export function took(ms: number): string {
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
