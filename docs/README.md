# Revlyra documentation

Start here depending on what you need.

## Getting started

- [Quickstart](QUICKSTART.md) — install, initialize, score a review, run the console.
- [Architecture](ARCHITECTURE.md) — pipeline, stores, jobs, extensibility.
- [Engine and model](ENGINE.md) — features, ensemble, calibration, conformal risk control, triage, drift.

## Reference

- [Detector catalog](DETECTORS.md) — all 50 reason codes, triggers, thresholds.
- [HTTP API](API.md) — Node API endpoints, schemas, errors.
- [Source adapters](ADAPTERS.md) — files, SQLite, Postgres, MySQL, MongoDB, REST.
- [Tuning](TUNING.md) — policies, thresholds, calibration, queue triage, drift.
- [Deployment](DEPLOYMENT.md) — Docker, Postgres, workers, health checks.

## Trust and compliance

- [Security](SECURITY.md) — controls and secure deployment.
- [Threat model](THREAT-MODEL.md) — adversaries and mitigations.
- [Privacy](PRIVACY.md) — identifiers, minimization, retention.
- [Compliance](COMPLIANCE.md) — FTC 16 CFR §465, EU DSA, UK DMCCA.
- [Limitations](LIMITATIONS.md) — what the engine cannot do.

## Project

- [Contributing](../CONTRIBUTING.md) — ground rules, tests, reason-code stability.
- [Changelog](../CHANGELOG.md) — release history.
- [Backend guide](../backend/README.md) — Python service, model artifacts, console.
- [Cross-runtime parity harness](../research/parity/README.md) — TS/Python score parity.
- [Research basis](ENGINE.md#research-basis) — papers and reports behind the design.
