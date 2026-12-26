// Server state through TanStack Query: one key per API resource, invalidated after runs and resets.
import { QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";

/** Retry once on a network or server error; a 4xx answer (not found, refused) comes back the same, so it is not retried. */
export function retryOnce(failures: number, error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return failures < 1 && !/^4\d\d\b/.test(message);
}

export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: retryOnce, refetchOnWindowFocus: false } },
});

const k = {
  domains: ["domains"] as const,
  health: ["health"] as const,
  domain: (d: string) => ["domain", d] as const,
  object: (d: string, o: string) => ["object", d, o] as const,
  runs: (d: string, o: string) => ["object", d, o, "runs"] as const,
  events: (d: string, o: string) => ["object", d, o, "events"] as const,
  data: (d: string, o: string, layer: string, engine = "local") => ["object", d, o, "data", layer, engine] as const,
  samples: ["samples"] as const,
};

export const useDomains = () => useQuery({ queryKey: k.domains, queryFn: api.domains });
export const useHealth = () => useQuery({ queryKey: k.health, queryFn: api.health });
export const useDomain = (d: string) => useQuery({ queryKey: k.domain(d), queryFn: () => api.domain(d) });
export const useObject = (d: string, o: string) =>
  useQuery({ queryKey: k.object(d, o), queryFn: () => api.object(d, o), enabled: !!d && !!o });
export const useRuns = (d: string, o: string) => useQuery({ queryKey: k.runs(d, o), queryFn: () => api.runs(d, o) });
export const useSchemaEvents = (d: string, o: string) =>
  useQuery({ queryKey: k.events(d, o), queryFn: () => api.schemaEvents(d, o) });
export const useSamples = () => useQuery({ queryKey: k.samples, queryFn: api.samples, staleTime: Infinity });
export const useSensitiveScheme = () =>
  // The shared client is passed in, so the spec editor also works where no provider wraps it (tests).
  useQuery({ queryKey: ["sensitive-data"], queryFn: api.sensitiveData, staleTime: 5 * 60_000 }, queryClient);
export const useStandards = () =>
  useQuery({ queryKey: ["settings", "standards"], queryFn: api.standards, staleTime: 5 * 60_000 }, queryClient);
/** Names of the columns PRISM adds, so a grid can tint them. */
export const useStandardNames = (): string[] => useStandards().data?.columns.map((c) => c.name) ?? NO_NAMES;
const NO_NAMES: string[] = [];
export const useRunOptions = (d: string, o: string) =>
  useQuery({ queryKey: ["object", d, o, "run-options"], queryFn: () => api.runOptions(d, o) });
export const useWaiting = (d: string, o: string, engine: string) =>
  useQuery({ queryKey: ["object", d, o, "waiting", engine], queryFn: () => api.waiting(d, o, engine) });
export const useData = (d: string, o: string, layer: string, engine = "local") =>
  useQuery({ queryKey: k.data(d, o, layer, engine), queryFn: () => api.data(d, o, layer, engine) });
export const useRowCounts = (d: string, o: string, layer: string, engine: string, enabled: boolean) =>
  useQuery({ queryKey: ["object", d, o, "row-counts", layer, engine], queryFn: () => api.rowCounts(d, o, layer, engine), enabled });
export const useChanges = (d: string, o: string, engine: string) =>
  useQuery({ queryKey: ["object", d, o, "changes", engine], queryFn: () => api.changes(d, o, engine) });
export const useEngines = () => useQuery({ queryKey: ["engines"], queryFn: api.engines, staleTime: 60_000 });

export const useDomainPage = (d: string) => useQuery({ queryKey: ["domain", d, "page"], queryFn: () => api.domainPage(d) });
export const useSidebar = (d: string | null) =>
  useQuery({ queryKey: ["domain", d, "sidebar"], queryFn: () => api.sidebar(d as string), enabled: !!d });
export const useSourceSystem = (d: string, s: string) =>
  useQuery({ queryKey: ["domain", d, "system", s], queryFn: () => api.sourceSystem(d, s) });
export const useSearch = (q: string) =>
  useQuery({ queryKey: ["search", q], queryFn: () => api.search(q), enabled: q.trim().length > 0, staleTime: 30_000 });
export const useLlmSettings = () => useQuery({ queryKey: ["settings", "llm"], queryFn: api.llmSettings });
export const useLlmStatus = () =>
  useQuery({ queryKey: ["settings", "llm", "status"], queryFn: api.llmStatus, refetchInterval: 60_000 });
export const useDomainRepos = () => useQuery({ queryKey: ["settings", "domain-repos"], queryFn: api.domainRepos });
export const useLumenReleases = () =>
  // The shared client is passed in, so the repository editor also works where no provider wraps it (tests).
  useQuery(
    {
      queryKey: ["settings", "lumen-releases"],
      queryFn: api.lumenReleases,
      staleTime: 5 * 60_000,
      refetchInterval: (q) => (q.state.data?.looking ? 2_000 : false), // a look is running in the background
    },
    queryClient,
  );
