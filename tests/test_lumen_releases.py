"""PRISM finds LUMEN's releases by itself (D186): from GitHub, S3 or a folder, and offline from the last list."""

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import domain_repos, job_bundle, lumen_pins, lumen_releases, settings_store
from prism.core.github_client import GitHubError
from prism.core.repo_link import DomainRepo

REPO = "example-org/lumen"


def manifest(version, runners=("glue_spark",), sources=("file_csv",), added=(), summary="What is new"):
    return json.dumps({
        "contract": "lumen-release/v1", "version": version, "status": "current",
        "release_notes": {"summary": summary, "breaking": False,
                          "changes": [{"kind": "added", "capability": c, "text": f"Adds {c}"} for c in added]},
        "runners": [{"name": n} for n in runners], "source_types": [{"name": n} for n in sources],
        "load_patterns": [{"name": "scd2"}]}).encode()


class FakeGitHub:
    def __init__(self, files, extra=(), digests=None):
        self.files, self.extra, self.reads = files, list(extra), []
        self.digests = digests or {}

    def releases(self, repo):
        assert repo == REPO
        out = []
        for version, raw in self.files.items():
            digest = self.digests.get(version) or (raw and hashlib.sha256(raw).hexdigest())
            out.append({"tag_name": f"v{version}", "draft": False, "prerelease": False, "published_at": "2027-01-05T10:00:00Z",
                        "assets": [{"name": "lumen-release.json", "digest": f"sha256:{digest}"}] if raw else []})
        return out + self.extra

    def file_bytes(self, repo, path, ref):
        assert path == "src/lumen/_release/lumen-release.json"
        self.reads.append(ref)
        return self.files[ref.removeprefix("v")]


@pytest.fixture
def github(monkeypatch):
    def use(fake):
        monkeypatch.setattr(domain_repos, "client", lambda settings: fake)
        return fake

    return use


def versions(view):
    return [r["version"] for r in view["releases"]]


# Where to look ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("typed, expected", [
    ("example-org/lumen", ("github", REPO)),
    ("https://github.com/example-org/lumen.git", ("github", REPO)),
    ("https://github.com/example-org/lumen/", ("github", REPO)),
    ("s3://artefacts/lumen/", ("s3", "s3://artefacts/lumen")),
    ("s3://artefacts", ("s3", "s3://artefacts/lumen")),
    ("/shared/lumen", ("folder", "/shared/lumen")),
    ("C:\\shared\\lumen", ("folder", "C:\\shared\\lumen")),
])
def test_the_place_is_recognised_from_what_is_typed(typed, expected):
    assert lumen_releases.parse_location(typed) == expected


@pytest.mark.parametrize("typed", ["lumen", "s3://", "s3://b/../x", "a/b/c"])
def test_a_place_that_is_none_of_these_is_refused(settings, typed):
    with pytest.raises(lumen_releases.ReleasesError):
        lumen_releases.save_location(settings, {"location": typed})
    assert lumen_releases.location(settings) == ""


def test_the_settings_page_wins_over_config(settings):
    (settings.root / "config.yaml").write_text("lumen:\n  releases_from: example-org/old\n")
    assert lumen_releases.location(settings) == "example-org/old"
    settings_store._write_local(settings, {"lumen": {"releases_from": REPO}})
    assert lumen_releases.location(settings) == REPO


# Reading ---------------------------------------------------------------------------------------------------------

def test_before_the_first_look_the_list_that_came_with_prism_answers(settings):
    view = lumen_releases.view(settings)
    assert view["kind"] == "built_in" and view["latest"] == "0.3.0" and not view["looking"]
    assert versions(view) == ["0.3.0", "0.2.3", "0.2.2", "0.2.1", "0.2.0", "0.1.1", "0.1.0"]


def test_github_releases_are_found_and_a_new_one_becomes_the_latest(settings, github):
    fake = github(FakeGitHub({"0.9.0": manifest("0.9.0"), "0.10.0": manifest("0.10.0", summary="JSON files"), "0.1.0": None},
                             extra=[{"tag_name": "v0.11.0", "draft": True}, {"tag_name": "v0.12.0", "prerelease": True},
                                    {"tag_name": "nightly"}]))
    view = lumen_releases.save_location(settings, {"location": f"https://github.com/{REPO}"})
    assert versions(view) == ["0.10.0", "0.9.0", "0.1.0"] and view["latest"] == "0.10.0"
    assert view["from"] == REPO and view["location"] == REPO and view["error"] is None
    assert view["releases"][0]["summary"] == "JSON files"
    assert view["releases"][2]["capabilities"] == []  # an early release without the file is still listed

    fake.files["0.11.0"] = manifest("0.11.0")
    fake.reads.clear()
    assert lumen_releases.look_now(settings)["latest"] == "0.11.0"
    assert fake.reads == ["v0.11.0"]  # a published release never changes, so the others are not read again


