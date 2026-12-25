import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Board, Left, Prices } from "./Board";
import { Choose, Live } from "./Call";
import { clock, facts } from "./format";
import { Pipes } from "./Pipes";
import type { BoardTarget, DayBoard, Desk, Inbox, Scene } from "./types";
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
  const changed = useCallback(() => setVersion((v) => v + 1), []);
  const call = useCall(changed);
  const { start, leave } = call;

  const pick = useCallback(
    (scene: Scene) => {
      start(scene);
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
        if (wanted) start(wanted);
      })
      .catch(() => setFailed(true));
  }, [start]);

  useEffect(() => {
    if (!day) return;
    let stale = false;
    Promise.all([read<DayBoard>(`/api/board?day=${day}`), read<Inbox>("/api/inbox")])
      .then(([b, i]) => {
        if (stale) return;
        setBoard(b);
        setInbox(i);
      })
      .catch(() => setFailed(true));
    return () => {
      stale = true;
    };
  }, [day, version]);

  // The pipes are laid for the newest sentence with facts, unless the reader has picked an older one.
  const latest = call.events.findLastIndex((e) => e.type === "agent" && facts(e.segments).length > 0);
  const shown = picked ?? latest;
  const targets = useMemo(() => {
    const event = call.events[shown];
    if (event?.type !== "agent") return [];
    return event.segments.map((s) => s.target).filter((t): t is BoardTarget => t?.type === "board");
  }, [call.events, shown]);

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
    remember(null);
    setDay(desk.today);
  };
  const reset = async () => {
    home();
    await fetch("/api/demo/reset", { method: "POST" });
    changed();
  };
  const alarm = call.events.some((e) => e.type === "emergency");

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
        {call.scene ? (
          <Live desk={desk} call={{ ...call, leave: home }} scene={call.scene} shown={shown} onShow={setPicked} />
        ) : (
          <Choose desk={desk} onStart={pick} />
        )}
      </aside>

      <main>
        <Board
          desk={desk}
          board={board}
          day={board?.date ?? day}
          now={now}
          callId={call.callId}
          offers={targets}
          onDay={setDay}
        />
        <div className="under">
          <Prices desk={desk} />
          <Left inbox={inbox} />
        </div>
        <footer>
          <p>
            Personal demo on synthetic data: the company, its customers and all numbers are invented. It is {clock(now)} on
            the demo clock. Answers come from {desk.model === "offline stand-in" ? "an offline stand-in, not an AI model" : desk.model}.
          </p>
          <button type="button" onClick={reset}>
            Reset the demo
          </button>
        </footer>
      </main>

      <Pipes root={root} signal={`${shown}|${board?.date}|${version}|${call.events.length}`} />
    </div>
  );
}
