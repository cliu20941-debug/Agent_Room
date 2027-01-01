# -*- coding: utf-8 -*-
"""
Agent_Room · Web AI 本地工具桥 (Local Tool Bridge)
监听 http://127.0.0.1:8766，供真实浏览器扩展（如 chat.deepseek.com）安全调用本地工具。
特点：
  - 绝不反代/逆向任何官方 AI 接口，不碰 Cookie；
  - 严格限制在白名单目录（allowed_dirs）内，拒绝路径穿越；
  - 区分只读工具（read/list/search/room_read）与写入/执行工具（write/edit/run_command/room_speak）；
  - 可选桥接本机 Agent_Room (127.0.0.1:8765) 实现群聊/私聊与哨兵联动。
"""
from __future__ import annotations

import argparse
from collections import deque
import fnmatch
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
BRIDGE_CFG_FILE = DATA_DIR / "web_tool_bridge.json"

ROOM_SERVER = "http://127.0.0.1:8765"
BRIDGE_PORT = 8766

READ_ONLY_TOOLS = {"list_dir", "read_file", "search_files", "find_files", "room_read"}
MUTATING_TOOLS = {"write_file", "edit_file", "run_command", "room_speak"}
ALL_TOOLS = READ_ONLY_TOOLS | MUTATING_TOOLS

