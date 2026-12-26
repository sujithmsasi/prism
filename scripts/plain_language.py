"""Find long sentences and hard words in the text PRISM shows a person (D142).

Scans the UI (`web/src`, not tests) and the error messages raised in `prism/` against the rules in
`prism/core/plain_language.py`. `tests/plain_language_baseline.json` lists the few files allowed some problems
for now; every other file must have none.

    python scripts/plain_language.py                   # list every problem, worst files first
    python scripts/plain_language.py FILE ...          # only these files
    python scripts/plain_language.py --update-baseline # write today's counts (only after lowering them)

Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from prism.core.plain_language import Problem, check_text  # noqa: E402

BASELINE = ROOT / "tests" / "plain_language_baseline.json"

# --- UI text in .tsx/.ts -------------------------------------------------------------------------------------

_JSX_TEXT = re.compile(r">([^<>{}]*[A-Za-z][^<>{}]*)<")
_STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`((?:[^`\\]|\\.)*)`', re.S)
_LINE_COMMENT = re.compile(r"(^|\s)//[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_TEMPLATE_EXPR = re.compile(r"\$\{[^{}]*(\{[^{}]*\}[^{}]*)*\}")
# A string a person reads: starts with a capital letter or a digit, has at least three words and no markup
_HUMAN = re.compile(r"^[A-Z0-9\"'(][^\n]*\s\S+\s\S+")
_CODE_LIKE = re.compile(r";|=|&&|\|\||\?\.|\bconst\b|\breturn\b|\buse[A-Z]\w*\(")
_NOT_HUMAN = re.compile(r"^(?:[A-Z_]+|[A-Z][a-z]+[A-Z]\w*)$|\b(?:px|rem|var\(|rgba?\(|hsl\(|oklch\()|^[A-Z]+ /")


def _strip_comments(src: str) -> str:
    src = _BLOCK_COMMENT.sub(" ", src)
    return _LINE_COMMENT.sub(lambda m: m.group(1), src)


def ui_texts(src: str) -> list[str]:
    """Text a person reads in a .tsx/.ts file: JSX text between tags, and string literals that read as words."""
    src = _strip_comments(src)
    texts = [" ".join(m.group(1).split()) for m in _JSX_TEXT.finditer(src)]
    texts = [t for t in texts if not _CODE_LIKE.search(t)]
    for m in _STRING.finditer(src):
        raw = next(g for g in m.groups() if g is not None)
        if "${" in raw and _CODE_LIKE.search(_TEMPLATE_EXPR.sub("X", raw)):
            continue
        raw = _TEMPLATE_EXPR.sub("X", raw)
        text = " ".join(raw.split())
        if _HUMAN.match(text) and not _NOT_HUMAN.search(text) and "className" not in text:
            texts.append(text)
    return [t for t in texts if len(t.split()) >= 2]


# --- error messages in Python --------------------------------------------------------------------------------

def _string_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "X" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _string_of(node.left), _string_of(node.right)
        if left is not None or right is not None:
            return (left or "X") + (right or "X")
    return None


def error_texts(src: str) -> list[str]:
    """Messages passed to `raise SomeError(...)` (and HTTPException's detail): what a person sees when a step fails."""
    texts: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            for arg in [*node.exc.args, *(k.value for k in node.exc.keywords if k.arg in ("detail", "message"))]:
                text = _string_of(arg)
                if text and len(text.split()) >= 3:
                    texts.append(" ".join(text.split()))
    return texts


# --- scanning ------------------------------------------------------------------------------------------------

def scanned_files() -> list[Path]:
    ui = [p for p in (ROOT / "web" / "src").rglob("*.ts*")
          if ".test." not in p.name and p.name != "test-setup.ts" and p.suffix in (".ts", ".tsx")]
    py = [p for p in (ROOT / "prism").rglob("*.py")]
    return sorted(ui + py)


def problems_in(path: Path) -> list[Problem]:
    src = path.read_text(encoding="utf-8")
    texts = error_texts(src) if path.suffix == ".py" else ui_texts(src)
    return [p for text in texts for p in check_text(text)]


def counts() -> dict[str, int]:
    out = {}
    for path in scanned_files():
        n = len(problems_in(path))
        if n:
            out[path.relative_to(ROOT).as_posix()] = n
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*")
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)
    if args.update_baseline:
        BASELINE.write_text(json.dumps(counts(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE.relative_to(ROOT)}")
        return 0
    paths = [ROOT / f for f in args.files] if args.files else scanned_files()
    found = {p: problems_in(p) for p in paths}
    total = 0
    for path, problems in sorted(found.items(), key=lambda kv: -len(kv[1])):
        if problems:
            total += len(problems)
            print(f"\n{path.relative_to(ROOT).as_posix()} ({len(problems)})")
            for p in problems:
                print(f"  - {p}")
    print(f"\n{total} problems")
    return 0


if __name__ == "__main__":
    sys.exit(main())
