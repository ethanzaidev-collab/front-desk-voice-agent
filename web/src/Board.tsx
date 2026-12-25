import { addDays, capital, clock, dayNumber, longDay, phone, shortDay, weekday } from "./format";
import type { BoardTarget, DayBoard, Desk, Inbox } from "./types";

const FROM = 8 * 60;
const TO = 18 * 60;
const HOURS = Array.from({ length: (TO - FROM) / 60 }, (_, i) => FROM + i * 60);
const share = (minutes: number) => `${(minutes / (TO - FROM)) * 100}%`;
const at = (minutes: number) => share(minutes - FROM);
const KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

interface Props {
  desk: Desk;
  board: DayBoard | null;
  day: string;
  now: number;
  callId: string | null;
  offers: BoardTarget[];
  onDay: (day: string) => void;
}

export function Board({ desk, board, day, now, callId, offers, onDay }: Props) {
  const outside = day < desk.today || day > addDays(desk.today, 9);
  const days = Array.from({ length: 10 }, (_, i) => addDays(outside ? day : desk.today, i));
  const isOpen = (d: string) => desk.open_days.includes(KEYS[weekday(d)]) && !desk.closed.includes(d);

  return (
    <section className="board" aria-label="Dispatch board">
      <header>
        <div>
          <h2>{longDay(day)}</h2>
          <p data-anchor="hours">Open {desk.hours}</p>
        </div>
        <nav aria-label="Day">
          {days.map((d) => (
            <button
              key={d}
              type="button"
              aria-pressed={d === day}
              data-closed={!isOpen(d) || undefined}
              onClick={() => onDay(d)}
            >
              <span>{shortDay(d)}</span> <strong>{dayNumber(d)}</strong>
              {!isOpen(d) && <em> closed</em>}
            </button>
          ))}
        </nav>
      </header>

      <div className="grid" key={board?.date} role="group" aria-label={`Visits on ${longDay(day)}`} tabIndex={0}>
        <div className="scale" aria-hidden="true">
          {HOURS.map((h) => (
            <span key={h} style={{ left: at(h) }}>
              {clock(h)}
            </span>
          ))}
        </div>
        {board?.technicians.map((tech) => {
          const free = offers.filter(
            (o) => o.date === day && o.technician === tech.id && !tech.visits.some((v) => v.start === o.start),
          );
          return (
            <div className="row" key={tech.id}>
              <div className="tech">
                <strong>{tech.name}</strong>
                <span>
                  {tech.skills.map((skill) => (
                    <i key={skill} data-skill={skill}>
                      {capital(skill)}
                    </i>
                  ))}
                </span>
              </div>
              <div className="track" data-away={Boolean(tech.away) || !board.open || undefined}>
                {tech.away || !board.open ? (
                  <p className="away">{board.open ? tech.away : "Closed"}</p>
                ) : (
                  <>
                    {tech.from > FROM && <i className="shut" style={{ left: 0, width: share(tech.from - FROM) }} />}
                    {tech.to < TO && <i className="shut" style={{ left: at(tech.to), width: share(TO - tech.to) }} />}
                    {day === desk.today && now < TO && <i className="now" style={{ left: at(now) }} />}
                  </>
                )}
                {tech.visits.map((visit) => (
                  <div
                    key={visit.start}
                    className="visit"
                    data-skill={visit.skill}
                    data-mine={(callId !== null && visit.call === callId) || undefined}
                    data-anchor={`board-${day}-${tech.id}-${visit.start}`}
                    style={{ left: at(visit.start), width: share(visit.minutes) }}
                    title={`${clock(visit.start)}: ${visit.service}, ${visit.customer}, ${visit.area}`}
                  >
                    <strong>{capital(visit.service)}</strong>
                    <span>{visit.customer}</span>
                  </div>
                ))}
                {free.map((offer) => (
                  <div
                    key={offer.start}
                    className="visit"
                    data-offer
                    data-anchor={`board-${day}-${tech.id}-${offer.start}`}
                    style={{ left: at(offer.start), width: share(offer.minutes) }}
                  >
                    <strong>Offered</strong>
                    <span>{clock(offer.start)}</span>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

export function Prices({ desk }: { desk: Desk }) {
  return (
    <section className="prices" aria-labelledby="prices">
      <h2 id="prices">Price list</h2>
      <dl>
        {desk.prices.map((item) => (
          <div key={item.id} data-anchor={`price-${item.id}`}>
            <dt>{capital(item.name)}</dt>
            <dd>
              {item.price}
              {item.from && <small> and up</small>}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function Left({ inbox }: { inbox: Inbox }) {
  return (
    <section className="inbox" aria-labelledby="inbox">
      <h2 id="inbox">Left for the office</h2>
      {inbox.tickets.length + inbox.messages.length === 0 && (
        <p className="empty">Messages and urgent tickets from calls land here.</p>
      )}
      <ul>
        {inbox.tickets.map((ticket) => (
          <li key={`t${ticket.id}`} data-urgent>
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
  );
}
