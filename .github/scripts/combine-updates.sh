#!/usr/bin/env bash
# Both proposals start at the same commit. Only an SDK revision bump may overlap.
set -euo pipefail
scripts=.github/scripts
bash "$scripts/apply-update.sh" "$1" "$STANDARD_SHA" "$GITHUB_SHA"
python3 "$scripts/validate-candidate.py" upstream
recipe=package/tailscale-rs/Makefile
if ! git diff --cached --quiet -- "$recipe"; then
    if git diff --cached --quiet -- .github/scripts/sdk.env; then exit 1; fi
    diff <(git show "HEAD:$recipe" | grep -v '^PKG_RELEASE:=') <(grep -v '^PKG_RELEASE:=' "$recipe")
    # The new Tailscale version or lock already carries its own revision.
    git restore --source=HEAD --staged --worktree -- "$recipe"
fi
bash "$scripts/apply-update.sh" "$2" "$TAILSCALE_SHA" "$GITHUB_SHA"
git diff --cached --check
python3 "$scripts/validate-candidate.py" upstream
git diff --cached --binary > "$3"
echo "sha=$(sha256sum "$3" | cut -d' ' -f1)" >> "$GITHUB_OUTPUT"
