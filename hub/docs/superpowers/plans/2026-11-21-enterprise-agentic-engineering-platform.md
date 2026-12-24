# Enterprise Agentic Engineering Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an open-source, enterprise-oriented Agent Engineering Platform that helps developers use AI to complete daily software tasks faster and with higher quality through explicit specs, constrained execution, deterministic gates, auditable evidence, resumable workflows, and project-specific knowledge packs.

**Architecture:** Use a protocol-first monorepo with a provider-neutral core, a Python reference runtime, generic feature/bugfix workflows, and adapters for agents, repositories, test runners, and external systems. Keep ManagerApp/ShareApp code, credentials, internal lessons, TAPD/Jenkins integrations, and real E2E assets outside the public repository; connect them through private enterprise packs and RAG sources. The runtime must keep LLM work advisory while code-defined policies control routing, evidence validity, permissions, and release of write operations.

**Tech Stack:** Python 3.11+, Pydantic v2, LangGraph as the first runtime implementation, SQLite checkpoint/event storage, Typer CLI, pytest, JSON Schema, Markdown artifacts, provider-neutral LLM adapter, replay fixtures, and GitHub Actions.

## Global Constraints

- The public repository must not contain ManagerApp/ShareApp source code, internal URLs, credentials, tokens, tenant/customer data, private lessons, real TAPD/Jenkins configuration, or real test accounts.
- LLMs may produce analysis and structured proposals, but may not decide workflow routing, gate results, permission grants, or high-risk write authorization.
- Every workflow transition must be code-checked and recorded in an append-only event ledger; missing evidence means the transition is rejected.
- Every human approval must be represented as an explicit interrupt/resume operation with a typed answer schema; no automatic approval fallback is allowed.
- Every workflow must support offline replay without network access or secret credentials.
- RAG results are advisory context only; they must never be treated as proof or as a direct approval signal.
- The first public release covers generic feature and bugfix workflows; release, deployment, and company-specific adapters are later extensions.
- Existing story-gate and bugfix-gate behavior is the reference baseline; migration must preserve their evidence and safety semantics before adding new abstractions.
- Do not commit, push, merge, publish packages, or expose private integrations without explicit user authorization.
- Use public synthetic fixtures and fake adapters for tests; all tests must be deterministic and runnable on a clean machine.

---

## Scope and delivery strategy

This is a platform effort, so it is split into independently testable milestones rather than one large implementation:

1. **M0 — Public repository contract and architecture skeleton**: repository boundaries, schemas, contributor contract, security checks, and a replayable hello workflow.
2. **M1 — Core protocol and deterministic runtime**: typed objects, event ledger, checkpoints, interrupts, policy evaluation, and replay.
3. **M2 — Generic feature workflow**: a provider-neutral story/spec workflow that turns a requirement into an approved implementation contract.
4. **M3 — Generic bugfix workflow**: evidence-first diagnosis, impact audit, verification strategy, and a 95-point quality gate.
5. **M4 — Agent/CLI integrations and evaluation**: adapters for coding agents, a usable CLI, benchmark fixtures, and quality metrics.
6. **M5 — Private enterprise pack integration**: a separate private repository/package that connects ManagerApp/ShareApp RAG, TAPD, GitLab, Jenkins, and E2E assets without contaminating the public core.

Each milestone must pass its own unit tests, replay tests, documentation review, and security scan before the next milestone starts.

## Target repository layout

```text
agentic-engineering/
├── pyproject.toml
├── src/agentic_engineering/
│   ├── core/
│   │   ├── ids.py
│   │   ├── models.py
│   │   ├── artifacts.py
│   │   ├── events.py
│   │   ├── gates.py
│   │   ├── policies.py
│   │   └── errors.py
│   ├── runtime/
│   │   ├── engine.py
│   │   ├── checkpoints.py
│   │   ├── ledger.py
│   │   ├── interrupts.py
│   │   ├── replay.py
│   │   └── permissions.py
│   ├── workflows/
│   │   ├── base.py
│   │   ├── feature/
│   │   └── bugfix/
│   ├── adapters/
│   │   ├── llm.py
│   │   ├── repository.py
│   │   ├── issue_tracker.py
│   │   ├── test_runner.py
│   │   └── knowledge.py
│   └── cli/
│       └── main.py
├── schemas/
├── fixtures/replays/
├── tests/unit/
├── tests/integration/
├── tests/replay/
├── docs/
│   ├── architecture/
│   ├── workflows/
│   ├── adapters/
│   └── evaluation/
└── .github/workflows/
```

