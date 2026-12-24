// What the guided tour shows (D200): one list of stops, each on a real page. A stop names its page and the part of
// the page to light up; the picks (which table, model and request) come from what the domain has today.
import { api, type SidebarData, type ModelListItem } from "@/api";
import { requestsApi, type RequestListItem } from "@/requestsApi";
import { href } from "@/router";

/** What the tour found to show. Null: the domain has none, so the stops that need it are left out or say so. */
export interface TourPicks {
  domain: string | null;
  object: string | null;
  /** False when the last load of the picked table is missing or did not go well, so its boxes can be empty. */
  loaded: boolean;
  model: string | null;
  request: string | null;
}

/** The parts of the pages the tour lights up, as `data-tour="..."` on the element. */
export type TourSpot =
  | "sources" | "pipeline" | "spec" | "ask" | "stages" | "model" | "publish" | "lineage" | "glossary" | "ai-use" | "help";

export interface TourStop {
  id: string;
  title: string;
  text: string;
  to: string;
  /** Null: the card stands in the middle of the page. */
  spot: TourSpot | null;
  /** A short numbered list in the card. */
  list?: string[];
}

export const REQUEST_STAGES = ["Capture", "Intent review", "Spec", "Plan", "Build", "Verify", "Review and evidence", "Live"];

/** The stops for these picks, in the order of the work: data in, table asked for, built, published, explained. */
export function tourStops(p: TourPicks): TourStop[] {
  const d = p.domain;
  const stops: (TourStop | null)[] = [
    {
      id: "welcome",
      title: "Welcome to PRISM",
      text: "PRISM brings data in, builds tables from it, and shows where every number comes from. This tour takes about 3 minutes. It only opens pages. It does not change anything.",
      to: d ? href.domain(d) : href.home(),
      spot: null,
    },
    d ? {
      id: "sources",
      title: "Where the data comes from",
      text: "Each row is a source system, such as a payments database or files from a partner. Here you see how its data arrives, and if the last load went well.",
      to: href.domain(d),
      spot: "sources",
    } : null,
    d && p.object ? {
      id: "pipeline",
      title: "From a file to the datalake",
      text: `Every load follows these steps, from left to right. Staging is a waiting area where the checks run. If a check that must pass fails, the load stops there. Bad rows go no further.${p.loaded ? "" : " This table has no good load yet, so some boxes can be empty."}`,
      to: href.object(d, p.object),
      spot: "pipeline",
    } : null,
    d && p.object ? {
      id: "spec",
      title: "One spec for each table",
      text: "A spec is a short file with the columns, types and checks of a table. People fill it in a form, or AI drafts it from a sample. PRISM loads the table from it.",
      to: href.object(d, p.object),
      spot: "spec",
    } : null,
    d ? {
      id: "ask",
      title: "Ask in your own words",
      text: "A new table starts with a request. Write what you need and who needs it. AI writes the first draft, and asks you when something is not clear.",
      to: href.requests(d),
      spot: "ask",
    } : null,
    d ? {
      id: "stages",
      title: "AI drafts, people decide",
      text: p.request
        ? "A request moves through these steps. AI writes the files and the build. People correct and accept each step. The final approval comes from someone who did not write it."
        : "A request moves through the steps below. People correct and accept each one. The final approval comes from someone who did not write it. This domain has no request yet.",
      to: p.request ? href.request(d, p.request) : href.requests(d),
      spot: p.request ? "stages" : null,
      list: p.request ? undefined : REQUEST_STAGES,
    } : null,
    d && p.model ? {
      id: "model",
      title: "How a table is built",
      text: "A model is the set of rules that makes one table from others. You pick the inputs and AI drafts the build. Verify then checks the rows, so you see a problem before you publish.",
      to: href.model(d, p.model),
      spot: "model",
    } : null,
    d && p.model ? {
      id: "publish",
      title: "Your team makes the final change",
      text: "PRISM sends the files to your team's GitHub repository as a pull request (a change for others to check). PRISM never merges it. Your team does.",
      to: href.model(d, p.model),
      spot: "publish",
    } : null,
    d ? {
      id: "lineage",
      title: "Where a number comes from",
      text: "This map shows which tables feed which. Open a table, then a column, to follow it back to the source. PRISM draws the map from the specs and the SQL.",
      to: href.lineage(d),
      spot: "lineage",
    } : null,
    d ? {
      id: "glossary",
      title: "What each column means",
      text: "Each column gets a meaning and a label for how sensitive it is. AI drafts them and people correct them. The Excel sheet is ready for the data catalogue.",
      to: href.glossary(d),
      spot: "glossary",
    } : null,
    {
      id: "ai-use",
      title: "Every AI call is on record",
      text: "These are the totals of all AI calls, with their cost. The list below shows who made each call, and if its answer was used.",
      to: href.aiUse(),
      spot: "ai-use",
    },
    {
      id: "end",
      title: "That is the full path",
      text: "Ask PRISM, lit above, answers questions about the page you are on. To see this tour again, open your account menu and press Take a tour.",
      to: d ? href.domain(d) : href.home(),
      spot: "help",
    },
  ];
  return stops.filter((s): s is TourStop => s !== null);
}

const STAGE_ORDER: RequestListItem["stage"][] = ["capture", "intent_review", "spec", "plan", "build", "verify", "review", "live"];

/** The best examples of this domain: a table that loaded well, and the request that went furthest with its model. */
export function pickExamples(
  domain: string,
  side: SidebarData | null,
  models: ModelListItem[] | null,
  requests: RequestListItem[] | null,
): TourPicks {
  const objects = (side?.systems ?? []).flatMap((s) => s.objects ?? []);
  const object = objects.find((o) => o.health === "healthy") ?? objects[0] ?? null;
  const request = (requests ?? [])
    .filter((r) => !r.archived)
    .sort((a, b) => STAGE_ORDER.indexOf(b.stage) - STAGE_ORDER.indexOf(a.stage) || (b.updated ?? b.created).localeCompare(a.updated ?? a.created))[0];
  const ready = (models ?? []).filter((m) => m.status !== "draft");
  const model = ready.find((m) => m.model === request?.live?.model) ?? ready[0] ?? null;
  return {
    domain,
    object: object?.name ?? null,
    loaded: object?.health === "healthy",
    model: model?.model ?? null,
    request: request?.id ?? null,
  };
}

/** Reads what the domain has. A list that cannot be read counts as empty, so the tour still starts. */
export async function findExamples(domain: string | null): Promise<TourPicks> {
  if (!domain) return { domain: null, object: null, loaded: false, model: null, request: null };
  const [side, models, requests] = await Promise.all([
    api.sidebar(domain).catch(() => null),
    api.models(domain).catch(() => null),
    requestsApi.list(domain).catch(() => null),
  ]);
  return pickExamples(domain, side, models, requests);
}
