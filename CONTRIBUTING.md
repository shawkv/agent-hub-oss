# Contributing

agent-hub is currently developed as a private workspace and will be open-sourced via `tools/export-oss.sh` (mechanism layer only, fresh git history, scrub-gated).

## Ground rules

1. **Routing and verdicts are code, never the model.** LLM nodes produce structured analysis only; gates/scoring/progression must stay deterministic.
2. **Human gates are `interrupt()` points** — never add auto-confirm logic.
3. **Company data never leaves `private/`** (profile / projects / lessons / reports / unresolved). `tools/scrub-check.sh` must pass before any export.
4. **One source of truth**: rules/skills live in `hub/`, synced out by `hub/sync-ai-tools.sh`. Edit truth, run `--apply`, then `--check` must be green. Never hand-edit deployed copies.
5. **Evidence ledger per run** — pipeline changes must keep the offline replay acceptance green:
   - `engines/bugfix-agent`: `--replay replays/1081242.json`
   - `engines/story-agent`: `tests/` (70 assertions) + `--replay replays/story-A-demo.json`
6. Lessons follow `private/lessons/TEMPLATE.md` and must end with a "rules landed" section.

## Local checks before committing

```bash
python3 hub/kb-directory-gen.py --check     # no unregistered dead links
bash hub/sync-ai-tools.sh --check           # hub drift = 0
bash tools/scrub-check.sh                   # see current baseline (export requires 0)
```
