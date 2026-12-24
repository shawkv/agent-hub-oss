# agent-hub

> A private-first AI development operations hub — a **knowledge hub**, **four gate pipelines** (`bugfix-agent` / `story-agent` / `release-agent` / `qa-agent`) on a shared resilient kernel (`engines/core/`), and **one-source sync** of rules/skills across AI coding agents.

English | [中文说明](README.zh-CN.md)

---

## What it is

agent-hub turns "working with AI coding agents" into a system with enforced quality gates instead of ad-hoc prompting. It grew out of a local AI knowledge base and now consists of three modules:

| Module | What it does |
|---|---|
| **Knowledge hub** | Single source of truth for project context, domain knowledge, incident retrospectives (lessons), templates — loaded on demand by any AI client. |
| **Gate pipelines** | Four production engines built on a shared resilient kernel (`engines/core/`): **bugfix-agent** (P0→P9 bug ticket → root cause → minimal fix → verified → scored ≥95 → MR), **story-agent** (S0→S3 PRD → source-anchored clauses → review → signed-off development contract), **release-agent** (R0→R7 version bump → 4D build checks → unique sha256 anti-mixup → staged rollout), and **qa-agent** (T0→T8 fail-closed automated QA: O1–O6 static blind-spot hunters, out-of-repo `mitmproxy` mock triage, SHA256 evidence & DingTalk writeback guards, iOS simulator automation with crash/assertion checks & `ios-cleanup`, 24/24 Canary gate). |
| **One Hub sync** | Rules / skills / MCP / memory live in one truth source (`hub/`) and are synced into Kimi CLI, Codex, Claude, Cursor, Qoder, etc. with a single script and drift checks. |

Core principle: **routing and verdicts are code, never the model.** LLMs only produce structured analysis; gates, scoring caps, and progression guards are deterministic checks. Human approval gates are `interrupt()` points in a LangGraph state machine — they cannot be skipped.

## Architecture

![agent-hub Overall Architecture](./docs/diagrams/agent_hub_overview.svg)

Full diagrams and mechanism deep-dive (7 architecture figures, trust-level ladder, metrics loop): **[docs/architecture.md](docs/architecture.md)** (Chinese).

## The two pipelines

| | bugfix-gate | story-gate |
|---|---|---|
| Input | Bug ticket (TAPD) | PRD / one-liner + UI design |
| Flow | Intake → triage → root cause → classify → fix audit → verify → score → review → MR/release | Intake → clause baseline → review pack → feature baseline → implement → self-test → UI check → case audit → score → deliver |
| Human gates | ① plan/direction ② write ops ③ submit | ① clause baseline ② **feature baseline = the only green light to code** ③ submit (planned) |
| Anti-hallucination | Data-contract verification, evidence ledger | Source-anchored clauses (anchor must hit original text or the clause is rejected) |
| Engine | LangGraph state machine + verifier subgraph | Sister engine (same skeleton) |

Both engines keep an evidence ledger per run (`stages.md`, artifacts, replay fixtures) — **no record, no happen**.

Android verification backends are pluggable and judged by code, never by the model: `adb` step-runner · `agentest` (accessibility tree) · `e2e` (agent explores once, then replays without model calls) · `e2e-pool` (regression asset pool selected by changed-file touchpoints). See `engines/bugfix-agent/README.md` and `pipeline/e2e-assets/README.md`.

## Repository layout

Modular layout (restructured 2026-10; legacy numbered paths kept as compatibility symlinks):

```
docs/         mechanism manuals, architecture deep-dive & debug mock protocol
engines/      core (shared guards/LLM failover/risk policy/verify contract) · bugfix-agent · story-agent · release-agent · qa-agent
pipeline/     gate-check, device verification and the e2e regression asset pool (with testkit & long-lang-ui)
hub/          One Hub: rules/skills/MCP/memory/RAG truth source + sync tooling
standards/    branch / merge / MR standards
skills/       SOPs        prompts/   delegation & review prompts
adapters/     per-client adapters        templates/  run/ledger/submission templates
knowledge/    domain knowledge (public-gradable parts)
workspace/    navigation & indexes
tools/        verify-hub.sh (unified gate) · check_graphs.py (static audit) · scrub-check · export-oss.sh
private/      git-ignored operational layer: profile · projects · lessons · reports (never published)
```

