#!/usr/bin/env bash
# Hook: PreToolUse on Bash
# BLOCKS any attempt to change GitHub branch protection or rulesets. The decision, fail-closed, is
# in lib/protection_guard.py; the hook JSON goes on stdin (no argv size limit) and any status other
# than "allow" blocks, so a crash of the guard blocks too.
#
# Pushes to master/main are not checked here: GitHub refuses them itself (legacy branch protection
# with enforce_admins, a reviewed PR and ci-success required). The regex this hook used for them
# blocked any command with "master" anywhere after "git push", e.g. `... && gh pr create --base master`.

set -uo pipefail

status=0
PYTHONPATH="$(dirname "$0")/lib" python3 "$(dirname "$0")/lib/protection_guard.py" || status=$?

if [ "$status" -ne 0 ]; then
    [ "$status" -eq 2 ] || echo "BLOCKED: the branch-protection guard failed (status $status)." >&2
    exit 2
fi
exit 0
