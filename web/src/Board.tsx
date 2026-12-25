import { addDays, clock, dayNumber, longDay, shortDay, weekday } from "./format";
import type { DayBoard, Desk, Target } from "./types";

const FROM = 8 * 60;
const TO = 18 * 60;
const HOURS = Array.from({ length: (TO - FROM) / 60 }, (_, i) => FROM + i * 60);
const at = (minutes: number) => `${((minutes - FROM) / (TO - FROM)) * 100}%`;
const wide = (minutes: number) => `${(minutes / (TO - FROM)) * 100}%`;
const KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

interface Props {
  desk: Desk;
  board: DayBoard | null;
  day: string;
  callId: string | null;
  offers: Extract<Target, { type: "board" }>[];
  onDay: (day: string) => void;
}

export function Board({ desk, board, day, callId, offers, onDay }: Props) {
  const outside = day < desk.today || day > addDays(desk.today, 9);
  const days = Array.from({ length: 10 }, (_, i) => addDays(outside ? day : desk.today, i));
  const isOpen = (d: string) => desk.open_days.includes(KEYS[weekday(d)]) && !desk.closed.includes(d);

  return (
    <section className="board" aria-label="Dispatch board">
      <header>
        <h2>{longDay(day)}</h2>
        <nav aria-label="Day">
          {days.map((d) => (
            <button
              key={d}
              type="button"
              aria-pressed={d === day}
              data-closed={!isOpen(d) || undefined}
              title={isOpen(d) ? longDay(d) : `${longDay(d)}, closed`}
              onClick={() => onDay(d)}
            >
              <span>{shortDay(d)}</span>
              <strong>{dayNumber(d)}</strong>
            </button>
          ))}
        </nav>
      </header>

      <div className="grid">
        <div className="scale" aria-hidden="true">
          {HOURS.map((h) => (
            <span key={h} style={{ left: at(h) }}>
              {clock(h)}
            </span>
          ))}
        </div>
        {board?.technicians.map((tech) => (
          <div className="row" key={tech.id}>
            <div className="tech">
              <strong>{tech.name}</strong>
              <span>{tech.skills.join(", ")}</span>
            </div>
            <div className="track">
              {tech.away || !board.open ? (
                <p className="away">{board.open ? tech.away : "Closed"}</p>
              ) : (
                <>
                  {tech.from > FROM && <i className="shut" style={{ left: 0, width: wide(tech.from - FROM) }} />}
                  {tech.to < TO && <i className="shut" style={{ left: at(tech.to), width: wide(TO - tech.to) }} />}
                  {day === desk.today && <i className="now" style={{ left: at(desk.now) }} />}
                </>
              )}
              {tech.visits.map((visit) => (
                <div
                  key={visit.id}
                  className="visit"
                  data-mine={(callId !== null && visit.call === callId) || undefined}
                  data-anchor={`board-${day}-${tech.id}-${visit.start}`}
                  style={{ left: at(visit.start), width: wide(visit.minutes) }}
                  title={`${clock(visit.start)}: ${visit.service}, ${visit.customer}, ${visit.area}`}
                >
                  <strong>{visit.service}</strong>
                  <span>
                    {visit.customer}, {visit.area}
                  </span>
                </div>
              ))}
              {offers
                .filter((o) => o.date === day && o.technician === tech.id && !tech.visits.some((v) => v.start === o.start))
                .map((offer) => (
                  <div
                    key={offer.start}
                    className="visit offer"
                    data-anchor={`board-${day}-${tech.id}-${offer.start}`}
                    style={{ left: at(offer.start), width: wide(offer.minutes) }}
                  >
                    <strong>Offered</strong>
                    <span>{clock(offer.start)}</span>
                  </div>
                ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
