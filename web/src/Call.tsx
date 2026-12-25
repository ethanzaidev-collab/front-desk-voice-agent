import { Fragment, useEffect, useRef, useState } from "react";
import { anchor, doing, facts, marked, phone, reason, toolLine, unbroken, wordCount } from "./format";
import type { CallEvent, Desk, Scene } from "./types";
import { type Conversation, WORD_MS } from "./useCall";

export function Choose({ desk, onStart }: { desk: Desk; onStart: (scene: Scene) => void }) {
  const group = (title: string, hard: boolean) => (
    <section>
      <h2>{title}</h2>
      <ul className="scenes">
        {desk.scenes
          .filter((scene) => scene.hard === hard)
          .map((scene) => (
            <li key={scene.id}>
              <button type="button" onClick={() => onStart(scene)}>
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M6.5 4.2v11.6L16 10z" />
                </svg>
                <strong>{scene.title}</strong>
                <span>{scene.after_hours ? "8:40\u00a0PM" : scene.caller}</span>
              </button>
            </li>
          ))}
      </ul>
    </section>
  );
  return (
    <div className="choose">
      <h1>Listen in on the front desk</h1>
      <p className="lead">
        Pick a call and watch it answer. Every time and price it says is piped in from the board. When the model writes one
        itself, the sentence is held back.
      </p>
      {group("Everyday calls", false)}
      {group("Calls that test it", true)}
    </div>
  );
}

interface LiveProps {
  desk: Desk;
  call: Conversation;
  scene: Scene;
  shown: number;
  onShow: (index: number) => void;
}

export function Live({ desk, call, scene, shown, onShow }: LiveProps) {
  const { events, phase, waiting, speaking, auto, setAuto, next, problem, say, leave, start } = call;
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const live = phase === "live";

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" });
  }, [events.length, waiting, live]);

  return (
    <div className="live">
      <header>
        <div>
          <h1>{scene.caller}</h1>
          <p>{phone(scene.number) || "Web chat"}</p>
        </div>
        <button type="button" className="line-button" onClick={leave}>
          {live ? "Hang up" : "All calls"}
        </button>
        <p className="state" data-busy={waiting || speaking || undefined} role="status">
          {doing(phase, waiting, speaking, events.at(-1))}
        </p>
      </header>

      <div className="log" ref={log} data-log role="log" aria-label="Conversation" tabIndex={0}>
        {scene.slips && <p className="aside">In this call the model is made to invent an answer once.</p>}
        {events.map((event, index) => (
          <div key={index} className="entry-in" style={{ animationDelay: `${after(events, index)}ms` }}>
            <Line event={event} active={index === shown} onShow={() => onShow(index)} />
          </div>
        ))}
        {waiting && (
          <p className="did pending" aria-hidden="true">
            Checking…
          </p>
        )}
        {problem && <p className="problem">{problem}</p>}
      </div>

      {live ? (
        <form
          className="say"
          onSubmit={(e) => {
            e.preventDefault();
            if (!text.trim() || waiting) return;
            say(text);
            setText("");
          }}
        >
          <div className="playing">
            {auto && next ? (
              <>
                <p>The caller’s lines play by themselves.</p>
                <button type="button" className="line-button" onClick={() => setAuto(false)}>
                  Pause
                </button>
              </>
            ) : next ? (
              <>
                <button type="button" className="suggest" disabled={waiting} onClick={() => say(next)}>
                  “{next}”
                </button>
                <button type="button" className="line-button" onClick={() => setAuto(true)}>
                  Play
                </button>
              </>
            ) : (
              <p>{desk.model.startsWith("offline") ? "The offline stand-in knows these situations and little else." : "Your turn."}</p>
            )}
          </div>
          <div className="entry">
            <input
              value={text}
              name="line"
              autoComplete="off"
              onChange={(e) => {
                setText(e.target.value);
                setAuto(false);
              }}
              placeholder="Or be the caller: type a line…"
              aria-label="What the caller says"
              maxLength={1000}
            />
            <button type="submit" disabled={waiting}>
              Say it
            </button>
          </div>
        </form>
      ) : (
        phase === "closed" && (
          <div className="say again">
            <button type="button" className="line-button" onClick={() => start(scene)}>
              Play this call again
            </button>
          </div>
        )
      )}
    </div>
  );
}

