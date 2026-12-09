#!/usr/bin/env python3
"""Decide whether a Bash command may change GitHub branch protection or rulesets.

Reads the PreToolUse hook JSON on stdin. Exit 2 = block, exit 0 = allow; the calling hook also blocks
on any other exit status, so a crash fails closed.

Fail-closed rule: block as soon as a keyword appears in the raw text or in any parsed argument
(quotes removed), unless EVERY occurrence sits in a simple command recognised as a read:
- `gh api`, `curl` or `wget` whose every option is in that tool's READ allowlist (an unknown,
  abbreviated or config-file option means "not a read"), with no method but GET, no `$` or backtick;
- `gh ruleset list|view|check`.
Heredoc bodies and `$(...)` / backticks inside arguments are judged as commands of their own.
Prose naming these endpoints (a commit message, a PR body) is therefore blocked: pass it through a file.

Scope: this stops an agent from changing protection by mistake or by a plain command. It cannot
out-parse bash; a deliberately obfuscated command is out of reach of any keyword guard. Pushes to
master are left to GitHub, which refuses them (legacy protection with enforce_admins).
"""
import json
import re
import sys

from command import simple_commands, split_heredocs

KEYWORDS = re.compile(r"rulesets?\b|enforce_admins|/protection|BranchProtection|RepositoryRuleset", re.I)
SUBSTITUTION = re.compile(r"\$\(|`")

# Options allowed in a read, per tool: (options without value, options taking a value).
# Short options are single letters, as they appear inside a bundle such as -sSL.
READ_OPTIONS = {
    "gh": ({"--paginate", "--slurp", "-i", "--include", "--silent", "--verbose"},
           {"-q", "--jq", "-t", "--template", "-H", "--header", "--hostname", "--cache", "-X", "--method"}),
    "curl": ({"-s", "--silent", "-S", "--show-error", "-L", "--location", "-f", "--fail", "-i", "--include",
              "-I", "--head", "-q", "--compressed", "-v", "--verbose", "-k", "--insecure", "-N", "--no-buffer"},
             {"-H", "--header", "-o", "--output", "-w", "--write-out", "-A", "--user-agent", "-m",
              "--max-time", "--connect-timeout", "--retry", "-u", "--user", "-X", "--request"}),
    "wget": ({"-q", "--quiet", "-nv", "--no-verbose", "-S", "--server-response", "--no-check-certificate"},
             {"-O", "--output-document", "--header", "-T", "--timeout", "-t", "--tries", "-U", "--user-agent"}),
}
METHOD_OPTIONS = {"-X", "--method", "--request"}


def read_options_ok(program, args):
    """True if every option is allowed for a read and every method is GET."""
    no_value, with_value = READ_OPTIONS[program]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        pairs = []
        if arg.startswith("--"):
            name, eq, value = arg.partition("=")
            if name in with_value and not eq:
                i += 1
                value = args[i] if i < len(args) else ""
            elif name not in no_value | with_value:
                return False
            pairs.append((name, value))
        elif arg.startswith("-") and len(arg) > 1:
            if program == "wget" and arg in no_value | with_value:  # wget's -nv is not a bundle
                bundle = [arg]
            else:
                bundle = ["-" + letter for letter in arg[1:]]
            for j, flag in enumerate(bundle):
                if flag in with_value:
                    rest = "".join(f[1:] for f in bundle[j + 1:])
                    if not rest:
                        i += 1
                        rest = args[i] if i < len(args) else ""
                    pairs.append((flag, rest))
                    break
                if flag not in no_value:
                    return False
        for name, value in pairs:
            if name in METHOD_OPTIONS and value.upper() != "GET":
                return False
            if name in ("-H", "--header") and "override" in value.lower():
                return False  # X-HTTP-Method-Override
        i += 1
    return True


def is_read(argv):
    program, args = argv[0], argv[1:]
    if any("$" in arg or "`" in arg for arg in args):
        return False
    if program == "gh" and args[:1] == ["ruleset"]:
        return args[1:2] in (["list"], ["ls"], ["view"], ["check"])
    if program == "gh":
        if args[:1] != ["api"] or args[1:2] == ["graphql"]:
            return False
        args = args[1:]
    if program not in READ_OPTIONS:
        return False
    return read_options_ok(program, args)


def substitutions(token):
    """The text of every $(...) and `...` inside a token, outermost first."""
    found, i = [], 0
    while i < len(token):
        if token.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(token) and depth:
                depth += {"(": 1, ")": -1}.get(token[j], 0)
                j += 1
            found.append(token[i + 2:j - 1])
            i = j
        elif token[i] == "`":
            j = token.find("`", i + 1)
            j = len(token) if j < 0 else j
            found.append(token[i + 1:j])
            i = j + 1
        else:
            i += 1
    return found


def blocked(raw):
    stripped, bodies = split_heredocs(raw)
    if any(blocked(body) for body in bodies):
        return True
    try:
        commands = simple_commands(stripped)
    except ValueError:
        return bool(KEYWORDS.search(stripped))
    accounted = 0
    for command in commands:
        for token in command["argv"]:
            if SUBSTITUTION.search(token) and any(blocked(inner) for inner in substitutions(token)):
                return True
        found = len(KEYWORDS.findall(" ".join(command["argv"])))
        if found and not is_read(command["argv"]):
            return True
        accounted += found
    # A keyword in the raw text that no parsed command carries (an assignment, a comment, a word
    # the parse cut) is not a known read.
    return accounted < len(KEYWORDS.findall(stripped))


def main():
    raw = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    if blocked(raw):
        print("BLOCKED: Modifying branch protections or rulesets is forbidden. If the command only "
              "mentions them in text (a commit message, a PR body), pass that text through a file.",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
