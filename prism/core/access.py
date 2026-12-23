"""Roles, what each role may do on a request, and the directory groups they come from (D169).

PRISM owns the rules: the roles and what each may do. The IS team owns the groups and who is in them. PRISM
proposes one group per role (per domain for the domain roles), IS creates the real groups under its own names,
and the real name is filled in here. PRISM never creates groups or adds people.

Until the real groups exist, a mock directory stands in: mock groups and a few users who sign in with a made-up
employee id (the letter e and six digits, the shape of a real one). Real employee ids never go in the repo.

Where people come from is the people source (prism.core.people): `prism` (the sign-in users in config.yaml,
D47, the default), `mock` (the mock directory) or `directory` (the company directory, not built). In role mode
(`mock`, and `directory` once it is connected) every request action checks the person's roles in the request's
domain. With `prism`
the older rules stay (D152, D167).

The choices made on Settings > Access (source, real group names, sent to IS) live in the gitignored
settings.local.yaml, never in the repo.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any

from prism.core import domain_store, settings_store
from prism.core.config import Settings

SOURCES = {
    "prism": "PRISM sign-in users (config.yaml)",
    "mock": "Mock directory (for trying the roles)",
    "directory": "Company directory (not built yet)",
}
ROLE_SOURCES = ("mock",)  # "directory" joins once it is connected; until then it locks nothing and says so

# Role key -> what a person reads. The order is the order of the Access page and decides a person's main role.
ROLES: dict[str, dict[str, str]] = {
    "admin": {"label": "Platform admin",
              "does": "Changes settings and who a step is with. Cannot accept or approve a request."},
    "governance_lead": {"label": "Data governance lead",
                        "does": "Looks after the Access page, the groups sent to IS and the request types."},
    "product_owner": {"label": "Product owner",
                      "does": "Raises requests. Accepts the intent of a request an engineer raised."},
    "de_lead": {"label": "Data engineering technical lead",
                "does": "Raises requests. Accepts intent and spec, and approves Review, for ingestion, base and "
                        "master."},
    "ds_lead": {"label": "Data science lead",
                "does": "Raises requests. Accepts intent and spec, and approves Review, for mart models."},
    "engineer": {"label": "Data engineer",
                 "does": "Raises requests. Builds ingestion, base and master: Plan, Build, Verify and Make it live."},
    "data_scientist": {"label": "Data scientist",
                       "does": "Raises requests. Builds mart models: Plan, Build, Verify and Make it live."},
    "steward": {"label": "Data steward", "does": "Reads requests and answers questions."},
    "viewer": {"label": "Read-only viewer", "does": "Reads requests and models."},
}
ALL_DOMAINS = ("admin", "governance_lead", "viewer")  # one group for every domain; the rest have one per domain

LEADS = {"data_engineering": "de_lead", "data_science": "ds_lead"}
BUILDERS = {"data_engineering": "engineer", "data_science": "data_scientist"}
RAISERS = ("product_owner", "de_lead", "ds_lead", "engineer", "data_scientist")

# Who may do each step, shown read-only on the Access page (the same rules core checks).
POLICIES = [
    {"step": "Raise a request", "who": "Product owner, a lead, an engineer or a data scientist",
     "blocked": "Admin, steward and viewer"},
    {"step": "Intent review", "who": "The area lead, or the product owner", "blocked": "The person who raised it"},
    {"step": "Spec", "who": "The area lead", "blocked": "The person who raised it"},
    {"step": "Plan, Build, Verify", "who": "The named engineer (a data scientist for mart)", "blocked": "Everyone else"},
    {"step": "Review", "who": "The area lead", "blocked": "Anyone who built the request"},
    {"step": "Make it live", "who": "The named engineer, or the engineer they hand it to",
     "blocked": "Leads and admins; only after Review is approved (an Emergency goes live from Verify, and Review "
                "comes after)"},
    {"step": "Review an emergency fix after it is live", "who": "The area lead", "blocked": "Anyone who built it"},
    {"step": "Change the request types", "who": "A platform admin or the data governance lead", "blocked": "Everyone else"},
    {"step": "Change who a step is with", "who": "The person named, who named them, or an admin", "blocked": "Viewers"},
    {"step": "Create a new asset", "who": "An engineer, a data scientist (mart) or the area lead. It stays locked to "
                                          "them until its first publish", "blocked": "Everyone else"},
    {"step": "Change a published asset", "who": "A model: the engineer of a request on it. Ingestion, run groups and "
                                                "workflows: the engineer the area lead opens it for, or the lead "
                                                "with a reason why no engineer is available. The person who made the "
                                                "last change may correct it until it is sent to the domain repository",
     "blocked": "Everyone else, admins too"},
    {"step": "Release an asset lock", "who": "The person who holds it, or a platform admin with a reason",
     "blocked": "Everyone else"},
]
AREAS = [
    {"area": "Ingestion", "approver": "de_lead", "builder": "engineer"},
    {"area": "Base model", "approver": "de_lead", "builder": "engineer"},
    {"area": "Master model", "approver": "de_lead", "builder": "engineer"},
    {"area": "Mart model", "approver": "ds_lead", "builder": "data_scientist"},
]

# The mock directory. Made-up ids in the shape of real employee ids; each user is in their roles' groups.
MOCK_USERS: list[dict[str, Any]] = [
    {"id": "e100101", "name": "Data engineer", "roles": ["engineer"]},
    {"id": "e100102", "name": "Second engineer", "roles": ["engineer"]},
    {"id": "e100151", "name": "Data scientist", "roles": ["data_scientist"]},
    {"id": "e100201", "name": "Data steward", "roles": ["steward"]},
    {"id": "e100251", "name": "Data engineering lead", "roles": ["de_lead"]},
    {"id": "e100252", "name": "Data science lead", "roles": ["ds_lead"]},
    {"id": "e100261", "name": "Product owner", "roles": ["product_owner"]},
    {"id": "e100271", "name": "Data governance lead", "roles": ["governance_lead"]},
    {"id": "e100301", "name": "Platform admin", "roles": ["admin"]},
    {"id": "e100401", "name": "Read-only viewer", "roles": ["viewer"]},
]


# Request types (D170): defined once for everyone. The type sets a request's steps; nobody picks steps per request.
ALL_STEPS = ("capture", "intent_review", "spec", "plan", "build", "verify", "review", "live")
REQUEST_TYPES: dict[str, dict[str, Any]] = {
    "new_asset": {"label": "New asset", "use_for": "A new model or ingestion object.", "steps": ALL_STEPS},
    "change": {"label": "Change", "use_for": "Changing the logic, columns, keys or rules of a published asset.",
               "steps": ALL_STEPS},
    "minor_fix": {"label": "Minor fix",
                  "use_for": "A description, a label or a test threshold. No change to logic, keys or output columns.",
                  "steps": ("capture", "build", "verify", "review", "live")},
    "emergency": {"label": "Emergency", "use_for": "A broken load in production that must be fixed now.",
                  "steps": ("capture", "build", "verify", "live"), "review_within_days": 2},
}
STEP_LABELS = {"capture": "Capture", "intent_review": "Intent review", "spec": "Spec", "plan": "Plan",
               "build": "Build", "verify": "Verify", "review": "Review", "live": "Live"}


class AccessError(ValueError):
    """A change on the Access page that cannot be made; the message is safe to show."""


def _state(settings: Settings) -> dict[str, Any]:
    raw = settings_store._read_local(settings).get("access")
    return raw if isinstance(raw, dict) else {}


def _write_state(settings: Settings, state: dict[str, Any]) -> None:
    data = settings_store._read_local(settings)
    data["access"] = state
    settings_store._write_local(settings, data)


def source(settings: Settings) -> str:
    """Where people come from: the Access page's choice, else people.source in config.yaml, else prism."""
    chosen = _state(settings).get("source")
    if chosen in SOURCES:
        return chosen
    from prism.core import people  # config.yaml's people.source (D152)

    return people.config_source(settings)


