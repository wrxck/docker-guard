#!/usr/bin/env python3
"""
Claude Code PostToolUse hook for Edit|Write|MultiEdit.
Validates Dockerfiles for quality and security:
- Non-root USER directive
- HEALTHCHECK instruction
- Pinned base image tags (no :latest)
- Alpine/slim suggestions for large base images
- apt-get --no-install-recommends
- Layer cache ordering (package.json before COPY . .)
- npm ci instead of npm install in production
"""

import json
import os
import re
import sys
from pathlib import Path


SLIM_ALTERNATIVES = {
    'node': 'node:{ver}-alpine',
    'python': 'python:{ver}-slim',
    'ruby': 'ruby:{ver}-slim',
    'golang': 'golang:{ver}-alpine',
    'php': 'php:{ver}-alpine',
    'openjdk': 'eclipse-temurin:{ver}-alpine',
    'ubuntu': 'debian:{ver}-slim or alpine',
    'debian': 'debian:{ver}-slim',
}

COPY_PACKAGE_RE = re.compile(
    r'^COPY\s+'
    r'(?:--\S+\s+)*'
    r'(?:\[[^\]]*?(?:package(?:[-.]lock)?\.json|yarn\.lock|pnpm-lock\.yaml)[^\]]*\]'
    r'|[^\n]*?(?:package\*?\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml))',
    re.IGNORECASE,
)
COPY_DOT_RE = re.compile(
    r'^COPY\s+(?:--\S+\s+)*(?:\[[^\]]*"\."[^\]]*\]|\.\s+\.)',
    re.IGNORECASE,
)


def is_dockerfile(file_path: str) -> bool:
    name = Path(file_path).name
    return name == 'Dockerfile' or name.startswith('Dockerfile.')


def _file_level_checks(content: str) -> list[str]:
    issues = []
    lines = content.strip().split('\n')

    has_user = False
    has_healthcheck = False
    has_copy_dot = False
    has_copy_package = False
    copy_dot_line = 0
    copy_package_line = 0
    is_multistage = content.count('FROM ') > 1

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        if stripped.startswith('#'):
            continue

        from_match = re.match(r'^FROM\s+(\S+)', stripped, re.IGNORECASE)
        if from_match:
            image = from_match.group(1)
            if image != 'scratch':
                if ':latest' in image:
                    issues.append(f'line {i}: using :latest tag - pin to a specific version for reproducible builds')
                elif ':' not in image and '@' not in image:
                    issues.append(f'line {i}: no version tag on {image} - pin to a specific version')

                base = image.split(':')[0].split('/')[-1]
                tag = image.split(':')[1] if ':' in image else ''
                if base in SLIM_ALTERNATIVES and not any(s in tag for s in ('alpine', 'slim', 'distroless', 'scratch')):
                    alt = SLIM_ALTERNATIVES[base].replace('{ver}', tag or 'VERSION')
                    issues.append(f'line {i}: consider smaller base image: {alt}')

        if re.match(r'^USER\s', stripped, re.IGNORECASE):
            has_user = True

        if re.match(r'^HEALTHCHECK\s', stripped, re.IGNORECASE):
            has_healthcheck = True

        if re.search(r'apt-get\s+install', stripped) and '--no-install-recommends' not in stripped:
            issues.append(f'line {i}: apt-get install without --no-install-recommends - adds unnecessary packages')

        if re.search(r'apt-get\s+install', stripped):
            run_block = stripped
            j = i - 1
            while j > 0 and lines[j - 1].strip().endswith('\\'):
                run_block = lines[j - 1].strip() + ' ' + run_block
                j -= 1
            k = i
            last = stripped
            while k < len(lines) and last.endswith('\\'):
                cont = lines[k].strip()
                run_block += ' ' + cont
                last = cont
                k += 1
            if 'rm -rf /var/lib/apt/lists' not in run_block:
                issues.append(f'line {i}: apt-get install without cleanup - add "rm -rf /var/lib/apt/lists/*" in same RUN')

        if COPY_PACKAGE_RE.match(stripped):
            has_copy_package = True
            copy_package_line = i
        if COPY_DOT_RE.match(stripped):
            has_copy_dot = True
            copy_dot_line = i

        if re.search(r'\bnpm\s+install\b', stripped) and 'npm ci' not in stripped:
            if is_multistage or re.search(r'NODE_ENV.*production', content):
                issues.append(f'line {i}: use "npm ci" instead of "npm install" for reproducible production builds')

    if has_copy_dot and has_copy_package and copy_dot_line < copy_package_line:
        issues.append(f'COPY . . (line {copy_dot_line}) before COPY package*.json (line {copy_package_line}) - busts Docker layer cache. Copy package files first, install deps, then copy source.')

    if not has_user:
        issues.append('no USER directive - container runs as root. Add a non-root user for security.')

    if not has_healthcheck:
        issues.append('no HEALTHCHECK instruction - Docker cannot determine container health.')

    return issues


def _line_level_checks(content: str) -> list[str]:
    issues = []
    lines = content.strip().split('\n')

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        if stripped.startswith('#'):
            continue

        from_match = re.match(r'^FROM\s+(\S+)', stripped, re.IGNORECASE)
        if from_match:
            image = from_match.group(1)
            if image != 'scratch':
                if ':latest' in image:
                    issues.append(f'line {i}: using :latest tag - pin to a specific version for reproducible builds')
                elif ':' not in image and '@' not in image:
                    issues.append(f'line {i}: no version tag on {image} - pin to a specific version')

        if re.search(r'apt-get\s+install', stripped) and '--no-install-recommends' not in stripped:
            issues.append(f'line {i}: apt-get install without --no-install-recommends - adds unnecessary packages')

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
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_input = input_data.get('tool_input', {})
    file_path = tool_input.get('file_path', '')

    if not file_path or not is_dockerfile(file_path):
        sys.exit(0)

    full_content = None
    if file_path and os.path.exists(file_path):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='replace') as fh:
                full_content = fh.read()
        except OSError:
            full_content = None

    fragment = _read_edits(tool_input)

    if full_content:
        issues = _file_level_checks(full_content)
        if fragment and fragment != full_content:
            frag_issues = _line_level_checks(fragment)
            for fi in frag_issues:
                if fi not in issues:
                    issues.append(fi)
    elif fragment:
        issues = _file_level_checks(fragment)
    else:
        sys.exit(0)

    if issues:
        out_lines = [f'Dockerfile quality review for {Path(file_path).name}:']
        for issue in issues[:8]:
            out_lines.append(f'  - {issue}')
        if len(issues) > 8:
            out_lines.append(f'  ... and {len(issues) - 8} more issues')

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
