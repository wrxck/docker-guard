#!/usr/bin/env python3
"""
Claude Code PreToolUse hook for Bash commands.
Blocks dangerous Docker commands that could affect multiple services
or production infrastructure without explicit targeting.
"""

import json
import re
import sys


def check_command(command: str) -> str | None:
    """check for dangerous docker commands.
    returns a reason string if blocked, None if safe."""

    # docker compose down without explicit service names
    # allowed: docker compose down <service>
    # blocked: docker compose down (no args, kills everything)
    if re.search(r'\bdocker\s+compose\s+down\s*$', command.strip()):
        return (
            'docker compose down without service names would stop ALL services. '
            'specify which services to stop, e.g. docker compose down <service>'
        )
    if re.search(r'\bdocker-compose\s+down\s*$', command.strip()):
        return (
            'docker-compose down without service names would stop ALL services. '
            'specify which services to stop, e.g. docker-compose down <service>'
        )

    # docker stop $(docker ps -q) — blanket stop all containers
    if re.search(r'\bdocker\s+stop\s+\$\(docker\s+ps', command):
        return (
            'docker stop $(docker ps ...) would stop ALL running containers. '
            'stop specific containers by name instead'
        )

    # docker kill $(docker ps -q) — same pattern
    if re.search(r'\bdocker\s+kill\s+\$\(docker\s+ps', command):
        return (
            'docker kill $(docker ps ...) would kill ALL running containers. '
            'kill specific containers by name instead'
        )

    # docker system prune without --filter
    if re.search(r'\bdocker\s+system\s+prune\b', command):
        if not re.search(r'--filter\b', command):
            return (
                'docker system prune without --filter removes all unused data. '
                'use --filter to limit scope, e.g. --filter "until=24h"'
            )

    return None


def check_warning(command: str) -> str | None:
    """check for commands that warrant a warning but not a block.
    returns a warning string or None."""

    # docker compose up --build for production
    if re.search(r'\bdocker\s+compose\s+up\b.*--build\b', command):
        return (
            'docker compose up --build will rebuild images — '
            'verify Dockerfile changes are intentional before proceeding'
        )

    # docker exec into database containers with destructive commands
    db_containers = ['postgres', 'mysql', 'redis', 'mongo', 'mariadb']
    if re.search(r'\bdocker\s+exec\b', command):
        for db in db_containers:
            if db in command.lower():
                destructive = ['DROP', 'DELETE', 'TRUNCATE', 'FLUSHALL', 'FLUSHDB', 'rm -rf']
                for d in destructive:
                    if d.lower() in command.lower():
                        return (
                            f'destructive command ({d}) inside {db} container — '
                            f'verify this is intentional'
                        )

    return None


def main():
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_input = input_data.get('tool_input', {})
    command = tool_input.get('command', '')

    if not command:
        sys.exit(0)

    reason = check_command(command)
    if reason:
        print("BLOCKED: docker safety guard", file=sys.stderr)
        print("", file=sys.stderr)
        print(f"  reason: {reason}", file=sys.stderr)
        print("", file=sys.stderr)
        print(f"  command: {command}", file=sys.stderr)
        print("", file=sys.stderr)
        print("if you genuinely need to run this, do it manually in the terminal.", file=sys.stderr)
        sys.exit(2)

    warning = check_warning(command)
    if warning:
        # warnings use additionalContext — non-blocking
        output = {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'additionalContext': f'docker safety warning: {warning}',
            }
        }
        print(json.dumps(output))

    sys.exit(0)


if __name__ == '__main__':
    main()
