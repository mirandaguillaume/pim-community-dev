"""Tests for the Bash PreToolUse hooks and their command parser.

Run from the repository root:  python3 -m unittest discover -s .claude/hooks/tests
Each hook is executed for real, with the JSON a Claude Code PreToolUse event sends on stdin.
"""
import json
import os
import subprocess
import sys
import unittest

HOOKS = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(HOOKS, "lib"))
from command import simple_commands  # noqa: E402

COMMIT_WITH_HEREDOC = """git add composer.lock && git commit -q -F - <<'EOF'
security(deps): bump Symfony

composer audit has failed on master every day.
composer.json files stayed behind; see the rulesets and /protection docs.
php is not run here.
EOF
git log --oneline -1"""


def run_hook(name, command):
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": HOOKS,
             "tool_input": {"command": command}}
    # A hook that times out does not block, so a slow hook is a failing hook: the timeout turns a
    # quadratic regex (a 300 KB command once took minutes) into an error instead of a hang.
    return subprocess.run([os.path.join(HOOKS, name)], input=json.dumps(event), timeout=10,
                          capture_output=True, text=True, env={**os.environ, "CLAUDE_PROJECT_DIR": HOOKS})


class SimpleCommandsTest(unittest.TestCase):
    def programs(self, command):
        return [c["program"] for c in simple_commands(command)]

    def test_heredoc_body_is_not_a_command(self):
        self.assertEqual(self.programs(COMMIT_WITH_HEREDOC), ["git", "git", "git"])

    def test_dash_heredoc_terminator_may_be_indented_with_tabs(self):
        self.assertEqual(self.programs("cat <<-END\n\tcomposer install\n\tEND\nls"), ["cat", "ls"])

    def test_command_substitution_and_operators_split_commands(self):
        self.assertEqual(self.programs('URL=$(gh pr create --base master) && echo "$URL" | tee x; ls'),
                         ["gh", "echo", "tee", "ls"])

    def test_environment_assignments_are_dropped(self):
        self.assertEqual(simple_commands("APP_ENV=test FOO=1 php -v")[0]["argv"], ["php", "-v"])

    def test_quoted_newlines_stay_inside_their_argument(self):
        commands = simple_commands('gh pr create --body "line one\ncomposer line two"')
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]["argv"][-1], "line one\ncomposer line two")

    def test_redirections_do_not_split(self):
        self.assertEqual(self.programs("docker-compose run php composer audit 2>&1 | tail -2"),
                         ["docker-compose", "tail"])


class EnforceDockerPhpTest(unittest.TestCase):
    def reminds(self, command):
        return "REMINDER" in run_hook("enforce-docker-php.sh", command).stdout

    def test_host_php_and_composer_get_the_reminder(self):
        for command in ["composer update symfony/routing", "cd /tmp && composer install",
                        "FOO=1 php bin/console cache:clear", "vendor/bin/phpunit -c .",
                        "ls && tools/php-cs-fixer fix"]:
            with self.subTest(command=command):
                self.assertTrue(self.reminds(command))

    def test_docker_and_prose_do_not(self):
        for command in ["docker-compose run --rm php composer update", COMMIT_WITH_HEREDOC,
                        'git commit -m "composer audit fixed"', "grep composer composer.json"]:
            with self.subTest(command=command):
                self.assertFalse(self.reminds(command))