def role_mode(settings: Settings) -> bool:
    """Whether request steps are locked to roles (people come from directory groups)."""
    return source(settings) in ROLE_SOURCES


def set_source(settings: Settings, value: str) -> dict[str, Any]:
    if value not in SOURCES:
        raise AccessError(f"source must be one of {', '.join(SOURCES)}")
    if value == "directory":
        raise AccessError("The company directory is not connected yet. Pick the mock directory to try the roles.")
    state = _state(settings)
    state["source"] = value
    _write_state(settings, state)
    return view(settings)


def area(layer: str | None) -> str:
    """Whose area a request is in: mart models belong to data science, everything else to data engineering."""
    return "data_science" if layer == "mart" else "data_engineering"


def allowed(step: str, layer: str | None) -> tuple[str, ...]:
    """The roles that may act on a request step ("raise", a stage id, or "release" for Make it live)."""
    where = area(layer)
    return {
        "raise": RAISERS,
        "intent_review": (LEADS[where], "product_owner"),
        "spec": (LEADS[where],),
        "plan": (BUILDERS[where],),
        "build": (BUILDERS[where],),
        "verify": (BUILDERS[where],),
        "release": (BUILDERS[where],),
        "review": (LEADS[where],),
        "late_review": (LEADS[where],),
    }.get(step, ())


