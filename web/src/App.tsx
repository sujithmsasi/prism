import { AppShell, type Crumb } from "@/components/layout/AppShell";
import { ErrorState, PageSkeleton } from "@/components/page";
import { SpecEditor } from "@/editor/SpecEditor";
import { humanize } from "@/format";
import { ActivityPage } from "@/pages/ActivityPage";
import { DomainHome } from "@/pages/DomainHome";
import { DomainsPage } from "@/pages/DomainsPage";
import { NewDomainPage } from "@/pages/NewDomainPage";
import { ImportJobPage } from "@/pages/ImportJobPage";
import { WorkflowPage, WorkflowsPage } from "@/pages/Workflows";
import { ModelDesigner } from "@/pages/ModelDesigner";
import { ModelsPage } from "@/pages/ModelsPage";
import { RunGroupsPage } from "@/pages/RunGroupsPage";
import { RunGroupPage } from "@/pages/RunGroupPage";
import { RunGroupEditor } from "@/pages/RunGroupEditor";
import { ObjectPage } from "@/pages/ObjectPage";
import { QueryPage } from "@/pages/QueryPage";
import { LineagePage } from "@/pages/LineagePage";
import { DayCheckPage } from "@/pages/DayCheckPage";
import { RegisterPage } from "@/pages/RegisterPage";
import { CodeListsPage } from "@/pages/CodeListsPage";
import { GlossaryPage } from "@/pages/GlossaryPage";
import { KnowledgePage } from "@/pages/KnowledgePage";
import { RequestPage } from "@/pages/RequestPage";
import { RequestsPage } from "@/pages/RequestsPage";
import { WorkItemsSettingsPage } from "@/pages/WorkItemsSettings";
import { OnboardWizard } from "@/pages/OnboardWizard";
import { RestApiOnboarding } from "@/pages/RestApiOnboarding";
import { DomainReposPage } from "@/pages/DomainReposPage";
import { AiUsePage } from "@/pages/AiUsePage";
import { LoggingSettingsPage, LogsPage } from "@/pages/LogsPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SensitiveDataSettingsPage } from "@/pages/SensitiveDataSettings";
import { StandardsSettingsPage } from "@/pages/StandardsSettings";
import { AccessSettingsPage } from "@/pages/AccessSettings";
import { LumenReleasesPage } from "@/pages/LumenReleasesSettings";
import { SettingsNav } from "@/components/SettingsNav";
import { SourceSystemPage } from "@/pages/SourceSystemPage";
import { useDomains, useObject } from "@/queries";
import { href, useRoute, type Route } from "@/router";

