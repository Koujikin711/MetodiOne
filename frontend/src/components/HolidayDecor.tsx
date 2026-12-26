import { useEffect, useMemo, useRef, useState } from "react";

const BULB_COLORS = ["#ff5a4f", "#ffb020", "#ffe08a", "#34d399", "#38bdf8", "#f8fafc", "#fb7185"];

type Bulb = { x: number; y: number; color: string; delay: string };

function buildGarland(width: number): { wire: string; bulbs: Bulb[] } {
  const safe = Math.max(width, 320);
  const step = 64;
  const top = 7;
  const sag = 11;
  const parts = [`M 0 ${top}`];
  for (let x = 0; x < safe; x += step) {
    const mid = x + step / 2;
    const end = Math.min(x + step, safe);
    parts.push(`Q ${mid} ${top + sag} ${end} ${top}`);
  }

  const bulbs: Bulb[] = [];
  let i = 0;
  for (let x = 16; x < safe - 8; x += 22) {
    const local = x % step;
    const t = local / step;
    const y = top + 4 * sag * t * (1 - t);
    bulbs.push({
      x,
      y: y + 5.5,
      color: BULB_COLORS[i % BULB_COLORS.length],
      delay: `${(i % 8) * 0.22}s`,
    });
    i += 1;
  }
  return { wire: parts.join(" "), bulbs };
}

function SnowflakeIcon({ size }: { size: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden>
      <g fill="none" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round">
        <path d="M12 2.2v19.6M3.4 7.1l17.2 9.8M3.4 16.9l17.2-9.8" />
        <path d="M12 5.1 9.7 6.6M12 5.1l2.3 1.5M12 18.9l-2.3-1.5M12 18.9l2.3-1.5" />
        <path d="M6.2 8.6 6.6 11.2M6.2 8.6 8.8 8.1M17.8 15.4l-.4-2.6M17.8 15.4l-2.6.5" />
        <path d="M6.2 15.4 8.8 15.9M6.2 15.4l.4-2.6M17.8 8.6l-2.6-.5M17.8 8.6l-.4 2.6" />
      </g>
    </svg>
  );
}

export function HolidayDecor() {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [width, setWidth] = useState(1200);

  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const apply = () => setWidth(Math.round(el.clientWidth || 1200));
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const garland = useMemo(() => buildGarland(width), [width]);

  const flakes = useMemo(
    () =>
      Array.from({ length: 12 }, (_, i) => ({
        id: i,
        left: `${(i * 23 + 7) % 100}%`,
        size: 8 + (i % 3) * 2,
        delay: `${-((i % 8) * 1.35)}s`,
        duration: `${14 + (i % 6)}s`,
        drift: `${(i % 2 === 0 ? 1 : -1) * (18 + (i % 14))}px`,
        sway: `${(i % 2 === 0 ? -1 : 1) * (22 + (i % 5) * 6)}px`,
        spin: `${9 + (i % 5)}s`,
        opacity: 0.5 + (i % 3) * 0.12,
      })),
    [],
  );

  return (
    <div className="holiday-decor" aria-hidden>
      <svg
        ref={svgRef}
        className="holiday-garland"
        viewBox={`0 0 ${width} 34`}
        preserveAspectRatio="xMidYMin meet"
      >
        <path d={garland.wire} fill="none" stroke="rgba(203, 213, 225, 0.42)" strokeWidth="1" />
        {garland.bulbs.map((bulb, idx) => (
          <g key={idx} className="holiday-bulb" style={{ animationDelay: bulb.delay, color: bulb.color }}>
            <line x1={bulb.x} y1={bulb.y - 5.5} x2={bulb.x} y2={bulb.y - 2.2} stroke="rgba(203,213,225,0.45)" strokeWidth="0.8" />
            <circle cx={bulb.x} cy={bulb.y} r="2.35" fill={bulb.color} />
          </g>
        ))}
      </svg>
      <svg className="holiday-snow-pile" viewBox="0 0 1200 48" preserveAspectRatio="none" aria-hidden>
        <path
          d="M0 48 V28 C80 12 150 32 240 18 C330 6 400 30 500 16 C600 4 680 32 780 17 C880 5 960 30 1060 16 C1120 8 1160 22 1200 14 V48 Z"
          fill="#f8fafc"
        />
        <path
          d="M0 48 V34 C100 24 180 38 280 28 C380 18 470 36 580 26 C690 16 780 36 890 25 C990 16 1080 34 1200 24 V48 Z"
          fill="#ffffff"
        />
      </svg>
      <div className="holiday-snow">
        {flakes.map((flake) => (
          <span
            key={flake.id}
            style={{
              left: flake.left,
              width: flake.size,
              height: flake.size,
              opacity: flake.opacity,
              animationDelay: flake.delay,
              animationDuration: flake.duration,
              ["--holiday-drift" as string]: flake.drift,
              ["--holiday-sway" as string]: flake.sway,
              ["--holiday-spin" as string]: flake.spin,
            }}
          >
            <SnowflakeIcon size={flake.size} />
          </span>
        ))}
      </div>
    </div>
  );
}

export function SantaHatMark() {
  return (
    <svg className="holiday-santa-hat" viewBox="0 0 72 52" aria-hidden>
      <path
        d="M10 30 C12 12 30 4 48 12 C56 16 62 22 64 28 C52 24 36 26 24 32 Z"
        fill="#e11d2e"
      />
      <path
        d="M12 28 C28 22 46 23 58 29 C50 31 28 32 14 31 Z"
        fill="#b91c1c"
        opacity="0.35"
      />
      <rect x="7" y="30" width="48" height="12" rx="6" fill="#f8fafc" />
      <circle cx="63.5" cy="27.5" r="6.2" fill="#f8fafc" />
    </svg>
  );
}
