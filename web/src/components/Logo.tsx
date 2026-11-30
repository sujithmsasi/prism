import { useId } from "react";
import { cn } from "@/lib/utils";

/** The PRISM mark: one beam enters a prism and leaves as three bands, the way one spec drives every layer.
 * The same drawing is public/favicon.svg. */
export function PrismLogo({ className, title }: { className?: string; title?: string }) {
  const id = useId().replace(/:/g, "");
  return (
    <svg viewBox="0 0 32 32" className={cn("shrink-0", className)} role={title ? "img" : undefined} aria-hidden={title ? undefined : true}>
      {title && <title>{title}</title>}
      <defs>
        <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#312e81" />
          <stop offset="1" stopColor="#6d28d9" />
        </linearGradient>
        <linearGradient id={`${id}-glass`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#ffffff" stopOpacity=".35" />
          <stop offset="1" stopColor="#ffffff" stopOpacity=".08" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="7.5" fill={`url(#${id}-bg)`} />
      <path d="M3 18.5 12.2 15.6" stroke="#ffffff" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M19.6 14.6 29 10.6" stroke="#67e8f9" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M20.3 16.2 29 16" stroke="#c4b5fd" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M20.9 17.8 29 21.4" stroke="#f9a8d4" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M16 6.5 7 24.5h18L16 6.5Z" fill={`url(#${id}-glass)`} stroke="#ffffff" strokeWidth="1.8" strokeLinejoin="round" />
    </svg>
  );
}
