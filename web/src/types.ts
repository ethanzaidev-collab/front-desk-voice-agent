export type Target =
  | { type: "board"; date: string; technician: string; start: number; minutes: number }
  | { type: "price"; id: string }
  | { type: "hours" };

export type BoardTarget = Extract<Target, { type: "board" }>;

export interface Segment {
  text: string;
  ref?: string;
  kind?: "slot" | "appointment" | "price" | "day" | "hours" | "reference" | "address";
  target?: Target | null;
}

/** When a piece of an answer is heard: `wait` ms after it arrived, for `ms`. */
export interface Cue {
  from: number;
  to: number;
  wait: number;
  ms: number;
}

export type CallEvent =
  | { type: "caller"; text: string }
  | { type: "agent"; segments: Segment[]; source: "model" | "system" }
  | { type: "tool"; name: string; args: Record<string, string>; result: Record<string, unknown>; ms: number }
  | { type: "blocked"; text: string; reasons: { code: string; detail: string }[] }
  | { type: "emergency"; kind: string; label: string; source: "keywords" | "model" }
  | { type: "transfer"; reason: string; to: "office" | "on_call" }
  | { type: "status"; state: string; summary?: string; details?: { label: string; value: string }[] }
  | { type: "model_error" }
  | { type: "hold"; text: string } // said to bridge a silence, not part of the answer
  // Only in spoken calls:
  | { type: "timing"; total: number; waiting: number; hearing: number; thinking: number; speaking: number }
  | { type: "interrupted"; heard: number; of: number }
  | { type: "spoke"; at: number; ms: number }
  | { type: "spoken"; at: number; id: number; from: number; to: number; ms: number; last: boolean };

export type StoredEvent = CallEvent & { at: number };

export interface CallHead {
  id: string;
  channel: string;
  number: string | null;
  summary: string;
  ms: number;
  audio: boolean;
}

export interface CallRecord extends CallHead {
  events: StoredEvent[];
}

export interface Scene {
  id: string;
  title: string;
  caller: string;
  number: string | null;
  channel: string;
  lines: string[];
  after_hours: boolean;
  slips: boolean;
  hard: boolean;
  cuts_in: number | null;
}

export interface Desk {
  company: string;
  model: string;
  voice: boolean;
  today: string;
  now: number;
  late: number; // the time of the call after closing
  from: number; // the board shows the day from here
  to: number;
  open_days: string[];
  hours: string;
  closed: string[];
  prices: { id: string; name: string; price: string; from: boolean }[];
  scenes: Scene[];
}

export interface Visit {
  id: number;
  start: number;
  minutes: number;
  service: string;
  skill: string;
  area: string;
  customer: string;
  call: string | null;
}

export interface DayBoard {
  date: string;
  open: boolean;
  technicians: {
    id: string;
    name: string;
    skills: string[];
    from: number;
    to: number;
    away: string | null;
    visits: Visit[];
  }[];
}

export interface Inbox {
  tickets: { id: number; label: string; details: string; phone: string | null; call: string }[];
  messages: { id: number; name: string; body: string; phone: string; warning: string | null }[];
}