The first implementation may use LangGraph internally, but workflow code must depend on the runtime interfaces, not directly on LangGraph-specific state objects. This keeps the public protocol reusable if the runtime changes later.

---

### Task 1: Create the public repository contract

**Files:**
- Create: `pyproject.toml`
- Create: `src/agentic_engineering/__init__.py`
- Create: `LICENSE`
- Create: `SECURITY.md`
- Create: `CONTRIBUTING.md`
- Create: `docs/architecture/public-private-boundary.md`
- Create: `.gitignore`
- Create: `.github/workflows/quality.yml`
- Test: `tests/unit/test_repository_contract.py`

**Interfaces:**
- Produces package metadata, supported Python version, test/lint commands, and the documented public/private boundary used by all later tasks.

- [ ] **Step 1: Write the repository contract test**

```python
from pathlib import Path


def test_public_repository_does_not_include_private_business_paths():
    root = Path(__file__).parents[2]
    forbidden = {"managerapp", "shareapp", "tapd", "jenkins", "private-rag", "real-e2e"}
    tracked_paths = {p.as_posix().lower() for p in root.rglob("*") if p.is_file()}
    assert not any(any(part in path for part in forbidden) for path in tracked_paths)
```

- [ ] **Step 2: Run the test to verify the repository contract is initially defined**

Run: `python -m pytest tests/unit/test_repository_contract.py -q`
Expected: PASS after the initial skeleton is created; if it fails, remove or rename the offending public path before continuing.

- [ ] **Step 3: Add package metadata and project tooling**

Use Python 3.11 as the minimum version and declare runtime dependencies only for Pydantic, Typer, LangGraph, and SQLite support. Put test and lint commands in `pyproject.toml` so contributors run the same checks locally and in CI.

- [ ] **Step 4: Document the public/private boundary**

`docs/architecture/public-private-boundary.md` must state that the public repository contains protocol, runtime, generic workflows, synthetic fixtures, and generic adapters; private packs contain business code, credentials, internal lessons, enterprise systems, and real test assets. Include the rule that removing a secret after commit does not make it safe.

- [ ] **Step 5: Add CI quality checks**

`.github/workflows/quality.yml` must run on pull requests and pushes: install the package, run `pytest`, run type checking, run formatting/lint checks, scan for forbidden private path names, and run a secret-pattern scan. CI must fail on any check failure.

- [ ] **Step 6: Run the complete skeleton checks**

Run: `python -m pytest -q && python -m compileall src`
Expected: PASS with no private business paths or secrets detected.

- [ ] **Step 7: Commit locally when authorized**

```bash
git add pyproject.toml src/agentic_engineering/__init__.py LICENSE SECURITY.md CONTRIBUTING.md docs/architecture/public-private-boundary.md .gitignore .github/workflows/quality.yml tests/unit/test_repository_contract.py
git commit -m "chore: establish public agent platform repository contract"
```

Do not execute this commit without explicit authorization.

---

### Task 2: Define the core protocol models

**Files:**
- Create: `src/agentic_engineering/core/ids.py`
- Create: `src/agentic_engineering/core/models.py`
- Create: `src/agentic_engineering/core/artifacts.py`
- Create: `src/agentic_engineering/core/errors.py`
- Create: `schemas/spec.schema.json`
- Create: `schemas/evidence.schema.json`
- Create: `tests/unit/core/test_models.py`

**Interfaces:**
- `RunId`, `ArtifactId`, `StageId`, and `GateId` are opaque validated identifiers.
- `Spec` contains `spec_id`, `title`, `goal`, `constraints`, `acceptance_criteria`, `source_refs`, and `status`.
- `ArtifactRef` contains `artifact_id`, `kind`, `path`, `sha256`, `created_by`, and `created_at`.
- `Evidence` contains `evidence_id`, `kind`, `claim`, `source`, `status`, and `collected_at`.
- `GateDecision` contains `gate_id`, `status`, `required_evidence`, `missing_evidence`, `decision_reason`, and `decided_by`.
- No model may include secrets or accept arbitrary unvalidated dictionary fields.

- [ ] **Step 1: Write failing model tests**

```python
import pytest
from pydantic import ValidationError
from agentic_engineering.core.models import Evidence, Spec


def test_spec_requires_acceptance_criteria():
    with pytest.raises(ValidationError):
        Spec(spec_id="sp-1", title="x", goal="y", acceptance_criteria=[])


def test_evidence_rejects_unknown_status():
    with pytest.raises(ValidationError):
        Evidence(evidence_id="ev-1", kind="test", claim="pass", source="x", status="maybe")
```

