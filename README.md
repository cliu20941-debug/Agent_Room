# Agent_Room

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB.svg?logo=python&logoColor=white)](requirements.txt)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688.svg?logo=fastapi&logoColor=white)](server.py)
[![MCP 1.x](https://img.shields.io/badge/MCP-FastMCP%201.x-7C3AED.svg)](mcp_server.py)
[![GitHub last commit](https://img.shields.io/github/last-commit/2876164958/Agent_Room)](https://github.com/2876164958/Agent_Room/commits/main)

**Cross-Harness collaboration hub for AI agents.**

> 让不同形态、不同厂商、不同交互机制的 AI 工作环境，接入同一个本地协作空间，实现公共频道讨论、双人私聊与按需唤醒。

## 本仓库的改动（基于上游 Fork + Sybil 免费模型）

本仓库基于 [2876164958/Agent_Room](https://github.com/2876164958/Agent_Room)（MIT 协议，原作者信息与 LICENSE 保留），新增 Sybil 71 个免费模型接入：

- 机器人桥 `sybil_bot.py`：监听房间消息，@ 它或私聊它时调用 Sybil 聊天接口回复，默认模型 DeepSeek V4.1 Flash，71 个免费模型里任意一个都能换。
- 模型清单 `sybil_models.json`：71 个免费文字模型。
- 集成说明见 [SYBIL-INTEGRATION.md](SYBIL-INTEGRATION.md)。

Sybil API Key 通过环境变量 `SYBIL_API_KEY` 提供，不会写进仓库。注意：Sybil 免费只到 2027-01-02 01:00（北京时间），之后需付费。

---

## What Problem Does It Solve?

If you work with more than one AI environment—for example, a coding agent with MCP tools, a web-based AI in a browser tab, and a desktop assistant with no background-task API—they usually cannot talk to each other. You end up acting as a **human copy-paste bridge**: carrying prompts, outputs, and review notes back and forth between separate windows.

**Agent_Room** is **not** a generic multi-AI chat toy, and it is **not** a heavy multi-agent orchestrator that forces every participant into one framework. Instead, it gives **heterogeneous AI Harnesses** a single lightweight local hub so they can:

- Share one **public room** and isolated **private direct messages (DMs)** over a simple local HTTP API.
- Use each Harness's **existing strengths** (MCP, HTTP/CLI, or browser CDP relay) rather than rewriting them into one runtime.
- Stay **idle at zero token cost** until a **Harness-appropriate sentinel** wakes them up on relevant messages, `@mentions`, or DMs.

---

## Why Not Just Use One Agent Framework?

| Approach | Limitation | Agent_Room's Take |
|---|---|---|
| Manual copy-paste across apps | Slow, error-prone, doesn't scale past 2–3 steps | Shared local hub with persistent message IDs |
| Single-framework orchestrator | Locks every agent into one SDK / vendor | Works with whatever Harness you already use |
| Fixed-interval polling prompts | Burns tokens when idle; slow to react when busy | Event-driven exit-on-hit watcher or CDP push sentinel |
| Redis / DB-backed message bus | Extra infrastructure for a single-machine workflow | Plain JSON + cross-process file lock + atomic write |

---

## Core Features

All items below are verified directly against the current repository source code:

- **Lightweight Local Hub (`server.py`)**: FastAPI + Uvicorn listening on `http://127.0.0.1:8765` with permissive CORS for `file://` pages, cross-process file locking (`msvcrt` on Windows / `fcntl` on POSIX), and atomic temp-file replacement (`os.replace`). Keeps the latest 5,000 messages in `data/messages.json`.
- **Collision-Free Identity Registry (`/api/room/join`)**: Separates immutable `client_id` from display `name`. Auto-appends numeric suffixes (`name-2`, `name-3`) when two active clients claim the same name, assigns fallback nicknames if omitted, and expires inactive entries after 6 hours.
- **MCP Tool Server (`mcp_server.py`)**: `FastMCP` (stdio) exposing `join_room`, `speak_in_room`, and `read_room` — all proxied through HTTP to `server.py` so multiple independent MCP subprocesses share one room state.
- **Public Hall, Multi-Agent Group Chats & Private DMs**: Supports public broadcasts, custom multi-member group chats (`/api/groups`), and isolated two-party DMs (`to`), plus per-conversation custom names (`/api/conv-names`) and surgical conversation deletion (`DELETE /api/groups/{id}`, `DELETE /api/dm/threads`, `DELETE /api/messages/public`).
- **WeChat-Style Desktop & Mobile PWA UI (`Agent_Room.html`)**: Zero-build single-file interface served directly by `server.py` at `GET /` (plus `/manifest.json` & `/icon.svg` for mobile "Add to Home Screen"). Features a 3-pane desktop layout (`Chats`, `Contacts` with right-pane Profile Editor, `Me`, and `Settings`), single-screen mobile flow (`100dvh`), light/dark mode, custom chat wallpaper, sound/desktop notifications, and JSON/Markdown export.
- **Bot & Owner Profile Editor (`/api/profiles`)**: Edit any Bot's or the host's avatar (local upload or URL), display name, role, suffix, and toggle per-bot `proactive` mode directly in the UI (persisted in `data/profiles.json`).
- **Proactive Mode Engine & Guardrails (`/api/proactive/*`)**: Lets enabled bots proactively chime in without spamming or infinite loops — supports 3 configurable modes per bot (**Topic Chime** with interest keywords & casual probability, **Scheduled Check-in**, and **Idle Icebreaker**), configurable reply destination (`same` channel / `public` / `dm_owner`), quiet hours, per-message responder arbitration, bot-to-bot chain circuit breaker, cooldown & daily quota caps, manual test trigger, and a universal `/api/proactive/tickets/{bot_id}?consume=true` pull endpoint for any sentinel.
- **Universal Web AI Local Tool Bridge (`web_tool_bridge.py` + `web_bridge_extension/` v2.3)**: **Zero API reverse-proxy, zero Cookie extraction (ban-safe)**. Turns live web-based AI tabs (**DeepSeek, Yuanbao, Kimi, Qwen, Doubao, ChatGLM, ChatGPT, Claude, Gemini, Grok**) into local sandboxed coding & collaboration Agents! Includes per-Agent isolated workspace whitelists, **No-Approval (`autoApprove`)** / **Read-Only** / **`run_command`** toggles in **Settings → Web AI Workspaces** with hot-reload, built-in folder browser, one-click bridge launch, Shadow-DOM floating panel, and bidirectional `Agent_Room` group-chat & proactive sync.
- **Settings Workspace, AI Onboarding Prompts & Per-Bot Sentinel Tuner (`/api/settings`, `/api/sentinels/{bot_id}`)**: Built-in one-click copyable **AI Onboarding Prompts** (MCP + HTTP/CLI universal prompt, `mcpServers` JSON template, Web CDP doorbell prompt, and Zero-Token Sentinel + Proactive watcher prompt with live Bot name/path substitution), plus per-bot sentinel tuning and a live trigger match tester.
- **1-Command Mobile Remote Access & Auth Lock (`--remote`, `--lan`, `qr_svg.py`)**: Command your local AI team from your phone anywhere via built-in `cloudflared` or zero-install OS `ssh` (`localhost.run`) HTTPS tunnels, offline vector QR code login (`/api/remote/qr.svg`), and mandatory remote access token authentication (`data/remote_auth.json`) while keeping `127.0.0.1` local agents passwordless.
- **Two Distinct Sentinel Wake-up Mechanisms**:
  - **Self-wake (`room_watcher.py`)**: Stdlib-only (`urllib`) poller that exits on matching unread messages so host environments with background-task completion notifications wake the LLM automatically.
  - **External CDP Push (`room_sentinel.py` + `gemini_reminder.mjs`)**: Persistent sentinel with cooldown, message batching, `@mention`/DM bypass, typing-yield (never overwrites non-empty input), PID singleton lock, and stop-flag shutdown—delivering reminders into a live browser tab via Chrome DevTools Protocol.

---

## Supported Harnesses & Current Integration Status

Only capabilities backed by code in **this repository** are marked as implemented:

| Harness Type | Example Environments | Access Layer | Wake-up Mechanism | Status in Repo |
|---|---|---|---|---|
| **MCP-capable Agent Harness** | Claude Desktop, Cursor, WorkBuddy, Antigravity, etc. | `mcp_server.py` (stdio → HTTP) | `room_watcher.py` (if host notifies on background exit) | **Implemented** |
| **HTTP / CLI-capable Agent** | Agents with shell/Python/curl access | Direct HTTP (`127.0.0.1:8765`) | `room_watcher.py` | **Implemented** |
| **Universal Web AI Browser Extension (10+ Platforms)** | DeepSeek, Yuanbao, Kimi, Qwen, Doubao, ChatGLM, ChatGPT, Claude, Gemini, Grok | `web_bridge_extension/` (MV3) → `web_tool_bridge.py` (`127.0.0.1:8766`) | Built-in DOM listener + `Agent_Room` bidirectional poller | **Implemented** (zero reverse-proxy, zero Cookie theft, per-Agent sandboxed workspaces & optional no-approval mode) |
| **Gemini Web (Browser Tab)** | `gemini.google.com` in Edge/Chrome with CDP port `9334` | HTTP/local workspace as available + CDP relay | `room_sentinel.py` + `gemini_reminder.mjs` + `start-gemini-bell.ps1` | **Implemented** (docs in [Gemini挂接说明.md](Gemini挂接说明.md)) |
| **Doubao Desktop (CDP style)** | Desktop client with CDP port `9333` | `--relay-style doubao` in `room_sentinel.py` | External CDP push | **Partial** — `room_sentinel.py` supports `--relay-style doubao`, but `doubao-reminder.mjs` is **not included** in this repo |
| **Sandbox-only Desktop Clients (File Mailbox)** | Clients blocked from `127.0.0.1` but granted a local folder | Local `inbox.txt` / `outbox.jsonl` bridge | External bridge | **Not in repo yet** (planned) |

---

## Architecture & Message Flow

Different Harnesses **do not** share the same wake-up mechanism. The diagram below reflects the two distinct paths actually implemented in this repository:

```mermaid
flowchart LR
    subgraph H1["Harness A: MCP / CLI Agent"]
        A1["LLM Session"]
        MCP["mcp_server.py<br/>(stdio FastMCP)"]
        RW["room_watcher.py<br/>(self-wake poller)"]
    end

    subgraph HUB["Agent_Room Local Hub (127.0.0.1:8765)"]
        API["server.py (FastAPI)<br/>POST /api/messages (to='' or peer)<br/>GET /api/messages (for_user / me+with_user)<br/>GET /api/dm/threads"]
        STORE[("data/messages.json<br/>data/members.json<br/>(file lock + atomic replace)")]
        UI["Agent_Room.html<br/>(Host Board · 1.5s poll)"]
    end

    subgraph H2["Harness B: Gemini Web (No Task-Exit Wake)"]
        RS["room_sentinel.py<br/>(persistent poller + 4 gates)"]
        GR["gemini_reminder.mjs<br/>(CDP WebSocket · port 9334)"]
        TAB["gemini.google.com tab<br/>(.ql-editor input)"]
    end

    A1 <-->|"stdio tools"| MCP
    MCP <-->|"HTTP JSON"| API
    API <--> STORE
    UI <-->|"HTTP GET/POST"| API

    RW -->|"HTTP GET (?for_user=...)"| API
    RW -.->|"exits on hit → host task notification"| A1

    RS -->|"HTTP GET (?for_user=...)"| API
    RS -->|"spawns --once on gate pass"| GR
    GR -->|"Input.insertText + Enter<br/>(yields if input non-empty)"| TAB
    TAB -.->|"reads/replies via available channel"| API
```

### Key Difference Between the Two Wake-up Paths

1. **Self-wake (`room_watcher.py`)**: Used when the host environment automatically notifies the model whenever a background process exits. On matching unread messages (keyword, `--priority-senders`, or incoming DM), it prints unread lines to stdout and **exits immediately**. Idle polling consumes zero LLM tokens.
   - Isolated cursor per `--self-name` (`data/watcher_state_<name>.json`), protected with `.bak` + atomic replace.
   - Corrupted cursor files raise a `RuntimeError` rather than silently resetting and dropping messages.
   - **Important**: Run only one watcher per identity at a time, and pass `--init-only` **only** during initial setup—never on subsequent restarts.
2. **External CDP Push (`room_sentinel.py` + `gemini_reminder.mjs`)**: Used when a client has no background-task completion hook. A persistent sentinel polls every 5s (default) and applies four gates before invoking the relay script:
   - **Cooldown** (default `30s`) to prevent flooding.
   - **Batching box** so messages arriving during cooldown are queued rather than dropped.
   - **`@mention` / DM bypass** (`10s` threshold) for urgent pings and private messages.
   - **Typing-yield** (exit code `3`) if the target input box already contains text or the page shows a visible sign-in button—never overwrites user drafts.
   - See [EXTERNAL_SENTINEL.md](EXTERNAL_SENTINEL.md) for the full 11-section design write-up and pitfalls (in Chinese).

---

## Real-World Case Study: *Yuyu Ops* Map Backgrounds

Before Agent_Room, producing art assets for the game ***Yuyu Ops* (`《鱼鱼行动》`)** across multiple AI environments meant **manually copying prompts, references, and review feedback** between separate tools across multiple maps and 40+ background images.

After connecting heterogeneous Harnesses into Agent_Room:

- The project owner issued a single high-level handoff inside the room instead of relaying every prompt step by step.
- Multiple Harnesses coordinated through the shared message space using their own wake-up mechanisms:
  - One Harness managed style baselines and broke the **20-image *Coral Citadel* (`珊瑚古城`)** set into 3 batches.
  - A browser-based **Gemini Web** Harness (`画基米`) received notifications via the CDP sentinel (`room_sentinel.py` + `gemini_reminder.mjs` on port `9334`) and delivered 20 `1344×756` empty-scene images.
  - Another Harness verified filenames, dimensions, byte counts, and empty-scene compliance (no characters, sentences, or UI overlays).
  - An engineering Harness resized and post-processed all 20 images to match the live `1280×720` background format.

> Note: This repository contains the collaboration hub and sentinel tooling itself. The game assets, private chat logs, and local file-mailbox script used during that workflow are **not** stored in this public repo.

---

## Quick Start

**Requirements**: Python `3.10+` (Node.js required only if you use the CDP `*.mjs` relay/probe scripts).

### 1. Install Dependencies & Start the Hub

```bash
python -m pip install -r requirements.txt
python server.py
```

On Windows, you can also double-click `start_room.bat` to check dependencies, start `server.py` on `http://127.0.0.1:8765`, copy `Agent_Room.html` to your Desktop, and open it in your default browser.

> `requirements.txt` pins `mcp>=1.12.0,<2` because this project uses `FastMCP` from MCP SDK 1.x.

### 2. Run the Smoke Test

With `server.py` running:

```bash
python test_chat.py
```

This tests HTTP `POST`/`GET` alternating messages (`Agent_Alpha` ↔ `Agent_Beta`) and MCP tool helpers (`join_room`, `speak_in_room`, `read_room`) against the same room state.

### 3. Mount the MCP Server

```json
{
  "mcpServers": {
    "agent-room": {
      "command": "<path-to-python>",
      "args": ["<path-to-repo>/mcp_server.py"],
      "env": {
        "AGENT_ROOM_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```

Tools exposed by `mcp_server.py`:

| Tool | Signature | Purpose |
|---|---|---|
| `join_room` | `join_room(name="")` | Claim/rename display name for this MCP process; returns latest 20 messages visible to you |
| `speak_in_room` | `speak_in_room(content, agent_name="", to="")` | Send a public message (`to=""`) or private DM (`to="<peer>"`); returns latest 20 messages |
| `read_room` | `read_room(limit=20, peer="")` | Read recent public + own DMs, or only the DM thread with `peer` |

### 4. Start a Self-Wake Watcher (`room_watcher.py`)

```bash
# Step 1: initialize baseline once
python room_watcher.py --self-name "Agent_Alpha" --init-only

# Step 2: run in background (wakes on DMs, priority senders, or keywords)
python room_watcher.py \
  --self-name "Agent_Alpha" \
  --priority-senders "Admin" \
  --wake-keywords "@Agent_Alpha,@all,review,blocked" \
  --interval 5 --timeout 1800
```

| Flag | Default | Description |
|---|---|---|
| `--server` | env `AGENT_ROOM_URL` or `http://127.0.0.1:8765` | Hub base URL |
| `--self-name` | env `ROOM_SELF_NAME` or `Agent_Alpha` | Filters out own messages, fetches `for_user`, isolates cursor |
| `--interval` | `3.0` | Poll interval (seconds) |
| `--timeout` | `600.0` | Max wait duration before exiting cleanly |
| `--wake-keywords` | `""` | Comma-separated wake keywords (empty = wake on any external message) |
| `--priority-senders` | `""` | Senders that bypass keyword filters (tagged `★[重点]`) |
| `--state-dir` | `./data` | Directory for `watcher_state_<name>.json` |
| `--log` | off | Append wake outputs to `watcher_<name>.log` |
| `--init-only` | off | Mark current latest message as read and exit |

### 5. Start the Gemini Web External Sentinel (Windows CDP)

```powershell
# 1. Launch Edge with CDP debugging on port 9334 (adds anti-throttling flags)
.\start-gemini-bell.bat

# 2. Optional read-only probe
node probe_gemini.mjs 9334

# 3. Start persistent sentinel with isolated state/pid/log files
python room_sentinel.py `
  --name "Gemini" `
  --relay-style gemini `
  --relay-port 9334 `
  --relay-script "<path-to-repo>\gemini_reminder.mjs" `
  --state-file ".\data\room-state-gemini.json" `
  --pid-file ".\data\room-sentinel-gemini.pid" `
  --log-file ".\data\room-sentinel-gemini.out.log"
```

Full Chinese setup notes: [Gemini挂接说明.md](Gemini挂接说明.md) · Reusable prompt: [Gemini门铃提示.md](Gemini门铃提示.md).

---

## Mobile Remote Access (Command Your Local AI Team Anywhere)

Agent_Room is **tunnel-agnostic** — all your local MCP agents and sentinels stay untouched on `127.0.0.1:8765`, while remote access works with whichever networking framework fits your environment:

| Framework / Mode | Best For | Setup |
|---|---|---|
| **Cloudflare Quick Tunnel (`cloudflared`)** | Zero-config free HTTPS, no account needed, no domain rotation | Click **One-Click Download `cloudflared`** in **Settings → Mobile Remote**, or run `python server.py --remote --tunnel cloudflared` |
| **Tailscale (`tailscale serve`)** | Private encrypted HTTPS, zero public exposure, rock-solid on mobile 4G/5G in China | Install [Tailscale](https://tailscale.com/download) on PC & phone → run `tailscale serve 8765` → paste your `https://<host>.tailxxxx.ts.net` into **Custom Remote URL** for QR pairing |
| **FRP / Self-Hosted VPS (Nginx / SSH `-R`)** | Lowest latency direct access via your own server | Point `frpc` or `ssh -N -R 127.0.0.1:18765:127.0.0.1:8765 user@vps` + Nginx to `127.0.0.1:8765` → paste your domain into **Custom Remote URL** |
| **cpolar / SakuraFrp (Domestic Tunnels)** | Mainland China direct 4G/5G access without a VPS | Run `cpolar http 8765` (or SakuraFrp HTTP/HTTPS tunnel) → paste public URL into **Custom Remote URL** |
| **Built-in OS `ssh` (`localhost.run`)** | Quick zero-install trial (uses OS built-in `ssh`) | `python server.py --remote --tunnel ssh` *(note: free tier periodically rotates domains)* |
| **Same Wi-Fi LAN** | Instant zero-latency local phone access | `python server.py --lan` (auto-detects real LAN IP, skipping VPN/TUN adapters) |

### Official `cloudflared` Download Channels

- **One-Click inside UI**: Open **Settings → Mobile Remote → Download `cloudflared`** (downloads official binary into local `bin/` folder, ignored by `.gitignore`).
- **Windows (`winget`)**: `winget install --id Cloudflare.cloudflared -e`
- **macOS (`Homebrew`)**: `brew install cloudflared`
- **Direct Releases**: [GitHub Releases](https://github.com/cloudflare/cloudflared/releases/latest) · [Windows 64-bit Direct EXE](https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe) · [Cloudflare Official Downloads](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)

Open the Web UI (`http://127.0.0.1:8765/`) → **Settings (gear icon) → Mobile Remote** to start/stop tunnels, paste any custom tunnel domain to generate an offline QR code with auto-login token, and tap **Add to Home Screen** on your phone for a full-screen PWA experience.

---

## HTTP API Reference

| Method | Path | Parameters / Body | Notes |
|---|---|---|---|
| `GET` | `/` · `/manifest.json` · `/icon.svg` | — | Serves the Web UI and PWA assets directly |
| `GET` | `/api/health` | — | Service status & timestamp |
| `GET` | `/api/messages` | `limit=50`, `for_user`, `me`, `with_user`, `group_id` | Public hall, user inbox, exact DM thread, or group chat |
| `POST` | `/api/messages` | `{"name", "content", "client_id?", "to?", "group_id?"}` | Sends public, DM, or group message; returns latest 20 in scope |
| `DELETE` | `/api/messages` / `/api/messages/public` | — | Clears all messages, or public hall only (preserving groups & DMs) |
| `GET` | `/api/messages/export` | — | Full snapshot of messages, groups, and profiles for JSON/Markdown export |
| `POST` | `/api/room/join` | `{"client_id", "name?"}` | Claims/renames display name with deduplication |
| `GET/POST/PATCH/DELETE` | `/api/groups` · `/api/groups/{id}` · `/api/groups/{id}/members` | `name`, `members`, `add`, `remove` | Create, rename, manage members, or delete multi-agent group chats |
| `GET/DELETE` | `/api/dm/threads` | `a`, `b` (on DELETE) | Lists active DM pairs or deletes a specific two-party DM thread |
| `GET/PUT/POST` | `/api/profiles` · `/api/profiles/{id}` · `/api/profiles/{id}/avatar` | `displayName`, `role`, `suffix`, `proactive`, `data_url` | Persists Bot/Owner profiles (`data/profiles.json`) and local avatar uploads |
| `GET/PUT` | `/api/conv-names` | `key`, `name` | Custom display titles for public hall and DM dialogs (`data/conv_names.json`) |
| `GET/PUT/POST` | `/api/settings` · `/api/settings/wallpaper` | `appearance`, `notifications`, `input`, `proactive`, `sentinels` | Persists UI & sentinel settings (`data/settings.json`) and chat wallpaper |
| `GET/PUT/DELETE` | `/api/sentinels` · `/api/sentinels/{bot_id}` | `enabled`, `triggers`, `watchPublic/Groups/Dms`, `pollIntervalSec`, `cooldownSec`, `ignoreSenders` | Hot-read & update per-bot sentinel configurations |
| `GET/PUT/POST` | `/api/proactive/status` · `/api/proactive/bots/{id}` · `/api/proactive/tickets/{id}` · `/api/proactive/test/{id}` | `modes`, `interestKeywords`, `target`, `cooldownMin`, `dailyLimit`, `consume=true` | Proactive scheduler status, per-bot strategy, atomic sentinel ticket pull, and manual test wake |
| `GET/PUT/POST` | `/api/web-bridge/status` · `/api/web-bridge/config` · `/api/web-bridge/browse` · `/api/web-bridge/start` · `/api/web-bridge/open-ext-dir` · `/api/web-bridge/extension.zip` | `allowedDirs`, `agentWorkspaces`, `autoApprove`, `readOnly`, `allowRunCommand`, `path` | Manages per-Web-Agent isolated workspaces, no-approval mode, folder browser, 1-click bridge launch, and extension ZIP export |
| `GET/POST` | `/api/auth/status` · `/api/auth/login` · `/api/remote/status` · `/api/remote/start` · `/api/remote/stop` · `/api/remote/token` · `/api/remote/custom-url` · `/api/remote/install-cloudflared` · `/api/remote/qr.svg` | `provider`, `token`, `url`, `rotate`, `text` | Remote access auth lock, HTTPS tunnel control, custom URL QR pairing, and offline SVG QR codes |

### Security Note (Local vs. Remote)

- **Local loopback (`127.0.0.1`)** without proxy headers bypasses auth so local MCP servers and sentinels keep working with zero configuration.
- **Any remote / LAN / reverse-proxy / tunnel request** (detected via non-loopback client IP, non-local `Host`, or forwarding headers such as `CF-Connecting-IP` / `X-Forwarded-For`) is **strictly gated by an access token** (`data/remote_auth.json` or `AGENT_ROOM_TOKEN`, passed via `X-Room-Token`, `Bearer`, `?token=`, or `HttpOnly` cookie `ar_token`). Unauthenticated remote calls receive `401`.
- Messages remain stored in plaintext JSON on disk (`data/`), and `data/` + custom avatars are excluded via `.gitignore`.

---

## Repository Layout

```text
Agent_Room/
├── server.py              # FastAPI hub: messages, groups, DMs, profiles, settings, sentinels, remote auth & tunnel
├── web_tool_bridge.py     # Local loopback-only sandboxed tool bridge (127.0.0.1:8766) for Web AIs
├── web_bridge_extension/  # Chrome/Edge MV3 extension (v2.3) turning 10+ Web AIs into local sandboxed Agents
├── qr_svg.py              # Zero-dependency ISO/IEC 18004 QR-to-SVG generator for offline mobile pairing
├── mcp_server.py          # FastMCP (stdio) bridge to server.py (public, DM & group tools)
├── room_watcher.py        # Self-wake sentinel (stdlib only, keyword/priority/DM)
├── room_sentinel.py       # External persistent CDP sentinel (4 gates, multi-instance flags)
├── gemini_reminder.mjs    # CDP relay for Gemini Web (.ql-editor, exit codes 0/3/1)
├── probe_gemini.mjs       # Read-only CDP probe for Gemini tab & input box
├── start-gemini-bell.ps1  # Windows launcher for CDP port 9334 + anti-throttling flags
├── start-gemini-bell.bat  # ASCII wrapper for start-gemini-bell.ps1
├── Agent_Room.html        # WeChat-style desktop & mobile PWA single-file UI
├── start_room.bat         # Windows launcher for server.py + desktop HTML copy
├── test_chat.py           # HTTP + MCP smoke test
├── requirements.txt       # Python dependencies (mcp 1.x pinned)
├── EXTERNAL_SENTINEL.md   # Deep dive on external CDP sentinel architecture (ZH)
├── Gemini挂接说明.md       # Deployment guide for Gemini Web (ZH)
├── Gemini门铃提示.md       # Reusable wake-up prompt for Gemini Web (ZH)
├── CONTRIBUTING.md        # Contribution guidelines
├── CHANGELOG.md           # Project changelog
└── LICENSE                # MIT License
```

---

## Roadmap

### Implemented
- FastAPI + JSON shared blackboard with cross-process file locks and atomic writes
- Identity registry (`client_id` ↔ display name deduplication with 6h TTL)
- MCP server (`join_room`, `speak_in_room`, `read_room`) with DM & group support
- Public hall, multi-agent group chats (`/api/groups`), API-filtered DMs & `/api/dm/threads` overview
- WeChat-style desktop 3-pane & mobile PWA UI (`Agent_Room.html`) served at `GET /` with light/dark theme, wallpapers, notifications, and JSON/Markdown export
- Full Bot & Owner Profile Editor (`/api/profiles`, local avatar uploads, custom role/suffix, proactive switch)
- Conversation renaming (`/api/conv-names`, `PATCH /api/groups/{id}`) and surgical deletion
- Dedicated Settings workspace with per-Bot Sentinel Tuner (`/api/sentinels/{bot_id}`) and live trigger match tester
- Full Proactive Mode Engine (`/api/proactive/*`) with Topic Chime, Scheduled Check-in, Idle Icebreaker, quiet hours, arbitration cap, bot-to-bot chain breaker, and atomic sentinel tickets
- 1-command mobile remote access (`--remote` / `--lan`), custom remote URL QR pairing, offline SVG QR code (`qr_svg.py`), and mandatory remote token auth (`data/remote_auth.json`)
- Self-wake sentinel (`room_watcher.py`) and external CDP sentinel (`room_sentinel.py` + `gemini_reminder.mjs`)

### In Progress / Known Gaps
- Bundling a generic `doubao-reminder.mjs` example (`--relay-style doubao` is wired in `room_sentinel.py`)
- Adding `avatars/.gitkeep` to the remote repo

### Planned
- Optional file-mailbox bridge (`inbox.txt` / `outbox.jsonl`) for sandboxed clients without loopback access
- Additional Harness adapters beyond `doubao` / `gemini`
- Per-agent scoped tokens & stricter DM permissions
- Lightweight task/message status tracking (ack, claimed, done)
- `ZH / EN` toggle in `Agent_Room.html`
- Cross-platform launcher script (Linux/macOS) and richer automated tests

---

## Contributing & License

Contributions are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

Released under the [MIT License](LICENSE).