> `private/` is the company-data half of this repo and is excluded from git and from every export. The public open-source edition is produced by `tools/export-oss.sh` with a fresh git history.

## Quickstart

**Bug pipeline** (ticket in, verified fix out):

```bash
cd engines/bugfix-agent
.venv/bin/python -m src.pipeline.run --ticket <TAPD_ID>          # runs to a human gate, exit 30
.venv/bin/python -m src.pipeline.run --resume <run_id> --answer '<JSON>'
.venv/bin/python -m src.pipeline.run --replay replays/1081242.json   # offline acceptance
```

**Story pipeline** (PRD in, signed-off development contract out):

```bash
cd engines/story-agent
.venv/bin/python -m src.pipeline.run --story <STORY_ID> --repo <repo> --platform android
.venv/bin/python -m src.pipeline.run --replay replays/story-A-demo.json
```

**Release pipeline** (version bump, 4D build checks, sha256 anti-mixup & staged upload):

```bash
cd engines/release-agent
.venv/bin/python -m src.pipeline.run --app shareapp-intl --lines ub,eco --type weekly
.venv/bin/python -m src.pipeline.run --replay replays/release-ub-eco-demo.json
```

**QA automation engine** (static hunters, mock triage, Canary gate & iOS cleanup):

```bash
cd engines/qa-agent
python3 -m src.cli canary                                         # 24/24 historical defect benchmark
python3 -m unittest tests/test_qa_agent.py -v                     # 18 fail-closed unit tests
scripts/ios-sim.sh ios-cleanup --keep-apps 2 --keep-logs-days 7   # dry-run temp artifact cleanup
```

**Hub sync** (one truth source → all AI clients):

```bash
hub/sync-ai-tools.sh --apply   # sync rules/skills to every client
hub/sync-ai-tools.sh --check   # drift check (must be green)
```

**Unified regression & architecture gate** (static graph integrity + shared core + all 3 engines + TypeScript typecheck):

```bash
bash tools/verify-hub.sh
```

## Docs

- [docs/architecture.md](docs/architecture.md) — full mechanism docs (Chinese): layered loading, SVG architecture diagrams, trust levels TL0–TL4, metrics loop, maintenance & cross-project reuse guides.
- [engines/qa-agent/README.md](engines/qa-agent/README.md) — QA-Master automated testing engine (O1–O6 hunters, out-of-repo mock triage, evidence manifests, DingTalk writeback guard, iOS simulator automation & `ios-cleanup`).
- [docs/mobile-e2e-debug-protocol.md](docs/mobile-e2e-debug-protocol.md) — Debug-only local mock injection protocol for deterministic zero-pollution mobile E2E testing.

## Roadmap

- [x] Four gate pipelines in production use (`bugfix-agent` V6.3.6, `story-agent` V1, `release-agent` V1, `qa-agent` Phase 0–3)
- [x] **Restructure**: numbered dirs → modular layout (`engines/ pipeline/ hub/ docs/ standards/ templates/ private/`)
- [x] **Privacy split**: operational layer moved to gitignored `private/`; export pipeline guarded by `tools/scrub-check.sh`
- [x] **Shared kernel & static architecture gate**: `engines/core/` (abort guards, LLM failover, anti-false-green verify contract, risk policy) + `tools/check_graphs.py` + `tools/verify-hub.sh`
- [ ] Open-source release: MIT license, CI, export script with scrub gate (fresh git history; this repo stays private)
- [ ] story-gate V2/V3: dev-phase takeover (S4–S9), UI diff, case audit, delivery automation

## Status & License

Private repository, actively used in daily work. Open-source release planned via the export pipeline above (MIT). Not yet licensed for redistribution.
