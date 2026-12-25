import { useLayoutEffect, useRef, useState, type RefObject } from "react";

interface Pipe {
  key: string;
  d: string;
  ends: [number, number][];
}

const RADIUS = 7;

/** A path of straight runs joined by round elbows, the way a plumber would lay it. */
function route(points: [number, number][]): string {
  let d = `M${points[0][0]},${points[0][1]}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [px, py] = points[i - 1];
    const [x, y] = points[i];
    const [nx, ny] = points[i + 1];
    const before = Math.hypot(x - px, y - py);
    const after = Math.hypot(nx - x, ny - y);
    const r = Math.min(RADIUS, before / 2, after / 2);
    if (r < 1) {
      d += `L${x},${y}`;
      continue;
    }
    d += `L${x - ((x - px) / before) * r},${y - ((y - py) / before) * r}`;
    d += `Q${x},${y} ${x + ((nx - x) / after) * r},${y + ((ny - y) / after) * r}`;
  }
  const [x, y] = points[points.length - 1];
  return `${d}L${x},${y}`;
}

/** Draws a pipe from every fact in the shown sentence to the place on the right it was taken from. */
export function Pipes({ root, signal }: { root: RefObject<HTMLDivElement | null>; signal: string }) {
  const [pipes, setPipes] = useState<Pipe[]>([]);
  const frame = useRef(0);

  useLayoutEffect(() => {
    const host = root.current;
    if (!host) return;

    const measure = () => {
      const base = host.getBoundingClientRect();
      const log = host.querySelector("[data-log]")?.getBoundingClientRect();
      const facts = [...host.querySelectorAll<HTMLElement>("[data-fact]")];
      if (!log || getComputedStyle(host).getPropertyValue("--pipes").trim() !== "on") {
        setPipes([]);
        return;
      }
      const next: Pipe[] = [];
      facts.forEach((fact, i) => {
        const name = fact.dataset.fact ?? "";
        const goal = host.querySelector<HTMLElement>(`[data-anchor="${CSS.escape(name)}"]`);
        const boxes = fact.getClientRects();
        if (!goal || boxes.length === 0) return;
        const from = boxes[boxes.length - 1];
        const y = from.bottom - 1 + i * 0.01;
        if (y < log.top || y > log.bottom) return;
        const to = goal.getBoundingClientRect();
        const x0 = log.right - base.left;
        const y0 = y - base.top + (facts.length > 1 && i > 0 && same(facts[i - 1], fact) ? 6 : 0);
        const lane = x0 + 14 + (facts.length - 1 - i) * 8;
        const onBoard = name.startsWith("board-");
        const points: [number, number][] = onBoard
          ? [
              [x0, y0],
              [lane, y0],
              [lane, to.top - base.top - 6],
              [to.left - base.left + Math.min(to.width / 2, 40), to.top - base.top - 6],
              [to.left - base.left + Math.min(to.width / 2, 40), to.top - base.top],
            ]
          : [
              [x0, y0],
              [lane, y0],
              [lane, to.top - base.top + to.height / 2],
              [to.left - base.left - 2, to.top - base.top + to.height / 2],
            ];
        next.push({ key: `${name}-${i}`, d: route(points), ends: [points[0], points[points.length - 1]] });
      });
      setPipes(next);
    };

    const later = () => {
      cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(measure);
    };
    later();
    const observer = new ResizeObserver(later);
    observer.observe(host);
    host.addEventListener("scroll", later, true);
    document.fonts?.ready.then(later);
    return () => {
      cancelAnimationFrame(frame.current);
      observer.disconnect();
      host.removeEventListener("scroll", later, true);
    };
  }, [root, signal]);

  return (
    <svg className="pipes" aria-hidden="true">
      {pipes.map((pipe) => (
        <g key={pipe.key}>
          <path className="run" d={pipe.d} pathLength={1} />
          {pipe.ends.map(([x, y], i) => (
            <circle key={i} cx={x} cy={y} r={3.5} />
          ))}
        </g>
      ))}
    </svg>
  );
}

const same = (a: HTMLElement, b: HTMLElement) => {
  const [p, q] = [a.getClientRects(), b.getClientRects()];
  return p.length > 0 && q.length > 0 && Math.abs(p[p.length - 1].bottom - q[q.length - 1].bottom) < 4;
};
