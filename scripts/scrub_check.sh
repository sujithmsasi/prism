#!/usr/bin/env bash
# Run from the repo root before copying this code anywhere else (make scrub).
# Personal patterns live in .scrub-patterns (one per line, gitignored) so they never enter the repo:
# your personal email, full name, GitHub username, AWS profile names, machine name.
set -uo pipefail

fail=0
self="scrub_check.sh"
skip_dirs=(--exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv --exclude-dir=warehouse --exclude-dir=landing --exclude-dir=out --exclude-dir=dist)

echo "== Secrets"
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --no-git --source . --redact || fail=1
else
  echo "gitleaks is not installed: secrets scan skipped (https://github.com/gitleaks/gitleaks)"
fi

echo "== Personal patterns from .scrub-patterns"
if [ -s .scrub-patterns ]; then
  if grep -RIn -i "${skip_dirs[@]}" --exclude=.scrub-patterns -F -f .scrub-patterns . ; then fail=1; fi
else
  echo "No .scrub-patterns file: create one so this check can look for your personal details"
fi

echo "== Home-folder paths"
if grep -RInE "${skip_dirs[@]}" --exclude="$self" '(/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\)' . ; then fail=1; fi

echo "== Files that must not travel"
for f in .env config.yaml settings.local.yaml .scrub-patterns .claude/settings.local.json; do
  if [ -e "$f" ]; then echo "present locally, keep out of the copy: $f"; fi
done
for f in .env config.yaml settings.local.yaml .claude/settings.local.json; do
  if git ls-files --error-unmatch "$f" >/dev/null 2>&1; then
    echo "tracked by git and must be removed: $f"; fail=1
  fi
done

echo "== Notebooks with outputs"
while IFS= read -r nb; do
  if grep -q '"output_type"' "$nb"; then echo "clear outputs: $nb"; fail=1; fi
done < <(find . -name '*.ipynb' -not -path './node_modules/*' -not -path './.venv/*')

echo "== Licence files and copyright lines"
for f in LICENSE LICENSE.md LICENSE.txt COPYING; do
  if [ -e "$f" ]; then echo "remove before the copy: $f"; fail=1; fi
done
if grep -RInE -i "${skip_dirs[@]}" --exclude="$self" '(copyright \(c\)|copyright [0-9]{4}|©)' . ; then fail=1; fi

echo "== Possible AWS account IDs (review only)"
grep -RInwE "${skip_dirs[@]}" --exclude="$self" --include='*.py' --include='*.ts' --include='*.tsx' \
  --include='*.yaml' --include='*.yml' --include='*.json' --include='*.toml' '[0-9]{12}' . || true

if [ "$fail" -eq 0 ]; then
  echo "Scrub check passed"
else
  echo "Scrub check found items to fix"
  exit 1
fi
