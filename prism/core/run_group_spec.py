"""Pydantic model for a run group spec (D80, built in D91).

A run group is a named set of small source objects of one domain that a person picks to run together in one
execution: one Spark session in LUMEN (one Glue job run), one engine session locally. Every member keeps its own
run, status, counts and log; the group adds a roll-up status. The spec is YAML under
`specs/<domain>/run_groups/<name>.yaml` (repo baseline) or saved from the UI, and is edited with a form.

The spec says what runs together, in which order and what a failure does. It never names an engine or a
deployment unit (CLAUDE.md engine rule): routing picks the adapter when the group is published.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from prism.core.spec import _check_snake, _Model

Trigger = Literal["schedule", "on_inputs", "manual"]
FailurePolicy = Literal["continue", "stop_dependents", "stop_all"]
# An EventBridge or Control-M style cron with six fields, cron(min hour day-of-month month day-of-week year),
# or a plain five-field cron. Checked for shape only; the orchestrator owns the calendar.
CRON = re.compile(r"^(cron\((\S+\s+){5}\S+\)|(\S+\s+){4}\S+)$")


class RunGroupMember(_Model):
    object: str = Field(description="Object name in this domain (object names are unique per domain)")
    after: list[str] = Field(default_factory=list,
                             description="Members that must finish before this one starts")

    @field_validator("object")
    @classmethod
    def _object(cls, v: str) -> str:
        return _check_snake(v, "member object")

    @field_validator("after")
    @classmethod
    def _after(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for name in v:
            _check_snake(name, "after")
            if name not in out:
                out.append(name)
        return out


class RunGroupBudget(_Model):
    max_members: int = Field(default=40, ge=1, le=500, description="Most members the group may hold")
    max_minutes: int = Field(default=45, ge=1, le=2880, description="Expected longest run of the whole group")


class RunGroupSpec(_Model):
    spec_version: int = Field(default=1, ge=1)
    name: str = Field(description="snake_case, unique in the domain")
    domain: str
    description: str | None = None
    owner: str | None = None
    enabled: bool = True
    trigger: Trigger = Field(default="manual", description="schedule, on_inputs (every member's input has "
                             "arrived) or manual")
    schedule: str | None = Field(default=None, description="Cron for trigger schedule, for example "
                                 "cron(0 6 * * ? *)")
    wait_limit_minutes: int | None = Field(
        default=None, ge=1, le=1440,
        description="trigger on_inputs: after this long the members whose input has arrived run without the rest")
    max_parallel: int = Field(default=4, ge=1, le=32, description="Members processed at once inside the execution")
    failure_policy: FailurePolicy = Field(
        default="continue",
        description="continue: a failure stops nothing else; stop_dependents: members that wait on a failed "
                    "member are skipped; stop_all: the first failure skips every member not started yet")
    job_fails_on: Literal["partial", "failed"] = Field(
        default="partial",
        description="When the execution reports failure to the orchestrator: partial (any member failed) or "
                    "failed (every member failed)")
    member_timeout_minutes: int = Field(default=20, ge=1, le=720)
    budget: RunGroupBudget = Field(default_factory=RunGroupBudget)
    members: list[RunGroupMember] = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _check_snake(v, "run group name")
        if len(v) > 60:
            raise ValueError("run group name: at most 60 characters")
        return v

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str) -> str:
        return _check_snake(v, "domain")

    @field_validator("members", mode="before")
    @classmethod
    def _short_members(cls, v):
        """A member may be written as just its object name."""
        if isinstance(v, list):
            return [{"object": m} if isinstance(m, str) else m for m in v]
        return v

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not CRON.match(v):
            raise ValueError("schedule must be a cron expression, for example cron(0 6 * * ? *) or 0 6 * * *")
        return v

    @model_validator(mode="after")
    def _check(self) -> "RunGroupSpec":
        if self.trigger == "schedule" and not self.schedule:
            raise ValueError("a run group with trigger schedule needs a schedule")
        if self.trigger != "schedule" and self.schedule:
            raise ValueError("schedule is only used with trigger schedule")
        if self.trigger != "on_inputs" and self.wait_limit_minutes is not None:
            raise ValueError("wait_limit_minutes is only used with trigger on_inputs")
        names = [m.object for m in self.members]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"members listed twice: {', '.join(dupes)}")
        if len(names) > self.budget.max_members:
            raise ValueError(f"{len(names)} members is more than the budget's max_members ({self.budget.max_members})")
        known = set(names)
        for m in self.members:
            if m.object in m.after:
                raise ValueError(f"{m.object} cannot wait on itself")
            missing = [a for a in m.after if a not in known]
            if missing:
                raise ValueError(f"{m.object} waits on {', '.join(missing)}, which is not a member of this group")
        run_order(self)  # raises on a cycle
        return self


def run_order(spec: RunGroupSpec) -> list[str]:
    """Members in the order they start: each after the members it waits on, otherwise in the listed order."""
    after = {m.object: list(m.after) for m in spec.members}
    done: list[str] = []
    pending = [m.object for m in spec.members]
    while pending:
        ready = next((n for n in pending if all(a in done for a in after[n])), None)
        if ready is None:
            raise ValueError(f"members wait on each other in a cycle: {', '.join(pending)}")
        done.append(ready)
        pending.remove(ready)
    return done


def waits_on(spec: RunGroupSpec, failed: str) -> set[str]:
    """Every member that waits on `failed`, directly or through other members."""
    after = {m.object: set(m.after) for m in spec.members}
    out: set[str] = set()
    grew = True
    while grew:
        grew = False
        for name, deps in after.items():
            if name not in out and (failed in deps or deps & out):
                out.add(name)
                grew = True
    return out