- [ ] **Step 2: Run the focused tests**

Run: `python -m pytest tests/unit/core/test_models.py -q`
Expected: FAIL because the protocol models do not exist.

- [ ] **Step 3: Implement strict Pydantic models**

Use enums for status and evidence kind, `extra="forbid"`, timezone-aware timestamps, non-empty acceptance criteria, and immutable identifiers. Add serialization helpers that emit stable JSON suitable for replay fixtures.

- [ ] **Step 4: Generate and validate JSON Schemas**

Export schemas from the Pydantic models and validate a valid fixture plus malformed fixtures. The schemas are public protocol artifacts and must not expose provider-specific or enterprise-specific fields.

- [ ] **Step 5: Run focused tests**

Run: `python -m pytest tests/unit/core/test_models.py -q`
Expected: PASS.

- [ ] **Step 6: Commit locally when authorized**

```bash
git add src/agentic_engineering/core schemas tests/unit/core/test_models.py
git commit -m "feat: define agent engineering core protocol models"
```

---

### Task 3: Implement the event ledger and checkpoint contract

**Files:**
- Create: `src/agentic_engineering/runtime/ledger.py`
- Create: `src/agentic_engineering/runtime/checkpoints.py`
- Create: `src/agentic_engineering/core/events.py`
- Create: `tests/unit/runtime/test_ledger.py`
- Create: `tests/integration/runtime/test_checkpoint_resume.py`

**Interfaces:**
- `EventLedger.append(event: WorkflowEvent) -> SequenceNumber`.
- `EventLedger.read(run_id: RunId) -> list[WorkflowEvent]`.
- `EventLedger.rebuild(run_id: RunId) -> RuntimeSnapshot`.
- `CheckpointStore.save(run_id: RunId, state: dict) -> None`.
- `CheckpointStore.load(run_id: RunId) -> dict | None`.
- The event stream is authoritative; checkpoint state is a performance cache and must be rebuildable.

- [ ] **Step 1: Write tests for append-only ordering and rebuild**

```python
def test_rebuild_uses_events_as_authority(tmp_path):
    ledger = SqliteEventLedger(tmp_path / "events.sqlite")
    ledger.append(stage="intake", status="completed", payload={"count": 1})
    ledger.append(stage="gate", status="blocked", payload={"missing": ["approval"]})
    snapshot = ledger.rebuild()
    assert snapshot.stage == "gate"
    assert snapshot.status == "blocked"
```

- [ ] **Step 2: Run the tests and confirm failure**

Run: `python -m pytest tests/unit/runtime/test_ledger.py tests/integration/runtime/test_checkpoint_resume.py -q`
Expected: FAIL because the ledger and checkpoint implementations are absent.

- [ ] **Step 3: Implement SQLite-backed append-only events**

Store event sequence, run ID, event type, stage, status, JSON payload, timestamp, and schema version. Reject sequence mutation, malformed payloads, and writes after a terminal run unless the event is an explicit recovery event.

- [ ] **Step 4: Implement checkpoint persistence and rebuild**

Persist checkpoints separately from events. Add a cross-process test that starts a run, saves a checkpoint, exits the process, resumes it, and verifies the same run ID and next stage. Add a rebuild command that deletes the derived snapshot in the test database and recreates it from events.

- [ ] **Step 5: Run focused and integration tests**

Run: `python -m pytest tests/unit/runtime/test_ledger.py tests/integration/runtime/test_checkpoint_resume.py -q`
Expected: PASS, including cross-process resume and rebuild.

- [ ] **Step 6: Commit locally when authorized**

```bash
git add src/agentic_engineering/core/events.py src/agentic_engineering/runtime tests/unit/runtime tests/integration/runtime
git commit -m "feat: add auditable event ledger and resumable checkpoints"
```

---

### Task 4: Implement policies, gates, permissions, and typed interrupts

**Files:**
- Create: `src/agentic_engineering/core/policies.py`
- Create: `src/agentic_engineering/core/gates.py`
- Create: `src/agentic_engineering/runtime/interrupts.py`
- Create: `src/agentic_engineering/runtime/permissions.py`
- Create: `tests/unit/core/test_gate_policy.py`
- Create: `tests/unit/runtime/test_interrupts.py`

