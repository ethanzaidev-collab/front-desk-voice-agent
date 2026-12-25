import { useCallback, useEffect, useRef, useState } from "react";
import { wordCount } from "./format";
import { type Speech, Sound, mayPlay, openAudio } from "./sound";
import type { CallEvent, Cue, Scene } from "./types";

export type Phase = "idle" | "connecting" | "live" | "closed";
export type Microphone = "off" | "asking" | "on" | "refused";

export const WORD_MS = 45; // how fast a sentence appears without sound
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** One conversation over a WebSocket, written or spoken. With `auto` on, the caller's lines play by themselves. */
export function useCall(onChange: () => void) {
  const socket = useRef<WebSocket | null>(null);
  const sound = useRef<Sound | null>(null);
  const log = useRef<CallEvent[]>([]);
  const [scene, setScene] = useState<Scene | null>(null);
  const [callId, setCallId] = useState<string | null>(null);
  const [events, setEvents] = useState<CallEvent[]>([]);
  const [phase, setPhase] = useState<Phase>("idle");
  const [waiting, setWaiting] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [auto, setAuto] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);
  // Only in a spoken call:
  const [aloud, setAloud] = useState(false);
  const [caption, setCaption] = useState("");
  const [bridging, setBridging] = useState(false); // the desk says something while the answer is being worked out
  const [cues, setCues] = useState<Record<number, Cue[]>>({}); // when each piece of an answer is heard, by event
  const [microphone, setMicrophone] = useState<Microphone>("off");
  const [played, setPlayed] = useState(0); // how many of the caller's lines were said
  const [talking, setTalking] = useState(false); // the demo's caller

  const drop = useCallback(() => {
    const open = socket.current;
    socket.current = null;
    open?.close();
    sound.current?.close();
    sound.current = null;
    if (open) setTimeout(onChange, 600); // by then the server has filed the call and its recording
  }, [onChange]);

  const append = useCallback((fresh: CallEvent[]) => {
    log.current = [...log.current, ...fresh];
    setEvents(log.current);
  }, []);

  const start = useCallback(
    async (next: Scene, wanted: boolean) => {
      drop();
      log.current = [];
      setScene(next);
      setEvents([]);
      setCallId(null);
      setProblem(null);
      setWaiting(false);
      setSpeaking(false);
      setAuto(true);
      setCaption("");
      setBridging(false);
      setCues({});
      setMicrophone("off");
      setPlayed(0);
      setTalking(false);
      setPhase("connecting");

      const withSound = wanted && next.channel !== "web_chat" && mayPlay();
      setAloud(withSound);
      let ctx: AudioContext | null = null;
      if (withSound) {
        try {
          ctx = await openAudio();
        } catch {
          setAloud(false);
          setProblem("This browser cannot play the call aloud, so it is shown in writing.");
        }
      }

      const base = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
      const ws = new WebSocket(ctx ? `${base}/voice?scene=${next.id}` : `${base}/conversation`);
      ws.binaryType = "arraybuffer";
      socket.current = ws;
      const tell = (message: object) => ws.readyState === ws.OPEN && ws.send(JSON.stringify(message));
      let ended = false;
      const finish = () => {
        setPhase("closed");
        if (ctx && socket.current === ws) drop(); // the recording is complete once we have hung up
        onChange();
      };
      if (ctx) {
        sound.current = new Sound(ctx, {
          heard: (piece) => ws.readyState === ws.OPEN && ws.send(piece),
          played: (id) => tell({ type: "done", id }),
          quiet: (bridge) => {
            setSpeaking(false);
            setBridging(false);
            if (ended && !bridge) finish();
          },
        });
      } else {
        ws.onopen = () => tell({ type: "start", scene: next.id });
      }

      let announced: Speech | null = null; // its audio is the next binary message
      ws.onmessage = (message) => {
        if (socket.current !== ws) return;
        if (message.data instanceof ArrayBuffer) {
          const speech = announced;
          announced = null;
          if (!speech || !sound.current) return;
          const wait = sound.current.play(speech, message.data);
          setBridging(Boolean(speech.bridge));
          setSpeaking(true);
          if (speech.bridge) return;
          const of = log.current.findLastIndex((e) => e.type === "agent");
          const cue: Cue = { from: speech.from, to: speech.to, ms: speech.ms, wait };
          setCues((old) => ({ ...old, [of]: [...(old[of] ?? []), cue] }));
          setWaiting(false);
          return;
        }
        const data = JSON.parse(message.data as string);
        switch (data.type) {
          case "started":
            setCallId(data.call);
            setPhase("live");
            break;
          case "events": {
            const fresh = (data.events as CallEvent[]).filter(
              (e) => e.type !== "spoken" && e.type !== "spoke" && (ctx || e.type !== "caller"),
            );
            if (!fresh.length) break;
            append(fresh);
            if (!ctx) setWaiting(false);
            else if (fresh.some((e) => e.type === "caller")) {
              setCaption("");
              setWaiting(true);
            }
            if (fresh.some((e) => e.type === "status")) {
              ended = true;
              // The goodbye may still have to be said; without sound there is nothing to wait for.
              if (!ctx) finish();
              else setTimeout(() => socket.current === ws && !sound.current?.speaking && finish(), 4000);
            }
            onChange();
            break;
          }
          case "speech":
            announced = data as Speech;
            break;
          case "hold":
            announced = { id: data.id, from: 0, to: 0, ms: data.ms, last: true, bridge: true };
            break;
          case "caption":
            setCaption(data.text);
            break;
          case "stop":
            if (sound.current) tell({ type: "stopped", ...sound.current.stop() });
            break;
          case "duck":
          case "unduck":
            sound.current?.duck(data.type === "duck");
            break;
          case "error":
            setWaiting(false);
            setProblem(data.text);
        }
      };
      ws.onclose = () => {
        if (socket.current !== ws) return;
        drop();
        setWaiting(false);
        setSpeaking(false);
        setPhase("closed");
        if (!ended) setProblem((p) => p ?? "The connection was lost. Start the call again.");
      };
    },
    [drop, append, onChange],
  );

  /** The caller writes a line. */
  const say = useCallback(
    (text: string) => {
      if (!socket.current || !text.trim()) return;
      if (!sound.current) append([{ type: "caller", text: text.trim() }]);
      setWaiting(true);
      socket.current.send(JSON.stringify({ type: "say", text }));
    },
    [append],
  );

  const leave = useCallback(() => {
    drop();
    setPhase("idle");
    setScene(null);
    setEvents([]);
    setProblem(null);
  }, [drop]);

  const useOwnVoice = useCallback(async () => {
    const line = sound.current;
    if (!line) return;
    setAuto(false);
    setMicrophone("asking");
    try {
      await line.useMicrophone();
      if (sound.current === line) setMicrophone("on");
    } catch {
      if (sound.current === line) setMicrophone("refused");
    }
  }, []);
  const mute = useCallback(() => {
    sound.current?.dropMicrophone();
    setMicrophone("off");
  }, []);

  // Without sound the front desk is "speaking" while its newest sentence appears on the screen.
  const last = events.findLast((e) => e.type === "agent");
  useEffect(() => {
    if (!last || aloud) return;
    setSpeaking(true);
    const timer = setTimeout(() => setSpeaking(false), still() ? 0 : wordCount(last) * WORD_MS + 200);
    return () => clearTimeout(timer);
  }, [last, aloud]);

  const said = aloud ? played : events.filter((e) => e.type === "caller").length;
  const next = scene?.lines[said];

  const speak = useCallback(async () => {
    const line = sound.current;
    if (!line || !scene || said >= scene.lines.length) return;
    setTalking(true);
    try {
      await line.say(`/api/voice/${scene.id}/${said}.wav`);
    } catch {
      if (sound.current === line) say(scene.lines[said]); // the line cannot be played, so it is written
    }
    if (sound.current === line) {
      setPlayed(said + 1);
      setTalking(false);
      // The next line waits for the answer, or for a while if this one was not understood at all.
      setWaiting(true);
      const understood = () => log.current.filter((e) => e.type === "caller").length;
      const before = understood();
      setTimeout(() => sound.current === line && understood() === before && setWaiting(false), 5000);
    }
  }, [scene, said, say]);

  // The next line of the demo's caller: after the answer, or into the middle of it.
  const cutsIn = aloud && scene?.cuts_in === said;
  const answered = aloud && last ? (cues[events.lastIndexOf(last)]?.length ?? 0) > 0 : Boolean(last);
  useEffect(() => {
    if (!auto || phase !== "live" || waiting || talking || !next || !last || !answered) return;
    if (speaking && !cutsIn) return;
    const pause = cutsIn ? 2600 : aloud ? 650 : 1100 + wordCount(last) * 70; // time to read the answer
    const timer = setTimeout(() => (aloud ? void speak() : say(next)), pause);
    return () => clearTimeout(timer);
  }, [auto, phase, waiting, speaking, talking, next, last, answered, cutsIn, aloud, say, speak]);

  useEffect(() => drop, [drop]);
  return {
    scene,
    callId,
    events,
    phase,
    waiting,
    speaking,
    auto,
    setAuto,
    next,
    problem,
    start,
    say: useCallback((text: string) => (aloud && text === next ? void speak() : say(text)), [aloud, next, speak, say]),
    leave,
    aloud,
    caption,
    bridging,
    cues,
    talking,
    microphone,
    useOwnVoice,
    mute,
  };
}

export type Conversation = ReturnType<typeof useCall>;
