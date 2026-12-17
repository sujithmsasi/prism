"""A link from a domain to one of its GitHub repositories (D84, D86). Pure Pydantic, so the domain spec can hold it.

A domain may link several repositories (for example one per source system or per engine). One is the default;
a repository that lists source systems takes those systems' objects. Publish to domain repo resolves the link for
an object from its source system, and the person can pick another link at publish.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
BRANCH = re.compile(r"^(?!/)(?!.*//)(?!.*\.\.)[A-Za-z0-9._/-]{1,200}(?<!/)$")
VERSION = re.compile(r"^\d+\.\d+\.\d+([.-][A-Za-z0-9.]+)?$")
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
PLACEHOLDERS = {"domain", "system", "object"}
IAC_TARGETS = ("cloudformation",)  # one renderer per target in job_bundle; Terraform can join later (D86)
DEPLOY_MODES = ("codepipeline", "github_actions")  # how the domain repository deploys after merge (D87)
# An s3:// location: a bucket name (3 to 63 characters) and an optional prefix, no spaces or wildcards.
S3_URI = re.compile(r"^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9](/[A-Za-z0-9!_.*'()/=+-]*)?$")
ARCHIVE_SINCE = (0, 1, 1)  # the first LUMEN release that archives landing files (D93)
JDBC_SINCE = (0, 4, 0)  # the LUMEN release planned to run JDBC extracts on Glue (LUMEN roadmap; D99)
# Glue 6.1 runs Spark 4.1.3, Python 3.14 and Iceberg 1.11.0, the lines PRISM's Spark engine runs (D135).
DEFAULT_GLUE_VERSION = "6.1"
GRAVITON_SINCE = (6, 0)  # Graviton (arm64) worker types need Glue 6.0 or later
GLUE_WORKERS = ("graviton", "x86")
# The first LUMEN release tested on each Glue 6 version (Spark 4.1 with ANSI mode on): 0.1.x is tested on Glue 5.1,
# 0.2.0 on Glue 6.0, and 0.2.3 is the first on Glue 6.1 (Python 3.14, Graviton) (D135, D155). LUMEN's release
# manifest lists the same as `glue_runtimes` from 0.2.3; PRISM reads this table until it reads the manifest (D90).
GLUE_LUMEN_SINCE = {"6.0": (0, 2, 0), "6.1": (0, 2, 3)}
# An AWS Glue connection name, optionally with ${Environment} where the environment name goes (D99).
GLUE_CONNECTION = re.compile(r"^(?:[A-Za-z0-9_.-]|\$\{Environment\})+$")
SYSTEM_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def lumen_release(version: str) -> tuple[int, int, int]:
    """The release number of a LUMEN version, for comparisons: 0.1.1-rc1 is (0, 1, 1)."""
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", version or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)


def glue_release(version: str) -> tuple[int, int]:
    """An AWS Glue version as numbers, for comparisons: 6.1 is (6, 1)."""
    m = re.match(r"^(\d+)\.(\d+)", version or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


class DomainRepo(BaseModel):
    """Where one domain's jobs go, and the LUMEN release they run on."""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(description="owner/name of the domain's GitHub repository")
    base_branch: str = Field(default="main", description="Branch the pull requests target")
    root: str = Field(default="prism", description="Folder PRISM owns in the repository (D83); empty = top")
    spec_path: str = Field(default="specs/{system}/{object}.yaml")
    job_path: str = Field(default="generated/jobs/{system}/{object}.json")
    infra_path: str = Field(default="generated/cloudformation/{system}/{object}.yaml")
    iac: Literal["cloudformation"] = "cloudformation"
    lumen_version: str = Field(default="0.1.0", description="LUMEN release every job of this domain is pinned to")
    glue_version: str = Field(default=DEFAULT_GLUE_VERSION, description="AWS Glue version for glue_spark jobs (D135)")
    glue_workers: Literal["graviton", "x86"] = Field(
        default="graviton",
        description="Worker architecture of this link's Glue jobs on Glue 6.0 and later (D135): Graviton (arm64, "
                    "the Glue 6.1 default and cheaper per DPU-hour) or x86 for jobs whose native libraries have no "
                    "arm64 build. Older Glue versions run x86 workers whatever this says")
    branch_prefix: str = Field(default="prism/", description="Prefix of the branches PRISM pushes")
    deploy: Literal["codepipeline", "github_actions"] = Field(
        default="codepipeline",
        description="How the repository deploys after merge: an AWS CodePipeline on the base branch that runs PRISM's "
                    "buildspec, or a GitHub Actions workflow with OIDC (D87)")
    include_workflow: bool = Field(
        default=True, description="Add the deploy files (buildspec and parameter file, or the GitHub Actions deploy "
                                  "workflow) when the repository lacks them")
    include_checks: bool = Field(
        default=True, description="Add the pull request checks (GitHub Actions, no AWS access) when the repository "
                                  "lacks them (D87)")
    archive_uri: str = Field(
        default="", description="Where LUMEN moves each landing file once it is loaded (D93): written as ArchiveUri "
                                "into the repository's stack parameter file, where the domain team owns it per "
                                "environment. Empty = files stay in landing")

    glue_connections: dict[str, str] = Field(
        default_factory=dict,
        description="Database (jdbc) source system -> the AWS Glue connection its Glue jobs attach in the account "
                    "this repository deploys to (D99): the network path (VPC, subnet, security groups) to the "
                    "database. ${Environment} in a name becomes the environment, for example ${Environment}-aps. "
                    "Credentials never go here: the job reads them from the secret named by the system's "
                    "connection_ref")

    appflow_connections: dict[str, str] = Field(
        default_factory=dict,
        description="Salesforce source system -> the Amazon AppFlow connector profile its generated flows read with, "
                    "in the account this repository deploys to (D112). The profile holds the OAuth sign-in and stays "
                    "in that account; ${Environment} in a name becomes the environment, for example "
                    "${Environment}-crm")

    @field_validator("glue_connections", "appflow_connections")
    @classmethod
    def _glue_connections(cls, v: dict[str, str], info) -> dict[str, str]:
        what = "glue connection" if info.field_name == "glue_connections" else "AppFlow connection"
        out = {}
        for system, name in (v or {}).items():
            system, name = str(system).strip(), str(name or "").strip()
            if not name:
                continue  # an empty field means no connection
            if not SYSTEM_NAME.match(system):
                raise ValueError(f"{what}: {system!r} is not a source system name")
            if len(name) > 255 or not GLUE_CONNECTION.match(name):
                raise ValueError(f"{what} for {system}: use letters, digits, - _ . and ${{Environment}} "
                                 "only, for example ${Environment}-aps")
            out[system] = name
        return dict(sorted(out.items()))

    @field_validator("archive_uri")
    @classmethod
    def _archive(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and (not S3_URI.match(v) or "*" in v or ".." in v.split("/")):
            raise ValueError("the archive location is an s3:// location such as s3://bucket/archive")
        return v

    @field_validator("repo")
    @classmethod
    def _repo(cls, v: str) -> str:
        """owner/name, or a repository URL (https or ssh) of the Git host, kept as owner/name."""
        v = v.strip()
        m = re.fullmatch(r"(?:https?://[^/\s]+/|git@[^:\s]+:)([^/\s]+/[^/\s]+?)(?:\.git)?/?", v)
        if m:
            v = m.group(1)
        if not REPO.match(v):
            raise ValueError("repo must be owner/name or the repository's URL")
        return v

    @field_validator("base_branch", "branch_prefix")
    @classmethod
    def _branch(cls, v: str) -> str:
        v = v.strip()
        if v and not BRANCH.match(v.rstrip("/") or "x"):
            raise ValueError("branch names use letters, digits and . _ / - only")
        return v

    @field_validator("lumen_version")
    @classmethod
    def _version(cls, v: str) -> str:
        v = v.strip()
        if not VERSION.match(v):
            raise ValueError("the LUMEN version must be a release number such as 0.1.0")
        return v

    @field_validator("glue_version")
    @classmethod
    def _glue(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"\d+\.\d+", v):
            raise ValueError("the Glue version looks like 6.1")
        return v

    @field_validator("root")
    @classmethod
    def _root(cls, v: str) -> str:
        v = v.strip().strip("/")
        if v and (not re.fullmatch(r"[A-Za-z0-9._/-]+", v) or ".." in v.split("/")):
            raise ValueError("root must be a plain folder path inside the repository")
        return v

    @field_validator("spec_path", "job_path", "infra_path")
    @classmethod
    def _path(cls, v: str) -> str:
        v = v.strip()
        names = set(re.findall(r"\{([^}]*)\}", v))
        if names - PLACEHOLDERS:
            raise ValueError(f"paths may use only {{domain}}, {{system}} and {{object}}, not {sorted(names - PLACEHOLDERS)}")
        if "{object}" not in v:
            raise ValueError("each path must contain {object} so objects do not overwrite each other")
        bare = re.sub(r"\{[^}]*\}", "x", v)
        if v.startswith("/") or ".." in bare.split("/") or not re.fullmatch(r"[A-Za-z0-9._/-]+", bare):
            raise ValueError("paths are relative, without .. or spaces")
        return v

    def archives(self) -> bool:
        """True when the pinned LUMEN release moves landing files to the archive location (D93)."""
        return lumen_release(self.lumen_version) >= ARCHIVE_SINCE

    def graviton(self) -> bool:
        """True when this link's Glue jobs run on Graviton workers (D135)."""
        return self.glue_workers == "graviton" and glue_release(self.glue_version) >= GRAVITON_SINCE

    def glue_worker_type(self, size: str) -> str:
        """The WorkerType for a worker size such as G.1X on this link: G.1X.GRAVITON on Graviton, else G.1X."""
        base = size.removesuffix(".GRAVITON")
        return f"{base}.GRAVITON" if self.graviton() else base

    def runs_jdbc(self, version: str | None = None) -> bool:
        """True when the LUMEN release (the job's own, else the link's) runs JDBC extracts on Glue (D99)."""
        return lumen_release(version or self.lumen_version) >= JDBC_SINCE

    def path(self, template: str, domain: str, system: str, obj: str) -> str:
        rel = template.format(domain=domain, system=system, object=obj)
        return f"{self.root}/{rel}" if self.root else rel

    def lock_path(self) -> str:
        return self._under_root("prism.lock")

    def buildspec_path(self) -> str:
        return self._under_root("deploy/buildspec.yml")

    def parameters_path(self) -> str:
        return self._under_root("deploy/parameters.json")

    def check_script_path(self) -> str:
        return self._under_root("ci/prism_check.py")

    def jobs_root(self) -> str:
        """The folder the deploy and check scripts search for job configs: the fixed start of the job path."""
        fixed = []
        for part in self.job_path.split("/")[:-1]:
            if "{" in part:
                break
            fixed.append(part)
        return self._under_root("/".join(fixed)) if fixed else (self.root or ".")

    def _fixed(self, template: str) -> str:
        """The fixed folders at the start of a path template, before the first placeholder."""
        fixed = []
        for part in template.split("/")[:-1]:
            if "{" in part:
                break
            fixed.append(part)
        return "/".join(fixed)

    def group_path(self, kind: str, name: str) -> str:
        """Where a run group's spec, job config or template goes (D91): beside the objects' files, in a
        `_run_groups` folder (a source system name never starts with `_`, so it cannot clash)."""
        template, ext = {"spec": (self.spec_path, "yaml"), "job": (self.job_path, "json"),
                         "infra": (self.infra_path, "yaml")}[kind]
        return self._under_root("/".join(p for p in (self._fixed(template), "_run_groups", f"{name}.{ext}") if p))

    def model_path(self, kind: str, name: str) -> str:
        """Where a model's spec, job config or template goes (D129): beside the objects' files, in a `_models`
        folder, as run groups use `_run_groups`."""
        template, ext = {"spec": (self.spec_path, "yaml"), "job": (self.job_path, "json"),
                         "infra": (self.infra_path, "yaml")}[kind]
        return self._under_root("/".join(p for p in (self._fixed(template), "_models", f"{name}.{ext}") if p))

    def _under_root(self, rel: str) -> str:
        return f"{self.root}/{rel}".strip("/") if self.root else rel

    def managed_dirs(self) -> list[str]:
        """Top folders PRISM writes specs and job configs into (the deploy workflow uploads them)."""
        out = []
        for template in (self.spec_path, self.job_path):
            first = template.split("/")[0]
            folder = first if "{" not in first else ""
            folder = f"{self.root}/{folder}".strip("/") if self.root else folder
            if folder and folder not in out:
                out.append(folder)
        return out or [self.root or "."]



class DomainRepository(DomainRepo):
    """A repository linked on a domain: DomainRepo plus its name, whether it is the default, and the source systems
    it takes. The domain spec checks that names are unique, one link is the default and no system is in two."""

    name: str = Field(default="default", description="Short name of the link, unique in the domain")
    default: bool = Field(default=False, description="Takes every object whose system no other link lists")
    systems: list[str] = Field(default_factory=list, description="Source systems whose objects go to this repository")

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not NAME.match(v):
            raise ValueError("link names are lower case letters, digits, - and _, starting with a letter")
        return v

    @field_validator("systems")
    @classmethod
    def _systems(cls, v: list[str]) -> list[str]:
        out = sorted({s.strip() for s in v if s and s.strip()})
        return out