**Interfaces:**
- `Policy.evaluate(context: PolicyContext) -> PolicyResult` is deterministic and side-effect free.
- `Gate.evaluate(evidence: EvidenceSet) -> GateDecision` rejects missing or invalid evidence.
- `ApprovalRequest` contains `request_id`, `gate_id`, `question`, `expected_answer_schema`, and `risk_level`.
- `InterruptStore.create(request: ApprovalRequest) -> request_id`.
- `InterruptStore.resume(request_id, answer: dict) -> ApprovalResult` validates the answer schema before resuming.
- `PermissionScope` exposes read, local-write, repository-write, and external-write capabilities; workflows must request the smallest scope.

- [ ] **Step 1: Write tests for deterministic gate behavior**

```python
def test_gate_is_no_go_when_required_evidence_is_missing():
    decision = Gate("implementation-ready", required={"diff_audit", "tests"}).evaluate(
        EvidenceSet({"diff_audit"})
    )
    assert decision.status == "NO_GO"
    assert decision.missing_evidence == ["tests"]
```

- [ ] **Step 2: Write tests for typed interrupt rejection**

```python
def test_interrupt_rejects_answer_outside_schema(store):
    request_id = store.create(ApprovalRequest(...))
    with pytest.raises(InvalidApprovalAnswer):
        store.resume(request_id, {"approved": "yes"})
```

- [ ] **Step 3: Run focused tests to confirm failure**

Run: `python -m pytest tests/unit/core/test_gate_policy.py tests/unit/runtime/test_interrupts.py -q`
Expected: FAIL because policy, gate, and interrupt implementations are absent.

- [ ] **Step 4: Implement deterministic gates and policy composition**

Separate evidence collection from evidence judgment. A gate may inspect only typed evidence and policy context; it must not call an LLM, network service, or repository write operation. Record the complete decision and missing evidence in the event ledger.

- [ ] **Step 5: Implement approval interrupts and permissions**

Validate answers against JSON Schema, reject duplicate approval use, expire unresolved requests without approving them, and ensure a workflow cannot obtain external-write permission before the required gate is approved.

- [ ] **Step 6: Run focused tests**

Run: `python -m pytest tests/unit/core/test_gate_policy.py tests/unit/runtime/test_interrupts.py -q`
Expected: PASS.

- [ ] **Step 7: Commit locally when authorized**

```bash
git add src/agentic_engineering/core src/agentic_engineering/runtime tests/unit/core/test_gate_policy.py tests/unit/runtime/test_interrupts.py
git commit -m "feat: add deterministic gates and typed approval interrupts"
```

---

### Task 5: Build the provider-neutral workflow runtime

**Files:**
- Create: `src/agentic_engineering/runtime/engine.py`
- Create: `src/agentic_engineering/runtime/replay.py`
- Create: `src/agentic_engineering/workflows/base.py`
- Create: `tests/integration/runtime/test_engine.py`
- Create: `tests/replay/test_runtime_replay.py`
- Create: `fixtures/replays/hello-gate.json`

**Interfaces:**
- `Workflow.run(input: WorkflowInput, runtime: Runtime) -> RunResult`.
- `Workflow.resume(run_id: RunId, answer: dict) -> RunResult`.
- `Runtime.execute(node: WorkflowNode, state: WorkflowState) -> NodeResult`.
- `ReplayRunner.run(fixture_path: Path) -> ReplayResult`.
- Runtime nodes return structured state/evidence/events and do not directly mutate external systems.

- [ ] **Step 1: Write the hello workflow replay fixture and expected assertions**

The fixture must exercise: intake, deterministic policy check, approval interrupt, resume with a valid answer, terminal success, and event reconstruction. It must contain no network calls, secrets, or machine-specific paths.

- [ ] **Step 2: Run the replay test to confirm failure**

Run: `python -m pytest tests/replay/test_runtime_replay.py -q`
Expected: FAIL because the runtime and replay runner are absent.

- [ ] **Step 3: Implement the workflow interface and runtime dispatcher**

Create a small node protocol with explicit input state, output state, emitted evidence, and next-stage decision. Keep LangGraph integration behind a runtime adapter; the generic workflow interface must remain usable by a simple deterministic test runtime.

- [ ] **Step 4: Implement resume, terminal states, and failure semantics**

Support `COMPLETED`, `WAITING_APPROVAL`, `BLOCKED`, `FAILED`, and `ABORTED`. A failed tool call must be recorded with error class and retryability; it must never silently become an empty result or an approval.

- [ ] **Step 5: Implement offline replay**

