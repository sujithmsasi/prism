"""Whether the built UI in web/dist matches the source in web/src (D138).

`prism serve` serves web/dist as built; after a pull the source can be newer than the bundle and the browser shows
the old UI. Comparing modification times is enough to warn: a rebuild writes a newer index.html.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

# Files outside web/src that change the bundle too.
_EXTRA = ("index.html", "package.json", "package-lock.json", "vite.config.ts")


def _newest_source(web: Path) -> Path | None:
    files = [p for p in (web / "src").rglob("*") if p.is_file()] if (web / "src").is_dir() else []
    files += [web / name for name in _EXTRA if (web / name).is_file()]
    return max(files, key=lambda p: p.stat().st_mtime, default=None)


def bundle_status(root: Path) -> dict[str, Any]:
    """built: web/dist/index.html exists; stale: a source file is newer than it."""
    web = root / "web"
    index = web / "dist" / "index.html"
    newest = _newest_source(web)
    built = index.is_file()
    stale = bool(built and newest and newest.stat().st_mtime > index.stat().st_mtime)
    return {
        "built": built,
        "stale": stale,
        "newest_source": str(newest.relative_to(root)) if newest else None,
    }


def warning(status: dict[str, Any]) -> str | None:
    """One line for the serve console and the app log, or None when the bundle is current."""
    if not status["built"]:
        return "web/dist not built: the API runs, the UI does not. Build it with: cd web; npm install; npm run build"
    if status["stale"]:
        return (f"web/dist is older than the UI source ({status['newest_source']}): the browser shows the previous "
                "UI. Rebuild it with: cd web; npm install; npm run build (or make web-setup web-build)")
    return None
