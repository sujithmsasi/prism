import { useEffect } from "react";
import { AppShell, type Crumb } from "@/components/layout/AppShell";
import { EmptyState, ErrorState } from "@/components/page";
import { SpecEditor } from "@/editor/SpecEditor";
import { DomainHome } from "@/pages/DomainHome";
import { ObjectPage } from "@/pages/ObjectPage";
import { OnboardWizard } from "@/pages/OnboardWizard";
import { useDomains } from "@/queries";
import { href, useRoute, type Route } from "@/router";

function crumbsFor(route: Route): Crumb[] {
  const root: Crumb = { label: "Catalog", href: "#/" };
  if (route.page === "home") return [root];
  const domain: Crumb = { label: route.domain, href: href.domain(route.domain) };
  if (route.page === "domain") return [root, { label: route.domain }];
  if (route.page === "onboard") return [root, domain, { label: "Onboard a source object" }];
  if (route.page === "object") return [root, domain, { label: route.object }];
  return [root, domain, { label: route.object, href: href.object(route.domain, route.object) }, { label: "Edit spec" }];
}

export function App() {
  const route = useRoute();
  const domains = useDomains();

  // The home route opens the first domain; the prototype has one.
  useEffect(() => {
    if (route.page === "home" && domains.data?.length) {
      window.location.replace(href.domain(domains.data[0].domain));
    }
  }, [route, domains.data]);

  return (
    <AppShell route={route} crumbs={crumbsFor(route)}>
      {domains.error ? (
        <ErrorState error={`Cannot reach the PRISM API (${(domains.error as Error).message}). Is "python -m prism serve" running?`} />
      ) : null}
      {route.page === "home" && domains.data?.length === 0 && <EmptyState title="No domains yet">Add a domain spec under specs/.</EmptyState>}
      {route.page === "domain" && <DomainHome key={route.domain} domain={route.domain} />}
      {route.page === "object" && <ObjectPage key={`${route.domain}/${route.object}`} domain={route.domain} object={route.object} tab={route.tab} />}
      {route.page === "onboard" && <OnboardWizard key={route.domain} domain={route.domain} />}
      {route.page === "edit" && (
        <SpecEditor key={`${route.domain}/${route.object}/${route.event}`} domain={route.domain} object={route.object} event={route.event} />
      )}
    </AppShell>
  );
}
