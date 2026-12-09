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
    """The simple commands of a full command line, heredoc bodies removed."""
    return lex_commands(strip_heredoc_bodies(command))


def lex_commands(text: str, include_assignment_only: bool = False):
    """Split text that has NO heredoc body left into simple commands.

    Each is {"program", "argv", "assignments", "comment"}: `assignments` are the leading VAR=value
    words, `comment` says a word starting with `#` cut the rest of the line. shlex cannot tell a
    quoted "#" from a real comment, so callers that judge safety must not trust a command whose
    `comment` is true. With include_assignment_only, a statement made only of assignments or of a
    comment is kept, with an empty program.
    """
    text = text.replace("\\\n", " ")
    # `<` and `>` are punctuation too, so that `2>&1` lexes as `2`, `>&`, `1` and its `&` is not
    # taken for the background operator.
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # No shlex comments: shlex cuts `a#b` at the `#`, bash does not.
    lexer.commenters = ""

    commands, argv, in_comment, commented = [], [], False, False
    for token in list(lexer) + ["\n"]:
        if token not in SEPARATORS:
            if not in_comment and token.startswith("#"):
                in_comment = commented = True
            if not in_comment:
                argv.append(token)
            continue
        if token == "\n":
            in_comment = False
        assignments = []
        while argv and ASSIGNMENT.match(argv[0]):
            assignments.append(argv.pop(0))
        if argv or ((assignments or commented) and include_assignment_only):
            commands.append({"program": argv[0] if argv else "", "argv": argv,
                             "assignments": assignments, "comment": commented})
        argv, commented = [], False
    return commands


def main():
    command = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    try:
        print(json.dumps(simple_commands(command)))
    except ValueError as error:  # shlex: "No closing quotation", "No escaped character"
        print(json.dumps({"error": str(error)}))


if __name__ == "__main__":
    main()
