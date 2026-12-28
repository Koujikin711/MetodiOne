import { useEffect, useMemo, useRef, useState } from "react";

import gnomeIdleUrl from "@/assets/holiday-gnome-idle.gif";
import gnomeLaughUrl from "@/assets/holiday-gnome-laugh.gif";
import gnomePeekLeftUrl from "@/assets/holiday-gnome-peek-left.gif";
import gnomePeekRightUrl from "@/assets/holiday-gnome-peek-right.gif";
import gnomeRunUrl from "@/assets/holiday-gnome-run-cycle.gif";
import gnomeSnowballUrl from "@/assets/holiday-gnome-snowball.png";
import gnomeSplatUrl from "@/assets/holiday-gnome-splat.png";
import gnomeThrowUrl from "@/assets/holiday-gnome-throw-once.gif";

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

const GNOME_EDGES = ["left", "right", "top", "bottom"] as const;
type GnomeEdge = (typeof GNOME_EDGES)[number];
type GnomePhase = "peek" | "ready" | "throw" | "laugh" | "run";

const GNOME_PEEK_MS = 1500;
const GNOME_READY_MS = 780;
const GNOME_RELEASE_MS = 280;
const GNOME_THROW_MS = 1180;
const GNOME_FLIGHT_MS = 640;
const GNOME_GAP_MS = 360;
const GNOME_LAUGH_MS = 1100;
const GNOME_RUN_MS = 3000;
const GNOME_HIT_MS = 4200;

type SnowShot = { id: number; fromX: number; fromY: number; dx: number; dy: number };
type SnowHit = { id: number; x: number; y: number };

function pickGnomeEdge(previous: GnomeEdge | null): GnomeEdge {
  const pool = GNOME_EDGES.filter((edge) => edge !== previous);
  return pool[Math.floor(Math.random() * pool.length)] ?? "left";
}

function gnomeFacesLeft(edge: GnomeEdge): boolean {
  if (edge === "right") return true;
  if (edge === "left") return false;
  return Math.random() < 0.5;
}

function gnomeExit(edge: GnomeEdge): "left" | "right" | "up" | "down" {
  if (edge === "left") return "right";
  if (edge === "right") return "left";
  if (edge === "top") return "down";
  return "up";
}

function gnomeExitLeft(edge: GnomeEdge, facesLeft: boolean): boolean {
  const exit = gnomeExit(edge);
  if (exit === "left") return true;
  if (exit === "right") return false;
  return facesLeft;
}

function gnomeSrc(phase: GnomePhase, edge: GnomeEdge): string {
  if (phase === "peek" && edge === "left") return gnomePeekLeftUrl;
  if (phase === "peek" && edge === "right") return gnomePeekRightUrl;
  if (phase === "throw") return gnomeThrowUrl;
  if (phase === "laugh") return gnomeLaughUrl;
  if (phase === "run") return gnomeRunUrl;
  return gnomeIdleUrl;
}

