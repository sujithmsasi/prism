// The guided tour (D200). Opening #/tour starts it from any page: it walks the real pages, lights up one part at a
// time and explains it on a small card. The page underneath cannot be clicked, so a tour never changes anything.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, ArrowRight, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Route } from "@/router";
import { findExamples, tourStops, type TourStop } from "./steps";

interface Box { left: number; top: number; width: number; height: number }
type Size = { width: number; height: number };

const EDGE = 12;
const GAP = 12;
const PAD = 6;
const PHONE = 640;
/** The top bar stays in place while a page scrolls, so nothing is lit under it. */
const HEADER = 56;
const MIN_LIGHT = 80;
/** A page may still be loading its data; after this the card shows in the middle, and moves when the part appears. */
const WAIT_MS = 700;
const SETTLE_MS = 1500;

/** Where the card goes: below the lit part, else above, right or left of it, else in the bottom right corner. */
export function cardPlace(spot: Box | null, card: Size, view: Size): { left: number; top: number } {
  const clampX = (x: number) => Math.max(EDGE, Math.min(x, view.width - card.width - EDGE));
  const clampY = (y: number) => Math.max(EDGE, Math.min(y, view.height - card.height - EDGE));
  if (view.width < PHONE) {
    // On a phone the card keeps to the bottom, unless the lit part is there.
    const low = view.height - card.height - EDGE;
    return { left: clampX((view.width - card.width) / 2), top: spot && spot.top + spot.height > low && spot.top >= card.height + EDGE + GAP ? EDGE : Math.max(EDGE, low) };
  }
  if (!spot) return { left: clampX((view.width - card.width) / 2), top: clampY((view.height - card.height) / 2) };
  const right = spot.left + spot.width;
  const bottom = spot.top + spot.height;
  const middle = spot.left + (spot.width - card.width) / 2;
  if (bottom + GAP + card.height + EDGE <= view.height) return { left: clampX(middle), top: bottom + GAP };
  if (spot.top - GAP - card.height >= EDGE) return { left: clampX(middle), top: spot.top - GAP - card.height };
  if (right + GAP + card.width + EDGE <= view.width) return { left: right + GAP, top: clampY(spot.top) };
  if (spot.left - GAP - card.width >= EDGE) return { left: spot.left - GAP - card.width, top: clampY(spot.top) };
  return { left: view.width - card.width - EDGE, top: view.height - card.height - EDGE };
}

/** Two stops can share a page, so each page in the browser's history remembers which stop it showed. */
const remember = (i: number) => window.history.replaceState({ ...window.history.state, tour: i }, "");

/**
 * The stop to show after the browser's Back or Forward button: the one that page remembers, else the nearest one on
 * that page, earlier ones first. Null when the tour has no stop there.
 */
export function stopForHash(stops: TourStop[], at: number, hash: string, remembered?: number): number | null {
  if (remembered != null && stops[remembered]?.to === hash) return remembered;
  if (stops[at]?.to === hash) return at;
  for (let i = at - 1; i >= 0; i--) if (stops[i].to === hash) return i;
  for (let i = at + 1; i < stops.length; i++) if (stops[i].to === hash) return i;
  return null;
}

/** A lit part too tall to share the window with the card is cut short, so the card has room below it. */
export function fitLight(spot: Box | null, card: Size, view: Size): Box | null {
  if (!spot) return null;
  const room = view.height - card.height - EDGE - GAP;
  const tall = spot.height > room - HEADER && spot.top < room - MIN_LIGHT;
  return tall && spot.top + spot.height > room ? { ...spot, height: room - spot.top } : spot;
}

// The window without its scroll bar. On a phone, innerWidth grows when a page is too wide, so it is not used first.
const viewSize = (): Size => ({
  width: document.documentElement.clientWidth || window.innerWidth,
  height: document.documentElement.clientHeight || window.innerHeight,
});

