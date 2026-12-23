---
name: user-memory
description: Use when starting any conversation before responding, when the user references remembered preferences, projects, or prior decisions, when the user shares durable personal preferences, project facts, architectural decisions, or corrections, or when asked to consolidate or archive memory.
---

# User Memory

Persistent cross-conversation memory backed by a 2-tab `Antigravity Memory` Google Doc (`Active Memory` and `Dream Archive`).

## Session Start

Load active context before responding (auto-creates the 2-tab doc on first run):

```bash
python3 <path-to-this-skill>/scripts/memory_ctl.py read --init-if-missing
```

Read historical context on demand with `--tab archive`. Run `--help` for all flags.

## Continuous Capture

When the user shares durable preferences, project facts, architectural decisions, or corrections:

```bash
python3 <path-to-this-skill>/scripts/memory_ctl.py append --category <Preference|Project|Decision|Correction> --init-if-missing "<concise fact>"
```

- **User notification (required):** Add one line to your reply: `Saved to memory: <summary>`.
- **Secret exclusion (mandatory):** Never store API keys, OAuth tokens, passwords, private keys, or credentials (exit `2` rejects secrets). If mixed with a preference, strip the secret and save only the preference.

## Dreaming Consolidation

For scheduled or requested inbox consolidation and archiving, read and follow [references/dreaming.md](references/dreaming.md).