Replay must consume recorded inputs and expected outputs, avoid network and LLM calls, validate every event transition, and report the first divergence with run ID, stage, expected value, and actual value.

- [ ] **Step 6: Run runtime tests**

Run: `python -m pytest tests/integration/runtime tests/replay -q`
Expected: PASS, including interrupt/resume and deterministic replay.

- [ ] **Step 7: Commit locally when authorized**

```bash
git add src/agentic_engineering/runtime src/agentic_engineering/workflows/base.py tests/integration/runtime tests/replay fixtures/replays/hello-gate.json
git commit -m "feat: add provider-neutral resumable workflow runtime"
```

---

### Task 6: Implement the generic feature/spec workflow

**Files:**
- Create: `src/agentic_engineering/workflows/feature/models.py`
- Create: `src/agentic_engineering/workflows/feature/nodes.py`
- Create: `src/agentic_engineering/workflows/feature/workflow.py`
- Create: `docs/workflows/feature-workflow.md`
- Create: `fixtures/replays/feature-basic.json`
- Create: `tests/replay/test_feature_workflow.py`
- Create: `tests/unit/workflows/feature/test_feature_rules.py`

**Interfaces:**
- `FeatureSpec` extends `Spec` with atomic requirements, source references, constraints, design references, and acceptance cases.
- `FeatureWorkflow` stages: `INTAKE -> SPEC_BASELINE -> REVIEW -> IMPLEMENTATION_PLAN -> IMPLEMENTATION_GATE`.
- `FeatureWorkflow` produces `spec.json`, `review.md`, `plan.json`, `traceability.json`, and a typed implementation gate decision.
- Source anchors must be validated against supplied source text; inferred content must be explicitly marked and cannot count as confirmed evidence.

- [ ] **Step 1: Write failing tests for anchor validation and implementation gate**

```python
def test_unmatched_anchor_is_not_confirmed():
    clause = Clause(text="Show empty state", anchor="missing phrase", source="prd")
    assert validate_anchor(clause, "The page shows an empty state") == AnchorStatus.REJECTED


def test_feature_cannot_enter_implementation_without_approval():
    result = run_replay("fixtures/replays/feature-basic.json", answers={"review": {"approved": True}})
    assert result.final_status == "WAITING_APPROVAL"
```

- [ ] **Step 2: Run focused tests to confirm failure**

Run: `python -m pytest tests/unit/workflows/feature tests/replay/test_feature_workflow.py -q`
Expected: FAIL because the feature workflow is absent.

- [ ] **Step 3: Implement typed feature artifacts and source-anchor checking**

Use a generic source adapter input rather than TAPD-specific fields. Preserve source locator, exact anchor, source kind, confidence, and inferred status. Reject an unmatched confirmed clause and put it into a review-needed artifact.

- [ ] **Step 4: Implement review and traceability generation**

Generate atomic requirement rows, ambiguity findings, missing-boundary findings, and a matrix connecting requirement → acceptance case → planned code area. Do not let an LLM determine whether a requirement is complete; use deterministic checks for missing fields and unresolved review items.

- [ ] **Step 5: Implement the implementation approval gate**

Require approved spec, resolved blocking review items, traceability matrix, and plan artifact. The gate must pause using a typed interrupt and must not expose repository-write permission before approval.

- [ ] **Step 6: Run replay and unit tests**

Run: `python -m pytest tests/unit/workflows/feature tests/replay/test_feature_workflow.py -q`
Expected: PASS, including rejected hallucinated anchors and blocked unapproved implementation.

- [ ] **Step 7: Commit locally when authorized**

```bash
git add src/agentic_engineering/workflows/feature docs/workflows/feature-workflow.md fixtures/replays/feature-basic.json tests/unit/workflows/feature tests/replay/test_feature_workflow.py
git commit -m "feat: add generic spec-to-implementation workflow"
```

---

### Task 7: Implement the evidence-driven bugfix workflow

**Files:**
- Create: `src/agentic_engineering/workflows/bugfix/models.py`
- Create: `src/agentic_engineering/workflows/bugfix/nodes.py`
- Create: `src/agentic_engineering/workflows/bugfix/workflow.py`
- Create: `docs/workflows/bugfix-workflow.md`
- Create: `fixtures/replays/bugfix-verified.json`
- Create: `fixtures/replays/bugfix-blocked.json`
- Create: `tests/replay/test_bugfix_workflow.py`
- Create: `tests/unit/workflows/bugfix/test_bugfix_rules.py`