class BlockProtectionBypassTest(unittest.TestCase):
    def blocked(self, command):
        result = run_hook("block-protection-bypass.sh", command)
        self.assertIn(result.returncode, (0, 2), result.stderr)
        return result.returncode == 2

    def test_writes_to_protection_or_rulesets_are_blocked(self):
        for command in [
            "gh api repos/o/r/rulesets/1 -X PUT --input rules.json",
            "gh api repos/o/r/rulesets/1 -f enforcement=active",  # -f implies POST: the old hook let it through
            "gh api --method DELETE repos/o/r/branches/master/protection",
            "gh api -X GET -X PUT repos/o/r/rulesets/1",  # repeated method: the last one wins
            "gh api graphql -f query='mutation { updateBranchProtectionRule(input: {}) { clientMutationId } }'",
            "curl -X DELETE https://api.github.com/repos/o/r/branches/master/protection",
            "curl -sXPUT https://api.github.com/repos/o/r/rulesets/1",  # bundled short options
            "curl -d '{}' https://api.github.com/repos/o/r/rulesets",
            "python3 -c 'import requests; requests.put(\"https://api.github.com/repos/o/r/rulesets/1\")'",
            # wrappers, substitutions and heredoc bodies hide what runs: anything not a known read blocks
            "env gh api repos/o/r/rulesets/1 -X PUT",
            "timeout 30 gh api repos/o/r/rulesets/1 -X PUT",
            'echo "$(gh api repos/o/r/rulesets/1 -X PUT)"',
            'bash -c "gh api repos/o/r/rulesets/1 -X PUT --input r.json"',
            "bash <<'EOF'\ngh api repos/o/r/rulesets/1 -X PUT\nEOF",
            "U=repos/o/r/rulesets/1 && gh api $U -X PUT",
            'gh api "repos/o/r/$NAME/rulesets"',  # a variable can change the target: not a known read
            'gh api repos/o/r/rule"sets"/1 -X PUT',  # quotes split the keyword in the raw text
            "gh api repos/o/r/rulesets/1#x -X PUT",  # bash keeps `1#x` as one word; shlex cut it there
            "wget --post-d='{}' https://api.github.com/repos/o/r/rulesets",  # abbreviated long option
            "curl -K req.cfg https://api.github.com/repos/o/r/rulesets",  # method hidden in a config file
            "gh api repos/o/r/rulesets/1 -H 'X-HTTP-Method-Override: PUT'",
            "ls  # rulesets",  # a keyword the parse cannot see is not a known read
            'gh api repos/o/r/rulesets/1 "#" -X PUT',  # a quoted "#" is no comment to bash
            # a quote-split keyword in a read offset the keyword a "#" cut from the PUT
            'gh api repos/o/r/rule"sets"; gh api -X PUT "#" repos/o/r/rulesets/1',
            'gh api repos/o/r/rule"sets"\n# rulesets',
            "gh() { command gh api -X PUT \"$@\"; }; gh api repos/o/r/rulesets/1",  # shadowed gh
            "GH_CONFIG_DIR=/tmp/x gh api repos/o/r/rulesets",
            "export PATH=/tmp/evil:$PATH; gh api repos/o/r/rulesets",
            # ~/.curlrc can set the method: curl is never a known read
            "curl -s https://api.github.com/repos/o/r/rulesets",
        ]:
            with self.subTest(command=command):
                self.assertTrue(self.blocked(command))

    def test_reads_are_allowed(self):
        for command in [
            "gh api repos/o/r/rulesets --jq '.[].name'",
            "gh api repos/o/r/rulesets -X GET",
            "gh api repos/o/r/branches/master/protection/enforce_admins --jq .enabled",
            "gh ruleset list",
            "gh api repos/o/r/rulesets | jq '.[].id' && gh pr list",
            # heredocs are stripped once: the second pass used to swallow every line after one
            "cat <<EOF\nhello\nEOF\ngh api repos/o/r/rulesets",
            # Pushes are GitHub's to refuse (legacy protection, enforce_admins): not this hook's job,
            # and its old regex blocked any command with "master" anywhere after "git push".
            "git push -u origin feature && gh pr create --base master --fill",
        ]:
            with self.subTest(command=command):
                self.assertFalse(self.blocked(command))

    def test_prose_mentioning_them_is_blocked_put_it_in_a_file(self):
        # Fail-closed trade-off: a heredoc body may feed a shell, so it is not exempt.
        self.assertTrue(self.blocked(COMMIT_WITH_HEREDOC))
        self.assertTrue(self.blocked('git commit -m "drop the rulesets note"'))
        self.assertFalse(self.blocked("git commit -F /tmp/message.txt"))

    def test_unparsable_command_mentioning_protection_fails_closed(self):
        self.assertTrue(self.blocked("gh api repos/o/r/rulesets/1 -X PUT 'unterminated"))

    def test_commands_beyond_the_argument_size_limit_are_still_judged(self):
        # The hook JSON used to go through argv: past 128 KiB python could not start and the hook let it pass.
        padding = "x" * 300_000
        self.assertTrue(self.blocked(f"gh api repos/o/r/rulesets/1 -X PUT -f note={padding}"))
        self.assertFalse(self.blocked(f"echo {padding} > /dev/null && gh api repos/o/r/rulesets"))


if __name__ == "__main__":
    unittest.main()