def refusal(step: str, layer: str | None, name: str, roles: list[str] | set[str]) -> str | None:
    """Why a person with these roles may not act on this step, in plain words, or None."""
    wanted = allowed(step, layer)
    if not wanted or set(roles) & set(wanted):
        return None
    who = " or ".join(label(r).lower() if r != "product_owner" else "product owner" for r in wanted)
    what = {"raise": "raise a request", "intent_review": "accept the intent", "spec": "accept the spec",
            "review": "approve at Review", "release": "make it live",
            "late_review": "review this emergency fix"}.get(step, "build this request")
    return f"{name} is not a {who} here, so {name} cannot {what}."


def label(role: str) -> str:
    return ROLES.get(role, {}).get("label", role)


def main_role(roles: list[str] | set[str]) -> str:
    """The first of a person's roles in the Access page order."""
    return next((r for r in ROLES if r in set(roles)), "viewer")


def _domains(settings: Settings) -> list[str]:
    return sorted(domain_store.domain_files(settings))


def group_name(role: str, domain: str | None = None) -> str:
    """The group name PRISM proposes: PRISM-<ROLE>, or PRISM-<DOMAIN>-<ROLE> for a domain role."""
    tail = role.upper().replace("_", "-")
    return f"PRISM-{tail}" if domain is None else f"PRISM-{domain.upper().replace('_', '-')}-{tail}"


def proposed_groups(settings: Settings) -> list[dict[str, Any]]:
    """One group per role: all-domain roles once, the other roles once per domain."""
    out = [{"name": group_name(r), "role": r, "domain": None} for r in ALL_DOMAINS]
    for d in _domains(settings):
        out += [{"name": group_name(r, d), "role": r, "domain": d} for r in ROLES if r not in ALL_DOMAINS]
    return out


def _user_groups(settings: Settings, user: dict[str, Any]) -> list[str]:
    names = []
    for role in user["roles"]:
        names += [group_name(role)] if role in ALL_DOMAINS else [group_name(role, d) for d in _domains(settings)]
    return names


def roles_in(settings: Settings, user: dict[str, Any], domain: str | None) -> list[str]:
    """A mock user's roles in one domain (all their roles when domain is None)."""
    if domain is None:
        return list(user["roles"])
    groups = set(_user_groups(settings, user))
    return [r for r in user["roles"] if (group_name(r) if r in ALL_DOMAINS else group_name(r, domain)) in groups]


def mock_people(settings: Settings, domain: str | None = None) -> list[dict[str, Any]]:
    out = []
    for u in MOCK_USERS:
        roles = roles_in(settings, u, domain)
        out.append({"id": u["id"], "name": u["name"], "role": main_role(roles), "roles": roles})
    return out


def roles_by_name(settings: Settings, domain: str | None) -> dict[str, list[str]] | None:
    """In role mode, each known person's roles in this domain; None when roles are not enforced."""
    if not role_mode(settings):
        return None
    from prism.core import people

    try:
        return {p["name"]: list(p.get("roles") or [p["role"]]) for p in people.list_people(settings, domain)}
    except people.PeopleUnavailable:
        return {}


def _status(entry: dict[str, Any]) -> str:
    if entry.get("seen"):
        return "Active"
    if entry.get("real_name"):
        return "Created"
    if entry.get("sent"):
        return "Sent to IS"
    return "Proposed"


def groups_view(settings: Settings) -> list[dict[str, Any]]:
    saved = _state(settings).get("groups") or {}
    out = []
    for g in proposed_groups(settings):
        entry = saved.get(g["name"]) or {}
        out.append({**g, "role_label": label(g["role"]), "does": ROLES[g["role"]]["does"],
                    "real_name": entry.get("real_name"), "sent": entry.get("sent"), "seen": entry.get("seen"),
                    "status": _status(entry)})
    return out


def _update_groups(settings: Settings, names: list[str], change: dict[str, Any]) -> None:
    known = {g["name"] for g in proposed_groups(settings)}
    unknown = [n for n in names if n not in known]
    if unknown:
        raise AccessError(f"PRISM does not propose a group named {', '.join(unknown)}.")
    state = _state(settings)
    groups = state.setdefault("groups", {})
    for n in names:
        entry = {**(groups.get(n) or {}), **change}
        groups[n] = {k: v for k, v in entry.items() if v not in (None, "")}
    _write_state(settings, state)


def mark_sent(settings: Settings, names: list[str]) -> dict[str, Any]:
    _update_groups(settings, names, {"sent": _now()})
    return view(settings)


def set_real_name(settings: Settings, name: str, real_name: str | None) -> dict[str, Any]:
    real = (real_name or "").strip()
    if len(real) > 256 or any(c in real for c in "\r\n,"):
        raise AccessError("A group name is one line, up to 256 characters, with no commas.")
    _update_groups(settings, [name], {"real_name": real or None})
    return view(settings)


