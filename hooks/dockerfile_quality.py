#!/usr/bin/env python3
"""
Claude Code PostToolUse hook for Edit|Write.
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
import re
import sys
from pathlib import Path


# base images that have smaller alternatives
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


def is_dockerfile(file_path: str) -> bool:
    """check if file is a Dockerfile"""
    name = Path(file_path).name
    return name == 'Dockerfile' or name.startswith('Dockerfile.')


def check_dockerfile(content: str) -> list[str]:
    """check Dockerfile for quality issues"""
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

        # skip comments
        if stripped.startswith('#'):
            continue

        # check FROM for :latest or no tag
        from_match = re.match(r'^FROM\s+(\S+)', stripped, re.IGNORECASE)
        if from_match:
            image = from_match.group(1)
            # skip scratch and AS aliases
            if image != 'scratch':
                if ':latest' in image:
                    issues.append(f'line {i}: using :latest tag — pin to a specific version for reproducible builds')
                elif ':' not in image and '@' not in image:
                    issues.append(f'line {i}: no version tag on {image} — pin to a specific version')

                # check for large base images
                base = image.split(':')[0].split('/')[-1]
                tag = image.split(':')[1] if ':' in image else ''
                if base in SLIM_ALTERNATIVES and not any(s in tag for s in ('alpine', 'slim', 'distroless', 'scratch')):
                    alt = SLIM_ALTERNATIVES[base].replace('{ver}', tag or 'VERSION')
                    issues.append(f'line {i}: consider smaller base image: {alt}')

        # check for USER directive
        if re.match(r'^USER\s', stripped, re.IGNORECASE):
            has_user = True

        # check for HEALTHCHECK
        if re.match(r'^HEALTHCHECK\s', stripped, re.IGNORECASE):
            has_healthcheck = True

        # check for apt-get install without --no-install-recommends
        if re.search(r'apt-get\s+install', stripped) and '--no-install-recommends' not in stripped:
            issues.append(f'line {i}: apt-get install without --no-install-recommends — adds unnecessary packages')

        # check for missing apt cache cleanup in same RUN layer
        if re.search(r'apt-get\s+install', stripped):
            # look for rm in the same RUN command (could span lines with \)
            run_block = stripped
            j = i - 1
            while j > 0 and lines[j - 1].strip().endswith('\\'):
                run_block = lines[j - 1].strip() + ' ' + run_block
                j -= 1
            # look forward too
            k = i
            while k < len(lines) and stripped.endswith('\\'):
                stripped = lines[k].strip()
                run_block += ' ' + stripped
                k += 1
            if 'rm -rf /var/lib/apt/lists' not in run_block:
                issues.append(f'line {i}: apt-get install without cleanup — add "rm -rf /var/lib/apt/lists/*" in same RUN')

        # track COPY ordering
        if re.match(r'^COPY\s+package\*?\.json', stripped, re.IGNORECASE):
            has_copy_package = True
            copy_package_line = i
        if re.match(r'^COPY\s+\.\s+\.', stripped, re.IGNORECASE):
            has_copy_dot = True
            copy_dot_line = i

        # check for npm install instead of npm ci
        if re.search(r'\bnpm\s+install\b', stripped) and 'npm ci' not in stripped:
            # only flag if this looks like production (not dev setup)
            if is_multistage or re.search(r'NODE_ENV.*production', content):
                issues.append(f'line {i}: use "npm ci" instead of "npm install" for reproducible production builds')

    # check COPY ordering (package.json should come before COPY . .)
    if has_copy_dot and has_copy_package and copy_dot_line < copy_package_line:
        issues.append(f'COPY . . (line {copy_dot_line}) before COPY package*.json (line {copy_package_line}) — busts Docker layer cache. Copy package files first, install deps, then copy source.')

    if not has_user:
        issues.append('no USER directive — container runs as root. Add a non-root user for security.')

    if not has_healthcheck:
        issues.append('no HEALTHCHECK instruction — Docker cannot determine container health.')

    return issues


def main():
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_input = input_data.get('tool_input', {})
    file_path = tool_input.get('file_path', '')

    if not file_path or not is_dockerfile(file_path):
        sys.exit(0)

    content = tool_input.get('new_string', '') or tool_input.get('content', '')
    if not content:
        sys.exit(0)

    issues = check_dockerfile(content)

    if issues:
        lines = [f'Dockerfile quality review for {Path(file_path).name}:']
        for issue in issues[:8]:
            lines.append(f'  - {issue}')
        if len(issues) > 8:
            lines.append(f'  ... and {len(issues) - 8} more issues')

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
