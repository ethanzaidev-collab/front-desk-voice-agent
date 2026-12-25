import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Board } from "./Board";
import { Call, callTime } from "./Call";
import { phone } from "./format";
import { Pipes } from "./Pipes";
import type { CallEvent, DayBoard, Desk, Inbox, Target } from "./types";
import { useCall } from "./useCall";

type BoardTarget = Extract<Target, { type: "board" }>;

async function read<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return (await response.json()) as T;
}

const pointsSomewhere = (event: CallEvent) => event.type === "agent" && event.segments.some((s) => s.target);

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

  useEffect(() => {
    read<Desk>("/api/desk")
      .then((d) => {
        setDesk(d);
        setDay(d.today);
      })
      .catch(() => setFailed(true));
  }, []);

  useEffect(() => {
    if (!day) return;
    let stale = false;
    read<DayBoard>(`/api/board?day=${day}`).then((b) => !stale && setBoard(b)).catch(() => setFailed(true));
    read<Inbox>("/api/inbox").then((i) => !stale && setInbox(i)).catch(() => setFailed(true));
    return () => {
      stale = true;
    };
  }, [day, version]);

  // The newest sentence with facts is the one the pipes are drawn for, unless the reader points at an older one.
  const latest = call.events.findLastIndex(pointsSomewhere);
  const shown = picked ?? latest;
  const targets = useMemo(() => {
    const event = call.events[shown];
    return event?.type === "agent"
      ? event.segments.map((s) => s.target).filter((t): t is BoardTarget => t?.type === "board")
      : [];
  }, [call.events, shown]);

  useEffect(() => setPicked(null), [latest]);
  useEffect(() => {
    if (targets.length) setDay(targets[0].date);
  }, [targets]);

  if (failed) {
    return <p className="stop">The front desk server is not answering. Start it with “python -m frontdesk” and reload this page.</p>;
  }
  if (!desk) return null;

  const reset = async () => {
    call.leave();
    await fetch("/api/demo/reset", { method: "POST" });
    setDay(desk.today);
    changed();
  };

  return (
    <div className="app" ref={root}>
      <header className="top">
        <svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
          <path d="M10 26V17a7 7 0 0 1 7-7h9" fill="none" stroke="currentColor" strokeWidth="7" />
          <path d="M4 27.5h12M27.5 4v12" stroke="currentColor" strokeWidth="3" />
        </svg>
        <h1>{desk.company}</h1>
        <p data-anchor="hours">Open {desk.hours}</p>
        <p className="moment">It is {callTime(desk, call.scene)} on the demo clock</p>
        <button type="button" className="quiet" onClick={reset}>
          Reset the demo
        </button>
      </header>

      <Call
        desk={desk}
        scene={call.scene}
        events={call.events}
        phase={call.phase}
        waiting={call.waiting}
        problem={call.problem}
        shown={shown}
        onShow={setPicked}
        onStart={call.start}
        onSay={call.say}
        onLeave={call.leave}
      />

      <main>
        <Board
          desk={desk}
          board={board?.date === day ? board : null}
          day={day}
          callId={call.callId}
          offers={targets}
          onDay={setDay}
        />
        <div className="under">
          <section aria-labelledby="prices">
            <h2 id="prices">Price list</h2>
            <table>
              <tbody>
                {desk.prices.map((item) => (
                  <tr key={item.id} data-anchor={`price-${item.id}`}>
                    <th scope="row">{item.name}</th>
                    <td>{item.price}</td>
                    <td className="up">{item.from && "and up"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section aria-labelledby="inbox">
            <h2 id="inbox">Left for the office</h2>
            {inbox.tickets.length + inbox.messages.length === 0 && (
              <p className="empty">Messages and urgent tickets from calls appear here.</p>
            )}
            <ul>
              {inbox.tickets.map((ticket) => (
                <li key={`t${ticket.id}`} className="urgent">
                  <strong>{ticket.label}</strong>
                  <span>{phone(ticket.phone) || "No number"}</span>
                  <p>{ticket.details}</p>
                </li>
              ))}
              {inbox.messages.map((message) => (
                <li key={`m${message.id}`}>
                  <strong>{message.name}</strong>
                  <span>{phone(message.phone)}</span>
                  <p>{message.body}</p>
                  {message.warning && <p className="warning">{message.warning}</p>}
                </li>
              ))}
            </ul>
          </section>
        </div>
        <footer>
          Personal demo project on synthetic data. The company, its customers and all phone numbers are invented. Answers
          come from: {desk.model}.
        </footer>
      </main>

      <Pipes root={root} signal={`${shown}|${day}|${board?.date}|${version}|${call.events.length}`} />
    </div>
  );
}
