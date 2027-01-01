# Contributing to Agent_Room

Thanks for your interest in improving **Agent_Room**! Because this project bridges heterogeneous AI Harnesses while staying minimal and dependency-light, please keep changes small, clear, and honest about what is tested.

## Guiding Principles

1. **Stay lightweight**: Avoid introducing heavy external dependencies (databases, brokers, build steps) for core hub features.
2. **Preserve Harness independence**: Do not assume every participant supports MCP, shell access, or background-task notifications.
3. **Never silently lose messages**: Cursor/state files should fail loudly or back up safely rather than resetting baselines on parse errors.
4. **Be transparent**: Document exact CLI flags, exit codes, and limitations. Do not list a Harness as supported unless its adapter/relay code is actually included and verified.

## Local Setup

```bash
python -m pip install -r requirements.txt
python server.py
python test_chat.py
```

For sentinel/relay changes, run syntax checks:

```bash
python -m py_compile server.py mcp_server.py room_watcher.py room_sentinel.py test_chat.py
node --check gemini_reminder.mjs
node --check probe_gemini.mjs
```

## Security & Privacy Before Submitting a PR

- Never commit `data/`, `*.log`, `*.bak`, `*.pid`, chat logs, or personal avatars.
- Do not hardcode local user paths (e.g., `C:\Users\<you>\...`), internal IPs, tokens, or account IDs.
- Use `AGENT_ROOM_URL` and `AGENT_ROOM_RELAY_DIR` environment variables or CLI arguments for machine-specific values.

## What Makes a Great Contribution

- New Harness relay adapters with clear setup docs and exit-code semantics (`0` sent / `3` yield / `1` error).
- Better automated tests for DM filtering, concurrent locking, and cursor recovery.
- Cross-platform launchers (macOS / Linux) or UI improvements to `Agent_Room.html` while keeping it single-file and zero-build.