def test_a_file_that_is_not_the_published_one_is_not_used(settings, github):
    github(FakeGitHub({"0.9.0": manifest("0.9.0", runners=["json_split"])}, digests={"0.9.0": "0" * 64}))
    view = lumen_releases.save_location(settings, {"location": REPO})
    assert versions(view) == ["0.9.0"] and "checksum differs" in view["error"]
    assert lumen_releases.first_with(settings, "runner:json_split") is None


@pytest.mark.parametrize("raw", [b"not json", b"[]", b'{"contract": "lumen-release/v2", "version": "0.9.0"}', manifest("0.8.0")])
def test_a_file_prism_cannot_read_leaves_the_release_listed(settings, github, raw):
    github(FakeGitHub({"0.9.0": raw}))
    view = lumen_releases.save_location(settings, {"location": REPO})
    assert view["latest"] == "0.9.0" and "cannot read the release file" in view["error"]


def _publish(folder, *found):
    """The files LUMEN's pipeline puts in its bucket."""
    index = []
    for version, status, raw in found:
        (folder / version).mkdir(parents=True)
        (folder / version / "lumen-release.json").write_bytes(raw)
        index.append({"version": version, "status": status, "released_at": "2027-01-05T10:00:00Z",
                      "manifest_sha256": hashlib.sha256(raw).hexdigest()})
    (folder / "index.json").write_text(json.dumps(index))


def test_a_folder_with_the_bucket_files_works_and_a_withdrawn_release_is_not_offered(settings, tmp_path):
    _publish(tmp_path / "copy", ("0.9.1", "yanked", manifest("0.9.1")), ("0.9.0", "supported", manifest("0.9.0")))
    view = lumen_releases.save_location(settings, {"location": str(tmp_path / "copy")})
    assert versions(view) == ["0.9.1", "0.9.0"] and view["latest"] == "0.9.0"
    assert [r["version"] for r in lumen_releases.releases(settings)] == ["0.9.0"]


def test_s3_reads_the_index_and_explains_a_refusal(settings, tmp_path, monkeypatch):
    _publish(tmp_path / "s3" / "lumen", ("0.9.0", "current", manifest("0.9.0")))

    class S3:
        code = None

        def get_object(self, Bucket, Key):
            assert Bucket == "artefacts"
            if self.code:
                error = Exception("arn:aws:iam::000000000000:role/x")
                error.response = {"Error": {"Code": self.code}}
                raise error
            import io

            return {"Body": io.BytesIO((tmp_path / "s3" / Key).read_bytes())}

    s3 = S3()
    monkeypatch.setattr(lumen_releases, "_s3_client", lambda settings: s3)
    view = lumen_releases.save_location(settings, {"location": "s3://artefacts/lumen"})
    assert view["latest"] == "0.9.0" and view["kind"] == "s3"
    for code, words in (("AccessDenied", "s3:GetObject"), ("NoSuchKey", "There is no index.json"), ("ExpiredToken", "expired")):
        s3.code = code
        view = lumen_releases.look_now(settings)
        assert words in view["error"] and "000000000000" not in view["error"]
        assert view["latest"] == "0.9.0"


def test_offline_the_last_list_stays(settings, github, monkeypatch):
    github(FakeGitHub({"0.9.0": manifest("0.9.0")}))
    first = lumen_releases.save_location(settings, {"location": REPO})

    def offline(settings):
        raise GitHubError("Could not reach GitHub")

    monkeypatch.setattr(domain_repos, "client", offline)
    view = lumen_releases.look_now(settings)
    assert view["latest"] == "0.9.0" and view["error"] == "Could not reach GitHub"
    assert view["checked_at"] == first["checked_at"]  # the page says how old the list is


def test_a_damaged_list_on_disk_falls_back_to_the_one_that_came_with_prism(settings):
    path = lumen_releases._path(settings)
    path.parent.mkdir(parents=True)
    path.write_text("{half")
    assert lumen_releases.latest(settings) == "0.3.0"


# Looking by itself -----------------------------------------------------------------------------------------------

def _wait(settings):
    deadline = time.monotonic() + 10
    while lumen_releases._path(settings) in lumen_releases._looking:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_an_old_list_is_read_again_in_the_background(settings, github):
    fake = github(FakeGitHub({"0.9.0": manifest("0.9.0")}))
    lumen_releases.save_location(settings, {"location": REPO})
    fake.files["0.10.0"] = manifest("0.10.0")
    assert not lumen_releases.view(settings)["looking"]  # just read

    def age(**by):
        kept = lumen_releases._kept(settings)
        kept["tried_at"] = (datetime.now(timezone.utc) - timedelta(**by)).isoformat()
        lumen_releases._keep(settings, kept)

    age(hours=5)
    assert not lumen_releases.view(settings)["looking"]
    age(hours=7)
    view = lumen_releases.view(settings)
    assert view["looking"] and view["latest"] == "0.9.0"  # the page does not wait for GitHub
    _wait(settings)
    assert lumen_releases.view(settings)["latest"] == "0.10.0"


