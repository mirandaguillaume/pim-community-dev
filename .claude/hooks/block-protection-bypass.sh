#!/usr/bin/env bash
# Hook: PreToolUse on Bash
# BLOCKS any attempt to change GitHub branch protection or rulesets (gh api, curl, wget, scripts).
#
# Pushes to master/main are not checked here: GitHub refuses them itself (legacy branch protection
# with enforce_admins, a reviewed PR and ci-success required). The regex this hook used for them
# blocked any command with "master" anywhere after "git push", e.g. `... && gh pr create --base master`.

set -euo pipefail

INPUT=$(cat)
LIB="$(dirname "$0")/lib"

python3 - "$LIB" "$INPUT" <<'PY'
import json
import re
import sys

sys.path.insert(0, sys.argv[1])
from command import simple_commands

KEYWORDS = re.compile(r"rulesets|enforce_admins|/protection", re.I)
SHELLS = {"bash", "sh", "zsh"}
SCRIPTING = {"python", "python3", "node", "ruby", "perl", "php", "http", "https", "xh"}


def method_of(args, flags):
    for i, arg in enumerate(args):
        for flag in flags:
            if arg == flag and i + 1 < len(args):
                return args[i + 1].upper()
            if flag.startswith("--") and arg.startswith(flag + "="):
                return arg.split("=", 1)[1].upper()
            if not flag.startswith("--") and arg.startswith(flag) and len(arg) > len(flag):
                return arg[len(flag):].upper()
    return None


def has_any(args, flags):
    return any(arg == f or arg.startswith(f + "=") or (not f.startswith("--") and arg.startswith(f))
               for arg in args for f in flags)


def is_write(argv):
    program, args = argv[0].rsplit("/", 1)[-1], argv[1:]
    if program == "gh":
        if args[:1] != ["api"]:
            return False  # `gh ruleset` only lists, views and checks
        method = method_of(args, ["-X", "--method"])
        if method:
            return method != "GET"
        # gh api switches to POST as soon as a field or a body is given
        return has_any(args, ["-f", "-F", "--field", "--raw-field", "--input"])
    if program == "curl":
        method = method_of(args, ["-X", "--request"])
        if method:
            return method != "GET"
        return has_any(args, ["-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
                              "--json", "-F", "--form", "-T", "--upload-file"])
    if program == "wget":
        method = method_of(args, ["--method"])
        return (method is not None and method != "GET") or has_any(
            args, ["--post-data", "--post-file", "--body-data", "--body-file"])
    return program in SCRIPTING  # a script that names these endpoints: assume it writes


def blocked(commands):
    for command in commands:
        argv = command["argv"]
        if argv[0] in SHELLS and "-c" in argv[1:-1]:
            if blocked(simple_commands(argv[argv.index("-c") + 1])):
                return True
        elif KEYWORDS.search(" ".join(argv)) and is_write(argv):
            return True
    return False


raw = (json.loads(sys.argv[2]).get("tool_input") or {}).get("command") or ""
try:
    decision = blocked(simple_commands(raw))
except ValueError:
    decision = bool(KEYWORDS.search(raw))  # cannot tell what runs: fail closed if it mentions them

if decision:
    print("BLOCKED: Modifying branch protections or rulesets is forbidden.", file=sys.stderr)
    sys.exit(2)
PY
