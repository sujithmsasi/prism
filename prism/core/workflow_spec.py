"""Pydantic model for a workflow spec (D94, built in D117).

A workflow is a named graph of nodes in one domain, triggered as a unit: object loads, run groups, models, waits
for inputs, gates on controls, branches, notifications, a final publish and existing jobs not built in PRISM. A
run group clubs small independent loads into one execution; a workflow orders different kinds of work with
dependencies and conditions. The spec is YAML under `specs/<domain>/workflows/<name>.yaml` (repo baseline) or
saved from the UI's workflow editor. It never names an engine or a scheduler: Control-M renders it later (D95).

Each node names exactly one kind of work, written as in the design:
`{name: party, model: account_party, after: [load_small]}`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from prism.core.model_spec import ModelParam
from prism.core.run_group_spec import CRON
from prism.core.spec import _check_snake, _Model

NODE_TYPES = ["object", "run_group", "model", "wait", "gate", "branch", "notify", "external_job", "publish"]
NodeStatus = Literal["succeeded", "partial", "failed", "skipped", "no_input"]


class WorkflowTrigger(_Model):
    type: Literal["schedule", "on_inputs", "manual"] = "manual"
    schedule: str | None = Field(None, description="Cron for type schedule, for example cron(0 6 * * ? *)")
    wait_limit_minutes: int | None = Field(None, ge=1, le=1440, description="on_inputs: run what is ready after this")

    @model_validator(mode="after")
    def _schedule(self) -> "WorkflowTrigger":
        if self.type == "schedule" and not (self.schedule and CRON.match(self.schedule.strip())):
            raise ValueError("a scheduled workflow needs a cron schedule, for example cron(0 6 * * ? *)")
        return self


class Retries(_Model):
    max_attempts: int = Field(1, ge=1, le=10)
    backoff_minutes: int = Field(5, ge=0, le=240)


class Defaults(_Model):
    retries: Retries = Field(default_factory=Retries)
    timeout_minutes: int = Field(60, ge=1, le=2880)


class WaitFor(_Model):
    object: str | None = None
    model: str | None = None
    for_: Literal["business_date", "any_data"] = Field("business_date", alias="for")

    model_config = {"extra": "forbid", "populate_by_name": True, "serialize_by_alias": True}

    @model_validator(mode="after")
    def _one(self) -> "WaitFor":
        if bool(self.object) == bool(self.model):
            raise ValueError("a wait names exactly one object or model")
        return self


class Gate(_Model):
    node: str
    stop_on: Literal["fail", "warn"] = Field("fail", description="fail: stop on failing controls; warn: on warnings too")


class BranchCase(_Model):
    when: str | None = None
    then: list[str] = Field(default_factory=list)
    otherwise: list[str] | None = None

    @model_validator(mode="after")
    def _shape(self) -> "BranchCase":
        if (self.when is None) == (self.otherwise is None):
            raise ValueError("a branch case has either when (with then) or otherwise")
        return self


class Notify(_Model):
    channel: str = Field(description="A channel name that config maps to an address; never an address")
    message: str


class ExternalJob(_Model):
    name: str = Field(description="The existing job's name in the domain (for example a Glue job)")
    arguments: dict[str, str] = Field(default_factory=dict)


class WorkflowNode(_Model):
    name: str
    description: str | None = None
    after: list[str] = Field(default_factory=list)
    when: str | None = Field(None, description="Condition; when false the node is skipped")
    run_on: Literal["success", "any_finish"] = Field("success", description="any_finish: runs even after a failure upstream")
    retries: Retries | None = None
    timeout_minutes: int | None = Field(None, ge=1, le=2880)
    params: dict[str, Any] = Field(default_factory=dict, description="Model node: parameter values or :workflow_param")
    object: str | None = None
    run_group: str | None = None
    model: str | None = None
    wait: WaitFor | None = None
    gate: Gate | None = None
    branch: list[BranchCase] | None = None
    notify: Notify | None = None
    external_job: ExternalJob | None = None
    publish: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "node name")

    @model_validator(mode="after")
    def _one_kind(self) -> "WorkflowNode":
        kinds = [k for k in NODE_TYPES if getattr(self, k) not in (None, False)]
        if len(kinds) != 1:
            raise ValueError(f"node {self.name!r} must name exactly one of: {', '.join(NODE_TYPES)}"
                             + (f" (it names {', '.join(kinds)})" if kinds else ""))
        if self.params and kinds[0] != "model":
            raise ValueError(f"node {self.name!r}: only model nodes take params")
        if kinds[0] == "branch":
            if not self.branch or not any(c.when for c in self.branch):
                raise ValueError(f"branch {self.name!r} needs at least one case with when")
            if sum(1 for c in self.branch if c.otherwise is not None) > 1:
                raise ValueError(f"branch {self.name!r} has more than one otherwise")
        return self

    @property
    def type(self) -> str:
        return next(k for k in NODE_TYPES if getattr(self, k) not in (None, False))

    @property
    def target(self) -> str | None:
        """What the node runs: the object, run group, model, waited input, gated node or external job."""
        t = self.type
        if t in ("object", "run_group", "model"):
            return getattr(self, t)
        if t == "wait" and self.wait:
            return self.wait.object or self.wait.model
        if t == "gate" and self.gate:
            return self.gate.node
        if t == "external_job" and self.external_job:
            return self.external_job.name
        return None

    def branch_targets(self) -> list[str]:
        out: list[str] = []
        for c in self.branch or []:
            out += c.then + (c.otherwise or [])
        return out


class WorkflowSpec(_Model):
    spec_version: int = Field(1, ge=1)
    workflow: str
    domain: str
    description: str | None = None
    owner: str | None = None
    enabled: bool = True
    trigger: WorkflowTrigger = Field(default_factory=WorkflowTrigger)
    publish: Literal["per_model", "at_end"] = "per_model"
    params: list[ModelParam] = Field(default_factory=list)
    defaults: Defaults = Field(default_factory=Defaults)
    failure_policy: Literal["continue", "stop_dependents", "stop_all"] = "stop_dependents"
    nodes: list[WorkflowNode] = Field(min_length=1)

    @field_validator("workflow", "domain")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "name")

    @model_validator(mode="after")
    def _graph(self) -> "WorkflowSpec":
        names = [n.name for n in self.nodes]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"node names must be unique: {', '.join(dupes)}")
        known = set(names)
        for n in self.nodes:
            for a in n.after:
                if a not in known:
                    raise ValueError(f"node {n.name!r} runs after {a!r}, which is not a node")
                if a == n.name:
                    raise ValueError(f"node {n.name!r} cannot run after itself")
            for t in n.branch_targets():
                if t not in known:
                    raise ValueError(f"branch {n.name!r} chooses {t!r}, which is not a node")
            if n.gate and n.gate.node not in known:
                raise ValueError(f"gate {n.name!r} checks {n.gate.node!r}, which is not a node")
        chosen = {t: n.name for n in self.nodes for t in n.branch_targets()}
        for n in self.nodes:
            if n.name in chosen and n.after:
                raise ValueError(f"node {n.name!r} is chosen by branch {chosen[n.name]!r}, so it cannot also "
                                 "run after other nodes")
        params = [p.name for p in self.params]
        if len(set(params)) != len(params):
            raise ValueError("parameter names must be unique")
        return self
