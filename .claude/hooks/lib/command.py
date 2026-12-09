#!/usr/bin/env python3
"""Split the shell command of a Claude Code Bash hook into the simple commands it actually runs.

The PreToolUse hooks used to grep the raw command string, so a heredoc body was read as commands:
a commit message line starting with "composer" triggered the "use Docker for composer" reminder,
and a message mentioning "rulesets" could be blocked as a branch-protection change.

Reads the hook input JSON on stdin and prints a JSON list with one entry per simple command,
heredoc bodies removed and leading environment assignments (`FOO=bar cmd`) dropped:
    [{"program": "gh", "argv": ["gh", "api", "..."]}, ...]
Commands are split on `&&`, `||`, `|`, `;`, `&`, newlines and parentheses, so the inside of `$(...)`
is a command of its own. If the command cannot be tokenized (unbalanced quotes), prints
{"error": "..."}: each caller decides whether to fail open or closed.

Tests: python3 -m unittest discover -s .claude/hooks/tests
"""
import json
import re
import shlex
import sys

SEPARATORS = {"&&", "||", "|", "|&", ";", ";;", "&", "\n", "(", ")"}
HEREDOC_START = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def strip_heredoc_bodies(command: str) -> str:
    """Drop the body lines of every heredoc and keep the line that opens it."""
    kept = []
    pending = []  # terminators still open, in order: (word, tabs_stripped)
    for line in command.split("\n"):
        if pending:
            word, dash = pending[0]
            if (line.lstrip("\t") if dash else line) == word:
                pending.pop(0)
            continue
        kept.append(line)
        pending.extend((m.group(3), m.group(1) == "-") for m in HEREDOC_START.finditer(line))
    return "\n".join(kept)


def simple_commands(command: str):
    text = strip_heredoc_bodies(command).replace("\\\n", " ")
    # `<` and `>` are punctuation too, so that `2>&1` lexes as `2`, `>&`, `1` and its `&` is not
    # taken for the background operator.
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = "#"

    commands, argv = [], []
    for token in list(lexer) + ["\n"]:
        if token not in SEPARATORS:
            argv.append(token)
            continue
        while argv and ASSIGNMENT.match(argv[0]):
            argv.pop(0)
        if argv:
            commands.append({"program": argv[0], "argv": argv})
        argv = []
    return commands


def main():
    command = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    try:
        print(json.dumps(simple_commands(command)))
    except ValueError as error:  # shlex: "No closing quotation", "No escaped character"
        print(json.dumps({"error": str(error)}))


if __name__ == "__main__":
    main()