**Interfaces:**
- `RootCauseStatus` values: `CONFIRMED`, `PARTIALLY_CONFIRMED`, `SUSPECTED`, `UNKNOWN`.
- `VerificationStrategy` values: `CODE`, `MOCK_EQUIVALENT`, `USER_HANDOFF`, `E2E`.
- `BugfixWorkflow` stages: `INTAKE -> INVESTIGATE -> CLASSIFY -> IMPACT_AUDIT -> VERIFY -> SCORE -> DELIVERY_GATE`.
- `QualityScore` contains five dimension scores, cap reasons, total, and `eligible_for_delivery`.
- Delivery requires root-cause evidence, actual diff audit, impact/behavior matrix, verification evidence, and score >= 95 with no cap condition.

- [ ] **Step 1: Write failing tests for root-cause and score caps**

```python
def test_suspected_root_cause_cannot_score_95():
    score = calculate_score(root_cause="SUSPECTED", reproduction=20, evidence=25, precision=20, regression=25, environment=10)
    assert score.total <= 69
    assert not score.eligible_for_delivery


def test_verified_bugfix_requires_original_path_and_regression_evidence():
    result = run_replay("fixtures/replays/bugfix-blocked.json")
    assert result.final_status == "BLOCKED"
    assert "original_path" in result.missing_evidence
```

- [ ] **Step 2: Run focused tests to confirm failure**

Run: `python -m pytest tests/unit/workflows/bugfix tests/replay/test_bugfix_workflow.py -q`
Expected: FAIL because the bugfix workflow is absent.

- [ ] **Step 3: Implement typed bug evidence and impact audit**

Require a structured chain from symptom to trigger, call path, input/state/environment, failing branch, and root cause. Require a before/after behavior matrix for every changed symbol and a gray-list of nearby shared components. Do not accept “compile passed” as repair evidence.

- [ ] **Step 4: Implement verification strategy selection as a policy decision**

The workflow may recommend CODE, MOCK_EQUIVALENT, USER_HANDOFF, or E2E, but the final strategy must be explicit in the state and validated against the evidence required by that strategy. Three failed attempts on the same strategy must produce a checkpoint and require a new strategy or human decision.

- [ ] **Step 5: Implement score and cap rules**

Implement the five dimensions and hard caps from the existing bugfix standard: suspected root cause <=69, missing reproduction/equivalent proof <=79, missing original-path validation <=84, missing core regression <=89, unresolved necessary simulation <=89, unresolved real-environment difference <=94. Only a VERIFIED result with total >=95 reaches delivery gate.

- [ ] **Step 6: Implement blocked and verified replay fixtures**

The blocked fixture must prove that missing evidence cannot be overridden by a high numeric score. The verified fixture must include synthetic root-cause evidence, diff audit, behavior matrix, original-path verification, regression evidence, and a 95+ result without external calls.

- [ ] **Step 7: Run all bugfix tests**

Run: `python -m pytest tests/unit/workflows/bugfix tests/replay/test_bugfix_workflow.py -q`
Expected: PASS, including honest BLOCKED behavior and VERIFIED behavior.

- [ ] **Step 8: Commit locally when authorized**

```bash
git add src/agentic_engineering/workflows/bugfix docs/workflows/bugfix-workflow.md fixtures/replays/bugfix-*.json tests/unit/workflows/bugfix tests/replay/test_bugfix_workflow.py
git commit -m "feat: add evidence-driven bugfix workflow"
```

---

### Task 8: Add generic adapters and CLI integration

**Files:**
- Create: `src/agentic_engineering/adapters/llm.py`
- Create: `src/agentic_engineering/adapters/repository.py`
- Create: `src/agentic_engineering/adapters/test_runner.py`
- Create: `src/agentic_engineering/adapters/knowledge.py`
- Create: `src/agentic_engineering/cli/main.py`
- Create: `tests/unit/adapters/test_adapters.py`
- Create: `tests/integration/cli/test_cli.py`
- Create: `docs/adapters/authoring.md`

**Interfaces:**
- `LLMProvider.analyze(request: AnalysisRequest) -> AnalysisResult` is analysis-only and cannot access permissions or gates.
- `Repository.read(request: ReadRequest) -> ReadResult`; write methods require an explicit `PermissionScope`.
- `TestRunner.run(request: TestRequest) -> TestResult` returns command, exit code, assertions, and evidence paths.
- `KnowledgeProvider.search(query: KnowledgeQuery) -> list[KnowledgeHit]` returns advisory hits with provenance and confidence.
- CLI commands: `agentic init`, `agentic run`, `agentic resume`, `agentic replay`, `agentic inspect`.

