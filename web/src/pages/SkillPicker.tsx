import type { ReactNode } from "react";
import { AlertTriangle, Check, Sparkles } from "lucide-react";
import type { ModelSkill } from "@/api";
import { Callout, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

const LAYER_WORD: Record<string, string> = { base: "a base", master: "a master", mart: "a mart" };

const count = (n: number, word: string) => `${n === 1 ? "one" : n === 2 ? "two" : n} ${word}${n === 1 ? "" : "s"}`;

/** The skills that fit a layer, in the order of the list. */
export const skillsFor = (skills: ModelSkill[], layer: string) => skills.filter((s) => s.layers.includes(layer));

/** The example as plain words for the box: the page shows a name between backticks as code, and the box cannot. */
export const exampleText = (skill: ModelSkill) => skill.example.replaceAll("`", "");

/** The example may go into the box while the person has typed nothing there: it is empty, or holds an example still (D223). */
export const canTakeExample = (prompt: string, skills: ModelSkill[]) =>
  !prompt.trim() || skills.some((s) => exampleText(s) === prompt.trim());

/** Text of a skill file, with a name between backticks shown as code: "A `source_system` column". */
function withNames(text: string): ReactNode[] {
  return text.split("`").map((part, i) => (i % 2 ? <Mono key={i}>{part}</Mono> : part));
}

/** The instructions as paragraphs. A skill file breaks its lines for the editor, and the page wraps them itself. */
const paragraphs = (text: string) => text.split(/\n\s*\n/).map((p) => p.replace(/\s*\n\s*/g, " ").trim()).filter(Boolean);

/** One list of skills, and under it what the chosen skill is for and what the draft will have (D223).
 *  All text comes from the skill file, through `GET /api/model-skills`. */
export function SkillPicker({ skills, value, onChange, layer, tables, onUseExample }: {
  skills: ModelSkill[];
  value: string;
  onChange: (name: string) => void;
  layer: string;
  tables: number; // how many input tables the model has now
  onUseExample?: (text: string) => void; // left out when the box has the person's own words
}) {
  const chosen = skills.find((s) => s.name === value);
  if (!skills.length) return null;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <Label htmlFor="model-skill">Skill</Label>
        <span className="text-xs text-muted-foreground">{count(skills.length, "skill")} for {LAYER_WORD[layer] ?? "this"} table. Choose the one nearest to what you need.</span>
      </div>
      <Select value={chosen ? value : ""} onValueChange={onChange}>
        <SelectTrigger id="model-skill" aria-label="Skill" className="h-10 max-w-2xl font-medium">
          <SelectValue placeholder="Choose a skill" />
        </SelectTrigger>
        <SelectContent>
          {skills.map((s) => (
            <SelectItem key={s.name} value={s.name} hint={s.description}>{s.title}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {chosen && (
        <section aria-label={`About the skill ${chosen.title}`} aria-live="polite" className="space-y-3 rounded-lg border bg-muted/30 p-4">
          <p className="text-sm">{withNames(chosen.description)}</p>
          <div className="grid gap-x-6 gap-y-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.3fr)]">
            <Part title="Use it when">{chosen.use_when}</Part>
            <Part title="It needs">{chosen.needs}</Part>
            <div>
              <PartTitle>What you get</PartTitle>
              <ul className="mt-1 space-y-1 text-sm">
                {chosen.gives.map((line) => (
                  <li key={line} className="flex items-start gap-2">
                    <Check className="mt-0.5 size-3.5 shrink-0 text-success" aria-hidden />
                    <span>{withNames(line)}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          {tables > 0 && tables < chosen.min_inputs && (
            <Callout tone="warn" icon={<AlertTriangle />} title={`This skill needs ${count(chosen.min_inputs, "table")} or more`}>
              You chose {count(tables, "table")}. Go back to Inputs and add the other one, or choose another skill.
            </Callout>
          )}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t pt-3">
            <PartTitle>For example</PartTitle>
            <span className="min-w-0 flex-1 basis-80 text-sm italic text-foreground/80">“{withNames(chosen.example)}”</span>
            {onUseExample && (
              <Button variant="outline" size="sm" onClick={() => onUseExample(exampleText(chosen))}>
                <Sparkles /> Use this example
              </Button>
            )}
          </div>
          <details className="text-sm">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">Show what the agent is told</summary>
            <p className="mt-1 text-xs text-muted-foreground">These are the instructions the agent gets with your words. They are written for the agent, so they use SQL terms.</p>
            <div className="mt-2 max-h-64 space-y-2 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5">
              {paragraphs(chosen.instructions).map((text) => <p key={text}>{text}</p>)}
            </div>
          </details>
        </section>
      )}
    </div>
  );
}

function PartTitle({ children }: { children: string }) {
  return <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{children}</div>;
}

function Part({ title, children }: { title: string; children: string }) {
  return (
    <div>
      <PartTitle>{title}</PartTitle>
      <p className="mt-1 text-sm">{withNames(children)}</p>
    </div>
  );
}
