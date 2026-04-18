# docker-guard

[![CI](https://github.com/wrxck/docker-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/wrxck/docker-guard/actions/workflows/ci.yml)

Docker quality and safety enforcement for Claude Code sessions.

## What it checks

- **Dockerfile quality**: non-root USER, HEALTHCHECK, pinned base image tags, alpine/slim suggestions, apt-get best practices, npm ci over npm install, layer cache ordering
- **Compose validation**: healthcheck on services, restart policy, depends_on with condition, logging config, resource limits
- **Command blocking**: blanket docker compose down, docker stop/kill all containers, docker system prune without filters

## Installation

```
claude plugin marketplace add wrxck/claude-plugins
claude plugin install docker-guard@wrxck-claude-plugins
```