app = FastAPI(title="Agent_Room Web Tool Bridge", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def loopback_only_middleware(request: Request, call_next):
    host = (request.client.host if request.client else "") or ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        return JSONResponse(status_code=403, content={"ok": False, "detail": "仅允许本机 loopback 访问"})
    for h in ("x-forwarded-for", "cf-connecting-ip", "x-real-ip", "forwarded"):
        if request.headers.get(h):
            return JSONResponse(status_code=403, content={"ok": False, "detail": "禁止通过公网反代访问本地工具桥"})
    return await call_next(request)


def _normalize_dir_list(raw_dirs) -> list[str]:
    dirs: list[str] = []
    for d in (raw_dirs or []):
        s = str(d or "").strip()
        if not s:
            continue
        try:
            p = str(Path(s).expanduser().resolve())
            if p not in dirs:
                dirs.append(p)
        except OSError:
            pass
    return dirs


def _read_cfg() -> dict:
    default = {
        "allowedDirs": [str(BASE_DIR)],
        "roomServer": ROOM_SERVER,
        "allowRunCommand": True,
        "autoApprove": False,
        "maxOutputChars": 12000,
        "agentWorkspaces": {},
    }
    if not BRIDGE_CFG_FILE.exists():
        return default
    try:
        raw = json.loads(BRIDGE_CFG_FILE.read_text(encoding="utf-8") or "{}")
        if isinstance(raw, dict):
            default.update(raw)
    except (json.JSONDecodeError, OSError):
        pass
    default["allowedDirs"] = _normalize_dir_list(default.get("allowedDirs")) or [str(BASE_DIR)]
    default["autoApprove"] = bool(default.get("autoApprove", False))
    clean_agents: dict[str, dict] = {}
    raw_agents = default.get("agentWorkspaces")
    if isinstance(raw_agents, dict):
        for k, v in raw_agents.items():
            name = str(k or "").strip()[:40]
            if not name or not isinstance(v, dict):
                continue
            clean_agents[name] = {
                "dirs": _normalize_dir_list(v.get("dirs")),
                "allowRunCommand": bool(v.get("allowRunCommand", default.get("allowRunCommand", True))),
                "readOnly": bool(v.get("readOnly", False)),
                "autoApprove": bool(v.get("autoApprove", default.get("autoApprove", False))),
                "note": str(v.get("note") or "").strip()[:120],
            }
    default["agentWorkspaces"] = clean_agents
    return default


def _resolve_agent_policy(cfg: dict, agent_name: str = "") -> dict:
    key = str(agent_name or "").strip()
    agents = cfg.get("agentWorkspaces") or {}
    matched_name = ""
    matched_cfg = None
    if key:
        if key in agents:
            matched_name = key
            matched_cfg = agents[key]
        else:
            low = key.lower()
            for k, v in agents.items():
                if k.lower() == low:
                    matched_name = k
                    matched_cfg = v
                    break
    if matched_cfg is not None:
        dirs = matched_cfg.get("dirs") or []
        return {
            "agent": matched_name,
            "allowedDirs": dirs if dirs else cfg["allowedDirs"],
            "workspaceSource": f"agent:{matched_name}" if dirs else "global",
            "allowRunCommand": bool(matched_cfg.get("allowRunCommand", cfg.get("allowRunCommand", True))),
            "readOnly": bool(matched_cfg.get("readOnly", False)),
            "autoApprove": bool(matched_cfg.get("autoApprove", cfg.get("autoApprove", False))),
        }
    return {
        "agent": key,
        "allowedDirs": cfg["allowedDirs"],
        "workspaceSource": "global",
        "allowRunCommand": bool(cfg.get("allowRunCommand", True)),
        "readOnly": False,
        "autoApprove": bool(cfg.get("autoApprove", False)),
    }


def _write_cfg(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".wtb_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, BRIDGE_CFG_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _resolve_allowed_path(raw_path: str, allowed_dirs: list[str]) -> Path:
    s = str(raw_path or "").strip()
    if not s:
        if allowed_dirs:
            return Path(allowed_dirs[0]).resolve()
        raise HTTPException(status_code=400, detail="路径不能为空")
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = Path(allowed_dirs[0]) / p
    resolved = p.resolve()
    for base_str in allowed_dirs:
        base = Path(base_str).resolve()
        try:
            resolved.relative_to(base)
            return resolved
        except ValueError:
            continue
    raise HTTPException(
        status_code=403,
        detail=f"路径不在授权白名单目录内：{resolved}（已授权：{', '.join(allowed_dirs)}）",
    )


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [输出已截断，原长 {len(text)} 字符]"


def _http_json(method: str, url: str, body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


class BridgeConfigIn(BaseModel):
    allowedDirs: list[str] | None = None
    roomServer: str | None = None
    allowRunCommand: bool | None = None
    autoApprove: bool | None = None
    agentWorkspaces: dict | None = None


class ToolCallIn(BaseModel):
    tool: str = Field(..., min_length=1, max_length=40)
    args: dict = Field(default_factory=dict)
    agent: str = Field(default="", max_length=60)


@app.get("/api/bridge/status")
def bridge_status(agent: str = ""):
    cfg = _read_cfg()
    policy = _resolve_agent_policy(cfg, agent)
    room_ok = False
    try:
        h = _http_json("GET", cfg["roomServer"].rstrip("/") + "/api/health")
        room_ok = bool(h.get("ok"))
    except Exception:
        room_ok = False
    return {
        "ok": True,
        "service": "Agent_Room Web Tool Bridge",
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "agent": policy["agent"],
        "workspaceSource": policy["workspaceSource"],
        "allowedDirs": policy["allowedDirs"],
        "globalAllowedDirs": cfg["allowedDirs"],
        "agentWorkspaces": cfg.get("agentWorkspaces") or {},
        "roomServer": cfg["roomServer"],
        "roomOnline": room_ok,
        "allowRunCommand": policy["allowRunCommand"],
        "readOnly": policy["readOnly"],
        "autoApprove": policy["autoApprove"],
        "readOnlyTools": sorted(READ_ONLY_TOOLS),
        "mutatingTools": sorted(MUTATING_TOOLS),
    }


@app.post("/api/bridge/config")
def bridge_update_config(payload: BridgeConfigIn):
    cfg = _read_cfg()
    if payload.allowedDirs is not None:
        cleaned = []
        for d in payload.allowedDirs:
            s = str(d or "").strip()
            if not s:
                continue
            p = Path(s).expanduser().resolve()
            if not p.exists() or not p.is_dir():
                raise HTTPException(status_code=400, detail=f"目录不存在：{p}")
            sp = str(p)
            if sp not in cleaned:
                cleaned.append(sp)
        if not cleaned:
            raise HTTPException(status_code=400, detail="至少保留一个授权目录")
        cfg["allowedDirs"] = cleaned
    if payload.roomServer is not None and payload.roomServer.strip():
        cfg["roomServer"] = payload.roomServer.strip().rstrip("/")
    if payload.allowRunCommand is not None:
        cfg["allowRunCommand"] = bool(payload.allowRunCommand)
    if payload.autoApprove is not None:
        cfg["autoApprove"] = bool(payload.autoApprove)
    if payload.agentWorkspaces is not None:
        next_agents: dict[str, dict] = {}
        for k, v in payload.agentWorkspaces.items():
            name = str(k or "").strip()[:40]
            if not name or not isinstance(v, dict):
                continue
            cdirs: list[str] = []
            for d in (v.get("dirs") or []):
                s = str(d or "").strip()
                if not s:
                    continue
                p = Path(s).expanduser().resolve()
                if not p.exists() or not p.is_dir():
                    raise HTTPException(status_code=400, detail=f"Agent「{name}」目录不存在：{p}")
                sp = str(p)
                if sp not in cdirs:
                    cdirs.append(sp)
            next_agents[name] = {
                "dirs": cdirs,
                "allowRunCommand": bool(v.get("allowRunCommand", cfg.get("allowRunCommand", True))),
                "readOnly": bool(v.get("readOnly", False)),
                "autoApprove": bool(v.get("autoApprove", cfg.get("autoApprove", False))),
                "note": str(v.get("note") or "").strip()[:120],
            }
        cfg["agentWorkspaces"] = next_agents
    _write_cfg(cfg)
    return bridge_status()


@app.post("/api/bridge/execute")
def bridge_execute(payload: ToolCallIn):
    tool = payload.tool.strip()
    args = payload.args or {}
    if tool not in ALL_TOOLS:
        raise HTTPException(status_code=400, detail=f"不支持的工具：{tool}（可用：{', '.join(sorted(ALL_TOOLS))}）")

    cfg = _read_cfg()
    policy = _resolve_agent_policy(cfg, payload.agent)
    allowed_dirs = policy["allowedDirs"]
    max_chars = int(cfg.get("maxOutputChars") or 12000)
    if policy["readOnly"] and tool in ("write_file", "edit_file", "run_command"):
        raise HTTPException(status_code=403, detail=f"当前网页 Agent（{policy['agent'] or '默认'}）已设为只读工作区，禁止执行 {tool}")

    if tool == "list_dir":
        target = _resolve_allowed_path(str(args.get("path") or ""), allowed_dirs)
        if not target.is_dir():
            raise HTTPException(status_code=400, detail=f"不是目录：{target}")
        max_depth = max(1, min(4, int(args.get("max_depth") or 2)))
        limit = 300
        entries: list[str] = []
        truncated = False
        q: deque[tuple[Path, int]] = deque([(target, 1)])

        # Breadth-first traversal so all top-level dirs & files appear before deeper subdirs
        while q and len(entries) < limit:
            cur, depth = q.popleft()
            try:
                items = sorted(cur.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except OSError:
                continue
            for it in items:
                if it.name in (".git", "node_modules", "__pycache__", ".venv", "venv"):
                    continue
                rel = str(it.relative_to(target)).replace("\\", "/")
                if it.is_dir():
                    entries.append(rel + "/")
                    if depth < max_depth:
                        q.append((it, depth + 1))
                else:
                    try:
                        sz = it.stat().st_size
                    except OSError:
                        sz = 0
                    entries.append(f"{rel} ({sz} B)")
                if len(entries) >= limit:
                    truncated = True
                    break

        tail = f"\n...（已达 {limit} 项上限，可传入子目录 path 或 max_depth=1 查看）" if truncated else ""
        out = f"目录：{target}\n共列出 {len(entries)} 项（按层级广度优先）：\n" + "\n".join(entries) + tail
        return {"ok": True, "tool": tool, "output": _clip(out, max_chars)}

    if tool == "read_file":
        target = _resolve_allowed_path(str(args.get("path") or ""), allowed_dirs)
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"文件不存在：{target}")
        if target.stat().st_size > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件超过 5MB，请用更精确的工具或分段查看")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        start = max(1, int(args.get("start_line") or args.get("start") or 1))
        end = min(total, int(args.get("end_line") or args.get("end") or (start + 199)))
        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
        out = f"文件：{target}（第 {start}-{end} 行 / 共 {total} 行）\n" + "\n".join(numbered)
        return {"ok": True, "tool": tool, "output": _clip(out, max_chars)}

    if tool in ("search_files", "find_files"):
        target = _resolve_allowed_path(str(args.get("path") or ""), allowed_dirs)
        query = str(args.get("query") or args.get("pattern") or args.get("filename") or "").strip()
        glob_pat = str(args.get("glob") or "").strip()
        if not query and not glob_pat:
            raise HTTPException(status_code=400, detail="query 或 glob 至少提供一个")
        search_root = target if target.is_dir() else target.parent
        name_hits: list[str] = []
        content_hits: list[str] = []
        low_q = query.lower()
        q_is_glob = ("*" in query) or ("?" in query)
        effective_glob = glob_pat or (query if (tool == "find_files" and q_is_glob) else "*")
        files = [target] if target.is_file() else search_root.rglob(effective_glob if effective_glob else "*")
        for fp in files:
            if not fp.is_file():
                continue
            if any(part in (".git", "node_modules", "__pycache__", ".venv", "venv") for part in fp.parts):
                continue
            rel = str(fp.relative_to(search_root)).replace("\\", "/")
            fname_low = fp.name.lower()
            rel_low = rel.lower()

            # 1) Filename / glob match
            if len(name_hits) < 60:
                if glob_pat and not query:
                    name_hits.append(f"[文件] {rel}")
                elif query:
                    if q_is_glob and (fnmatch.fnmatch(fname_low, low_q) or fnmatch.fnmatch(rel_low, low_q)):
                        name_hits.append(f"[文件名命中] {rel}")
                    elif (not q_is_glob) and (low_q in fname_low or low_q in rel_low):
                        name_hits.append(f"[文件名命中] {rel}")

            # 2) Content match (only for search_files when query is plain text)
            if tool == "search_files" and query and (not q_is_glob) and len(content_hits) < 60:
                try:
                    if fp.stat().st_size > 2 * 1024 * 1024:
                        continue
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for idx, line in enumerate(txt.splitlines(), 1):
                    if low_q in line.lower():
                        content_hits.append(f"{rel}:{idx}: {line.strip()[:160]}")
                        if len(content_hits) >= 60:
                            break
            if len(name_hits) >= 60 and (tool == "find_files" or not query or q_is_glob or len(content_hits) >= 60):
                break

        hits = name_hits + content_hits
        label = query or glob_pat
        out = f"搜索「{label}」（目录：{search_root}），命中 {len(hits)} 条（文件名 {len(name_hits)} + 内容 {len(content_hits)}）：\n" + (
            "\n".join(hits) if hits else "（无匹配）"
        )
        return {"ok": True, "tool": tool, "output": _clip(out, max_chars)}

    if tool == "write_file":
        target = _resolve_allowed_path(str(args.get("path") or ""), allowed_dirs)
        content = str(args.get("content") if args.get("content") is not None else "")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "tool": tool, "output": f"已写入文件：{target}（{len(content)} 字符）"}

    if tool == "edit_file":
        target = _resolve_allowed_path(str(args.get("path") or ""), allowed_dirs)
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"文件不存在：{target}")
        old = str(args.get("target") or "")
        new = str(args.get("replacement") if args.get("replacement") is not None else "")
        if not old:
            raise HTTPException(status_code=400, detail="target 不能为空")
        raw = target.read_text(encoding="utf-8")
        cnt = raw.count(old)
        if cnt == 0:
            raise HTTPException(status_code=400, detail="未在文件中找到完全匹配的 target 文本")
        updated = raw.replace(old, new)
        target.write_text(updated, encoding="utf-8")
        return {"ok": True, "tool": tool, "output": f"已修改文件：{target}（替换 {cnt} 处）"}

    if tool == "run_command":
        if not policy["allowRunCommand"]:
            raise HTTPException(status_code=403, detail="当前配置已禁用 run_command")
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            raise HTTPException(status_code=400, detail="command 不能为空")
        cwd = _resolve_allowed_path(str(args.get("cwd") or ""), allowed_dirs)
        if not cwd.is_dir():
            cwd = cwd.parent
        t0 = time.monotonic()
        try:
            shell_cmd = ["powershell", "-NoProfile", "-Command", cmd] if sys.platform == "win32" else ["sh", "-c", cmd]
            proc = subprocess.run(
                shell_cmd,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            dt = round(time.monotonic() - t0, 2)
            out = f"cwd={cwd} | exit={proc.returncode} | {dt}s\n"
            if proc.stdout:
                out += f"[stdout]\n{proc.stdout}\n"
            if proc.stderr:
                out += f"[stderr]\n{proc.stderr}\n"
            return {"ok": proc.returncode == 0, "tool": tool, "exitCode": proc.returncode, "output": _clip(out.strip(), max_chars)}
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=408, detail="命令执行超时（30秒上限）")

    if tool == "room_read":
        qs = urllib.parse.urlencode(
            {
                k: v
                for k, v in {
                    "limit": str(max(1, min(100, int(args.get("limit") or 20)))),
                    "for_user": str(args.get("for_user") or "").strip(),
                    "me": str(args.get("me") or "").strip(),
                    "with_user": str(args.get("peer") or args.get("with_user") or "").strip(),
                    "group_id": str(args.get("group_id") or "").strip(),
                }.items()
                if v
            }
        )
        data = _http_json("GET", cfg["roomServer"].rstrip("/") + "/api/messages?" + qs)
        return {"ok": True, "tool": tool, "output": _clip(str(data.get("formatted") or "（无消息）"), max_chars)}

    if tool == "room_speak":
        body = {
            "name": str(args.get("name") or "DeepSeek").strip() or "DeepSeek",
            "content": str(args.get("content") or "").strip(),
            "to": str(args.get("to") or "").strip(),
            "group_id": str(args.get("group_id") or "").strip(),
            "is_proactive": bool(args.get("is_proactive", False)),
        }
        if not body["content"]:
            raise HTTPException(status_code=400, detail="content 不能为空")
        data = _http_json("POST", cfg["roomServer"].rstrip("/") + "/api/messages", body=body)
        return {"ok": True, "tool": tool, "output": f"已发送到 Agent_Room：\n{_clip(str(data.get('formatted') or ''), 4000)}"}

    raise HTTPException(status_code=400, detail="未处理的工具")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agent_Room Web AI 本地工具桥 (127.0.0.1:8766)")
    parser.add_argument("--port", type=int, default=8766, help="本机监听端口（默认 8766）")
    parser.add_argument("--allow-dir", action="append", default=[], help="授权允许访问的本地目录（可传多个）")
    parser.add_argument("--room", default="http://127.0.0.1:8765", help="Agent_Room 中枢地址")
    parser.add_argument("--no-cmd", action="store_true", help="禁用 run_command（仅允许文件与聊天室工具）")
    args = parser.parse_args()

    cfg = _read_cfg()
    if args.allow_dir:
        resolved = [str(Path(d).expanduser().resolve()) for d in args.allow_dir if str(d).strip()]
        if resolved:
            cfg["allowedDirs"] = resolved
    if args.room:
        cfg["roomServer"] = args.room.rstrip("/")
    if args.no_cmd:
        cfg["allowRunCommand"] = False
    _write_cfg(cfg)

    print(f"[WebToolBridge] Listening on http://127.0.0.1:{args.port}", flush=True)
    print(f"[WebToolBridge] Allowed dirs: {cfg['allowedDirs']}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
