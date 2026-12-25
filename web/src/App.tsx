import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Board, Left, Prices } from "./Board";
import { Choose, Live } from "./Call";
import { clock, cutAt, facts, laid } from "./format";
import { Pipes } from "./Pipes";
import { Replay } from "./Replay";
import type { BoardTarget, CallEvent, CallHead, CallRecord, DayBoard, Desk, Inbox, Scene } from "./types";
import { useCall } from "./useCall";

const AFTER_HOURS = 20 * 60 + 40;

async function read<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return (await response.json()) as T;
}

/** The address bar names the call, so that a link can open one. */
function remember(scene: string | null) {
  history.replaceState(null, "", scene ? `?call=${encodeURIComponent(scene)}` : location.pathname);
}

export function App() {
  const root = useRef<HTMLDivElement>(null);
  const [desk, setDesk] = useState<Desk | null>(null);
  const [failed, setFailed] = useState(false);
  const [day, setDay] = useState("");
  const [board, setBoard] = useState<DayBoard | null>(null);
  const [inbox, setInbox] = useState<Inbox>({ tickets: [], messages: [] });
  const [version, setVersion] = useState(0);
  const [picked, setPicked] = useState<number | null>(null);
  const [aloud, setAloud] = useState(true);
  const [calls, setCalls] = useState<CallHead[]>([]);
  const [record, setRecord] = useState<CallRecord | null>(null);
  const changed = useCallback(() => setVersion((v) => v + 1), []);
  const call = useCall(changed);
  const { start, leave } = call;

  const pick = useCallback(
    (scene: Scene, sound: boolean) => {
      setRecord(null);
      setAloud(sound);
      void start(scene, sound);
      remember(scene.id);
    },
    [start],
  );

  useEffect(() => {
    read<Desk>("/api/desk")
      .then((d) => {
        setDesk(d);
        setDay(d.today);
        const wanted = d.scenes.find((s) => s.id === new URLSearchParams(location.search).get("call"));
        if (!d.voice) setAloud(false);
        if (wanted) void start(wanted, d.voice);
      })
      .catch(() => setFailed(true));
  }, [start]);

  useEffect(() => {
    if (!day) return;
    let stale = false;
    Promise.all([read<DayBoard>(`/api/board?day=${day}`), read<Inbox>("/api/inbox"), read<CallHead[]>("/api/calls")])
      .then(([b, i, c]) => {
        if (stale) return;
        setBoard(b);
        setInbox(i);
        setCalls(c);
      })
      .catch(() => setFailed(true));
    return () => {
      stale = true;
    };
  }, [day, version]);

  // The pipes are laid for the newest sentence with facts, unless the reader has picked an older one.
  const events: CallEvent[] = record?.events ?? call.events;
  const latest = events.findLastIndex((e) => e.type === "agent" && facts(e.segments).length > 0);
  const shown = picked ?? latest;
  const targets = useMemo(() => {
    const event = events[shown];
    if (event?.type !== "agent") return [];
    return laid(event.segments, cutAt(events, shown))
      .filter((piece) => !piece.lost)
      .map((piece) => piece.segment.target)
      .filter((t): t is BoardTarget => t?.type === "board");
  }, [events, shown]);

  useEffect(() => setPicked(null), [latest]);
  useEffect(() => {
    if (targets.length) setDay(targets[0].date);
  }, [targets]);

  if (failed) {
    return (
      <p className="stop">
        The front desk server is not answering. Start it with <code>python -m frontdesk</code>, then reload this page.
      </p>
    );
  }
  if (!desk) return null;

  const now = call.scene?.after_hours ? AFTER_HOURS : desk.now;
  const home = () => {
    leave();
    setRecord(null);
    setPicked(null);
    remember(null);
    setDay(desk.today);
  };
  const reset = async () => {
    home();
    await fetch("/api/demo/reset", { method: "POST" });
    changed();
  };
  const open = async (id: string) => {
    const found = await read<CallRecord>(`/api/calls/${id}`);
    leave();
    remember(null);
    setRecord(found);
  };
  const alarm = events.some((e) => e.type === "emergency");
  const cueCount = Object.values(call.cues).reduce((sum, cues) => sum + cues.length, 0);

  return (
    <div className="app" ref={root}>
      <aside className="desk" data-alarm={alarm || undefined} aria-label="Call">
        <p className="brand" translate="no">
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M10 26V17a7 7 0 0 1 7-7h9" fill="none" stroke="currentColor" strokeWidth="7" />
            <path d="M4 27.5h12M27.5 4v12" stroke="currentColor" strokeWidth="3" />
          </svg>
          {desk.company}
        </p>
        {record ? (
          <Replay key={record.id} call={record} onLeave={home} onShow={setPicked} />
        ) : call.scene ? (
          <Live
            desk={desk}
            call={{ ...call, leave: home }}
            scene={call.scene}
            shown={shown}
            onShow={setPicked}
            onAgain={(sound) => call.scene && pick(call.scene, sound)}
            onOpen={open}
          />
        ) : (
          <Choose
            desk={desk}
            calls={calls}
            aloud={aloud}
            onAloud={setAloud}
            onStart={(scene) => pick(scene, aloud)}
            onOpen={open}
          />
        )}
      </aside>

      <main>
        <Board
          desk={desk}
          board={board}
          day={board?.date ?? day}
          now={now}
          callId={record?.id ?? call.callId}
          offers={targets}
          onDay={setDay}
        />
        <div className="under">
          <Prices desk={desk} />
          <Left inbox={inbox} />
        </div>
        <footer>
          <p>
            Personal demo on synthetic data: the company, its customers and all numbers are invented, and every voice is
            synthetic. It is {clock(now)} on the demo clock. Answers come from{" "}
            {desk.model === "offline stand-in" ? "an offline stand-in, not an AI model" : desk.model}.
          </p>
          <button type="button" onClick={reset}>
            Reset the demo
          </button>
        </footer>
      </main>

      <Pipes root={root} signal={`${shown}|${board?.date}|${version}|${events.length}|${cueCount}|${record?.id}`} />
    </div>
  );
}
