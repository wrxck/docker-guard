#!/usr/bin/env python3
"""
Claude Code PostToolUse hook for Edit|Write.
Validates docker-compose files for:
- Missing healthcheck on services
- depends_on without condition: service_healthy
- Missing restart policy
- Missing logging configuration
- Missing resource limits for production services
"""

import json
import re
import sys
from pathlib import Path


def is_compose_file(file_path: str) -> bool:
    """check if file is a docker-compose file"""
    name = Path(file_path).name
    return bool(re.match(r'^(docker-)?compose.*\.ya?ml$', name))


def parse_services(content: str) -> dict[str, dict]:
    """basic YAML service block parser — extracts service names and their content blocks.
    not a full YAML parser, but sufficient for detecting presence of keys."""
    services = {}
    in_services = False
    current_service = None
    current_indent = 0
    service_lines = []

    for line in content.split('\n'):
        stripped = line.strip()

        # detect services: top-level key
        if re.match(r'^services\s*:', stripped):
            in_services = True
            continue

        if not in_services:
            continue

        # detect top-level key (not indented at services level) — end of services block
        if stripped and not line.startswith(' ') and not line.startswith('\t') and ':' in stripped:
            if current_service:
                services[current_service] = '\n'.join(service_lines)
            break

        # detect service name (indented once under services)
        service_match = re.match(r'^  (\w[\w.-]*)\s*:', line)
        if service_match and not stripped.startswith('#'):
            if current_service:
                services[current_service] = '\n'.join(service_lines)
            current_service = service_match.group(1)
            service_lines = [line]
            current_indent = len(line) - len(line.lstrip())
            continue

        if current_service:
            service_lines.append(line)

    # capture last service
    if current_service:
        services[current_service] = '\n'.join(service_lines)

    return services


def check_compose(content: str) -> list[str]:
    """check docker-compose for quality issues"""
    issues = []

    services = parse_services(content)

    if not services:
        return issues

    for name, block in services.items():
        # check for healthcheck
        if 'healthcheck:' not in block:
            issues.append(f'service "{name}": missing healthcheck — Docker cannot determine if the service is healthy')

        # check for restart policy
        if 'restart:' not in block and 'restart_policy:' not in block:
            issues.append(f'service "{name}": missing restart policy — add "restart: unless-stopped"')

        # check depends_on without condition
        depends_match = re.search(r'depends_on\s*:', block)
        if depends_match:
            # check if it's the simple list form (no condition)
            depends_section = block[depends_match.start():]
            # look for condition: service_healthy
            if 'condition:' not in depends_section.split('\n\n')[0]:
                # simple list form — no health condition
                if re.search(r'depends_on\s*:\s*\n\s+-\s', depends_section):
                    issues.append(f'service "{name}": depends_on without "condition: service_healthy" — service may start before dependency is ready')

        # check for logging config
        if 'logging:' not in block:
            issues.append(f'service "{name}": missing logging configuration — consider json-file driver with max-size 10m')

        # check for resource limits (deploy.resources.limits)
        if 'deploy:' not in block or 'limits:' not in block:
            # only flag if there's no mem_limit either (older compose format)
            if 'mem_limit:' not in block and 'memswap_limit:' not in block:
                issues.append(f'service "{name}": no resource limits — consider adding deploy.resources.limits')

    return issues


def main():
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_input = input_data.get('tool_input', {})
    file_path = tool_input.get('file_path', '')

    if not file_path or not is_compose_file(file_path):
        sys.exit(0)

    content = tool_input.get('new_string', '') or tool_input.get('content', '')
    if not content:
        sys.exit(0)

    issues = check_compose(content)

    if issues:
        lines = [f'docker-compose quality review for {Path(file_path).name}:']
        for issue in issues[:10]:
            lines.append(f'  - {issue}')
        if len(issues) > 10:
            lines.append(f'  ... and {len(issues) - 10} more issues')

        output = {
            'hookSpecificOutput': {
                'hookEventName': 'PostToolUse',
                'additionalContext': '\n'.join(lines),
            }
        }
        print(json.dumps(output))

    sys.exit(0)


if __name__ == '__main__':
    main()