def test_nothing_is_looked_up_until_a_place_is_set(settings, monkeypatch):
    monkeypatch.setattr(lumen_releases, "look", lambda settings: pytest.fail("looked"))
    assert not lumen_releases.view(settings)["looking"]
    with pytest.raises(lumen_releases.ReleasesError, match="where LUMEN is published"):
        lumen_releases.look_now(settings)


# What a release can do -------------------------------------------------------------------------------------------

def _known(settings, github, files):
    github(FakeGitHub(files))
    lumen_releases.save_location(settings, {"location": REPO})


def test_the_release_file_decides_when_an_adapter_can_be_used(settings, github):
    planned = job_bundle.ADAPTER_SINCE["json_split"]
    assert job_bundle.lacks_adapter(settings, "json_split", "0.3.0") == planned  # no release has it: the plan
    # LUMEN ships it under another number than planned: no change in PRISM is needed
    _known(settings, github, {"0.4.0": manifest("0.4.0"), "0.5.0": manifest("0.5.0", runners=["glue_spark", "json_split"])})
    assert job_bundle.lacks_adapter(settings, "json_split", "0.4.0") == "0.5.0"
    assert job_bundle.lacks_adapter(settings, "json_split", "0.5.0") is None


def test_a_planned_release_that_came_out_without_it_does_not_count(settings, github):
    _known(settings, github, {"0.9.0": manifest("0.9.0")})
    assert job_bundle.lacks_adapter(settings, "rest_pull", "0.9.0") == "0.9.1"


def test_config_still_wins(settings, github):
    _known(settings, github, {"0.5.0": manifest("0.5.0", runners=["json_split"])})
    (settings.root / "config.yaml").write_text("runtime:\n  adapter_since: {json_split: 0.6.0}\n")
    assert job_bundle.lacks_adapter(settings, "json_split", "0.5.0") == "0.6.0"


def test_jdbc_and_staging_only_columns_follow_the_release_file(settings, github):
    repo = DomainRepo(repo="o/r", glue_connections={"aps": "c"}, lumen_version="0.3.5")
    jobs = [{"system": "aps", "connection": {"ref": "X", "glue_connection": "c"}}]
    assert any("planned for 0.4.0" in n for n in job_bundle.connection_notes(settings, repo, "glue_spark", jobs))
    _known(settings, github, {"0.3.5": manifest("0.3.5", sources=["file_csv", "jdbc/postgresql"]),
                              "0.4.1": manifest("0.4.1", sources=["jdbc"], added=["spec_field:staging_only"])})
    assert not any("JDBC" in n for n in job_bundle.connection_notes(settings, repo, "glue_spark", jobs))
    assert job_bundle._standards_since(settings) == "0.4.1"


def test_a_change_list_follows_the_release_file(settings, github):
    from tests.test_change_list import terms

    spec = terms(object="payment_term")
    # 0.9.0 is only the plan: when it comes out without the change list, the job keeps waiting.
    _known(settings, github, {"0.9.0": manifest("0.9.0")})
    assert "from release 0.9.1" in job_bundle.change_list_reason(settings, [spec], "0.9.0")
    _known(settings, github, {"0.6.0": manifest("0.6.0", added=["spec_field:change_list"])})
    assert "from release 0.6.0" in job_bundle.change_list_reason(settings, [spec], "0.5.0")
    assert job_bundle.change_list_reason(settings, [spec], "0.6.0") is None


# Telling, not changing -------------------------------------------------------------------------------------------

def test_a_new_release_is_shown_and_no_pin_moves(tmp_path, github):
    import shutil

    from prism.core.config import Settings
    from tests.conftest import REPO as ROOT

    shutil.copytree(ROOT / "specs", tmp_path / "specs")
    s = Settings(root=tmp_path, landing=tmp_path / "landing", warehouse=tmp_path / "warehouse", specs=tmp_path / "specs")
    from prism.core import domain_store

    client = TestClient(create_app(s))
    d = "finance_accounting"
    path = domain_store.domain_files(s)[d]
    path.write_text(path.read_text() + f"\nrepositories:\n  - {{name: default, repo: example-org/fin-aws, default: true, lumen_version: 0.3.0}}\n")
    lumen_pins.set_object_pin(s, d, "adyen_settlement_detail", "0.2.3")
    github(FakeGitHub({"0.3.0": manifest("0.3.0"), "0.4.0": manifest("0.4.0")}))
    view = client.put("/api/settings/lumen-releases", json={"values": {"location": REPO}}).json()
    assert view["latest"] == "0.4.0"
    assert view["behind"] == [{"domain": d, "link": "default", "version": "0.3.0"}]
    pin = lumen_pins.object_pin(s, d, "adyen_settlement_detail")
    assert (pin["default"], pin["effective"], pin["latest"]) == ("0.3.0", "0.2.3", "0.4.0")
    assert "0.4.0" in pin["known"]
    assert client.get("/api/settings/lumen-releases").json()["latest"] == "0.4.0"
    assert client.post("/api/settings/lumen-releases/look").status_code == 200
    refused = client.put("/api/settings/lumen-releases", json={"values": {"location": "nonsense"}})
    assert refused.status_code == 422 and "owner/name" in refused.json()["detail"]
