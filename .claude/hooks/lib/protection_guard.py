#!/usr/bin/env python3
"""Decide whether a Bash command may change GitHub branch protection or rulesets.

Reads the PreToolUse hook JSON on stdin. Exit 2 = block, exit 0 = allow; the calling hook also blocks
on any other exit status, so a crash fails closed.

Fail-closed rule: once a keyword appears, in the raw text or in a parsed argument (quotes removed),
the command is blocked unless EVERY occurrence sits in a recognised read:
- `gh api` whose every option is in the read allowlist (unknown or abbreviated options are not
  reads), with no method but GET, no `$` or backtick, no VAR= prefix and no comment cutting the line;
- `gh ruleset list|view|check`.
A line that also changes how later words run (an assignment, export, alias, a function definition,
eval, source...) is blocked outright. Heredoc bodies and $(...) / backticks are judged as commands.
curl and wget are never reads here: ~/.curlrc and ~/.wgetrc can change their method.
Prose naming these endpoints (a commit message, a PR body) is blocked: pass it through a file.

Scope: this catches a command that names these endpoints. It is not a sandbox: a script written
earlier and run without naming them escapes any keyword guard. The real control is the token's scope.
Pushes to master are left to GitHub, which refuses them (legacy protection with enforce_admins).
"""
import json
import re
import sys

from command import lex_commands, split_heredocs

KEYWORDS = re.compile(r"rulesets?\b|enforce_admins|/protection|BranchProtection|RepositoryRuleset", re.I)
SUBSTITUTION = re.compile(r"\$\(|`")
# The lookbehind starts a match only at the beginning of a word: without it, a long word made the
# search quadratic (300 KB took minutes, and a hook that times out does not block).
FUNCTION_DEFINITION = re.compile(r"(?<![\w.:-])[\w.:-]+\s*\(\s*\)|\bfunction\s+\S")
SHELL_STATE = {"export", "declare", "typeset", "readonly", "local", "alias", "unalias", "hash", "enable",
               "source", ".", "eval", "set", "setopt", "unsetopt", "shopt", "builtin", "trap", "unset"}

# gh api options allowed in a read: (without value, taking a value). Short ones may be bundled.
NO_VALUE = {"--paginate", "--slurp", "-i", "--include", "--silent", "--verbose"}
WITH_VALUE = {"-q", "--jq", "-t", "--template", "-H", "--header", "--hostname", "--cache", "-X", "--method"}


def read_options_ok(args):
    """True if every gh api option is allowed for a read and every method is GET."""
    i = 0
    while i < len(args):
        arg, pairs = args[i], []
        if arg.startswith("--"):
            name, eq, value = arg.partition("=")
            if name in WITH_VALUE and not eq:
                i += 1
                value = args[i] if i < len(args) else ""
            elif name not in NO_VALUE | WITH_VALUE:
                return False
            pairs.append((name, value))
        elif arg.startswith("-") and len(arg) > 1:
            bundle = ["-" + letter for letter in arg[1:]]
            for j, flag in enumerate(bundle):
                if flag in WITH_VALUE:
                    rest = "".join(f[1:] for f in bundle[j + 1:])
                    if not rest:
                        i += 1
                        rest = args[i] if i < len(args) else ""
                    pairs.append((flag, rest))
                    break
                if flag not in NO_VALUE:
                    return False
        for name, value in pairs:
            if name in ("-X", "--method") and value.upper() != "GET":
                return False
            if name in ("-H", "--header") and "override" in value.lower():
                return False  # X-HTTP-Method-Override
        i += 1
    return True


def is_read(command):
    argv = command["argv"]
    if command["assignments"] or command["comment"] or argv[:1] != ["gh"]:
        return False
    args = argv[1:]
    if any("$" in arg or "`" in arg for arg in args):
        return False
    if args[:1] == ["ruleset"]:
        return args[1:2] in (["list"], ["ls"], ["view"], ["check"])
    if args[:1] != ["api"] or args[1:2] == ["graphql"]:
        return False
    return read_options_ok(args[1:])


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
        commands = lex_commands(stripped, include_assignment_only=True)  # heredocs already gone
    except ValueError:
        return bool(KEYWORDS.search(stripped))
    words = [c["argv"] + c["assignments"] for c in commands]
    for tokens in words:
        for token in tokens:
            if SUBSTITUTION.search(token) and any(blocked(inner) for inner in substitutions(token)):
                return True
    counts = [len(KEYWORDS.findall(" ".join(tokens))) for tokens in words]
    raw_count = len(KEYWORDS.findall(stripped))
    if raw_count == 0 and not any(counts):
        return False
    if (FUNCTION_DEFINITION.search(stripped)
            or any(c["assignments"] or c["program"] in SHELL_STATE for c in commands)):
        return True  # the line changes how its own words run: nothing in it is a known read
    if any(c["comment"] for c in commands):
        # shlex cannot tell a quoted "#" from a comment, so what a comment cut is unknown. Comparing
        # keyword totals is not enough: a keyword split by quotes elsewhere offsets the one cut here.
        return True
    if any(found and not is_read(c) for c, found in zip(commands, counts)):
        return True
    # A keyword in the raw text that no parsed command carries (a comment, a word the parse cut)
    # is not a known read.
    return sum(counts) < raw_count


def main():
    raw = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    if blocked(raw):
        print("BLOCKED: Modifying branch protections or rulesets is forbidden. If the command only "
              "mentions them in text (a commit message, a PR body), pass that text through a file.",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
