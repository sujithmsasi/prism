"""History, keys, links and code lists in the job configs (D219): what LUMEN needs to run them in AWS, and the other jobs that
must know about a table that keeps old versions (docs/base-history.md, "In AWS").

The columns of a key, a link or a code list are SQL, and are in the SQL of the job already. This adds what is not in it: how
versions are made, what the table says about itself, and the checks of a run as SQL.

A job that reads such a table must leave out the old versions, or its totals are too high. So its input has `rows: latest`.
LUMEN then looks at the table: when it keeps versions, the job gets the latest rows without the history columns. When it keeps
none yet, the job gets all rows. So the two jobs can be deployed in any order.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from prism.core import catalog, code_lists, job_bundle, model_history, surrogate_keys
from prism.core.config import Settings
from prism.core.github_client import GitHubClient, GitHubError
from prism.core.model_spec import ModelInput, ModelSpec
from prism.core.repo_link import DomainRepo

_log = logging.getLogger("prism.publish")
LATEST = "latest"
_texts: dict[tuple[str, str], str] = {}


# The job of the model itself -----------------------------------------------------------------------------------------

def compiled(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    """The blocks that go into the compiled part of a job config, so its digest covers them. Nothing for a model without history
    and without columns that PRISM adds. `spec`: the model as a person wrote it."""
    out: dict[str, Any] = {}
    if spec.keeps_history:
        out["history"] = _history(settings, spec)
    if spec.surrogate_key or spec.links:
        # Rows that a run does not build keep their links. These must point to the numbers that the other model has now.
        out["keys"] = {"property": model_history.KEYS, "value": surrogate_keys.says(settings, spec),
                       "same_as_before": [link.column for link in spec.links] if surrogate_keys.rows_stay(spec) else []}
    if surrogate_keys.adds_columns(spec):
        out["checks"] = checks(settings, spec)
    return out


def _history(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    """How a run writes versions. The names of the history columns are in `settings.scd2` of the job config."""
    keep = model_history.Keep.of(settings, spec, datetime.now(UTC), {c.name: c.type or "" for c in spec.columns})
    start = settings.scd2("effective_from")
    return {"starts": keep.starts or "run", "not_for": list(keep.not_for), "new_logic": "correct" if keep.corrects_logic else "new_version",
            "end_missing_keys": bool(spec.load and spec.load.delete_missing), "split_by": settings.scd2("is_current"),
            "shortest_ms": round(model_history.TICK.total_seconds() * 1000),
            "version_number": {"column": keep.number, "sql": surrogate_keys.spark_version_number("key_hash", start)} if keep.number else None,
            "properties": {"logic": {"name": model_history.PROPERTY, "value": keep.print},
                           "left_columns": {"name": model_history.LEFT_COLUMNS},
                           "version_number": {"name": model_history.VERSION_NUMBER, "value": keep.number or ""}}}


def checks(settings: Settings, spec: ModelSpec) -> list[dict[str, Any]]:
    """What a run checks before it writes. `sql` gives one row with the number `failed_rows`. It reads `__out`, the rows of the run,
    and the `tables`, each with its latest rows or with all versions. What LUMEN does with them: docs/domain-repo-publish.md."""
    from prism.core import modelling  # it imports modules that import this one

    out = []
    for c in [*surrogate_keys.sql_checks(settings, spec), *code_lists.sql_checks(spec)]:
        texts = {k: modelling.spark_sql(c[k]) for k in ("sql", "examples") if c.get(k)}
        out.append({"name": c["name"], "on_failure": c["on_failure"], "tables": c.get("tables") or [], **texts})
    return out


def notes(job: dict[str, Any]) -> list[str]:
    """For the publish preview and the text of the pull request."""
    out = []
    if job["compiled"].get("history"):
        scd2 = job["settings"]["scd2"]
        out.append(f"{job['target']['table']} keeps old versions. A report or a query outside PRISM that reads it must take only the rows "
                   f"where {scd2['columns']['is_current']} is '{scd2['flags']['current']}'. History in AWS starts with the first run there.")
    if job.get("code_lists"):
        said = ", ".join(c["list"] + (f" (version {c['version']})" if c["version"] else "") for c in job["code_lists"])
        out.append(f"The values of these code lists are in the job: {said}. When a list changes, publish this model again.")
    return out


def changed_lists(settings: Settings, spec: ModelSpec, then: list[dict[str, Any]]) -> list[str]:
    """The code lists that give this model other values than the job in the repository has."""
    out = []
    for was in then:
        try:
            now = next((c for c in code_lists.stamps(settings, spec, was["list"])), was)
        except code_lists.CodeListError:  # the page of the list says what is wrong
            continue
        out += [was["list"]] if now["digest"] != was["digest"] else []
    return out


def changed_links(settings: Settings, spec: ModelSpec, then: str | None) -> list[str]:
    """The links of the job in the repository that look for other numbers than the other model has now."""
    if not then or not spec.links:
        return []
    try:
        now = surrogate_keys.entries(surrogate_keys.says(settings, spec))
    except surrogate_keys.LinkError:  # the page of the model says what is wrong
        return []
    was = surrogate_keys.entries(then)
    return [link.column for link in spec.links if link.column in was and was[link.column] != now[link.column]]


# The jobs that read its table ----------------------------------------------------------------------------------------

def rows_of(inp: ModelInput, target: ModelSpec) -> dict[str, str]:
    """For the input of a job that reads the table of `target`."""
    return {"rows": LATEST} if target.keeps_history and inp.read != "history" else {}


def too_old(settings: Settings, version: str) -> bool:
    return job_bundle.lumen_release(version) < job_bundle.lumen_release(job_bundle.history_since(settings))


def move_together(settings: Settings, gh: GitHubClient, repo: DomainRepo, tree: dict[str, str], bundle: Any, put: Callable[..., None],
                  records: Mapping[str, list[dict[str, Any]]]) -> list[str]:
    """Bring the jobs that read a table with history into the pull request of its model. A job that reads such a table needs a LUMEN
    release that can leave out the old versions, so this looks from both sides. `records`: what PRISM knows of the earlier
    publishes of each model. Returns why the model cannot be published."""
    look = _Look(settings, gh, repo, tree, bundle, records)
    held = _own_reads(look)
    if bundle.job["compiled"].get("history"):
        held += _move_readers(look, put)
    return held


@dataclass
class _Place:
    """Where the job configs of the domain can be: a branch of a repository, or a pull request that is still open."""

    repo: str
    files: dict[str, str]
    jobs: list[str]  # the paths of model jobs in it
    linked: bool = True
    here: bool = False
    pull: int | None = None
    why: str | None = None  # it cannot be read


@dataclass
class _Look:
    settings: Settings
    gh: GitHubClient
    repo: DomainRepo
    tree: dict[str, str]
    bundle: Any
    records: Mapping[str, list[dict[str, Any]]]

    def places(self) -> Iterator[_Place]:
        """The repositories of the domain, this one first, and the ones that a model was published to before its link changed."""
        ours = (self.repo.repo, self.repo.base_branch)
        folders, known = {ours: [_folder(self.repo)]}, {}
        for link in catalog.load_domain(self.settings, self.bundle.domain).repositories:
            folders.setdefault((link.repo, link.base_branch), []).append(_folder(link))
        for model, entries in self.records.items():
            for e in entries:
                known.setdefault((e["repo"], e["base_branch"]), set()).update(p for p in e["files"] if p.endswith(f"/_models/{model}.json"))
        for repo, branch in dict.fromkeys([*folders, *known]):
            here, linked, files, why = (repo, branch) == ours, (repo, branch) in folders, self.tree, None
            if not here:
                try:
                    files = self.gh.tree(repo, self.gh.branch_sha(repo, branch))
                except GitHubError as exc:
                    if exc.empty_repo:
                        continue
                    files, why = {}, str(exc)
            jobs = sorted(p for p in files if p.endswith(".json") and
                          (p in known.get((repo, branch), ()) or p.rpartition("/")[0] in folders.get((repo, branch), ())))
            yield _Place(repo, files, jobs, linked, here, why=why)

    def open_pulls(self, models: Iterable[str]) -> Iterator[_Place]:
        """The last pull request of each model, when nobody has merged or closed it."""
        for model in models:
            for e in (self.records.get(model) or [])[-1:]:
                try:
                    pull = self.gh.find_pull(e["repo"], e["branch"])
                    files = self.gh.tree(e["repo"], e["commit"]) if pull else {}
                except GitHubError:
                    links = catalog.load_domain(self.settings, self.bundle.domain).repositories
                    if e["repo"] in (self.repo.repo, *(link.repo for link in links)):
                        raise
                    continue  # no longer linked, and `places` says that nobody can read it
                if pull:
                    yield _Place(e["repo"], files, [p for p in e["files"] if p.endswith(f"/_models/{model}.json")], pull=pull["number"])

    def job(self, place: _Place, path: str) -> dict[str, Any] | None:
        """A model's job config. An error of GitHub is raised, because a job that nobody could read may be a reader."""
        key = (place.repo, place.files[path])  # the text of a blob never changes, so each one is read once
        if key not in _texts:
            if len(_texts) >= 2000:
                _texts.clear()
            _texts[key] = self.gh.blob_text(*key)
        try:
            job = json.loads(_texts[key])
        except ValueError:
            _log.warning("%s in %s is not JSON, so nothing can deploy it", path, place.repo)
            return None
        return job if isinstance(job, dict) and job.get("contract") == job_bundle.MODEL_CONTRACT else None

    def unread(self, place: _Place, table: str) -> list[str]:
        """Why nobody knows what is in a place. One that the domain does not use any more, and that may be gone, gives only a note."""
        text = f"PRISM could not read {place.repo}, so it does not know if a job there works with {table}. {place.why}"
        if place.linked:
            return [text]
        self.bundle.warnings.append(f"{text}. Models of this domain were published to it earlier. If their jobs still run, look at them.")
        return []


