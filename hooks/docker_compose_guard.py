#!/usr/bin/env python3
"""
Claude Code PreToolUse hook for Bash commands.
Blocks dangerous Docker commands that could affect multiple services
or production infrastructure without explicit targeting.
"""

import json
import re
import sys


COMPOSE_DOWN_RE = re.compile(r'\bdocker(?:-|\s+)compose\s+down\b(.*)$')
DOCKER_PS_SUBSHELL_RE = re.compile(
    r'\bdocker\s+(?:stop|kill|rm)\b[^;&|]*\$\([^)]*\bdocker\s+ps\b'
)
DOCKER_PS_BACKTICK_RE = re.compile(
    r'\bdocker\s+(?:stop|kill|rm)\b[^;&|]*`[^`]*\bdocker\s+ps\b[^`]*`'
)
DOCKER_PS_XARGS_RE = re.compile(
    r'\bdocker\s+ps\b[^|]*\|\s*xargs\s+(?:-\S+\s+)*docker\s+(?:stop|kill|rm)\b'
)
DOCKER_RM_SHORT_VOLUME_RE = re.compile(
    r'\bdocker\s+rm\b[^;&|]*(?:^|\s)-\w*v\w*\b'
)
DOCKER_RM_LONG_VOLUME_RE = re.compile(
    r'\bdocker\s+rm\b[^;&|]*\s--volumes\b'
)
DOCKER_SYSTEM_PRUNE_RE = re.compile(r'\bdocker\s+system\s+prune\b')
FILTER_VALUE_RE = re.compile(r'--filter[=\s]+["\']?([^"\'\s]+)["\']?')
TRIVIAL_FILTERS = {'label=keep=false', 'label=preserve=false'}


def _compose_down_flags(rest: str) -> list[str]:
    """tokenise the part of the command after 'docker compose down'."""
    tokens = []
    for part in re.split(r'[;&|]', rest, maxsplit=1)[0].split():
        tokens.append(part)
    return tokens


def _has_volumes_flag(tokens: list[str]) -> bool:
    for tok in tokens:
        if tok == '--volumes' or tok.startswith('--volumes='):
            return True
        if tok.startswith('-') and not tok.startswith('--') and 'v' in tok[1:]:
            return True
    return False


FLAGS_WITH_VALUE = {'-t', '--timeout', '--rmi'}


def _has_named_service(tokens: list[str]) -> bool:
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if tok in FLAGS_WITH_VALUE:
            skip_next = True
            continue
        if tok.startswith('--') and '=' in tok:
            continue
        if tok.startswith('-'):
            continue
        return True
    return False


def check_command(command: str) -> str | None:
    """check for dangerous docker commands.
    returns a reason string if blocked, None if safe."""

    stripped_cmd = command.strip()

    m = COMPOSE_DOWN_RE.search(stripped_cmd)
    if m:
        rest = m.group(1)
        tokens = _compose_down_flags(rest)
        if _has_volumes_flag(tokens):
            return (
                'docker compose down with -v/--volumes will DELETE named volumes. '
                'remove the volumes flag, or target specific volumes manually'
            )
        if not _has_named_service(tokens):
            return (
                'docker compose down without service names would stop ALL services. '
                'specify which services to stop, e.g. docker compose down <service>'
            )

    if DOCKER_PS_SUBSHELL_RE.search(stripped_cmd):
        return (
            'docker stop/kill/rm with $(docker ps ...) would affect ALL running containers. '
            'target specific containers by name instead'
        )

    if DOCKER_PS_BACKTICK_RE.search(stripped_cmd):
        return (
            'docker stop/kill/rm with `docker ps ...` would affect ALL running containers. '
            'target specific containers by name instead'
        )

    if DOCKER_PS_XARGS_RE.search(stripped_cmd):
        return (
            'piping docker ps into xargs docker stop/kill/rm would affect ALL running containers. '
            'target specific containers by name instead'
        )

    if DOCKER_RM_SHORT_VOLUME_RE.search(stripped_cmd) or DOCKER_RM_LONG_VOLUME_RE.search(stripped_cmd):
        return (
            'docker rm with -v/--volumes will DELETE the container\'s volumes. '
            'omit the volumes flag unless you intend to destroy data'
        )

    if DOCKER_SYSTEM_PRUNE_RE.search(stripped_cmd):
        filter_match = FILTER_VALUE_RE.search(stripped_cmd)
        if not filter_match:
            return (
                'docker system prune without --filter removes all unused data. '
                'use --filter to limit scope, e.g. --filter "until=24h"'
            )
        value = filter_match.group(1).lower()
        if value in TRIVIAL_FILTERS:
            return (
                f'docker system prune --filter {value} is effectively unfiltered. '
                'provide a meaningful filter such as until=24h'
            )

    return None


def check_warning(command: str) -> str | None:
    """check for commands that warrant a warning but not a block."""

    if re.search(r'\bdocker\s+compose\s+up\b.*--build\b', command):
        return (
            'docker compose up --build will rebuild images — '
            'verify Dockerfile changes are intentional before proceeding'
        )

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
    except json.JSONDecodeError as exc:
        print(f"BLOCKED: docker safety guard could not parse hook input: {exc}", file=sys.stderr)
        sys.exit(2)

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
