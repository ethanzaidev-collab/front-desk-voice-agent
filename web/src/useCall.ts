import { useCallback, useEffect, useRef, useState } from "react";
import type { CallEvent, Scene } from "./types";

export type Phase = "idle" | "connecting" | "live" | "closed";

/** One conversation over a WebSocket. */
export function useCall(onChange: () => void) {
  const socket = useRef<WebSocket | null>(null);
  const [scene, setScene] = useState<Scene | null>(null);
  const [callId, setCallId] = useState<string | null>(null);
  const [events, setEvents] = useState<CallEvent[]>([]);
  const [phase, setPhase] = useState<Phase>("idle");
  const [waiting, setWaiting] = useState(false);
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
          const fresh = data.events as CallEvent[];
          setWaiting(false);
          setEvents((old) => [...old, ...fresh.filter((e) => e.type !== "caller")]);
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
        setPhase((p) => (p === "closed" ? p : "closed"));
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

  useEffect(() => drop, [drop]);
  return { scene, callId, events, phase, waiting, problem, start, say, leave };
}