- [ ] **Step 1: Write adapter contract tests**

Test that an LLM provider cannot call gate evaluation, that a knowledge result is marked advisory, and that repository write calls fail without a matching permission scope.

- [ ] **Step 2: Run tests to confirm failure**

Run: `python -m pytest tests/unit/adapters tests/integration/cli -q`
Expected: FAIL because adapters and CLI are absent.

- [ ] **Step 3: Implement provider-neutral adapter protocols and fake adapters**

Create deterministic fake adapters used by replay fixtures. Keep network, credentials, and provider SDKs out of the core package. Add timeout and explicit failure objects to every external operation.

- [ ] **Step 4: Implement CLI commands**

`run` starts a workflow and prints the run ID; `resume` requires a typed JSON answer; `replay` runs offline fixtures; `inspect` prints current stage, pending gates, missing evidence, and ledger path without modifying state.

- [ ] **Step 5: Run CLI and adapter tests**

Run: `python -m pytest tests/unit/adapters tests/integration/cli -q && python -m agentic_engineering.cli.main replay fixtures/replays/hello-gate.json`
Expected: PASS and a deterministic replay summary with no network access.

- [ ] **Step 6: Commit locally when authorized**

```bash
git add src/agentic_engineering/adapters src/agentic_engineering/cli tests/unit/adapters tests/integration/cli docs/adapters/authoring.md
git commit -m "feat: add provider-neutral adapters and workflow CLI"
```

---

### Task 9: Build evaluation, benchmark, and security evidence

**Files:**
- Create: `src/agentic_engineering/evaluation/metrics.py`
- Create: `src/agentic_engineering/evaluation/report.py`
- Create: `fixtures/evaluation/feature-cases.jsonl`
- Create: `fixtures/evaluation/bugfix-cases.jsonl`
- Create: `tests/evaluation/test_metrics.py`
- Create: `docs/evaluation/quality-metrics.md`
- Modify: `.github/workflows/quality.yml`

**Interfaces:**
- Metrics: `replay_success_rate`, `gate_false_positive_rate`, `gate_false_negative_rate`, `evidence_completeness`, `approval_recovery_rate`, `unplanned_change_block_rate`, `mean_time_to_resume`, and `cost_per_run`.
- `EvaluationReport.generate(results: list[RunResult]) -> EvaluationReport` emits JSON and Markdown with raw counts, denominators, and fixture versions.
- No metric may claim production quality from synthetic fixtures alone; reports must label synthetic vs real evidence.

- [ ] **Step 1: Write metric tests with known denominators**

```python
def test_replay_success_rate_uses_completed_runs_only():
    report = EvaluationReport.generate([completed(), completed(), failed()])
    assert report.metrics["replay_success_rate"] == 2 / 3
    assert report.denominators["replay_success_rate"] == 3
```

- [ ] **Step 2: Run tests to confirm failure**

Run: `python -m pytest tests/evaluation/test_metrics.py -q`
Expected: FAIL because evaluation modules are absent.

- [ ] **Step 3: Implement metrics and report generation**

Every metric must include numerator, denominator, value, fixture version, and evidence class. Keep quality, efficiency, and cost metrics separate; never use an aggregate score to hide a zero in a safety metric.

- [ ] **Step 4: Add benchmark fixtures**

Include at least five synthetic feature cases and five synthetic bugfix cases: clean approval, missing anchor, ambiguous requirement, suspected root cause, missing regression evidence, and successful recovery from an interrupt.

- [ ] **Step 5: Add security and boundary checks to CI**

Scan fixtures and generated artifacts for secret-like strings, absolute private paths, internal hostnames, and real account identifiers. Add a test that RAG hits are labeled advisory and cannot satisfy a required evidence key by themselves.

- [ ] **Step 6: Run evaluation and full checks**

Run: `python -m pytest -q && python -m agentic_engineering.cli.main replay fixtures/replays/hello-gate.json`
Expected: PASS with a generated evaluation report and no secret/boundary violations.

- [ ] **Step 7: Commit locally when authorized**

```bash
git add src/agentic_engineering/evaluation fixtures/evaluation tests/evaluation docs/evaluation .github/workflows/quality.yml
git commit -m "feat: add replay evaluation and public safety metrics"
```

---

### Task 10: Create the private enterprise integration pack

**Repository:** separate private repository, for example `agentic-engineering-enterprise`.

