import { Fragment, useEffect, useRef, useState } from "react";
import {
  anchor,
  clock,
  cutAt,
  doing,
  laid,
  marked,
  missedAt,
  phone,
  reason,
  timingOf,
  took,
  toolLine,
  unbroken,
  wordCount,
} from "./format";
import type { CallEvent, CallHead, Cue, Desk, Scene } from "./types";
import { type Conversation, WORD_MS } from "./useCall";

interface ChooseProps {
  desk: Desk;
  calls: CallHead[];
  aloud: boolean;
  onAloud: (on: boolean) => void;
  onStart: (scene: Scene) => void;
  onOpen: (id: string) => void;
}

const Triangle = () => (
  <svg viewBox="0 0 20 20" aria-hidden="true">
    <path d="M6.5 4.2v11.6L16 10z" />
  </svg>
);

export function Choose({ desk, calls, aloud, onAloud, onStart, onOpen }: ChooseProps) {
  const group = (title: string, hard: boolean) => (
    <section>
      <h2>{title}</h2>
      <ul className="scenes">
        {desk.scenes
          .filter((scene) => scene.hard === hard)
          .map((scene) => (
            <li key={scene.id}>
              <button type="button" onClick={() => onStart(scene)}>
                <Triangle />
                <strong>{scene.title}</strong>
                <span>{scene.after_hours ? unbroken(clock(desk.late)) : scene.caller}</span>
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
        Pick a call and hear it answer. Every time and price it says is piped in from the board. When the model writes one itself,
        the sentence is held back.
      </p>
      {desk.voice && (
        <label className="switch">
          <input type="checkbox" role="switch" checked={aloud} onChange={(e) => onAloud(e.target.checked)} />
          Play calls aloud, with two synthetic voices
        </label>
      )}
      {group("Everyday calls", false)}
      {group("Calls that test it", true)}
      {calls.length > 0 && (
        <section>
          <h2>Finished calls</h2>
          <ul className="scenes">
            {calls.map((call) => (
              <li key={call.id}>
                <button type="button" onClick={() => onOpen(call.id)}>
                  {call.audio ? (
                    <Triangle />
                  ) : (
                    <svg viewBox="0 0 20 20" aria-hidden="true">
                      <path d="M4 5h12v2H4zM4 9h12v2H4zM4 13h8v2H4z" />
                    </svg>
                  )}
                  <strong>{call.summary}</strong>
                  <span>{took(call.ms)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

interface LiveProps {
  desk: Desk;
  call: Conversation;
  scene: Scene;
  shown: number;
  onShow: (index: number) => void;
  onAgain: (aloud: boolean) => void;
  onOpen: (id: string) => void;
}

export function Live({ desk, call, scene, shown, onShow, onAgain, onOpen }: LiveProps) {
  const { events, phase, waiting, speaking, auto, setAuto, next, problem, say, leave, aloud, caption, cues, microphone } = call;
  const { bridging } = call;
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const live = phase === "live";
  const chat = scene.channel === "web_chat";
  const canSpeak = desk.voice && !chat;
  const who = chat ? "visitor" : "caller";

  // What follows an answer waits until the answer has been said.
  const answer = events.findLastIndex((e) => e.type === "agent");
  const holding =
    aloud && live && answer >= 0 && cutAt(events, answer) === undefined && ((speaking && !bridging) || !cues[answer]);
  const begun = holding && !cues[answer] ? answer - 1 : answer;
  const visible = (event: CallEvent, i: number) => !holding || i <= begun || event.type === "caller";

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" });
  }, [events.length, waiting, live, holding, caption]);

  return (
    <div className="live">
      <header>
        <div>
          <h1>{scene.caller}</h1>
          <p>
            {phone(scene.number) || "Web chat"}
            {scene.after_hours && `, after hours at ${clock(desk.late)}`}
          </p>
        </div>
        <button type="button" className="line-button" onClick={leave}>
          {live ? (chat ? "Leave chat" : "Hang up") : "All calls"}
        </button>
        <p className="state" data-busy={waiting || speaking || call.talking || undefined} role="status">
          {doing(
            call,
            events.findLast((e) => e.type === "status"),
            chat,
          )}
        </p>
      </header>

      <div className="log" ref={log} data-log role="log" aria-label="Conversation" tabIndex={0}>
        {canSpeak && !aloud && live && (
          <p className="aside with-button">
            This call is shown in writing.
            <button type="button" className="line-button" onClick={() => onAgain(true)}>
              Play it aloud
            </button>
          </p>
        )}
        {scene.slips && <p className="aside">In this call the model is made to invent an answer once.</p>}
        {events.map((event, index) =>
          visible(event, index) ? (
            <div key={index} className="entry-in" style={aloud ? undefined : { animationDelay: `${after(events, index)}ms` }}>
              <Line
                event={event}
                chat={chat}
                active={index === shown}
                cues={aloud ? (cues[index] ?? []) : undefined}
                cut={cutAt(events, index)}
                timing={timingOf(events, index)}
                missed={missedAt(events, index)}
                onShow={() => onShow(index)}
              />
            </div>
          ) : null,
        )}
        {caption && (
          <div className="line from-caller hearing" aria-hidden="true">
            <b>Caller</b>
            <p>{caption}…</p>
          </div>
        )}
        {waiting && !caption && events.at(-1)?.type !== "hold" && (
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
            {microphone === "on" ? (
              <>
                <p>Your microphone is on. {next ? <>You could say: “{next}”</> : "Headphones work best."}</p>
                <button type="button" className="line-button" onClick={call.mute}>
                  Mute
                </button>
              </>
            ) : microphone === "refused" ? (
              <p>The browser did not allow the microphone. You can type instead.</p>
            ) : auto && next ? (
              <>
                <p>The {who}’s lines play by themselves.</p>
                <button type="button" className="line-button" onClick={() => setAuto(false)}>
                  Pause
                </button>
              </>
            ) : next ? (
              <>
                <button type="button" className="suggest" disabled={waiting || call.talking} onClick={() => say(next)}>
                  “{next}”
                </button>
                <button type="button" className="line-button" onClick={() => setAuto(true)}>
                  Play
                </button>
              </>
            ) : events.some((e) => e.type === "emergency") ? (
              <p>The safety text cannot be interrupted.</p>
            ) : (
              <p>
                {desk.model.startsWith("offline") ? "The offline stand-in knows these situations and little else." : "Your turn."}
              </p>
            )}
          </div>
          <div className="entry">
            {aloud && microphone !== "on" && (
              <button
                type="button"
                className="mic"
                onClick={call.useOwnVoice}
                disabled={microphone === "asking"}
                aria-label="Speak with your microphone"
                title="Speak with your microphone"
              >
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <rect x="7.2" y="2" width="5.6" height="10" rx="2.8" />
                  <path
                    d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v3"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                  />
                </svg>
              </button>
            )}
            <input
              value={text}
              name="line"
              autoComplete="off"
              onChange={(e) => {
                setText(e.target.value);
                setAuto(false);
              }}
              placeholder={`Or type as the ${who}…`}
              aria-label={`What the ${who} says`}
              maxLength={1000}
            />
            <button type="submit" disabled={waiting}>
              {chat ? "Send" : "Say it"}
            </button>
          </div>
        </form>
      ) : (
        phase === "closed" && (
          <div className="say again">
            <button type="button" className="line-button" onClick={() => onAgain(aloud)}>
              Play this {chat ? "chat" : "call"} again
            </button>
            {aloud && call.callId && (
              <button type="button" className="line-button" onClick={() => onOpen(call.callId as string)}>
                Open the recording
              </button>
            )}
          </div>
        )
      )}
    </div>
  );
}

/** Without sound: what follows a sentence in the same breath waits until the sentence has appeared. */
function after(events: CallEvent[], index: number): number {
  const before = events[index - 1];
  if (before?.type === "agent" && events[index].type !== "caller") return wordCount(before) * WORD_MS;
  return events[index].type === "status" && before ? after(events, index - 1) : 0;
}

interface LineProps {
  event: CallEvent;
  chat?: boolean;
  active: boolean;
  cues?: Cue[]; // set in a spoken call: when each piece of the answer is heard
  cut?: number; // the caller interrupted after this many characters
  timing?: Extract<CallEvent, { type: "timing" }>;
  missed?: string;
  onShow: () => void;
}

export function Line({ event, chat, active, cues, cut, timing, missed, onShow }: LineProps) {
  switch (event.type) {
    case "caller":
      return (
        <div className="line from-caller">
          <b>{chat ? "Visitor" : "Caller"}</b>
          <p>{event.text}</p>
        </div>
      );
    case "agent":
      return (
        <div className="line from-desk">
          <b>Front desk</b>
          <Spoken event={event} active={active} cues={cues} cut={cut} onShow={onShow} />
          {timing && <Timing event={timing} />}
        </div>
      );
    case "tool":
      return (
        <details className="did">
          <summary>
            {toolLine(event, chat)}
            <span>{event.ms < 1 ? "<1" : Math.round(event.ms)}&nbsp;ms</span>
          </summary>
          <pre>
            {event.name}({JSON.stringify(event.args, null, 1)}){"\n"}
            {JSON.stringify(event.result, null, 1)}
          </pre>
        </details>
      );
    case "hold":
      return <Bridge text={event.text} />;
    case "interrupted":
      return <p className="did">{missed}</p>;
    case "blocked":
      return (
        <div className="held">
          <b>Held back, never spoken</b>
          <p>
            {marked(
              event.text,
              event.reasons.map((r) => r.detail),
            ).map((part, i) => (part.bad ? <mark key={i}>{part.text}</mark> : <Fragment key={i}>{part.text}</Fragment>))}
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
        <p className="did">{event.to === "on_call" ? "Passed to the on-call technician" : "Passed to a colleague"} (simulated)</p>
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
    default:
      return null;
  }
}

/** Said by code while the model is still thinking. */
function Bridge({ text }: { text: string }) {
  return (
    <div className="line from-desk bridge">
      <b>Front desk</b>
      <p>{text}</p>
    </div>
  );
}

function Timing({ event }: { event: Extract<CallEvent, { type: "timing" }> }) {
  return (
    <details className="did">
      <summary>
        Time to answer
        <span>{(event.total / 1000).toFixed(1)}&nbsp;s</span>
      </summary>
      <dl>
        {(
          [
            ["Made sure the caller had finished", event.waiting],
            ["Understood the words", event.hearing],
            ["Decided what to do", event.thinking],
            ["Spoke the first sentence", event.speaking],
          ] as const
        ).map(([what, ms]) => (
          <div key={what}>
            <dt>{what}</dt>
            <dd>{ms}&nbsp;ms</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

/** A sentence that appears word by word, with the voice if there is one. A fact in it is a link to the place on the
 *  board it came from. What the caller did not hear stays visible, but faint. */
function Spoken({ event, active, cues, cut, onShow }: LineProps & { event: Extract<CallEvent, { type: "agent" }> }) {
  let count = 0;
  /** In how many ms the character at this place is heard; null if it has not been spoken yet. */
  const due = (at: number): number | null => {
    if (!cues) return count * WORD_MS;
    const cue = cues.find((c) => at >= c.from - 1 && at < c.to);
    return cue ? cue.wait + (Math.max(0, at - cue.from) / (cue.to - cue.from)) * cue.ms : null;
  };
  const words = (text: string, from: number) => {
    let at = from;
    // The space goes with the word before it, so that an underline never runs ahead of the voice.
    return (unbroken(text).match(/^ +|[^ ]+ */g) ?? []).map((word, i) => {
      const start = at;
      at += word.length;
      if (!word.trim()) return word;
      const wait = due(start);
      count++;
      // Once cut off, nothing is still on its way: what was heard stands still, the rest is struck out.
      if (cut !== undefined)
        return (
          <span key={i} className={start < cut ? undefined : "unheard"}>
            {word}
          </span>
        );
      return (
        <span
          key={i}
          className={wait === null ? "unsaid" : "word"}
          style={wait === null ? undefined : { animationDelay: `${wait}ms` }}
        >
          {word}
        </span>
      );
    });
  };
  const pieces = laid(event.segments, cut);
  return (
    <p data-facts={pieces.some((p) => p.segment.target) || undefined}>
      {pieces.map(({ segment, from, lost }, i) => {
        const to = anchor(segment.target);
        const begins = due(from);
        const body = words(segment.text, from);
        if (!segment.ref) return <Fragment key={i}>{body}</Fragment>;
        if (!to || lost) return <strong key={i}>{body}</strong>;
        return (
          <a
            key={i}
            href={`#${to}`}
            className="fact"
            data-fact={active && begins !== null ? to : undefined}
            data-at={begins ?? undefined}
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
