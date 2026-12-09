#!/usr/bin/env python3
"""Decide whether a Bash command may change GitHub branch protection or rulesets.

Reads the PreToolUse hook JSON on stdin. Exit 2 = block, exit 0 = allow; the calling hook also blocks
on any other exit status, so a crash fails closed.

Fail-closed rule: block as soon as the raw command text mentions one of the KEYWORDS, unless EVERY
occurrence sits in a simple command recognised as a read: `gh api` / `curl` / `wget` with no method
other than GET, no field, body or data flag, and no `$` or backtick that could change the target, or
`gh ruleset` (list/view/check only). Anything else that carries a keyword blocks: a wrapper (`env`,
`sudo`, `xargs`), a script, a `$(...)` inside quotes, a heredoc body (which may be fed to a shell),
or plain prose such as a commit message. For prose, put the text in a file (`git commit -F`).
"""
import json
import re
import sys

from command import simple_commands

KEYWORDS = re.compile(r"rulesets?\b|enforce_admins|/protection|BranchProtection|RepositoryRuleset", re.I)


def options(args):
    """Yield (flag, value) pairs; expand single-dash bundles such as -sXPUT or -iX."""
    for i, arg in enumerate(args):
        following = args[i + 1] if i + 1 < len(args) else ""
        if arg.startswith("--"):
            name, _, value = arg.partition("=")
            yield name, value or following
        elif arg.startswith("-") and len(arg) > 1:
            for j, letter in enumerate(arg[1:], start=1):
                rest = arg[j + 1:]
                yield "-" + letter, rest or following
                if letter in "XdFfTo" and rest:
                    break  # the rest of the bundle is this option's value


def is_read(argv):
    program, args = argv[0], argv[1:]
    if any("$" in arg or "`" in arg for arg in args):
        return False
    flags = list(options(args))
    methods = {value.upper() for flag, value in flags if flag in ("-X", "--method", "--request")}
    if program == "gh":
        if args[:1] == ["ruleset"]:
            return True  # gh ruleset: list, view, check
        if args[:1] != ["api"] or args[1:2] == ["graphql"]:
            return False
        writes = {"-f", "-F", "--field", "--raw-field", "--input"}
    elif program == "curl":
        writes = {"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json",
                  "-F", "--form", "--form-string", "-T", "--upload-file"}
    elif program == "wget":
        writes = {"--post-data", "--post-file", "--body-data", "--body-file"}
    else:
        return False
    return methods <= {"GET"} and not any(flag in writes for flag, _ in flags)


def blocked(raw):
    total = len(KEYWORDS.findall(raw))
    if total == 0:
        return False
    try:
        commands = simple_commands(raw)
    except ValueError:
        return True
    accounted = 0
    for command in commands:
        found = len(KEYWORDS.findall(" ".join(command["argv"])))
        if found and not is_read(command["argv"]):
            return True
        accounted += found
    # An occurrence outside every parsed command (a heredoc body, an assignment) is not a known read.
    return accounted < total


def main():
    raw = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    if blocked(raw):
        print("BLOCKED: Modifying branch protections or rulesets is forbidden. If the command only "
              "mentions them in text (a commit message, a PR body), pass that text through a file.",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