function nextGnomeWaitMs() {
  return (60 + Math.random() * 30) * 60 * 1000;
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
  const [active, setActive] = useState(false);
  const [phase, setPhase] = useState<GnomePhase>("peek");
  const [edge, setEdge] = useState<GnomeEdge>("left");
  const [facesLeft, setFacesLeft] = useState(false);
  const [exitLeft, setExitLeft] = useState(false);
  const [exitDir, setExitDir] = useState<"left" | "right" | "up" | "down">("right");
  const [throwTick, setThrowTick] = useState(0);
  const [shot, setShot] = useState<SnowShot | null>(null);
  const [hits, setHits] = useState<SnowHit[]>([]);
  const lastEdge = useRef<GnomeEdge | null>(null);
  const sceneRef = useRef<HTMLDivElement | null>(null);
  const gnomeRef = useRef<HTMLImageElement | null>(null);
  const facesLeftRef = useRef(false);

  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const apply = () => setWidth(Math.round(el.clientWidth || 1200));
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const timers: number[] = [];
    let alive = true;
    const later = (fn: () => void, ms: number) => {
      timers.push(
        window.setTimeout(() => {
          if (alive) fn();
        }, ms),
      );
    };
    const previewSoon = window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1";
    let previewLeft = previewSoon ? 4 : 0;

    const launchBall = () => {
      const scene = sceneRef.current;
      const gnome = gnomeRef.current;
      if (!scene || !gnome) return;
      const box = scene.getBoundingClientRect();
      const body = gnome.getBoundingClientRect();
      const fromX = body.left + body.width * (facesLeftRef.current ? 0.34 : 0.66) - box.left;
      const fromY = body.top + body.height * 0.42 - box.top;
      const toX = box.width * (0.4 + Math.random() * 0.2);
      const toY = box.height * (0.34 + Math.random() * 0.18);
      const id = Date.now();
      setShot({ id, fromX, fromY, dx: toX - fromX, dy: toY - fromY });
      later(() => {
        setShot((current) => (current?.id === id ? null : current));
        setHits((current) => [...current, { id, x: toX, y: toY }]);
        later(() => {
          setHits((current) => current.filter((hit) => hit.id !== id));
        }, GNOME_HIT_MS);
      }, GNOME_FLIGHT_MS);
    };

    const startShow = () => {
      const next = pickGnomeEdge(lastEdge.current);
      const lookLeft = gnomeFacesLeft(next);
      const leave = gnomeExit(next);
      const leaveLeft = gnomeExitLeft(next, lookLeft);
      const throws = Math.random() < 0.5 ? 2 : 3;
      lastEdge.current = next;
      facesLeftRef.current = lookLeft;
      setEdge(next);
      setFacesLeft(lookLeft);
      setExitLeft(leaveLeft);
      setExitDir(leave);
      setPhase("peek");
      setShot(null);
      setThrowTick(0);
      setActive(true);

      let at = GNOME_PEEK_MS;
      later(() => setPhase("ready"), at);
      at += GNOME_READY_MS;
      for (let i = 0; i < throws; i += 1) {
        const tick = i + 1;
        later(() => {
          setPhase("throw");
          setThrowTick(tick);
        }, at);
        later(launchBall, at + 340);
        at += GNOME_THROW_MS + GNOME_GAP_MS;
      }
      later(() => setPhase("laugh"), at);
      at += GNOME_LAUGH_MS;
      later(() => {
        setFacesLeft(leaveLeft);
        setPhase("run");
      }, at);
      at += GNOME_RUN_MS;
      later(() => {
        setActive(false);
        setPhase("peek");
        setShot(null);
        const wait = previewLeft > 0 ? 900 : nextGnomeWaitMs();
        if (previewLeft > 0) previewLeft -= 1;
        later(startShow, wait);
      }, at);
    };

    later(startShow, previewSoon ? 600 : nextGnomeWaitMs());
    return () => {
      alive = false;
      for (const timer of timers) window.clearTimeout(timer);
    };
  }, []);

  const garland = useMemo(() => buildGarland(width), [width]);
  const flipGnome = active && phase !== "peek" && (phase === "run" ? exitLeft : facesLeft);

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
      <div
        ref={sceneRef}
        className={`holiday-gnome-scene is-${edge} is-${phase}${active ? " is-on" : ""}${flipGnome ? " is-flip" : ""} is-exit-${exitDir}`}
      >
        {active ? (
          <img
            key={`${edge}-${phase}-${throwTick}`}
            ref={gnomeRef}
            className="holiday-gnome"
            src={gnomeSrc(phase, edge)}
            alt=""
          />
        ) : null}
        {shot ? (
          <img
            key={shot.id}
            className="holiday-snowball-shot"
            src={gnomeSnowballUrl}
            alt=""
            style={{
              left: shot.fromX,
              top: shot.fromY,
              ["--shot-x" as string]: `${shot.dx}px`,
              ["--shot-y" as string]: `${shot.dy}px`,
            }}
          />
        ) : null}
        {hits.map((hit) => (
          <img
            key={hit.id}
            className="holiday-snow-hit"
            src={gnomeSplatUrl}
            alt=""
            style={{ left: hit.x, top: hit.y }}
          />
        ))}
      </div>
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