def _folder(repo: DomainRepo) -> str:
    return repo.model_path("job", "_").rpartition("/")[0]


def _own_reads(look: _Look) -> list[str]:
    """The tables that this job reads. With an older LUMEN it can still read one that keeps no versions in AWS yet."""
    job, version = look.bundle.job, look.bundle.lumen_version
    marked = [i for i in _inputs(job) if i.get("rows") == LATEST]
    if not marked:
        return []
    own = next(f for f in look.bundle.files if f.path == look.bundle.job_path)
    if not too_old(look.settings, version):
        _need(job)
        own.content = _text(job)
        return []
    held, since = [], job_bundle.history_since(look.settings)
    for table in dict.fromkeys(i["table"] for i in marked):
        model = table.partition(".")[2]
        for place in (*look.places(), *look.open_pulls([model])):
            if place.why:
                held += look.unread(place, table)
            for path in place.jobs:
                if path.endswith(f"/{model}.json") and ((look.job(place, path) or {}).get("compiled") or {}).get("history"):
                    where = f"will keep old versions in AWS after pull request #{place.pull}" if place.pull else "keeps old versions in AWS"
                    held.append(f"This model reads {table}, which {where}. LUMEN can leave them out from release {since}, and this job uses "
                                f"{version}. It would count them too. Move this job to that release first.")
    for i in marked:  # an older release does not know the mark, and can refuse a job that has it
        del i["rows"]
    _again(job)
    own.content = _text(job)
    return list(dict.fromkeys(held))