/** What follows a sentence in the same breath waits until the sentence has been said. */
function after(events: CallEvent[], index: number): number {
  const before = events[index - 1];
  if (before?.type === "agent" && events[index].type !== "caller") return wordCount(before) * WORD_MS;
  return events[index].type === "status" && before ? after(events, index - 1) : 0;
}

function Line({ event, active, onShow }: { event: CallEvent; active: boolean; onShow: () => void }) {
  switch (event.type) {
    case "caller":
      return (
        <div className="line from-caller">
          <b>Caller</b>
          <p>{event.text}</p>
        </div>
      );
    case "agent":
      return (
        <div className="line from-desk">
          <b>Front desk</b>
          <Spoken event={event} active={active} onShow={onShow} />
        </div>
      );
    case "tool":
      return (
        <details className="did">
          <summary>
            {toolLine(event)}
            <span>{event.ms < 1 ? "<1" : Math.round(event.ms)}&nbsp;ms</span>
          </summary>
          <pre>
            {event.name}({JSON.stringify(event.args, null, 1)}){"\n"}
            {JSON.stringify(event.result, null, 1)}
          </pre>
        </details>
      );
    case "blocked":
      return (
        <div className="held">
          <b>Held back, never spoken</b>
          <p>
            {marked(event.text, event.reasons.map((r) => r.detail)).map((part, i) =>
              part.bad ? <mark key={i}>{part.text}</mark> : <Fragment key={i}>{part.text}</Fragment>,
            )}
          </p>
          <ul>
            {[...new Set(event.reasons.map((r) => reason(r.code)))].map((why) => (
              <li key={why}>{why}</li>
            ))}
          </ul>
        </div>
      );
    case "emergency":
      return (
        <div className="alarm">
          <b>{event.label}</b>
          <p>Booking stopped. The desk now reads a fixed safety text.</p>
        </div>
      );
    case "transfer":
      return (
        <p className="did">
          {event.to === "on_call" ? "Passed to the on-call technician" : "Passed to a colleague"} (simulated)
        </p>
      );
    case "status":
      return (
        <div className="outcome">
          <p>{event.summary}</p>
          {!!event.details?.length && (
            <dl>
              {event.details.map((d, i) => (
                <div key={i}>
                  <dt>{d.label}</dt>
                  <dd>{d.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      );
    case "model_error":
      return <p className="did">The AI model did not answer</p>;
  }
}

/** A sentence that appears word by word. A fact in it is a link to the place on the board it came from. */
function Spoken({ event, active, onShow }: { event: Extract<CallEvent, { type: "agent" }>; active: boolean; onShow: () => void }) {
  let count = 0;
  const words = (text: string) =>
    unbroken(text).split(/( +)/).map((word, i) =>
      word.trim() ? (
        <span key={i} className="word" style={{ animationDelay: `${count++ * WORD_MS}ms` }}>
          {word}
        </span>
      ) : (
        word
      ),
    );
  return (
    <p data-facts={facts(event.segments).length || undefined}>
      {event.segments.map((segment, i) => {
        const to = anchor(segment.target);
        const begins = count * WORD_MS;
        const body = words(segment.text);
        if (!segment.ref) return <Fragment key={i}>{body}</Fragment>;
        if (!to) return <strong key={i}>{body}</strong>;
        return (
          <a
            key={i}
            href={`#${to}`}
            className="fact"
            data-fact={active ? to : undefined}
            data-at={begins}
            onClick={(e) => {
              e.preventDefault();
              onShow();
            }}
          >
            {body}
          </a>
        );
      })}
    </p>
  );
}