/** Breadcrumbs follow the hierarchy: domain > source system > object > tab (D42). */
export function crumbsFor(route: Route, objectSystem: string | null): Crumb[] {
  if (route.page === "home") return [{ label: "All domains" }];
  if (route.page === "tour") return [{ label: "Tour" }];
  if (route.page === "new-domain") return [{ label: "All domains", href: href.home() }, { label: "New domain" }];
  if (route.page === "activity") return [{ label: "Activity log" }];
  if (route.page === "logs") return [{ label: "App logs" }];
  if (route.page === "ai-use") return [{ label: "AI use" }];
  if (route.page === "knowledge") {
    return route.note || route.fresh ? [{ label: "Knowledge", href: href.knowledge() }, { label: route.note ?? "New note" }] : [{ label: "Knowledge" }];
  }
  if (route.page === "settings") {
    const label =
      { "domain-repos": "Domain repositories", lumen: "LUMEN releases", logging: "Logging", "jira-confluence": "Jira and Confluence", "sensitive-data": "Sensitive data", standards: "Standards" }[route.section] ?? "LLM connection";
    return [{ label: "Settings", href: href.settings() }, { label }];
  }
  const domain: Crumb = { label: route.domain, href: href.domain(route.domain) };
  if (route.page === "domain") return [{ label: route.domain }];
  if (route.page === "onboard") return [domain, { label: "Onboard a source object" }];
  if (route.page === "models") {
    const layer = route.layer ? `${route.layer[0].toUpperCase()}${route.layer.slice(1)}` : null;
    return layer ? [domain, { label: "Models", href: href.models(route.domain) }, { label: layer }] : [domain, { label: "Models" }];
  }
  if (route.page === "model") {
    return [domain, { label: "Models", href: href.models(route.domain) }, { label: route.model === "new" ? "New model" : route.model }];
  }
  if (route.page === "model-import") return [domain, { label: "Models", href: href.models(route.domain) }, { label: "Import existing job" }];
  if (route.page === "requests") return [domain, { label: "Requests" }];
  if (route.page === "request") return [domain, { label: "Requests", href: href.requests(route.domain) }, { label: route.id }];
  if (route.page === "workflows") return [domain, { label: "Workflows" }];
  if (route.page === "workflow") {
    return [domain, { label: "Workflows", href: href.workflows(route.domain) }, { label: route.workflow === "new" ? "New workflow" : route.workflow }];
  }
  if (route.page === "run-groups") return [domain, { label: "Run groups" }];
  if (route.page === "query") return [domain, { label: "Query data" }];
  if (route.page === "day-check") return [domain, { label: "End of day check" }];
  if (route.page === "register") return [domain, { label: "Table register" }];
  if (route.page === "lineage") return [domain, { label: "Lineage" }];
  if (route.page === "glossary") return [domain, { label: "Glossary" }];
  if (route.page === "code-lists") {
    return route.list ? [domain, { label: "Code lists", href: href.codeLists(route.domain) }, { label: route.list }] : [domain, { label: "Code lists" }];
  }
  if (route.page === "run-group" || route.page === "run-group-edit") {
    const groups = { label: "Run groups", href: href.runGroups(route.domain) };
    if (route.page === "run-group-edit" && route.group === "new") return [domain, groups, { label: "New run group" }];
    if (route.page === "run-group-edit") {
      return [domain, groups, { label: route.group, href: href.runGroup(route.domain, route.group) }, { label: "Edit" }];
    }
    return [domain, groups, { label: route.group }];
  }
  if (route.page === "system") {
    const sys = { label: route.system, href: href.system(route.domain, route.system) };
    return route.tab === "objects" ? [domain, { label: route.system }] : [domain, sys, { label: humanize(route.tab) }];
  }
  const system: Crumb[] = objectSystem ? [{ label: objectSystem, href: href.system(route.domain, objectSystem) }] : [];
  if (route.page === "object") {
    return [domain, ...system, { label: route.object, href: href.object(route.domain, route.object) }, { label: humanize(route.tab) }];
  }
  return [domain, ...system, { label: route.object, href: href.object(route.domain, route.object) }, { label: "Edit spec" }];
}