def _move_readers(look: _Look, put: Callable[..., None]) -> list[str]:
    settings, bundle, held = look.settings, look.bundle, []
    table, since = bundle.job["target"]["table"], job_bundle.history_since(look.settings)
    ours = {f.path: f.content for f in bundle.files if f.kind == "model_job"}  # also a job that moves to another LUMEN release
    for place in (*look.places(), *look.open_pulls(_reading(settings, bundle.domain, bundle.model))):
        if place.why:
            held += look.unread(place, table)
        for path in place.jobs:
            if place.here and path == bundle.job_path:
                continue
            job = json.loads(ours[path]) if place.here and path in ours else look.job(place, path)
            reads = [i for i in _inputs(job) if i.get("table") == table and i.get("read") != "history"] if job else []
            if not reads:
                continue
            name, version = job.get("model"), (job.get("lumen") or {}).get("version") or "0"
            marked = all(i.get("rows") == LATEST for i in reads)
            where = f"pull request #{place.pull} in {place.repo}" if place.pull else place.repo
            if too_old(settings, version):
                held.append(f"{name} reads {table}, and its job in {where} uses LUMEN {version}. It would count the old versions too. LUMEN "
                            f"can leave them out from release {since}. Move that job to this release first. If nobody needs it any more, "
                            "remove it there.")
            elif marked and (not place.here or model_history.CAPABILITY in (job.get("requires") or [])):
                continue
            elif place.pull:
                held.append(f"{name} reads {table}, and its new job is still in {where}. It would count the old versions too. Merge or "
                            "close that pull request first.")
            elif not place.here:
                held.append(f"{name} reads {table}, and its job is in {where}. It would count the old versions too. Publish {name} there "
                            "again first, or remove the job if nobody needs it any more. Then publish this model.")
            else:
                for i in reads:
                    i["rows"] = LATEST
                _need(job)
                _again(job)
                put(bundle, path, _text(job), "model_job", f"{name} reads {table}, which keeps old versions. Its job reads only the latest rows")
    return held


def _reading(settings: Settings, domain: str, model: str) -> list[str]:
    """The models whose published version reads this one."""
    from prism.core import modelling

    out = []
    for name in modelling.model_names(settings, domain):
        try:
            spec = modelling.load_model(settings, domain, name, prefer_draft=False)[0]
        except (catalog.NotFound, ValueError):
            continue
        out += [name] if any(i.kind == "model" and i.ref == model for i in spec.inputs) else []
    return out


def _inputs(job: dict[str, Any]) -> list[dict[str, Any]]:
    """What a job reads, also only for its end of day check."""
    return [*(job.get("inputs") or []), *((job.get("day_check") or {}).get("inputs") or [])]


def _need(job: dict[str, Any]) -> None:
    job["requires"] = sorted({*(job.get("requires") or []), model_history.CAPABILITY})


def _again(job: dict[str, Any]) -> None:
    """The digest of the end of day check, after a mark in it came or went."""
    if job.get("day_check"):
        job["day_check"] = job_bundle.with_digest(job["day_check"])


def _text(job: dict[str, Any]) -> str:
    return json.dumps(job, indent=2) + "\n"