def mark_seen(settings: Settings, user_id: str) -> None:
    """Someone signed in with these groups, so they work: the groups show Active."""
    user = next((u for u in MOCK_USERS if u["id"] == user_id), None)
    if user is None:
        return
    state = _state(settings)
    groups = state.setdefault("groups", {})
    names = _user_groups(settings, user)
    if all((groups.get(n) or {}).get("seen") for n in names):
        return
    for n in names:
        groups.setdefault(n, {}).setdefault("seen", _now())
    _write_state(settings, state)


def groups_csv(settings: Settings) -> str:
    """The list IS needs to create the groups: one row per proposed group."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["proposed_group", "role", "domain", "what_it_allows", "real_group", "status"])
    for g in groups_view(settings):
        writer.writerow([g["name"], g["role_label"], g["domain"] or "all domains", g["does"], g["real_name"] or "",
                         g["status"]])
    return buf.getvalue()


def can_manage(settings: Settings, who: str | None) -> str | None:
    """Why this person may not change the Access page, or None. In role mode only a signed-in admin or data
    governance lead may, so nobody can switch the role checks off by signing out; otherwise the usual settings rule
    (this machine) is enough."""
    if not role_mode(settings):
        return None
    roles = (roles_by_name(settings, None) or {}).get(who or "")
    if roles and {"admin", "governance_lead"} & set(roles):
        return None
    return ("Only a platform admin or the data governance lead can change the Access page. Sign in as one of them "
            "first.")


def request_types(settings: Settings) -> list[dict[str, Any]]:
    """The request types with the admin's or governance lead's edits (wording, on or off, review days)."""
    saved = _state(settings).get("request_types") or {}
    out = []
    for key, base in REQUEST_TYPES.items():
        mine = saved.get(key) or {}
        item = {"id": key, "label": base["label"], "use_for": mine.get("use_for") or base["use_for"],
                "enabled": mine.get("enabled", True), "steps": list(base["steps"]),
                "steps_label": ", ".join(STEP_LABELS[s] for s in base["steps"])}
        if "review_within_days" in base:
            item["review_within_days"] = int(mine.get("review_within_days") or base["review_within_days"])
            item["steps_label"] += f", then Review within {item['review_within_days']} days"
        out.append(item)
    return out


def request_type(settings: Settings, key: str) -> dict[str, Any]:
    found = next((t for t in request_types(settings) if t["id"] == key), None)
    if found is None:
        raise AccessError(f"Pick a request type: {', '.join(t['label'] for t in REQUEST_TYPES.values())}.")
    return found


def steps_of(key: str | None) -> tuple[str, ...]:
    """The steps a request of this type goes through; requests made before types have every step."""
    return tuple(REQUEST_TYPES.get(key or "", {}).get("steps") or ALL_STEPS)


def set_request_type(settings: Settings, key: str, values: dict[str, Any]) -> dict[str, Any]:
    request_type(settings, key)
    mine: dict[str, Any] = {}
    if "use_for" in values:
        text = " ".join(str(values.get("use_for") or "").split())
        if not 3 <= len(text) <= 300:
            raise AccessError("Say what the type is for in 3 to 300 characters.")
        mine["use_for"] = text
    if "enabled" in values:
        if not values["enabled"] and key in ("new_asset", "change"):
            raise AccessError("New asset and Change are always on: every request needs one of them.")
        if not isinstance(values["enabled"], bool):
            raise AccessError("On must be true or false.")
        mine["enabled"] = values["enabled"]
    if "review_within_days" in values:
        if "review_within_days" not in REQUEST_TYPES[key]:
            raise AccessError("Only Emergency has a late Review.")
        days = values["review_within_days"]
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 30:
            raise AccessError("Review within 1 to 30 days.")
        mine["review_within_days"] = days
    state = _state(settings)
    state.setdefault("request_types", {})[key] = {**(state.get("request_types") or {}).get(key, {}), **mine}
    _write_state(settings, state)
    return view(settings)


def view(settings: Settings) -> dict[str, Any]:
    src = source(settings)
    return {
        "source": src,
        "sources": [{"id": k, "label": v} for k, v in SOURCES.items()],
        "role_mode": src in ROLE_SOURCES,
        "roles": [{"id": k, **v} for k, v in ROLES.items()],
        "policies": POLICIES,
        "areas": [{**a, "approver_label": label(a["approver"]), "builder_label": label(a["builder"])} for a in AREAS],
        "groups": groups_view(settings),
        "request_types": request_types(settings),
        "mock_users": [{**u, "role_labels": [label(r) for r in u["roles"]], "groups": _user_groups(settings, u)}
                       for u in MOCK_USERS],
    }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