**Files:**
- Create: `pyproject.toml`
- Create: `src/enterprise_pack/project_profiles/managerapp_cn.yaml`
- Create: `src/enterprise_pack/project_profiles/shareapp.yaml`
- Create: `src/enterprise_pack/adapters/tapd.py`
- Create: `src/enterprise_pack/adapters/gitlab.py`
- Create: `src/enterprise_pack/adapters/jenkins.py`
- Create: `src/enterprise_pack/knowledge/rag.py`
- Create: `src/enterprise_pack/verification/e2e_assets.py`
- Create: `tests/replay/test_enterprise_pack_replay.py`
- Create: `docs/enterprise/private-pack-contract.md`

**Interfaces:**
- Enterprise adapters implement the public adapter protocols without modifying public core behavior.
- `ProjectProfile` injects repositories, platforms, branch policies, issue systems, verification preferences, and knowledge sources.
- Private RAG returns provenance-tagged advisory context; it cannot create gate evidence directly.
- Real credentials are read from environment/secret managers only and never serialized into events or artifacts.

- [ ] **Step 1: Write a private-pack contract test**

Verify that a ManagerApp replay can use a fake TAPD response, fake RAG hit, fake branch profile, and fake E2E result while producing the same public workflow artifacts as a generic run. Verify that the RAG hit remains advisory and cannot approve a gate.

- [ ] **Step 2: Implement project profiles and adapters**

Add real integrations only behind explicit adapter boundaries and timeouts. Keep ManagerApp/ShareApp-specific rules in profiles and policies, not in public workflow code.

- [ ] **Step 3: Add safe secret handling**

Use environment variables or the organization’s secret manager. Redact tokens and sensitive response fields before ledger persistence. Add tests that fail if a token-shaped value appears in an event or report.

- [ ] **Step 4: Integrate existing story-gate and bugfix-gate semantics**

Map existing story stages and bugfix stages into the public workflow protocol. Preserve anchor validation, root-cause statuses, behavior-conservation evidence, verification strategy declaration, 95-point threshold, human approval, and honest BLOCKED outcomes.

- [ ] **Step 5: Run enterprise replay and adapter contract tests**

Run: `python -m pytest tests/replay/test_enterprise_pack_replay.py -q`
Expected: PASS without contacting TAPD, GitLab, Jenkins, RAG, or real devices.

- [ ] **Step 6: Run one explicitly authorized live integration per adapter**

Only after replay passes and the user authorizes external access, run a read-only TAPD/GitLab/Jenkins/RAG smoke test. Record endpoint status and limitations; never treat a successful read smoke test as approval to perform writes.

- [ ] **Step 7: Commit privately when authorized**

```bash
git add src tests docs
 git commit -m "feat: add private enterprise integration pack"
```

Do not mirror this repository into the public GitHub project.

---

## Final acceptance criteria

The platform is ready for a first public portfolio release only when all of the following are true:

1. A clean machine can install the public package and run the hello, feature, and bugfix replay fixtures without credentials or network access.
2. A feature workflow cannot reach implementation permission without an approved spec, resolved blocking review items, traceability, and an explicit human approval.
3. A bugfix workflow cannot reach delivery with suspected root cause, missing original-path verification, missing regression evidence, or a score below 95.
4. Event ledger rebuild produces the same terminal state as checkpoint resume.
5. LLM and RAG adapters cannot directly change routing, gate results, permissions, or evidence validity.
6. All external writes are unreachable until the correct typed approval and permission scope exist.
7. CI blocks secrets, private business paths, unstable tests, schema drift, and replay divergence.
8. Evaluation reports publish raw denominators and distinguish synthetic replay evidence from private live evidence.
9. The private enterprise pack can connect the public runtime to ManagerApp/ShareApp knowledge and tool adapters without modifying public core source.
10. Documentation includes architecture, workflow authoring, adapter authoring, replay usage, security boundary, and a complete redacted demo.

## Self-review

- **Spec coverage:** The plan covers the approved public/private boundary, provider-neutral runtime, generic workflows, private RAG/adapter integration, enterprise quality gates, replay, evidence, security, and portfolio evaluation.
- **Placeholder scan:** No implementation step depends on an unspecified file, model, endpoint, or future decision. Real external endpoint details remain private-pack configuration, as required.
- **Type consistency:** Workflow, gate, evidence, interrupt, adapter, and evaluation interfaces are named once and reused consistently across later tasks.
- **Scope control:** Release/deployment automation is intentionally outside the first public release; it can become a later workflow after feature and bugfix reliability is demonstrated.
