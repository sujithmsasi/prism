import * as React from "react";
import { cn } from "@/lib/utils";

export const Card = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn("rounded-xl border bg-card text-card-foreground shadow-card", className)} {...props} />
);
// The title block takes the free room but never less than 16rem, so its description wraps and the actions stay
// top-right; only a card too narrow for both moves the actions under the title. Works for flex-col headers too (D133).
const HEADER =
  "flex flex-wrap items-start justify-between gap-x-4 gap-y-2 border-b px-5 py-3.5 [&>:first-child]:min-w-[min(16rem,100%)] [&>:first-child]:flex-1 [&>:last-child:not(:first-child)]:ml-auto";
export const CardHeader = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn(HEADER, className)} {...props} />
);
export const CardTitle = ({ className, ...props }: React.HTMLAttributes<HTMLHeadingElement>) => (
  <h3 className={cn("text-sm font-semibold leading-6", className)} {...props} />
);
export const CardDescription = ({ className, ...props }: React.HTMLAttributes<HTMLParagraphElement>) => (
  <p className={cn("text-xs text-muted-foreground", className)} {...props} />
);
export const CardContent = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn("p-5", className)} {...props} />
);
