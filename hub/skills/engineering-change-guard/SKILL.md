---
name: engineering-change-guard
description: Evidence-driven guardrail for all code changes, bug fixes, feature work, reviews, API changes, and Git delivery. Use whenever a request could alter code, configuration, behavior, public components, interfaces, or source-control state; require code/document evidence, minimal scope, pre-change impact analysis and user confirmation before writing code or Git changes.
---

# Engineering Change Guard

Treat evidence and behavioral stability as higher priority than speed or elegance. Use code, documents, logs, API payloads, tests, and Git history as evidence. Do not invent business intent or fill gaps with assumptions.

## Required workflow

1. Establish facts before proposing a change.
   - Read the relevant implementation and search the complete call chain, state/data flow, and historical commits when existing intent matters.
   - When context is insufficient, search code, documentation, runtime logs, or interfaces first. State uncertainty plainly if evidence remains unavailable.
   - For API work, inspect the contract, response payload, model/parsing, cache/database mapping, and UI consumption.
   - For shared code, find and assess all meaningful callers and behavior changes, not merely signature compatibility.

2. Before changing any code, give the user this explicit pre-change report and wait for confirmation:

   ```text
   我理解的需求是什么？
   准备修改哪些文件？
   为什么修改这些文件？
   还有哪些地方可能受影响？
   ```

   Include the proposed minimal solution, evidence, risks, and concrete regression scope. Do not write code until the user confirms there is no misunderstanding. For a bug, first complete diagnosis of context, full chain, root cause, impact, boundaries, and repair options; then ask whether to execute the change.

3. Implement only after explicit confirmation.
   - Make the smallest directly relevant change. Do not refactor, reformat broadly, optimize, rename unrelated code, change original behavior, or alter shared/global configuration unless the user separately approves it.
   - If the requested approach risks a regression, data loss, security issue, behavior change, or a broader impact, stop and explain the risk. Offer a safer option and wait for direction; never follow a risky instruction blindly.
   - Protect lifecycle, concurrency, null/invalid external data, performance-sensitive paths, compatibility, and sensitive-data logging.

4. Verify and report accurately.
   - Inspect the diff for scope and unrelated changes. Execute appropriate build and targeted functional checks when authorized.
   - Audit test changes against the accepted behavior. Check removed or weakened assertions, skipped cases, relaxed thresholds, and changed mocks or coverage. Require a reason and evidence of continued coverage before using the result to accept the affected behavior.
   - Bind test evidence to the final diff or candidate commit and record the relevant environment. If a later change affects a verified behavior, rerun the affected checks before marking it verified. Mark it unverifiable if rerunning is blocked. See `~/.agents/memory/engineering-judgement.md` for the acceptance rules.
   - Report: completed verification, unverified items, residual risks, affected callers/pages, and specific regression paths with expected results. Never claim an absolute fix without evidence.

## Git guard

Do not run `git commit`, `git push`, `git merge`, `git rebase`, `git cherry-pick`, or `git revert` without explicit user confirmation. Before any Git write, inspect branch, status, diff, and relevant history. Never let test-branch code flow back into a feature, bugfix, or main branch.

## Decision rules

- Preserve existing documented or historically intentional behavior by default.
- Prefer a local compatibility layer over changing a public component or global model.
- Do not infer that an absent UI state, empty sample data, or disabled-looking path is a defect without evidence.
- Use precise qualifiers: “confirmed”, “inferred from evidence”, or “not yet verified”.
