# Google Docs Memory (`gdocs-agent-memory`)

Persistent, human-editable, cross-conversation memory for AI coding agents — backed by a 2-tab Google Doc (`Antigravity Memory`) in your own Google Drive, with client-side secret filtering and scheduled **"dreaming"** memory consolidation.

Ships as a dual **Agent Skill** (`skills/user-memory`) and **Antigravity Plugin** (`plugin.json` + `rules/AGENTS.md` + `skills/user-memory`) using pure Python 3.10+ standard library (`0` third-party `pip` packages).

*by Alexandre Freire Kawakami - December 24th 2026*

---

## Why Google Docs Memory?

- **User-Owned & Auditable:** Memories live in a styled Google Doc inside your own Google Drive — read, edit, comment on, or delete any bullet directly in Google Docs at any time.
- **Zero Hardcoded IDs:** `memory_ctl.py` discovers your `Antigravity Memory` doc via Google Drive exact-title search (or `ANTIGRAVITY_MEMORY_DOC_ID`) and resolves tab IDs dynamically by title (`Active Memory`, `Dream Archive`).
- **Two-Tier Token Efficiency:** Only `Active Memory` is loaded at session start. Completed projects, superseded decisions, and consolidation logs live in `Dream Archive` and are read only on demand.
- **O(1) Frictionless Capture:** Mid-session observations append directly below the `Inbox Queue:` callout at the end of `Active Memory` without fragile document index math.
- **Built-In Secret Guard:** `memory_ctl.py append` scans every candidate entry before calling `gdocs` and rejects API keys, OAuth tokens, GitHub PATs, AWS keys, Slack tokens, Bearer tokens, PEM private keys, and inline password assignments with exit code `2`.

---

## Prerequisites

1. **Python `3.10+`** (`python3` on `PATH`).
2. **Authenticated `gdocs` and `gdrive` CLIs:**
   - **In Google Antigravity:** Open **Plugins** (labeled **Customizations** in earlier 2.x layouts) and connect the official **Google Docs** (`gdocs`) and **Google Drive** (`gdrive`) plugins.
   - Verify authentication from an agent session or shell where the plugin binaries are available:
     ```bash
     gdocs auth status
     gdrive auth status
     ```
   - *Note:* If you explicitly set `ANTIGRAVITY_MEMORY_DOC_ID`, Drive search is bypassed and only `gdocs` is required.

---

## Installation

### 1. Agent Skills CLI (`npx skills`)

Install the portable `user-memory` skill across Claude Code, Gemini CLI, Codex, Cursor, Copilot, or Antigravity:

```bash
npx skills add alexandrefreire/gdocs-agent-memory
```

> **Tip for non-plugin runtimes:** To enable automatic recall at the start of every chat without manually invoking the skill, copy [`rules/AGENTS.md`](rules/AGENTS.md) into your global agent instructions file (for example `~/.gemini/GEMINI.md`, `~/.claude/CLAUDE.md`, or `~/.agents/AGENTS.md`).

### 2. Antigravity CLI (`agy plugin install`)

Install the complete Antigravity plugin bundle (`plugin.json`, always-on `rules/AGENTS.md`, and `skills/user-memory`):

```bash
agy plugin install https://github.com/alexandrefreire/gdocs-agent-memory
```

### 3. Antigravity Customizations / Plugins UI

1. Clone or download this repository.
2. Open Google Antigravity and navigate to **Plugins** (**Customizations**) in the left sidebar (**Installed > Plugins**), or copy/upload the plugin directory into `~/.gemini/config/plugins/gdocs-agent-memory` (global) or `.agents/plugins/gdocs-agent-memory` (workspace).
3. Ensure the **Google Docs Memory** plugin is enabled, alongside **Google Docs** and **Google Drive**.

---

## 2-Tab Document Architecture

On first run (`memory_ctl.py read --init-if-missing` or `memory_ctl.py init`), the skill idempotently creates a single Google Doc titled **`Antigravity Memory`** with two styled tabs:

| Tab | Tier | Loaded When | Sections |
| :--- | :--- | :--- | :--- |
| **`Active Memory`** | Hot Context | Every session start | `Profile & Preferences`<br>`Projects & Context`<br>`Decisions & Lessons`<br>`Recent Captures (Inbox)` *(ends with `Inbox Queue:` callout)* |
| **`Dream Archive`** | Cold Storage | On demand (`--tab archive`) & dreaming runs | `Completed Projects & Historical Context`<br>`Superseded Preferences & Decisions`<br>`Dreaming Consolidation Log` *(audit table)* |

Why does `Active Memory` end with the `Inbox Queue:` callout box and no trailing footer? Because `gdocs mutate append` appends to the end of the target tab — placing `Inbox Queue:` last guarantees every mid-chat capture lands cleanly inside `Recent Captures (Inbox)` in a single API call.

---

## `memory_ctl.py` CLI Reference

All deterministic discovery, caching, initialization, reading, secret validation, and inbox inspection live in [`skills/user-memory/scripts/memory_ctl.py`](skills/user-memory/scripts/memory_ctl.py):

