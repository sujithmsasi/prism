import { useEffect } from "react";
import { api } from "./api";
import { Empty, ErrorBox } from "./components/common";
import { SpecEditor } from "./editor/SpecEditor";
import { DomainHome } from "./pages/DomainHome";
import { ObjectPage } from "./pages/ObjectPage";
import { href, useRoute } from "./router";
import { useLoad } from "./useLoad";

export function App() {
  const route = useRoute();
  const domains = useLoad(() => api.domains(), []);

  // The home route opens the first domain; the prototype has one.
  useEffect(() => {
    if (route.page === "home" && domains.data?.length) {
      window.location.replace(href.domain(domains.data[0].domain));
    }
  }, [route, domains.data]);

  const current = route.page === "home" ? null : route.domain;

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          PRISM
        </a>
        <nav className="topnav">
          {(domains.data ?? []).map((d) => (
            <a key={d.domain} href={href.domain(d.domain)} className={current === d.domain ? "active" : ""}>
              {d.domain}
            </a>
          ))}
        </nav>
        <span className="topbar-note">Local prototype · synthetic data only</span>
      </header>
      <main>
        <ErrorBox error={domains.error && `Cannot reach the PRISM API (${domains.error}). Is "python -m prism serve" running?`} />
        {route.page === "home" && !domains.error && (domains.data?.length === 0 ? <Empty>No domains in specs/.</Empty> : <Empty>Loading…</Empty>)}
        {route.page === "domain" && <DomainHome key={route.domain} domain={route.domain} />}
        {route.page === "object" && <ObjectPage key={`${route.domain}/${route.object}`} {...route} />}
        {route.page === "edit" && <SpecEditor key={`${route.domain}/${route.object}/${route.event}`} {...route} />}
      </main>
    </div>
  );
}
