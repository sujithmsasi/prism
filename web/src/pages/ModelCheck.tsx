// What is wrong with a model shows in Build, on the row that has it, before a person goes to Verify (D223).
// Core does the check (D10). This file asks for it and shows the answer.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { XCircle } from "lucide-react";
import { api, type ModelCheck, type ModelFieldError, type ModelSpec } from "@/api";
import { Callout, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { useSettled } from "./SqlVisual";

const NAME_OF_ROW = /^build\.mapping\.columns\.(\d+)\.name$/;
const MOST = 6; // a model can have many columns: the list stays short, and the table marks every row

/** The message for each target column whose name has a fault, by the place of its row (counted from 0). */
export function columnFaults(errors: ModelFieldError[]): Record<number, string> {
  const faults: Record<number, string> = {};
  for (const e of errors) {
    const row = NAME_OF_ROW.exec(e.path);
    if (row && !(Number(row[1]) in faults)) faults[Number(row[1])] = e.message;
  }
  return faults;
}

/** Core's answer for the model as it stands. It asks again a moment after the last change, and builds nothing. */
export function useModelCheck(domain: string, spec: ModelSpec | null): ModelCheck | undefined {
  const text = useSettled(spec ? JSON.stringify(spec) : "");
  const check = useQuery({
    queryKey: ["model-check", domain, text],
    queryFn: () => api.checkModel(domain, JSON.parse(text) as ModelSpec),
    enabled: !!text,
    placeholderData: keepPreviousData, // the last answer stays while the next one is on its way, so nothing flickers
    staleTime: 60_000,
    retry: false,
  });
  return spec && text ? check.data : undefined;
}

/** The list of what stops the build. A fault of one column has a button that takes the person to its row. */
export function ModelFaults({ check, names, onShow }: { check: ModelCheck | undefined; names: string[]; onShow: (row: number) => void }) {
  if (!check || check.ok || !check.errors.length) return null;
  const more = check.errors.length - MOST;
  return (
    <Callout tone="bad" icon={<XCircle />} title="The model will not build like this">
      <ul className="mt-1 space-y-1">
        {check.errors.slice(0, MOST).map((e) => {
          const row = NAME_OF_ROW.exec(e.path);
          if (!row) return <li key={e.path + e.message}>{e.path !== "spec" && <><Mono>{e.path}</Mono>: </>}{e.message}</li>;
          const i = Number(row[1]);
          return (
            <li key={e.path} className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span>Column {i + 1}{names[i] ? <> (<Mono>{names[i]}</Mono>)</> : null}: {e.message}</span>
              <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={() => onShow(i)} aria-label={`Show column ${i + 1}`}>Show</Button>
            </li>
          );
        })}
      </ul>
      {more > 0 && <p className="mt-1">And {more} more.</p>}
    </Callout>
  );
}
