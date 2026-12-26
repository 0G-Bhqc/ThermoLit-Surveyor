# Security policy

## Supported scope

ThermoLit-Surveyor can run as an offline agent, a CLI, or a FastAPI service. It
may handle literature metadata, API credentials, generated reports, and optional
server exports. The offline test path is the best-supported configuration;
production server deployment and credential management require separate review.

## Reporting a vulnerability

Do not disclose vulnerabilities, tokens, private literature collections, or
server configuration in a public issue. Use GitHub's private reporting channel:

https://github.com/0G-Bhqc/ThermoLit-Surveyor/security/advisories/new

If unavailable, open a minimal public issue requesting a private contact channel.

Include the affected commit, deployment mode, impact, and a reproduction with
synthetic data. Remove `SCIVERSE_TOKEN`, `DEEPSEEK_API_KEY`, `.env` contents,
and other secrets. Please allow time for investigation and remediation before
public disclosure; no formal response-time SLA is currently promised.