export const useDomainRepoStatus = (d: string, o: string) =>
  useQuery({
    queryKey: ["domain-repo-status", d, o],
    queryFn: () => api.domainRepoStatus(d, o),
    // Follow an open pull request and a running deploy; settle once merged and deployed.
    refetchInterval: (q) => {
      const l = q.state.data?.latest;
      if (!l) return false;
      if (l.state === "open" || l.deploy?.state === "running" || (l.state === "merged" && !l.deploy)) return 30_000;
      return false;
    },
  });
export const useAwsProfiles = (enabled: boolean) =>
  useQuery({ queryKey: ["settings", "aws-profiles"], queryFn: api.awsProfiles, enabled });

export const useModels = (d: string) => useQuery({ queryKey: ["models", d], queryFn: () => api.models(d) });
export const useModelInputs = (d: string) =>
  useQuery({ queryKey: ["models", d, "inputs"], queryFn: () => api.modelInputs(d) });
export const useModelSkills = () => useQuery({ queryKey: ["model-skills"], queryFn: api.modelSkills, staleTime: Infinity });
export const useModel = (d: string, m: string) =>
  useQuery({ queryKey: ["models", d, "detail", m], queryFn: () => api.model(d, m), enabled: !!m && m !== "new", retry: false, refetchOnMount: "always" });
export const useModelData = (d: string, m: string, enabled: boolean, engine = "local") =>
  useQuery({ queryKey: ["models", d, "data", m, engine], queryFn: () => api.modelData(d, m, engine), enabled });

export const useWorkflows = (d: string) => useQuery({ queryKey: ["workflows", d], queryFn: () => api.workflows(d) });
export const useWorkflow = (d: string, w: string) =>
  useQuery({ queryKey: ["workflows", d, "detail", w], queryFn: () => api.workflow(d, w), enabled: !!w && w !== "new", retry: false });
export const useRunGroups = (d: string) => useQuery({ queryKey: ["run-groups", d], queryFn: () => api.runGroups(d) });
export const useRunGroup = (d: string, g: string) =>
  useQuery({ queryKey: ["run-groups", d, "detail", g], queryFn: () => api.runGroup(d, g), enabled: !!g && g !== "new", retry: false });
export const useRunGroupCandidates = (d: string, group?: string | null) =>
  useQuery({ queryKey: ["run-groups", d, "candidates", group ?? ""], queryFn: () => api.runGroupCandidates(d, group) });
export const useGroupDomainRepoStatus = (d: string, g: string) =>
  useQuery({
    queryKey: ["group-domain-repo-status", d, g],
    queryFn: () => api.groupDomainRepoStatus(d, g),
    refetchInterval: (q) => (q.state.data?.latest?.state === "open" ? 30_000 : false),
  });

export const useModelDomainRepoStatus = (d: string, m: string, enabled = true) =>
  useQuery({
    queryKey: ["model-domain-repo-status", d, m],
    queryFn: () => api.modelDomainRepoStatus(d, m),
    enabled,
    refetchInterval: (q) => (q.state.data?.latest?.state === "open" ? 30_000 : false),
  });

const OBJECT_FAMILIES = ["object", "domain-repo-status", "job-start", "lumen-pin"];

/** Whether a query key belongs to one object: its detail, runs, events, data, publish status, job start or pin. */
export function isObjectQuery(key: readonly unknown[], d: string, o: string): boolean {
  return OBJECT_FAMILIES.includes(key[0] as string) && key[1] === d && key[2] === o;
}

/** After deleting an object: leave its page, refresh everything else, and drop its cached queries without
 * asking the API for an object that no longer exists (D131). */
export async function afterObjectDeleted(qc: QueryClient, d: string, o: string, to: string): Promise<void> {
  window.location.hash = to;
  await qc.invalidateQueries({ predicate: (q) => !isObjectQuery(q.queryKey, d, o) });
  qc.removeQueries({ predicate: (q) => isObjectQuery(q.queryKey, d, o), type: "inactive" });
}

function useInvalidateAll() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "samples" });
}

export function useRunNow(d: string, o: string) {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: ({
      sample,
      force = false,
      businessDate = null,
      engine = null,
      logId = null,
      to = null,
      waiting = false,
    }: {
      sample?: string | null;
      force?: boolean;
      businessDate?: string | null;
      engine?: string | null;
      logId?: string | null;
      /** Stop at staging (D212). */
      to?: "staging" | null;
      /** Load only the rows that wait in staging (D212). */
      waiting?: boolean;
    }) => (waiting ? api.loadWaiting(d, o, engine, logId) : api.runNow(d, o, sample ?? null, force, businessDate, engine, logId, to)),
    onSettled: invalidate,
  });
}

export function useRenameObject(d: string, o: string) {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (newName: string) => api.renameObject(d, o, newName),
    // Not awaited: the old name's page 404s on refetch and would unmount the caller before it navigates.
    onSettled: () => {
      void invalidate();
    },
  });
}

export function useReset() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: api.reset, onSettled: invalidate });
}
