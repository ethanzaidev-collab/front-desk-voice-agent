import { useLayoutEffect, useRef, useState, type RefObject } from "react";

type Point = [number, number];
interface Pipe {
  key: string;
  lead: string; // thin, from the words to the wall
  d: string; // the pipe itself, from the wall to the board
  wall: Point;
  end: Point;
  wait: number;
}

const RADIUS = 7;

/** Straight runs joined by round elbows, the way a plumber would lay them. */
function route(points: Point[]): string {
  let d = `M${points[0][0]},${points[0][1]}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [[px, py], [x, y], [nx, ny]] = [points[i - 1], points[i], points[i + 1]];
    const before = Math.hypot(x - px, y - py);
    const after = Math.hypot(nx - x, ny - y);
    const r = Math.min(RADIUS, before / 2, after / 2);
    if (r < 0.5) {
      d += `L${x},${y}`;
      continue;
    }
    d += `L${x - ((x - px) / before) * r},${y - ((y - py) / before) * r}`;
    d += `Q${x},${y} ${x + ((nx - x) / after) * r},${y + ((ny - y) / after) * r}`;
  }
  const [x, y] = points[points.length - 1];
  return `${d}L${x},${y}`;
}

/** Lays a pipe from every fact in the shown sentence to the place on the board it was taken from. */
export function Pipes({ root, signal }: { root: RefObject<HTMLDivElement | null>; signal: string }) {
  const [pipes, setPipes] = useState<Pipe[]>([]);
  const frame = useRef(0);

  useLayoutEffect(() => {
    const host = root.current;
    if (!host) return;

    const measure = () => {
      const base = host.getBoundingClientRect();
      const log = host.querySelector("[data-log]")?.getBoundingClientRect();
      if (!log || getComputedStyle(host).getPropertyValue("--pipes").trim() !== "on") {
        setPipes([]);
        return;
      }
      const wall = log.right - base.left;
      const found = [...host.querySelectorAll<HTMLElement>("[data-fact]")].flatMap((fact) => {
        const name = fact.dataset.fact ?? "";
        const goal = host.querySelector<HTMLElement>(`[data-anchor="${CSS.escape(name)}"]`);
        // From the end of its first line, once that line has been said.
        const words = [...fact.children].map((word) => ({ word, box: word.getBoundingClientRect() }));
        const last = words.findLast(({ box }) => Math.abs(box.bottom - words[0].box.bottom) < 4);
        const box = last?.box;
        if (!goal || !box || box.bottom < log.top + 8 || box.bottom > log.bottom) return [];
        return [
          { name, box, to: goal.getBoundingClientRect(), wait: parseFloat((last.word as HTMLElement).style.animationDelay) || 0 },
        ];
      });
      setPipes(
        found.map(({ name, box, to, wait }, i) => {
          const sameLine = found.slice(0, i).filter((f) => Math.abs(f.box.bottom - box.bottom) < 4).length;
          const x0 = box.right - base.left - 1;
          const y0 = box.bottom - base.top + 1;
          const run = y0 + 5 + sameLine * 6; // between two lines of text
          const lane = wall + 13 + (found.length - 1 - i) * 8;
          const top = to.top - base.top;
          const joint: Point = [wall, run];
          const lead = route([[x0, y0], [x0, run], joint]);
          const start: Point[] = [joint, [lane, run]];
          const rest = { key: name + i, lead, wall: joint, wait };
          if (name === "hours") {
            const y = top + to.height / 2;
            const end: Point = [to.left - base.left - 6, y];
            return { ...rest, d: route([...start, [lane, y], end]), end };
          }
          const x = to.left - base.left + Math.min(to.width / 2, 36);
          const gap = top - (name.startsWith("price") ? 7 : 6);
          return { ...rest, d: route([...start, [lane, gap], [x, gap], [x, top]]), end: [x, top] };
        }),
      );
    };

    const later = () => {
      cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(measure);
    };
    later();
    const settled = setTimeout(later, 320); // after the board has slid in and the log has scrolled
    const observer = new ResizeObserver(later);
    observer.observe(host);
    host.addEventListener("scroll", later, true);
    document.fonts?.ready.then(later);
    return () => {
      cancelAnimationFrame(frame.current);
      clearTimeout(settled);
      observer.disconnect();
      host.removeEventListener("scroll", later, true);
    };
  }, [root, signal]);

  return (
    <svg className="pipes" aria-hidden="true">
      {pipes.map((pipe) => (
        <g key={pipe.key}>
          <path className="lead" d={pipe.lead} pathLength={1} style={{ animationDelay: `${pipe.wait}ms` }} />
          <path d={pipe.d} pathLength={1} style={{ animationDelay: `${pipe.wait + 200}ms` }} />
          <circle cx={pipe.wall[0]} cy={pipe.wall[1]} r={3.5} style={{ animationDelay: `${pipe.wait + 200}ms` }} />
          <circle cx={pipe.end[0]} cy={pipe.end[1]} r={4} style={{ animationDelay: `${pipe.wait + 750}ms` }} />
        </g>
      ))}
    </svg>
  );
}
