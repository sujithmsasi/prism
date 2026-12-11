"""The built UI bundle (D139): serve warns when web/dist is older than web/src, and index.html is never cached."""
import os

from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import web_bundle


def _web(root, src_time, dist_time=None):
    src = root / "web" / "src"
    src.mkdir(parents=True)
    (src / "index.css").write_text(":root {}")
    os.utime(src / "index.css", (src_time, src_time))
    if dist_time is not None:
        dist = root / "web" / "dist"
        dist.mkdir(parents=True)
        (dist / "index.html").write_text("<html></html>")
        os.utime(dist / "index.html", (dist_time, dist_time))


def test_not_built(tmp_path):
    _web(tmp_path, 1_000)
    status = web_bundle.bundle_status(tmp_path)
    assert status["built"] is False and status["stale"] is False
    assert "npm run build" in web_bundle.warning(status)


def test_stale_after_a_pull(tmp_path):
    _web(tmp_path, src_time=2_000, dist_time=1_000)
    status = web_bundle.bundle_status(tmp_path)
    assert status["built"] is True and status["stale"] is True
    assert status["newest_source"].endswith("index.css")
    assert "older than" in web_bundle.warning(status)


def test_fresh_build_has_no_warning(tmp_path):
    _web(tmp_path, src_time=1_000, dist_time=2_000)
    status = web_bundle.bundle_status(tmp_path)
    assert status["stale"] is False
    assert web_bundle.warning(status) is None


def test_no_web_source_is_not_stale(tmp_path):
    assert web_bundle.bundle_status(tmp_path)["stale"] is False


def test_index_html_is_never_cached(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>prism</html>")
    client = TestClient(create_app(settings, web_dist=dist))
    response = client.get("/domains/finance_accounting")
    assert response.headers["cache-control"] == "no-cache"
