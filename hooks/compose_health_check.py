#!/usr/bin/env python3
"""
Claude Code PostToolUse hook for Edit|Write|MultiEdit.
Validates docker-compose files for:
- Missing healthcheck on services
- depends_on without condition: service_healthy
- Missing restart policy
- Missing logging configuration
- Missing resource limits for production services
"""

import json
import os
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None


def is_compose_file(file_path: str) -> bool:
    name = Path(file_path).name
    return bool(re.match(r'^(docker-)?compose.*\.ya?ml$', name))


def _iter_services(doc) -> dict:
    if not isinstance(doc, dict):
        return {}
    services = doc.get('services')
    if not isinstance(services, dict):
        return {}
    return services


def _has_key(mapping, key: str) -> bool:
    return isinstance(mapping, dict) and key in mapping


def _depends_missing_condition(service: dict) -> bool:
    deps = service.get('depends_on')
    if deps is None:
        return False
    if isinstance(deps, list):
        return len(deps) > 0
    if isinstance(deps, dict):
        for entry in deps.values():
            if not isinstance(entry, dict) or 'condition' not in entry:
                return True
    return False


def _has_resource_limits(service: dict) -> bool:
    if 'mem_limit' in service or 'memswap_limit' in service:
        return True
    deploy = service.get('deploy')
    if isinstance(deploy, dict):
        resources = deploy.get('resources')
        if isinstance(resources, dict):
            limits = resources.get('limits')
            if isinstance(limits, dict) and limits:
                return True
    return False


def check_compose_parsed(doc) -> list[str]:
    issues = []
    services = _iter_services(doc)
    if not services:
        return issues

    for name, service in services.items():
        if not isinstance(service, dict):
            continue

        if 'healthcheck' not in service:
            issues.append(f'service "{name}": missing healthcheck - Docker cannot determine if the service is healthy')

        if 'restart' not in service and 'restart_policy' not in service:
            issues.append(f'service "{name}": missing restart policy - add "restart: unless-stopped"')

        if _depends_missing_condition(service):
            issues.append(f'service "{name}": depends_on without "condition: service_healthy" - service may start before dependency is ready')

        if 'logging' not in service:
            issues.append(f'service "{name}": missing logging configuration - consider json-file driver with max-size 10m')

        if not _has_resource_limits(service):
            issues.append(f'service "{name}": no resource limits - consider adding deploy.resources.limits')

    return issues


def _read_edits(tool_input: dict) -> str:
    parts = []
    new_str = tool_input.get('new_string')
    if new_str:
        parts.append(new_str)
    content = tool_input.get('content')
    if content:
        parts.append(content)
    edits = tool_input.get('edits')
    if isinstance(edits, list):
        for edit in edits:
            ns = edit.get('new_string') if isinstance(edit, dict) else None
            if ns:
                parts.append(ns)
    return '\n'.join(parts)


def main():
    if yaml is None:
        print('compose_health_check: PyYAML not available, skipping', file=sys.stderr)
        sys.exit(0)

    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_input = input_data.get('tool_input', {})
    file_path = tool_input.get('file_path', '')

    if not file_path or not is_compose_file(file_path):
        sys.exit(0)

    source = None
    if file_path and os.path.exists(file_path):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='replace') as fh:
                source = fh.read()
        except OSError:
            source = None

    if source is None:
        source = _read_edits(tool_input)

    if not source:
        sys.exit(0)

    try:
        doc = yaml.safe_load(source)
    except yaml.YAMLError:
        sys.exit(0)

    issues = check_compose_parsed(doc)

    if issues:
        out_lines = [f'docker-compose quality review for {Path(file_path).name}:']
        for issue in issues[:10]:
            out_lines.append(f'  - {issue}')
        if len(issues) > 10:
            out_lines.append(f'  ... and {len(issues) - 10} more issues')

        output = {
            'hookSpecificOutput': {
                'hookEventName': 'PostToolUse',
                'additionalContext': '\n'.join(out_lines),
            }
        }
        print(json.dumps(output))

    sys.exit(0)


if __name__ == '__main__':
    main()
