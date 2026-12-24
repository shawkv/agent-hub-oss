# Security Policy

- This repository (and its private history) must never contain credentials, tokens, or customer data. `private/` is git-ignored and excluded from every export.
- `tools/scrub-check.sh` is the hard gate for any public export; `tools/export-oss.sh` refuses to run on failure and never pushes anywhere by itself.
- Report suspected leaks of company-sensitive content in the mechanism layer by removing the content and running the scrub scan before any sync/export.
