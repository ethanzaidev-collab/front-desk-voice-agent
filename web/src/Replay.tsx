import { useEffect, useMemo, useRef, useState } from "react";
import { Line } from "./Call";
import { cutAt, missedAt, phone, timingOf, took } from "./format";
import type { CallRecord, StoredEvent } from "./types";

const BARS = 160;
const SILENT = ["timing", "spoke", "spoken"]; // shown elsewhere

/** When each entry of the transcript was heard, in ms since the call began. */
function times(events: StoredEvent[]): { from: number; to: number }[] {
  return events.map((event, i) => {
    if (event.type === "caller") {
      const spoke = events[i - 1];
      return spoke?.type === "spoke" ? { from: spoke.at, to: spoke.at + spoke.ms } : { from: event.at, to: event.at };
    }
    if (event.type === "agent") {
      const end = events.findIndex((e, j) => j > i && e.type === "agent");
      const said = events.slice(i, end < 0 ? undefined : end).filter((e) => e.type === "spoken");
      if (said.length) return { from: said[0].at, to: said[said.length - 1].at + said[said.length - 1].ms };
    }
    return { from: event.at, to: event.at };
  });
}

/** The loudness of both sides over the call: the caller above the line, the front desk below it. */
async function wave(url: string): Promise<[string, string]> {
  const data = await (await fetch(url)).arrayBuffer();
  const audio = await new OfflineAudioContext(1, 1, 16_000).decodeAudioData(data);
  const size = Math.ceil(audio.length / BARS);
  const side = (channel: number, up: boolean) => {
    const samples = audio.getChannelData(channel);
    const peaks = Array.from({ length: BARS }, (_, bar) => {
      let peak = 0;
      for (let i = bar * size; i < Math.min(samples.length, (bar + 1) * size); i++) peak = Math.max(peak, Math.abs(samples[i]));
      return peak;
    });
    const loudest = Math.max(0.05, ...peaks);
    return peaks
      .map((peak, bar) =>
        peak > 0.01 ? `M${bar + 0.5},${up ? 19 : 21}v${(up ? -1 : 1) * Math.max(1, (peak / loudest) * 18)}` : "",
      )
      .join("");
  };
  return [side(0, true), side(1, false)];
}

const minutes = (ms: number) => `${Math.floor(ms / 60_000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, "0")}`;

export function Replay({ call, onLeave, onShow }: { call: CallRecord; onLeave: () => void; onShow: (index: number) => void }) {
  const player = useRef<HTMLAudioElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(0);
  const [length, setLength] = useState(call.ms);
  const [playing, setPlaying] = useState(false);
  const [sides, setSides] = useState<[string, string] | null>(null);
  const when = useMemo(() => times(call.events), [call]);
  const sound = `/api/calls/${call.id}/sound.wav`;

  useEffect(() => {
    if (call.audio) wave(sound).then(setSides, () => setSides(null));
  }, [call, sound]);

  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    const tick = () => {
      setNow((player.current?.currentTime ?? 0) * 1000);
      frame = requestAnimationFrame(tick);
    };
    tick();
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  // What is being said at this moment, or was said last.
  const current = call.events.findLastIndex((e, i) => (e.type === "caller" || e.type === "agent") && when[i].from <= now + 50);
  useEffect(() => {
    if (current < 0) return;
    onShow(current);
    log.current?.querySelector(`[data-entry="${current}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [current, onShow]);

  const seek = (ms: number) => {
    if (player.current) player.current.currentTime = ms / 1000;
    setNow(ms);
  };
  const toggle = () => (playing ? player.current?.pause() : void player.current?.play());
  const share = (ms: number) => `${Math.min(100, (ms / Math.max(1, length)) * 100)}%`;

  return (
    <div className="live">
      <header>
        <div>
          <h1>Finished call</h1>
          <p>{phone(call.number) || "Web chat"}</p>
        </div>
        <button type="button" className="line-button" onClick={onLeave}>
          All calls
        </button>
      </header>
      <div className="log" ref={log} data-log role="log" aria-label="Transcript" aria-live="off" tabIndex={0}>
        {call.events.map((event, i) =>
          SILENT.includes(event.type) ? null : (
            <div key={i} data-entry={i} data-now={(call.audio && i === current) || undefined} className="replayed">
              <Line
                event={event}
                chat={call.channel === "web_chat"}
                active={i === current}
                cut={cutAt(call.events, i)}
                timing={timingOf(call.events, i)}
                missed={missedAt(call.events, i)}
                onShow={() => (call.audio ? seek(when[i].from) : onShow(i))}
              />
            </div>
          ),
        )}
      </div>
      {call.audio ? (
        <div className="say player">
          <button type="button" className="play" onClick={toggle} aria-label={playing ? "Pause" : "Play the recording"}>
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d={playing ? "M5.5 4h3v12h-3zM11.5 4h3v12h-3z" : "M6 3.6v12.8L16.5 10z"} />
            </svg>
          </button>
          <div className="wave">
            <svg viewBox={`0 0 ${BARS} 40`} preserveAspectRatio="none" aria-hidden="true">
              <path className="theirs" d={sides?.[0]} />
              <path className="ours" d={sides?.[1]} />
            </svg>
            {call.events.map((event, i) =>
              event.type === "blocked" || event.type === "interrupted" || event.type === "emergency" ? (
                <i key={i} data-mark={event.type} style={{ left: share(event.at) }} />
              ) : null,
            )}
            <span className="head" style={{ left: share(now) }} />
            <input
              type="range"
              min={0}
              max={Math.round(length)}
              step={100}
              value={Math.round(now)}
              onChange={(e) => seek(Number(e.target.value))}
              aria-label="Position in the recording"
              aria-valuetext={minutes(now)}
            />
          </div>
          <p>
            {minutes(now)} / {minutes(length)}
          </p>
          <p className="legend">
            <span className="theirs">Caller</span> <span className="ours">Front desk</span>
          </p>
          <audio
            ref={player}
            src={sound}
            preload="auto"
            onLoadedMetadata={(e) => setLength(e.currentTarget.duration * 1000)}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
          />
        </div>
      ) : (
        <div className="say again">
          <p>This call was in writing and took {took(call.ms)}.</p>
        </div>
      )}
    </div>
  );
}
