#!/usr/bin/env bash
# Prove the exit-code contract end to end against a real repository.
#
#   0  nothing stale
#   1  at least one claim is stale
#   2  the command itself was wrong
#
# This is the contract CI and pre-commit depend on, so it is checked by running the installed
# CLI rather than by asserting on an internal function. Run it locally exactly as CI does:
#
#   ./scripts/verify-exit-codes.sh                 # uses `validwhile` from PATH
#   VALIDWHILE=./.venv/bin/validwhile ./scripts/verify-exit-codes.sh

set -euo pipefail

VALIDWHILE="${VALIDWHILE:-validwhile}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

expect() {
    local want="$1"
    shift
    local got=0
    "$@" >/dev/null 2>&1 || got=$?
    if [ "$got" -ne "$want" ]; then
        echo "FAIL: expected exit $want, got $got, from: $*" >&2
        exit 1
    fi
    echo "ok (exit $got): $*"
}

cd "$work"
git init --quiet --initial-branch=main .
git config user.email "verify@example.invalid"
git config user.name "Exit Code Check"
mkdir -p src/auth
echo "v1" > src/auth/middleware.ts
git add -A
git commit --quiet --no-gpg-sign -m "seed"

echo "== 2: no store yet =="
expect 2 "$VALIDWHILE" check

echo "== 0: a fresh, satisfied claim =="
"$VALIDWHILE" init >/dev/null
"$VALIDWHILE" add "Authentication uses JWT bearer tokens" --evidence 'src/auth/**' >/dev/null
expect 0 "$VALIDWHILE" check

echo "== 1: an uncommitted edit, seen only with --include-uncommitted =="
echo "v2" > src/auth/middleware.ts
expect 0 "$VALIDWHILE" check
expect 1 "$VALIDWHILE" check --include-uncommitted

echo "== 1: once committed, plain check sees it too =="
git add -A
git commit --quiet --no-gpg-sign -m "rework auth"
expect 1 "$VALIDWHILE" check

echo "== 0: after an explicit revalidate =="
"$VALIDWHILE" revalidate --all-stale >/dev/null
expect 0 "$VALIDWHILE" check

echo "== 0 by default, 1 under --strict, when a claim is merely suspect =="
"$VALIDWHILE" add "The pricing page lists three tiers" \
    --while url_etag \
    --param 'url=http://127.0.0.1:1/pricing' \
    --param 'etag="v1"' >/dev/null
expect 0 "$VALIDWHILE" check
expect 1 "$VALIDWHILE" check --strict

echo
echo "exit-code contract holds."
