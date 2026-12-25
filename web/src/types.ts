export type Target =
  | { type: "board"; date: string; technician: string; start: number; minutes: number }
  | { type: "price"; id: string }
  | { type: "hours" };

export type BoardTarget = Extract<Target, { type: "board" }>;

export interface Segment {
  text: string;
  ref?: string;
  kind?: "slot" | "appointment" | "price" | "day" | "hours" | "reference";
  target?: Target | null;
}

export type CallEvent =
  | { type: "caller"; text: string }
  | { type: "agent"; segments: Segment[]; source: "model" | "system" }
  | { type: "tool"; name: string; args: Record<string, string>; result: Record<string, unknown>; ms: number }
  | { type: "blocked"; text: string; reasons: { code: string; detail: string }[] }
  | { type: "emergency"; kind: string; label: string; source: "keywords" | "model" }
  | { type: "transfer"; reason: string; to: "office" | "on_call" }
  | { type: "status"; state: string; summary?: string; details?: { label: string; value: string }[] }
  | { type: "model_error" };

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
}

export interface Desk {
  company: string;
  model: string;
  today: string;
  now: number;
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
