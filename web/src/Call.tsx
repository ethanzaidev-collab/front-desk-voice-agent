import { useEffect, useRef, useState } from "react";
import { anchor, clock, phone, reason, toolLine } from "./format";
import type { CallEvent, Desk, Scene, Segment } from "./types";
import type { Phase } from "./useCall";

interface Props {
  desk: Desk;
  scene: Scene | null;
  events: CallEvent[];
  phase: Phase;
  waiting: boolean;
  problem: string | null;
  shown: number;
  onShow: (index: number) => void;
  onStart: (scene: Scene) => void;
  onSay: (text: string) => void;
  onLeave: () => void;
}

export function Call(props: Props) {
  return props.scene ? <Live {...props} scene={props.scene} /> : <Choose {...props} />;
}

function Choose({ desk, onStart }: Props) {
  return (
    <section className="call choose" aria-labelledby="choose">
      <h2 id="choose">Who is calling?</h2>
      <p className="lead">Play the caller. Pick a situation, then type what you would say, or use the suggested lines.</p>
      <ul className="scenes">
        {desk.scenes.map((scene) => (
          <li key={scene.id}>
            <button type="button" onClick={() => onStart(scene)}>
              <strong>{scene.title}</strong>
              <span>
                {scene.caller}
                {scene.after_hours && ", 8:40 PM"}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Live({ desk, scene, events, phase, waiting, problem, shown, onShow, onSay, onLeave }: Props & { scene: Scene }) {
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const said = events.filter((e) => e.type === "caller").length;
  const suggestion = scene.lines[said];
  const live = phase === "live";

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [events.length, waiting]);

  const send = (line: string) => {
    onSay(line);
    setText("");
  };

  return (
    <section className="call" aria-label="Call">
      <header className="caller">
        <div>
          <h2>{scene.caller}</h2>
          <p>{phone(scene.number) || "Web chat, no phone number"}</p>
        </div>
        <button type="button" className="quiet" onClick={onLeave}>
          {live ? "Hang up" : "New call"}
        </button>
      </header>

      <div className="log" ref={log} data-log role="log" aria-live="polite">
        {events.map((event, index) => (
          <Line key={index} event={event} index={index} active={index === shown} onShow={onShow} />
        ))}
        {waiting && <p className="waiting">Thinking</p>}
        {problem && <p className="problem">{problem}</p>}
      </div>

      {live && (
        <form
          className="say"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) send(text);
          }}
        >
          {suggestion && (
            <button type="button" className="suggest" disabled={waiting} onClick={() => send(suggestion)}>
              Say “{suggestion}”
            </button>
          )}
          <div className="entry">
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Or say something else"
              aria-label="What the caller says"
              maxLength={1000}
            />
            <button type="submit" disabled={waiting || !text.trim()}>
              Say it
            </button>
          </div>
          {desk.model.startsWith("offline") && (
            <p className="hint">Offline demo: a small script stands in for the AI model, so stay close to these situations.</p>
          )}
        </form>
      )}
    </section>
  );
}

function Line({ event, index, active, onShow }: { event: CallEvent; index: number; active: boolean; onShow: (i: number) => void }) {
  switch (event.type) {
    case "caller":
      return (
        <div className="line caller-line">
          <b>Caller</b>
          <p>{event.text}</p>
        </div>
      );
    case "agent":
      return (
        <div className="line agent-line">
          <b>Front desk</b>
          <p>
            {event.segments.map((segment, i) => (
              <Piece key={i} segment={segment} active={active} onShow={() => onShow(index)} />
            ))}
          </p>
        </div>
      );
    case "tool":
      return <p className="did">{toolLine(event)}</p>;
    case "blocked":
      return (
        <div className="held">
          <p>
            <s>{event.text}</s>
          </p>
          <p>Held back, not spoken: {[...new Set(event.reasons.map((r) => reason(r.code)))].join("; ")}.</p>
        </div>
      );
    case "emergency":
      return (
        <p className="alarm">
          <strong>{event.label}</strong> Booking stopped. Urgent ticket sent to the on-call technician.
        </p>
      );
    case "transfer":
      return <p className="did">{event.to === "on_call" ? "Transferred to the on-call technician" : "Transferred to a colleague"} (simulated)</p>;
    case "status":
      return event.summary ? <p className="closed">{event.summary}</p> : null;
    case "model_error":
      return <p className="did">The AI model did not answer</p>;
  }
}

function Piece({ segment, active, onShow }: { segment: Segment; active: boolean; onShow: () => void }) {
  if (!segment.ref) return <>{segment.text}</>;
  const to = anchor(segment.target);
  if (!to) return <span className="fact plain">{segment.text}</span>;
  return (
    <span
      role="button"
      tabIndex={0}
      className="fact"
      data-fact={active ? to : undefined}
      onClick={onShow}
      onKeyDown={(e) => e.key === "Enter" && onShow()}
    >
      {segment.text}
    </span>
  );
}

export const callTime = (desk: Desk, scene: Scene | null) => clock(scene?.after_hours ? 20 * 60 + 40 : desk.now);
