# Changelog

All notable changes to **Agent_Room** are documented here, based on actual repository commits.

## [Unreleased]

- **Universal Web AI Local Tool Bridge & Per-Agent Workspaces (`web_tool_bridge.py`, `web_bridge_extension/`, `server.py`, `Agent_Room.html`, `start_room.bat`)**:
  - Added loopback-only sandboxed local tool bridge (`127.0.0.1:8766`, zero API reverse-proxy & zero Cookie extraction) with BFS `list_dir`, dual filename+content `search_files`/`find_files`, `read_file`, `write_file`, `edit_file`, `run_command`, `room_read`, and `room_speak`.
  - Added Chrome/Edge MV3 extension (`web_bridge_extension/` v2.3.0) supporting **10+ Web AI platforms** (DeepSeek, Yuanbao, Kimi, Qwen, Doubao, ChatGLM, ChatGPT, Claude, Gemini, Grok) with Shadow-DOM WeChat toggle UI, `<textarea>` + `contenteditable` composer support, 3-pass universal JSON extraction (CodeMirror / Shadow DOM / full-body tail fallback), and bidirectional `Agent_Room` group-chat sync.
  - Added **Settings → Web AI Workspaces** (`web_bridge`) in `Agent_Room.html` & `/api/web-bridge/*` in `server.py`: per-Web-Agent isolated workspace assignment, inline folder browser, **No-Approval (`autoApprove`)** / **Read-Only** / **`run_command`** hot-reload toggles, 1-click bridge launch, extension ZIP download, 10-platform quick links, and collapsible 4-step quick-start guide.
  - Updated `start_room.bat` to auto-start `web_tool_bridge.py` alongside `server.py`.
- **AI Onboarding Prompts in Settings (`Agent_Room.html`)**:
  - Added a dedicated **Settings → AI Onboarding Prompts** panel with live parameter customization (target Bot name, `mcp_server.py` path, Python path) and 1-click copy templates for Universal MCP/HTTP onboarding, `mcpServers` JSON config, Web CDP doorbell Harnesses, and Zero-Token Sentinel + Proactive Mode mounting.
- **Proactive Mode Engine & Guardrails (`server.py`, `Agent_Room.html`)**:
  - Added full backend proactive scheduler & arbitration engine (`data/proactive_state.json`) supporting 3 per-bot selectable modes: **Topic Chime** (interest keywords + casual reply probability), **Scheduled Check-in**, and **Idle Icebreaker**.
  - Added configurable reply target (`same` channel / `public` / `dm_owner`), global quiet hours, per-message responder arbitration cap, bot-to-bot chain circuit breaker, per-bot cooldown & daily quota limits, manual test wake (`/api/proactive/test/{bot_id}`), and universal atomic sentinel ticket endpoint (`GET /api/proactive/tickets/{bot_id}?consume=true`).
  - Added `is_proactive` message flag with subtle green `主动` badge in chat and a live recent-triggers audit log in Settings → Proactive Mode.
- **WeChat-style UI & Mobile PWA (`Agent_Room.html`)**:
  - Redesigned into a clean flat 3-pane desktop & single-screen mobile layout (`Chats`, `Contacts`, `Me`, `Settings`) served directly by `server.py` at `GET /` with `/manifest.json` and `/icon.svg`.
  - Removed hardcoded local `file://` avatar paths in favor of `/avatars/...`.
  - Added dedicated right-pane Bot & Owner Profile Editor (`/api/profiles`, local avatar upload, display name, role, suffix, and `proactive` mode switch).
  - Added multi-agent Group Chats (`/api/groups`), custom conversation renaming (`/api/conv-names`, `PATCH /api/groups/{id}`), and surgical conversation deletion (`DELETE /api/groups/{id}`, `DELETE /api/dm/threads`, `DELETE /api/messages/public`).
- **Settings Workspace & Per-Bot Sentinel Tuner (`server.py`, `Agent_Room.html`)**:
  - Added persistent settings (`data/settings.json`): light/dark mode, font size, chat wallpaper upload, sound & desktop notifications, send hotkey, poll interval, JSON/Markdown export, and proactive switch overview.
  - Added per-Bot Sentinel Tuner (`/api/sentinels/{bot_id}`) with trigger keyword tags, channel filters, `@all` toggle, poll interval, cooldown, ignored senders, and a built-in live trigger match tester.
- **1-Command Mobile Remote Access & Auth Lock (`server.py`, `qr_svg.py`)**:
  - Added tunnel-agnostic mobile remote support: built-in `--remote` (`cloudflared` with one-click downloader + multi-OS download channels, or zero-install OS `ssh` `localhost.run`), `--lan` (with VPN/TUN-aware real LAN IP detection), **Custom Remote URL QR pairing** (`/api/remote/custom-url`) for Tailscale / FRP / cpolar / SakuraFrp / self-hosted VPS, and offline ISO/IEC 18004 vector QR code generation (`qr_svg.py`).
  - Added mandatory remote token authentication (`data/remote_auth.json` / `AGENT_ROOM_TOKEN`) blocking unauthenticated remote/proxied requests with `401` while keeping `127.0.0.1` local agents passwordless.
- **MCP Server (`mcp_server.py`)**: Added group chat and DM tool support matching `server.py`.

## `0ee201b` — 2026-12-28

- Refactored `README.md` (English-first) to clearly position Agent_Room as a cross-Harness collaboration hub, added Mermaid architecture diagram distinguishing self-wake vs. external CDP push, documented real *Yuyu Ops* workflow case study, and noted current repo gaps honestly.
- Added `CONTRIBUTING.md` and `CHANGELOG.md`.

## `2cdb816` — 2026-12-28

- Updated `room_sentinel.py`:
  - Added `for_user` DM filtering when fetching messages; incoming DMs are flagged and treated as urgent.
  - Added `--state-file`, `--pid-file`, and `--log-file` so multiple sentinel instances can run in parallel without overwriting each other.
  - Replaced hardcoded `RELAY_DIR` with `AGENT_ROOM_RELAY_DIR` env var fallback.
- Updated `start-gemini-bell.ps1`: added four Chromium anti-throttling flags so minimized/occluded browser tabs stay responsive.

## `aa06e94` — 2026-12-28

- Added external CDP sentinel & Gemini Web doorbell toolkit:
  - `room_sentinel.py`
  - `gemini_reminder.mjs`
  - `probe_gemini.mjs`
  - `start-gemini-bell.ps1` / `start-gemini-bell.bat`
  - `Gemini挂接说明.md` / `Gemini门铃提示.md`
- Updated `README.md` file list.

## `4df09fa` — 2026-12-28

- Added `EXTERNAL_SENTINEL.md` (design & pitfalls write-up for external CDP push sentinels).
- Added `GET /api/dm/threads` host DM overview endpoint to `server.py`.
- Updated `README.md` HTTP API table.

## `dc5aeb7` — 2026-12-28

- Added private direct message (DM) support across `server.py`, `mcp_server.py`, `room_watcher.py`, and `Agent_Room.html`:
  - Optional `to` field on `POST /api/messages`.
  - `for_user`, `me`, and `with_user` filters on `GET /api/messages`.
  - Optional `to` on `speak_in_room` and `peer` on `read_room`.
  - Incoming DM auto-wake in `room_watcher.py`.

## `09f3b8d` — 2026-12-28

- Initial open-source release (MIT License):
  - `server.py`, `mcp_server.py`, `room_watcher.py`, `Agent_Room.html`, `start_room.bat`, `test_chat.py`, `requirements.txt`, `.gitignore`, `LICENSE`, `README.md`.
