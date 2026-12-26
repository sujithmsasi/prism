import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";

/**
 * A small tooltip that shows on hover (after a short delay) and at once on keyboard focus (D132).
 *
 * It is drawn in a portal with fixed positioning, so a scrolling side bar does not clip it, and it is linked to the
 * wrapped content with aria-describedby. The wrapper is a block element, so a disabled item (pointer-events: none)
 * still shows its tooltip.
 */
export function Tooltip({
  content,
  children,
  side = "right",
  className,
  delay = 350,
}: {
  content: ReactNode;
  children: ReactNode;
  side?: "right" | "bottom";
  className?: string;
  delay?: number;
}) {
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);

  const place = () => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    setPos(side === "right" ? { x: r.right + 8, y: r.top + r.height / 2 } : { x: r.left, y: r.bottom + 6 });
  };
  const show = (wait: number) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(place, wait);
  };
  const hide = () => {
    window.clearTimeout(timer.current);
    setPos(null);
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);
  useEffect(() => {
    if (!pos) return;
    const close = (e: KeyboardEvent) => e.key === "Escape" && hide();
    window.addEventListener("keydown", close);
    window.addEventListener("scroll", hide, true);
    return () => {
      window.removeEventListener("keydown", close);
      window.removeEventListener("scroll", hide, true);
    };
  }, [pos]);

  if (!content) return <>{children}</>;
  return (
    <div
      ref={ref}
      className={className}
      aria-describedby={pos ? id : undefined}
      onMouseEnter={() => show(delay)}
      onMouseLeave={hide}
      onFocus={() => show(0)}
      onBlur={hide}
    >
      {children}
      <span id={id} className="sr-only">{content}</span>
      {pos &&
        createPortal(
          <div
            role="tooltip"
            style={{ left: pos.x, top: pos.y }}
            className={cn(
              "pointer-events-none fixed z-[60] max-w-64 rounded-md border bg-popover px-2.5 py-1.5 text-xs leading-snug text-popover-foreground shadow-lg",
              side === "right" && "-translate-y-1/2",
            )}
          >
            {content}
          </div>,
          document.body,
        )}
    </div>
  );
}
