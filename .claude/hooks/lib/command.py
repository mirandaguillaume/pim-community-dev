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


def split_heredocs(command: str):
    """Return (the command without heredoc bodies, the list of heredoc bodies)."""
    kept, bodies, body = [], [], []
    pending = []  # terminators still open, in order: (word, tabs_stripped)
    for line in command.split("\n"):
        if pending:
            word, dash = pending[0]
            if (line.lstrip("\t") if dash else line) == word:
                pending.pop(0)
                bodies.append("\n".join(body))
                body = []
            else:
                body.append(line)
            continue
        kept.append(line)
        pending.extend((m.group(3), m.group(1) == "-") for m in HEREDOC_START.finditer(line))
    if body:
        bodies.append("\n".join(body))  # unterminated heredoc: bash reads it to the end
    return "\n".join(kept), bodies


def strip_heredoc_bodies(command: str) -> str:
    return split_heredocs(command)[0]


def simple_commands(command: str):
    text = strip_heredoc_bodies(command).replace("\\\n", " ")
    # `<` and `>` are punctuation too, so that `2>&1` lexes as `2`, `>&`, `1` and its `&` is not
    # taken for the background operator.
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # No shlex comments: shlex cuts `a#b` at the `#`, bash does not. A word starting with `#`
    # starts a comment instead, handled below (a quoted "#x" is dropped too: callers that judge
    # safety count what the parse could not see).
    lexer.commenters = ""

    commands, argv, in_comment = [], [], False
    for token in list(lexer) + ["\n"]:
        if token not in SEPARATORS:
            in_comment = in_comment or token.startswith("#")
            if not in_comment:
                argv.append(token)
            continue
        if token == "\n":
            in_comment = False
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