/** The visible part of the element, with a little room around it. Null while it is not on the page. */
function measure(spot: string): Box | null {
  const el = document.querySelector(`[data-tour="${spot}"]`);
  const r = el?.getBoundingClientRect();
  if (!r || !r.width || !r.height) return null;
  const view = viewSize();
  const left = Math.max(4, r.left - PAD);
  const top = Math.max(el!.closest("header") ? 4 : HEADER + 4, r.top - PAD);
  const right = Math.min(view.width - 4, r.right + PAD);
  const bottom = Math.min(view.height - 4, r.bottom + PAD);
  return right > left && bottom > top ? { left, top, width: right - left, height: bottom - top } : null;
}

const sameBox = (a: Box | null, b: Box | null) =>
  a === b || (!!a && !!b && a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height);

function TourCard({ stops, at, onGo, onEnd }: { stops: TourStop[]; at: number; onGo: (i: number) => void; onEnd: () => void }) {
  const stop = stops[at];
  const last = at === stops.length - 1;
  const card = useRef<HTMLDivElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [ready, setReady] = useState(!stop.spot);
  const [size, setSize] = useState<Size>({ width: 384, height: 220 });

  // Pages load their data late and move while they do, so the lit part is measured again and again.
  useEffect(() => {
    setBox(null);
    setReady(!stop.spot);
    if (!stop.spot) return;
    const spot = stop.spot;
    let settled = 0;
    const look = () => {
      const el = document.querySelector(`[data-tour="${spot}"]`);
      // The page can still grow above the part, so the scroll is repeated for a moment; then the person may scroll.
      if (el && (!settled || Date.now() < settled)) {
        settled ||= Date.now() + SETTLE_MS;
        // A tall part, and any part on a phone, goes to the top to leave room for the card; a small one to the middle.
        const view = viewSize();
        const tall = view.width < PHONE || el.getBoundingClientRect().height > view.height * 0.4;
        (el as HTMLElement).style.scrollMarginTop = `${HEADER + GAP}px`;
        el.scrollIntoView({ block: tall ? "start" : "center" });
      }
      const found = measure(spot);
      setBox((old) => (sameBox(old, found) ? old : found));
      if (found) setReady(true);
    };
    look();
    const every = window.setInterval(look, 120);
    const giveUp = window.setTimeout(() => setReady(true), WAIT_MS);
    window.addEventListener("resize", look);
    return () => {
      window.clearInterval(every);
      window.clearTimeout(giveUp);
      window.removeEventListener("resize", look);
    };
  }, [stop]);

  useLayoutEffect(() => {
    const r = card.current?.getBoundingClientRect();
    if (r && r.height && (r.width !== size.width || r.height !== size.height)) setSize({ width: r.width, height: r.height });
  });

  // At the end, focus goes back to where it was, so a keyboard user does not lose the place.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    return () => {
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, []);
  // Focus moves into the card, and stays on the button in use (Back pressed twice goes back twice).
  useEffect(() => {
    if (!card.current?.contains(document.activeElement)) next.current?.focus({ preventScroll: true });
  }, [stop]);

  // Keys belong to the tour while it is open: the shortcuts of the page (search, Ask PRISM) wait.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const plain = !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey; // Alt+Left is the browser's own Back
      if (e.key === "Escape") onEnd();
      else if (plain && e.key === "ArrowRight" && !last) onGo(at + 1);
      else if (plain && e.key === "ArrowLeft" && at > 0) onGo(at - 1);
      else if (e.key === "Tab") {
        const all = [...(card.current?.querySelectorAll<HTMLElement>("button") ?? [])];
        const i = all.indexOf(document.activeElement as HTMLElement);
        all[(i + (e.shiftKey ? -1 : 1) + all.length) % all.length]?.focus();
      } else if ((e.ctrlKey || e.metaKey) && ["k", "i"].includes(e.key.toLowerCase())) {
        /* stopped below */
      } else return;
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [at, last, onGo, onEnd]);

  const view = viewSize();
  const light = fitLight(box, size, view);
  return createPortal(
    <div className="fixed inset-0 z-[70]" data-tour-layer>
      {/* The dark layer is the shadow of the lit part. Without one, the whole page is dark. */}
      {light ? (
        <div
          aria-hidden
          data-testid="tour-light"
          style={light}
          className="absolute rounded-xl shadow-[0_0_0_200vmax_rgb(15_23_42/0.55)] ring-2 ring-primary ring-offset-2 ring-offset-transparent"
        />
      ) : (
        <div aria-hidden className="absolute inset-0 bg-slate-900/55" />
      )}
      <div
        ref={card}
        role="dialog"
        aria-modal="true"
        aria-label="Guided tour"
        aria-describedby="tour-text"
        style={cardPlace(light, size, view)}
        className={cn(
          "absolute w-96 max-w-[calc(100vw-24px)] rounded-xl border bg-popover p-4 text-popover-foreground shadow-2xl",
          !ready && "opacity-0",
        )}
      >
        <Button variant="ghost" size="icon" className="absolute right-2.5 top-2.5" onClick={onEnd} aria-label="End the tour">
          <X />
        </Button>
        <div id="tour-text" aria-live="polite">
          <h2 className="pr-9 text-base font-semibold">{stop.title}</h2>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{stop.text}</p>
          {stop.list && (
            <ol className="mt-3 flex flex-wrap gap-1.5" aria-label="Steps of a request">
              {stop.list.map((s, i) => (
                <li key={s} className="rounded-full border px-2.5 py-0.5 text-xs">{i + 1} {s}</li>
              ))}
            </ol>
          )}
        </div>
        <div className="mt-4 flex items-center gap-2">
          <span className="mr-auto text-xs tabular-nums text-muted-foreground">{at + 1} of {stops.length}</span>
          {at > 0 && (
            <Button variant="outline" size="sm" onClick={() => onGo(at - 1)}>
              <ArrowLeft /> Back
            </Button>
          )}
          <Button ref={next} size="sm" onClick={() => (last ? onEnd() : onGo(at + 1))}>
            {last ? "Finish" : at === 0 ? "Start the tour" : "Next"} {!last && <ArrowRight />}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** Starts when the page is #/tour, on the domain that was open before (else the first one). `ready`: the domains are read. */
export function Tour({ route, domain, ready }: { route: Route; domain: string | null; ready: boolean }) {
  const [stops, setStops] = useState<TourStop[] | null>(null);
  const [at, setAt] = useState(0);
  const lastDomain = useRef<string | null>(null);
  if (route.page !== "tour" && "domain" in route) lastDomain.current = route.domain;
  const starting = route.page === "tour";
  const from = lastDomain.current ?? domain;

  useEffect(() => {
    if (!starting || !ready) return;
    let live = true;
    void findExamples(from).then((picks) => {
      if (!live) return;
      const found = tourStops(picks);
      setStops(found);
      setAt(0);
      // Replace, so the browser's Back button does not start the tour again.
      window.location.replace(found[0].to);
      remember(0);
    });
    return () => {
      live = false;
    };
  }, [starting, ready, from]);

  const go = useCallback((i: number) => {
    if (!stops) return;
    setAt(i);
    if (window.location.hash !== stops[i].to) window.location.hash = stops[i].to;
    remember(i);
  }, [stops]);
  const end = useCallback(() => setStops(null), []);

  // Back and Forward move the tour with the page. Any other page ends it.
  useEffect(() => {
    if (!stops) return;
    const onHash = () => {
      if (window.location.hash === "#/tour") return;
      const i = stopForHash(stops, at, window.location.hash, (window.history.state as { tour?: number } | null)?.tour);
      if (i === null) end();
      else setAt(i);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [stops, at, end]);

  if (!stops || starting) return null;
  return <TourCard stops={stops} at={at} onGo={go} onEnd={end} />;
}
