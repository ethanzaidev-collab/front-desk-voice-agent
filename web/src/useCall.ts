import { useCallback, useEffect, useRef, useState } from "react";
import { wordCount } from "./format";
import type { CallEvent, Scene } from "./types";

export type Phase = "idle" | "connecting" | "live" | "closed";

export const WORD_MS = 45; // how fast a sentence appears
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** One conversation over a WebSocket. With `auto` on, the caller's lines play by themselves. */
export function useCall(onChange: () => void) {
  const socket = useRef<WebSocket | null>(null);
  const [scene, setScene] = useState<Scene | null>(null);
  const [callId, setCallId] = useState<string | null>(null);
  const [events, setEvents] = useState<CallEvent[]>([]);
  const [phase, setPhase] = useState<Phase>("idle");
  const [waiting, setWaiting] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [auto, setAuto] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);

  const drop = useCallback(() => {
    const open = socket.current;
    socket.current = null;
    open?.close();
  }, []);

  const start = useCallback(
    (next: Scene) => {
      drop();
      setScene(next);
      setEvents([]);
      setCallId(null);
      setProblem(null);
      setWaiting(false);
      setAuto(true);
      setPhase("connecting");
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${scheme}://${location.host}/ws/conversation`);
      socket.current = ws;
      ws.onopen = () => ws.send(JSON.stringify({ type: "start", scene: next.id }));
      ws.onmessage = (message) => {
        if (socket.current !== ws) return;
        const data = JSON.parse(message.data as string);
        if (data.type === "started") {
          setCallId(data.call);
          setPhase("live");
        } else if (data.type === "events") {
          const fresh = (data.events as CallEvent[]).filter((e) => e.type !== "caller");
          setWaiting(false);
          setEvents((old) => [...old, ...fresh]);
          if (fresh.some((e) => e.type === "status")) setPhase("closed");
          onChange();
        } else if (data.type === "error") {
          setWaiting(false);
          setProblem(data.text);
        }
      };
      ws.onclose = () => {
        if (socket.current !== ws) return;
        setWaiting(false);
        setPhase("closed");
        setProblem((p) => p ?? "The connection was lost. Start the call again.");
      };
    },
    [drop, onChange],
  );

  const say = useCallback((text: string) => {
    if (!socket.current || !text.trim()) return;
    setEvents((old) => [...old, { type: "caller", text: text.trim() }]);
    setWaiting(true);
    socket.current.send(JSON.stringify({ type: "say", text }));
  }, []);

  const leave = useCallback(() => {
    drop();
    setPhase("idle");
    setScene(null);
    setEvents([]);
    setProblem(null);
  }, [drop]);

  // The front desk is "speaking" while its newest sentence appears on the screen.
  const last = events.findLast((e) => e.type === "agent");
  useEffect(() => {
    if (!last) return;
    setSpeaking(true);
    const timer = setTimeout(() => setSpeaking(false), still() ? 0 : wordCount(last) * WORD_MS + 200);
    return () => clearTimeout(timer);
  }, [last]);

  const said = events.filter((e) => e.type === "caller").length;
  const next = scene?.lines[said];
  useEffect(() => {
    if (!auto || phase !== "live" || waiting || speaking || !next || !last) return;
    const timer = setTimeout(() => say(next), 1100 + wordCount(last) * 70); // time to read the answer
    return () => clearTimeout(timer);
  }, [auto, phase, waiting, speaking, next, last, say]);

  useEffect(() => drop, [drop]);
  return { scene, callId, events, phase, waiting, speaking, auto, setAuto, next, problem, start, say, leave };
}

export type Conversation = ReturnType<typeof useCall>;
