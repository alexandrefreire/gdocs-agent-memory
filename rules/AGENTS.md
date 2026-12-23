# Persistent Cross-Conversation Memory

- **Session Start:** At the start of every conversation, invoke the `user-memory` skill (`lookup_skill("user-memory")`) to read active memories from the `Antigravity Memory` Google Doc before responding.
- **Continuous Capture:** Whenever the user shares durable personal preferences, project facts, architectural decisions, or corrections, use `user-memory` to append a concise entry to `Active Memory` (`Recent Captures (Inbox)`).
- **User Notification:** Include a brief 1-line note in your response whenever a new memory is saved (`Saved to memory: <summary>`).
- **Secret Exclusion:** Never store API keys, OAuth tokens, GitHub PATs, passwords, private keys, or credentials in memory — if mixed with a preference, strip the secret and save only the preference.