export function App() {
  const route = useRoute();
  const domains = useDomains();
  const objectRoute = route.page === "object" || route.page === "edit" ? route : null;
  const detail = useObject(objectRoute?.domain ?? "", objectRoute?.object ?? "");
  const objectSystem = objectRoute ? (detail.data?.summary.system ?? null) : null;
  const activeSystem = route.page === "system" ? route.system : objectSystem;

  return (
    <AppShell route={route} crumbs={crumbsFor(route, objectSystem)} activeSystem={activeSystem}>
      {domains.error ? (
        <ErrorState error={`Cannot reach the PRISM API (${(domains.error as Error).message}). Is "python -m prism serve" running?`} />
      ) : null}
      {route.page === "home" && <DomainsPage />}
      {route.page === "tour" && !domains.error && <PageSkeleton />}
      {route.page === "new-domain" && <NewDomainPage />}
      {route.page === "activity" && <ActivityPage kind={route.kind} />}
      {route.page === "logs" && <LogsPage level={route.level} request={route.request} q={route.q} />}
      {route.page === "ai-use" && <AiUsePage feature={route.feature} request={route.request} />}
      {route.page === "knowledge" && <KnowledgePage key={`${route.note}/${route.fresh}`} note={route.note} fresh={route.fresh} />}
      {route.page === "domain" && <DomainHome key={route.domain} domain={route.domain} />}
      {route.page === "system" && (
        <SourceSystemPage key={`${route.domain}/${route.system}`} domain={route.domain} system={route.system} tab={route.tab} query={route.query} />
      )}
      {route.page === "object" && <ObjectPage key={`${route.domain}/${route.object}`} domain={route.domain} object={route.object} tab={route.tab} />}
      {route.page === "onboard" && route.type === "rest_api" && (
        <RestApiOnboarding key={`${route.domain}/${route.system ?? ""}`} domain={route.domain} system={route.system} />
      )}
      {route.page === "onboard" && route.type !== "rest_api" && (
        <OnboardWizard key={`${route.domain}/${route.type ?? ""}/${route.system ?? ""}`} domain={route.domain} type={route.type} system={route.system} />
      )}
      {route.page === "edit" && (
        <SpecEditor key={`${route.domain}/${route.object}/${route.event}`} domain={route.domain} object={route.object} event={route.event} />
      )}
      {route.page === "settings" && (
        <>
          <SettingsNav section={route.section} />
          {route.section === "domain-repos" ? (
            <DomainReposPage />
          ) : route.section === "lumen" ? (
            <LumenReleasesPage />
          ) : route.section === "logging" ? (
            <LoggingSettingsPage />
          ) : route.section === "jira-confluence" ? (
            <WorkItemsSettingsPage />
          ) : route.section === "sensitive-data" ? (
            <SensitiveDataSettingsPage />
          ) : route.section === "standards" ? (
            <StandardsSettingsPage />
          ) : route.section === "access" ? (
            <AccessSettingsPage />
          ) : (
            <SettingsPage />
          )}
        </>
      )}
      {route.page === "models" && <ModelsPage key={route.domain} domain={route.domain} layer={route.layer} />}
      {route.page === "run-groups" && <RunGroupsPage key={route.domain} domain={route.domain} />}
      {route.page === "run-group" && (
        <RunGroupPage key={`${route.domain}/${route.group}`} domain={route.domain} group={route.group} tab={route.tab} run={route.run} />
      )}
      {route.page === "run-group-edit" && (
        <RunGroupEditor key={`${route.domain}/${route.group}/${route.add.join(",")}`} domain={route.domain} group={route.group} add={route.add} />
      )}
      {route.page === "lineage" && <LineagePage domain={route.domain} table={route.table} column={route.column} />}
      {route.page === "code-lists" && <CodeListsPage key={`${route.domain}/${route.list}`} domain={route.domain} list={route.list} />}
      {route.page === "glossary" && <GlossaryPage key={route.domain} domain={route.domain} table={route.table} terms={route.terms} term={route.term} />}
      {route.page === "day-check" && <DayCheckPage key={route.domain} domain={route.domain} />}
      {route.page === "register" && <RegisterPage key={route.domain} domain={route.domain} />}
      {route.page === "query" && (
        <QueryPage key={`${route.domain}/${JSON.stringify(route.params)}`} domain={route.domain} params={route.params} />
      )}
      {route.page === "requests" && (
        <RequestsPage key={`${route.domain}/${route.model ?? ""}/${route.story ?? ""}`} domain={route.domain} model={route.model} story={route.story} />
      )}
      {route.page === "request" && <RequestPage key={`${route.domain}/${route.id}`} domain={route.domain} id={route.id} />}
      {route.page === "workflows" && <WorkflowsPage key={route.domain} domain={route.domain} />}
      {route.page === "workflow" && <WorkflowPage key={`${route.domain}/${route.workflow}`} domain={route.domain} workflow={route.workflow} />}
      {route.page === "model-import" && <ImportJobPage key={route.domain} domain={route.domain} />}
      {route.page === "model" && <ModelDesigner key={`${route.domain}/${route.model}`} domain={route.domain} model={route.model} startLayer={route.layer} startPrompt={route.prompt} />}
    </AppShell>
  );
}
