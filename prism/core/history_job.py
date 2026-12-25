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
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

from prism.core import catalog, code_lists, job_bundle, model_history, surrogate_keys
from prism.core.config import Settings
from prism.core.github_client import GitHubClient, GitHubError
from prism.core.model_spec import ModelInput, ModelSpec
from prism.core.repo_link import DomainRepo

_log = logging.getLogger("prism.publish")
LATEST = "latest"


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
    and the `tables`, with every version. A check is left out when one of its tables is not there, or has not all its columns."""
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
    if not then:
        return []
    try:
        now = {c["list"]: c["digest"] for c in code_lists.stamps(settings, spec)}
    except code_lists.CodeListError:  # the page of the list says what is wrong
        return []
    return [c["list"] for c in then if now.get(c["list"], c["digest"]) != c["digest"]]


# The jobs that read its table ----------------------------------------------------------------------------------------

def rows_of(inp: ModelInput, target: ModelSpec) -> dict[str, str]:
    """For the input of a job that reads the table of `target`."""
    return {"rows": LATEST} if target.keeps_history and inp.read != "history" else {}


def too_old(settings: Settings, version: str) -> bool:
    return job_bundle.lumen_release(version) < job_bundle.lumen_release(job_bundle.history_since(settings))


def move_together(settings: Settings, gh: GitHubClient, repo: DomainRepo, tree: dict[str, str], bundle: Any,
                  put: Callable[..., None]) -> list[str]:
    """Bring the jobs that read a table with history into the pull request of its model. A job that reads such a table needs a LUMEN
    release that can leave out the old versions, so this looks from both sides. Returns why the model cannot be published."""
    held = _own_reads(settings, gh, repo, tree, bundle)
    if bundle.job["compiled"].get("history"):
        held += _move_readers(settings, gh, repo, tree, bundle, put)
    return held


def _own_reads(settings: Settings, gh: GitHubClient, repo: DomainRepo, tree: dict[str, str], bundle: Any) -> list[str]:
    """The tables that this job reads. With an older LUMEN it can still read one that keeps no versions in AWS yet."""
    reads = {i["table"]: i["ref"] for i in bundle.job["inputs"] if i.get("rows") == LATEST}
    if not reads:
        return []
    if not too_old(settings, bundle.lumen_version):
        _need(bundle.job)
        next(f for f in bundle.files if f.path == bundle.job_path).content = _text(bundle.job)
        return []
    held = []
    for link, files, why in _links(settings, gh, bundle.domain, repo, tree):
        for table, ref in reads.items():
            if why:
                held.append(f"PRISM could not read {link.repo}, so it does not know if {table} keeps old versions in AWS. {why}")
            elif ((_job(gh, link, files, link.model_path("job", ref)) or {}).get("compiled") or {}).get("history"):
                held.append(f"This model reads {table}, which keeps old versions in AWS. LUMEN can leave them out from release "
                            f"{job_bundle.history_since(settings)}, and this job uses {bundle.lumen_version}. It would count them too. "
                            "Move this job to that release first.")
    return held


def _move_readers(settings: Settings, gh: GitHubClient, repo: DomainRepo, tree: dict[str, str], bundle: Any,
                  put: Callable[..., None]) -> list[str]:
    table, held = bundle.job["target"]["table"], []
    ours = {f.path: f.content for f in bundle.files if f.kind == "model_job"}  # also a job that moves to another LUMEN release
    for link, files, why in _links(settings, gh, bundle.domain, repo, tree):
        if why:
            held.append(f"PRISM could not read {link.repo}, so it does not know if a job there reads {table}. {why}")
            continue
        here = files is tree
        folder = link.model_path("job", "_").rsplit("/", 1)[0] + "/"
        for path in sorted(p for p in files if p.startswith(folder) and p.endswith(".json") and not (here and p == bundle.job_path)):
            job = json.loads(ours[path]) if here and path in ours else _job(gh, link, files, path)
            reads = _reads(job, table) if job else []
            if not reads:
                continue
            name, version = job.get("model"), (job.get("lumen") or {}).get("version") or "0"
            if too_old(settings, version):
                held.append(f"{name} reads {table}, and its job uses LUMEN {version}. It would count the old versions too. LUMEN can "
                            f"leave them out from release {job_bundle.history_since(settings)}. Move the job of {name} to that release first.")
            elif all(i.get("rows") == LATEST for i in reads) and model_history.CAPABILITY in (job.get("requires") or []):
                continue
            elif not here:
                held.append(f"{name} reads {table}, and its job is in {link.repo}. It would count the old versions too. Publish {name} "
                            "again first. Then publish this model.")
            else:
                for i in reads:
                    i["rows"] = LATEST
                if job.get("day_check"):
                    job["day_check"] = job_bundle.with_digest(job["day_check"])
                _need(job)
                put(bundle, path, _text(job), "model_job", f"{name} reads {table}, which keeps old versions. Its job reads only the latest rows")
    return held


def _links(settings: Settings, gh: GitHubClient, domain: str, repo: DomainRepo, tree: dict[str, str]
           ) -> Iterator[tuple[DomainRepo, dict[str, str], str | None]]:
    """The repositories of a domain, this one first, each with its files, or with the reason why PRISM cannot read them."""
    yield repo, tree, None
    seen = {(repo.repo, repo.base_branch, repo.root)}
    for link in catalog.load_domain(settings, domain).repositories:
        place = (link.repo, link.base_branch, link.root)
        if place in seen:
            continue
        seen.add(place)
        if place[:2] == (repo.repo, repo.base_branch):  # another folder of the same repository
            yield link, tree, None
            continue
        try:
            yield link, gh.tree(link.repo, gh.branch_sha(link.repo, link.base_branch)), None
        except GitHubError as exc:
            if exc.empty_repo:
                continue
            yield link, {}, str(exc)


def _job(gh: GitHubClient, repo: DomainRepo, tree: dict[str, str], path: str) -> dict[str, Any] | None:
    """A model's job config in a repository. An error of GitHub is raised, because a job that nobody could read may be a reader."""
    if path not in tree:
        return None
    try:
        job = json.loads(gh.blob_text(repo.repo, tree[path]))
    except ValueError:
        _log.warning("%s in %s is not JSON, so nothing can deploy it", path, repo.repo)
        return None
    return job if isinstance(job, dict) and job.get("contract") == job_bundle.MODEL_CONTRACT else None


def _reads(job: dict[str, Any], table: str) -> list[dict[str, Any]]:
    """The inputs of a job, and of its end of day check, that read a table and not its history."""
    inputs = [*(job.get("inputs") or []), *((job.get("day_check") or {}).get("inputs") or [])]
    return [i for i in inputs if i.get("table") == table and i.get("read") != "history"]


def _need(job: dict[str, Any]) -> None:
    job["requires"] = sorted({*(job.get("requires") or []), model_history.CAPABILITY})


def _text(job: dict[str, Any]) -> str:
    return json.dumps(job, indent=2) + "\n"
