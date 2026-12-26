# ThermoLit-Surveyor: Physics-Constrained Research-Loop Agent Framework

**English** | [中文文档](README_ZH.md)

[![CI](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml/badge.svg)](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml)
[![Docs](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/docs.yml/badge.svg)](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/docs.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python](https://img.shields.io/badge/Python-3.11%2B-green.svg)](https://www.python.org/)
[![Code of conduct](https://img.shields.io/badge/Code%20of%20Conduct-Contributor%20Covenant-ff69b4.svg)](.github/CODE_OF_CONDUCT.md)
[![Contributing](https://img.shields.io/badge/Contributing-Welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Security](https://img.shields.io/badge/Security-Policy-blue.svg)](SECURITY.md)

> **AI4S tool family / AI for Science 工具族**: this repo is part of a "deterministic
> verification" line — [fieldmate](https://github.com/0G-Bhqc/fieldmate) (physics
> guardrails for agents) · [ResidueTrace](https://github.com/0G-Bhqc/ResidueTrace)
> (evidence auditing) · [pfdenoise](https://github.com/0G-Bhqc/pfdenoise)
> (physics-prior denoising benchmark) · ThermoLit-Surveyor (this research-loop agent).

**ThermoLit-Surveyor** is a gap-driven, physics-constrained agent **framework covering the research loop after the survey**: literature survey → structured falsifiable hypotheses → experiment design → **deterministic verification of experimental results** → next-round gap targeting. Between every stage sits a **deterministic domain audit layer**: numbers are computed by code, traceable to a DOI, and testable offline. Domain knowledge is pluggable via `DomainProfile`; the first profile is **thermoelectric transport** (Seebeck / σ / κ / zT).

[Quickstart](#-quickstart-guide) · [Architecture](#-key-architecture--highlights) · [Tests](#-running-tests) · [Evaluation](eval/README.md) · [Roadmap](ROADMAP.md)

```mermaid
flowchart LR
    A[Search literature] --> B[Extract measurements]
    B --> C[Parse units and audit physics]
    C --> D[Identify gaps]
    D --> E[Targeted search]
    E --> F[Hypotheses and experiment design]
    F --> G[Verify measured results]
    G --> D
```

The audit computes `κ_e = L·σ·T`, `κ_l = κ_tot − κ_e`, and `zT_calc = S²σT/κ` from parsed measurements. Hypotheses carry SI variables and thresholds for programmatic verification after experiments. The current formal gold evaluation has a record awaiting review; see the [evaluation notes](eval/README.md).

> **适用边界 / Where it applies**: which research domains, task types and evidence types
> this workflow covers — and where it should NOT be used — see
> [Boundaries & Positioning](docs/boundaries.md)(适用边界与定位,含科研领域清单与真实案例).

---

## 🌟 Key Architecture & Highlights

1. **Deterministic Physics Audit Layer** (the core innovation):
   - Parses unit-bearing text (µV/K, S/cm, mΩ·cm, mW/cmK, ×10⁵ …) into SI values — pure functions, fully unit-tested.
   - Computes Wiedemann-Franz decoupling and zT consistency **in code, not in the prompt**; flags `κ_l < 0`, zT mismatch > 30%, sub-amorphous `κ_l`.
   - The synthesized report must treat the programmatically generated *Physics Audit Table* as the single source of numeric truth.

2. **Parser-Driven Gap Loop (2-Pass retrieval)**:
   - **Pass 1 (broad)**: semantic retrieval over 25M+ full-text passages via Sciverse API.
   - **Gap detection is data-driven**: missing parameters = fields whose unit parsing failed, not an LLM's self-assessment.
   - **Pass 2 (targeted)**: follow-up queries generated from the real gap list, closing the extract → parse → gap → retrieve → re-extract loop.

3. **Pluggable DomainProfile architecture**:
   - One profile = extraction schema + audit engine + audit-table renderer + gap hints + synthesis directives.
   - The LangGraph orchestration (`graph.py`) is domain-agnostic; adding a new domain (superconductors, batteries, catalysis) requires zero changes to the graph.

4. **Reliability as a feature**:
   - 30+ offline tests: the whole agent (graph, hypotheses, experiment plan included) runs end-to-end with a fake LLM/adapter — **no API keys needed**, CI-friendly.
   - Golden-set evaluation harness (field recall / numeric error / fabrication rate) in `eval/`.
   - Hypothesis verdicts (supported / refuted / inconclusive) are computed in code from canonical SI variables — never judged by the LLM.

---

## 📁 Repository Structure

```
├── src/thermolit/                      # Core package
│   ├── config.py                       # Env loading (python-dotenv) & tuning knobs
│   ├── json_utils.py                   # Fence-aware JSON extraction + retries
│   ├── schemas.py                      # Pydantic extraction contract (+ retry feedback)
│   ├── physics.py                      # Thermoelectric physics engine (units, WF decoupling, zT audit)
│   ├── hypothesis.py                   # Structured falsifiable hypotheses + deterministic verification
│   ├── doi.py                          # DOI registry validation (doi.org handle API)
│   ├── adapter.py                      # Sciverse API adapter (lazy client, retries, dedup)
│   ├── graph.py                        # Domain-agnostic LangGraph orchestration (10 nodes)
│   ├── export.py                       # Markdown report -> docx
│   ├── api.py                          # FastAPI service (POST /survey, GET /jobs)
│   ├── cli.py                          # `thermolit` CLI (--profile/--verify/--checkpoint/--export_docx)
│   └── profiles/                       # DomainProfile plugins
│       ├── base.py                     #   interface + generic behaviors
│       └── thermoelectric.py           #   first profile (transport decoupling loop)
├── tests/                              # Offline test suite (no API keys needed)
├── eval/                               # Golden-set evaluation + real-model smoke (--live/--replay)
├── .github/workflows/ci.yml            # CI: lint + offline tests (py3.11/3.12)
├── pyproject.toml                      # Packaging + console script + extras (server/export/checkpoint)
├── Dockerfile                          # docker run -> FastAPI service
├── ROADMAP.md / CHANGELOG.md / CONTRIBUTING.md
├── run_survey.py / test_agent.py       # Thin compatibility entry points
└── .env.example                        # Credentials template (auto-loaded from .env)
```

Serve it as an API:

```bash
pip install ".[server]"
uvicorn thermolit.api:app --port 8000          # or: docker build -t thermolit . && docker run -p 8000:8000 thermolit
curl -X POST localhost:8000/survey -H "content-type: application/json" -d '{"query": "PbTe zT decoupling"}'
```

---

## 🚀 Quickstart Guide

### 1. Installation

Ensure Python 3.11+ is installed, then clone the repository and install:

```bash
git clone https://github.com/0G-Bhqc/ThermoLit-Surveyor.git
cd ThermoLit-Surveyor
pip install -e ".[dev]"       # editable; on Windows with non-ASCII paths use: pip install ".[dev]"
python -m unittest discover -s tests -v   # offline test suite, no API keys needed
```

> **Dependency source of truth**: `pyproject.toml` declares dependencies and extras and is what
> every automated path actually uses — CI (`pip install -e ".[dev,export,server,checkpoint]"`),
> the `Dockerfile` (`pip install ".[server,export,checkpoint]"`) and all docs. `requirements.txt`
> is only a compatibility shim (a single `.` line) for people who type
> `pip install -r requirements.txt`; it carries no pins of its own. `uv.lock` is the uv-resolved
> lockfile (editable source `.`, same pins as `pyproject.toml`) committed for reproducible
> resolution, but no CI job, Docker build or doc reads it today. If the three ever disagree,
> `pyproject.toml` wins and the lock is regenerated with `uv lock`.

### 2. Environment Credentials Setup

Copy `.env.example` to `.env` (auto-loaded via python-dotenv) or export environment variables directly:

```bash
# On Linux/macOS
export SCIVERSE_TOKEN="your_sciverse_token_here"
export DEEPSEEK_API_KEY="your_deepseek_api_key_here"

# On Windows (PowerShell)
$env:SCIVERSE_TOKEN="your_sciverse_token_here"
$env:DEEPSEEK_API_KEY="your_deepseek_api_key_here"
```

> **Note**: Obtain your Sciverse Token from [sciverse.opendatalab.com](https://sciverse.opendatalab.com) and DeepSeek API Key from [platform.deepseek.com](https://platform.deepseek.com). Any OpenAI-compatible endpoint works via `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL`.

### 3. Run Literature Survey Agent

Execute the default survey pipeline (thermoelectric profile, Bi2Te3 by default):

```bash
thermolit                                  # or: python run_survey.py
```

Run a custom material query:

```bash
thermolit --query "PbTe thermoelectric lattice thermal conductivity phonon scattering" \
          --output_report "pbte_survey_report.md"
```

As a Python library:

```python
from thermolit import run_agent, evaluate_hypotheses, THERMOELECTRIC_PROFILE

state = run_agent("PbTe thermoelectric zT decoupling", profile=THERMOELECTRIC_PROFILE)
print(state["audit_table_md"])      # deterministically computed audit table
print(state["hypotheses"])          # structured falsifiable hypotheses (SI vars + thresholds)
print(state["experiment_plan"])     # experiment matrix, targets = canonical variables
print(state["deep_gap_report"])     # grounded survey report

# After the lab runs: verify measured results (SI) programmatically
verdicts = evaluate_hypotheses(state["hypotheses"], {
    "S": -1.8e-4, "sigma": 1.2e5, "kappa": 1.3, "T_K": 350})
# -> [{"id": "H1", "status": "supported" | "refuted" | "inconclusive", ...}]
```

Or from the command line (verification mode, no survey run):

```bash
thermolit --verify results.json            # results.json: {"measurements": {"S": ..., "sigma": ...}}
# prints per-hypothesis verdicts + refluxes missing variables into next-round gap queries
```

---

## 🆕 What's New

**Latest release: 0.6.1** (`pyproject.toml`). Version history has a single source of truth —
[CHANGELOG.md](CHANGELOG.md) (Keep a Changelog, 0.6.1 → 0.1.0). This README deliberately keeps
no per-version notes of its own, so it cannot drift from the changelog again.

Coarse pointers only (details, dates and test counts live in the changelog):

- **0.6.x** — real-world calibration: async-compatible Sciverse adapter, Crossref title→DOI
  resolution, per-field temperature awareness, cited-excerpt containment checks, numeric-density
  retrieval ranking.
- **0.3.0** — the research loop after the survey: `hypothesize` → `design_experiments` →
  deterministic `thermolit --verify` (workflow 8 → 10 nodes).
- **0.2.0** — deterministic physics audit engine, `DomainProfile` plugins, data-driven gap retrieval.

Workflow: pass1_search → pass1_extract → **pass1_audit** → query_refine → pass2_search → pass2_extract → **pass2_audit** → **hypothesize** → **design_experiments** → synthesize
(then, after the lab runs: `thermolit --verify` closes the loop)

---

## 🧪 Running Tests

Unit and offline end-to-end tests need no API keys; real-API integration tests run
automatically when `SCIVERSE_TOKEN` is configured:

```bash
python -m unittest discover -s tests -v    # or: python test_agent.py
```

On 2026-11-12, the local Python 3.12 run completed 137 tests: 136 passed and
the real API integration test was skipped because `SCIVERSE_TOKEN` was not
configured. The historical formal gold file currently fails validation because
one record remains under review; see [evaluation notes](eval/README.md).

On 2026-12-05, the local Python 3.12 run (`unittest discover -s tests`,
Windows, fresh venv with `.[dev,export,server,checkpoint]` deps) completed
140 tests: 138 passed, 1 error and 1 skipped. The single error is
`test_cache_ui.test_corrupt_entry_is_removed_and_treated_as_miss`, which does
not close its sqlite connection, so the Windows-only `TemporaryDirectory`
cleanup fails with `PermissionError` (WinError 32); the suite passes on the
Linux CI. The real API integration test was skipped for lack of
`SCIVERSE_TOKEN`. `ruff check src tests eval` passed with no findings.

---

## Community and support

- Bugs, feature proposals, and usage questions: [GitHub Issues](https://github.com/0G-Bhqc/ThermoLit-Surveyor/issues)
- Development setup, test expectations, and PR structure: [CONTRIBUTING.md](CONTRIBUTING.md)
- Private vulnerability reports: [SECURITY.md](SECURITY.md)
- Community behavior: [CODE_OF_CONDUCT.md](.github/CODE_OF_CONDUCT.md)
- Never post API tokens, private literature collections, or sensitive server configuration in public issues.

## 📜 License

This project is licensed under the [Apache-2.0 License](LICENSE).
