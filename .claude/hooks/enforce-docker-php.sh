#!/usr/bin/env bash
# Hook: PreToolUse on Bash
# Reminds to run PHP and Composer in Docker: the host has PHP 8.1, the project pins PHP 8.4.
# Looks only at the commands the shell would run (lib/command.py): a heredoc body or a quoted
# commit message that mentions "composer" is not a command.

set -euo pipefail

COMMANDS=$(python3 "$(dirname "$0")/lib/command.py") || exit 0
PROGRAMS=$(jq -r 'if type == "array" then .[].program else empty end' <<<"$COMMANDS")

if grep -qxE 'php|composer|bin/console|vendor/bin/.+|tools/php-cs-fixer' <<<"$PROGRAMS"; then
    echo '{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"REMINDER: run PHP and Composer through Docker: docker-compose run --rm php php <command>, docker-compose run --rm php composer <command>. The host has PHP 8.1, the project needs 8.4."}}'
fi

exit 0