```bash
# Resolve doc_id, doc_url, active_tab_id, and archive_tab_id (exits 3 if uninitialized)
python3 skills/user-memory/scripts/memory_ctl.py resolve --json

# Idempotently create or upgrade the 2-tab Antigravity Memory doc
python3 skills/user-memory/scripts/memory_ctl.py init [--title "Antigravity Memory"] [--date YYYY-MM-DD] [--json]

# Read Active Memory (default) or Dream Archive, optionally initializing on first run
python3 skills/user-memory/scripts/memory_ctl.py read [--tab active|archive] [--init-if-missing]

# Validate against secret patterns and append a timestamped capture to Recent Captures (Inbox)
python3 skills/user-memory/scripts/memory_ctl.py append \
  --category <Preference|Project|Decision|Correction> \
  [--date YYYY-MM-DD] \
  [--init-if-missing] \
  "Prefers Python 3.10+ stdlib unittest suites with zero external dependencies."

# Check whether Recent Captures (Inbox) has pending items awaiting consolidation
python3 skills/user-memory/scripts/memory_ctl.py check-inbox --json
```

### Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success |
| `1` | CLI execution, authentication, or validation error |
| `2` | Candidate memory rejected by the secret/credential scanner |
| `3` | Memory Doc (or required `Active Memory` / `Dream Archive` tabs) not initialized yet |

### Configuration Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `ANTIGRAVITY_MEMORY_DOC_ID` | *(unset — searches Drive by title)* | Pin a specific Google Doc ID (`<YOUR_GOOGLE_DOC_ID>`) and skip `gdrive` search |
| `GDOCS_MEMORY_CACHE_PATH` | `/tmp/gdocs-agent-memory-cache.json` | Override local metadata cache location (validated on read; auto-invalidated if tabs or doc change) |
| `GDOCS_BIN` | `gdocs` on `PATH` (or Antigravity fallback) | Explicit path to the `gdocs` binary |
| `GDRIVE_BIN` | `gdrive` on `PATH` (or Antigravity fallback) | Explicit path to the `gdrive` binary |

---

## Scheduled Weekly "Dreaming" Consolidation

Over a week of pair-programming sessions, `Recent Captures (Inbox)` accumulates raw timestamped bullets. A **dreaming** cycle ([`skills/user-memory/references/dreaming.md`](skills/user-memory/references/dreaming.md)) drains the inbox:

1. Runs `memory_ctl.py check-inbox --json` and **fast-exits in seconds** with zero writes if `has_pending` is `false`.
2. Resolves dynamic tab IDs via `memory_ctl.py resolve --json`.
3. Deduplicates and promotes durable observations into `Profile & Preferences`, `Projects & Context`, and `Decisions & Lessons`.
4. Moves completed projects and superseded decisions into `Dream Archive` and records an audit entry in `Dreaming Consolidation Log`.
5. Verifies `check-inbox --json` reports `count: 0`.

### Example Weekly Schedule Prompt (`/schedule`)

In Antigravity **Scheduled Tasks** (or via `/schedule`), set a weekly cron (for example `0 9 * * 0` — Sundays at 9:00 AM) with:

```text
Scheduled weekly memory consolidation ("dreaming"):
Activate the `user-memory` skill and follow `references/dreaming.md`. First run `python3 <path-to-skill>/scripts/memory_ctl.py check-inbox --json`; if `has_pending` is false, exit immediately without modifying the document and tell me no inbox captures needed consolidation. Otherwise promote durable inbox captures into Active Memory, move completed projects or superseded decisions to Dream Archive, log the run in Dreaming Consolidation Log, confirm the inbox is empty, and share the link to Antigravity Memory.
```

---

## Repository Layout

```text
gdocs-agent-memory/
├── plugin.json                                  # Antigravity Plugin v1 manifest
├── assets/
│   └── logo.svg                                 # 128x128 plugin icon
├── rules/
│   └── AGENTS.md                                # Always-on session recall & capture rule
├── skills/
│   └── user-memory/
│       ├── SKILL.md                             # Concise (<200 words) progressive-disclosure skill
│       ├── assets/
│       │   ├── active_template.json             # gdocs batch template for Active Memory
│       │   └── archive_template.json            # gdocs batch template for Dream Archive
│       ├── references/
│       │   └── dreaming.md                      # Consolidation & archival runbook
│       └── scripts/
│           └── memory_ctl.py                    # Stdlib CLI for resolve/init/read/append/check-inbox
└── tests/
    ├── eval_scenarios.md                        # Clean-room subagent behavioral evaluation suite
    ├── test_memory_ctl.py                       # Mocked CLI integration & edge-case unit tests
    └── test_repo_hygiene.py                     # Manifest, template, word-budget, & zero-PII scanner
```

---

## Development & Verification

Run the offline unit test suite and repository zero-PII/secret hygiene checks (no Google account or network access required):

```bash
python3 -m unittest discover -s tests -v
```

See [`tests/eval_scenarios.md`](tests/eval_scenarios.md) for end-to-end subagent behavioral evaluation scenarios against mocked `gdocs` and `gdrive` binaries.

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
