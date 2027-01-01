# -*- coding: utf-8 -*-
"""
Agent_Room 本地消息中枢 (FastAPI)
监听 http://127.0.0.1:8765，提供共享黑板式的消息读写接口。
使用跨进程文件锁 + 原子替换写入，保证多 Agent 并发安全。
"""
from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

import qr_svg

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
HTML_FILE = BASE_DIR / "Agent_Room.html"
DATA_DIR = BASE_DIR / "data"
AVATARS_DIR = BASE_DIR / "avatars"
DATA_FILE = DATA_DIR / "messages.json"
MEMBERS_FILE = DATA_DIR / "members.json"
GROUPS_FILE = DATA_DIR / "groups.json"
PROFILES_FILE = DATA_DIR / "profiles.json"
CONV_NAMES_FILE = DATA_DIR / "conv_names.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
PROACTIVE_STATE_FILE = DATA_DIR / "proactive_state.json"
WEB_BRIDGE_CFG_FILE = DATA_DIR / "web_tool_bridge.json"
WEB_BRIDGE_SCRIPT = BASE_DIR / "web_tool_bridge.py"
WEB_BRIDGE_EXT_DIR = BASE_DIR / "web_bridge_extension"
WEB_BRIDGE_PORT = 8766
AUTH_FILE = DATA_DIR / "remote_auth.json"
LOCK_FILE = DATA_DIR / "messages.lock"

SERVER_HOST = "127.0.0.1"
SERVER_PORT = 8765

DEFAULT_SENTINEL_BOTS = ["零重力喵", "Kimi", "肥鱼工程师", "豆包", "画基米", "拾"]

# 名字认领登记簿：超过 6 小时未活动的名字视为释放（防止客户端退出后占着名字不放）
MEMBER_TTL_SECONDS = 6 * 3600
NICK_POOL = [
    "深海来客", "夜航船", "回声", "盐汽水", "浮标", "珊瑚",
    "潮声", "蓝洞", "灯塔", "白浪", "暗流", "信天翁",
    "铁锚", "星砂", "雾灯", "远礁", "听风", "拾贝",
]

# 单进程内线程锁（FastAPI 线程池并发保护）
_thread_lock = threading.Lock()
# 文件锁不可重入，同一线程内嵌套加锁会死锁，用 RLock 配合重入计数保护
_state_lock = threading.RLock()

app = FastAPI(title="Agent_Room", version="1.0.0")

# 全量 CORS，允许桌面 file:// 页面直接跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


_PUBLIC_PATHS = {
    "/",
    "/index.html",
    "/manifest.json",
    "/icon.svg",
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/logout",
}


def _read_auth_unlocked() -> dict:
    env_tok = (os.environ.get("AGENT_ROOM_TOKEN") or "").strip()
    data: dict = {}
    if AUTH_FILE.exists():
        try:
            raw = json.loads(AUTH_FILE.read_text(encoding="utf-8") or "{}")
            if isinstance(raw, dict):
                data = raw
        except (json.JSONDecodeError, OSError):
            data = {}
    if env_tok:
        data["token"] = env_tok
    elif not str(data.get("token") or "").strip():
        data["token"] = secrets.token_urlsafe(14)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".auth_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, AUTH_FILE)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    return data


def _write_auth_unlocked(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".auth_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, AUTH_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _get_room_token() -> str:
    with file_lock():
        return str(_read_auth_unlocked().get("token") or "")


def _is_local_request(request: Request) -> bool:
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        return False
    # 任何经过反向代理/隧道（cloudflared、localhost.run、Nginx）的请求均视为远程来源
    for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded", "x-forwarded-host"):
        if request.headers.get(h):
            return False
    host_hdr = (request.headers.get("host") or "").strip().lower()
    if host_hdr:
        host_only = host_hdr.split("]")[0].lstrip("[") if host_hdr.startswith("[") else host_hdr.split(":")[0]
        if host_only not in ("127.0.0.1", "localhost", "::1"):
            return False
    return True


def _extract_request_token(request: Request) -> str:
    tok = (request.headers.get("x-room-token") or "").strip()
    if tok:
        return tok
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    qtok = (request.query_params.get("token") or "").strip()
    if qtok:
        return qtok
    ctok = (request.cookies.get("ar_token") or "").strip()
    if ctok:
        return ctok
    return ""


def _is_request_authorized(request: Request) -> bool:
    if _is_local_request(request):
        return True
    expected = _get_room_token()
    if not expected:
        return True
    provided = _extract_request_token(request)
    return bool(provided) and secrets.compare_digest(provided, expected)


@app.middleware("http")
async def remote_auth_middleware(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path in _PUBLIC_PATHS:
        return await call_next(request)
    if not _is_request_authorized(request):
        return JSONResponse(
            status_code=401,
            content={"ok": False, "detail": "远程访问需要口令验证"},
        )
    return await call_next(request)


def _detect_lan_ip() -> str:
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip not in candidates:
                candidates.append(ip)
    except OSError:
        pass
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["ipconfig"],
                text=True,
                errors="replace",
                creationflags=0x08000000,
                timeout=3,
            )
            for ip in re.findall(r"IPv4[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", out):
                if ip not in candidates:
                    candidates.append(ip)
        except Exception:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 53))
        ip = s.getsockname()[0]
        s.close()
        if ip not in candidates:
            candidates.insert(0, ip)
    except OSError:
        pass

    def score(ip: str) -> int:
        if ip.startswith(("127.", "169.254.", "198.18.", "198.19.", "0.")):
            return -1
        if ip.startswith("192.168."):
            return 3
        if ip.startswith("10."):
            return 2
        if ip.startswith("172."):
            try:
                sec = int(ip.split(".")[1])
                if 16 <= sec <= 31:
                    return 2
            except ValueError:
                pass
        return 1

    valid = [(score(ip), ip) for ip in candidates if score(ip) > 0]
    valid.sort(reverse=True)
    return valid[0][1] if valid else "127.0.0.1"


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_TUNNEL_URL_RE = re.compile(r"https://[a-zA-Z0-9._-]+\.(?:trycloudflare\.com|lhr\.life)")


def _find_cloudflared() -> str | None:
    local_name = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    local_bin = BIN_DIR / local_name
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("cloudflared")


def _download_cloudflared_binary() -> str:
    import platform
    import urllib.request

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    mach = platform.machine().lower()
    if sys.platform == "win32":
        fname = "cloudflared-windows-amd64.exe"
        dst = BIN_DIR / "cloudflared.exe"
    elif sys.platform == "darwin":
        arch = "arm64" if "arm" in mach or "aarch" in mach else "amd64"
        raise RuntimeError(f"macOS 请执行 brew install cloudflared ({arch})")
    else:
        arch = "arm64" if "arm" in mach or "aarch" in mach else "amd64"
        fname = f"cloudflared-linux-{arch}"
        dst = BIN_DIR / "cloudflared"

    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{fname}"
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    urllib.request.urlretrieve(url, str(tmp))
    if sys.platform != "win32":
        os.chmod(tmp, 0o755)
    os.replace(tmp, dst)
    return str(dst)


class _TunnelManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._provider: str = ""
        self._public_url: str = ""
        self._started_at: str = ""
        self._error: str = ""
        self._logs: deque[str] = deque(maxlen=25)
        self._url_event = threading.Event()

    def _reader(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                line = _ANSI_RE.sub("", raw_line).strip()
                if not line:
                    continue
                with self._lock:
                    self._logs.append(line)
                    m = _TUNNEL_URL_RE.search(line)
                    if m:
                        self._public_url = m.group(0)
                        self._error = ""
                        self._url_event.set()
        except Exception:
            pass
        finally:
            code = proc.poll()
            with self._lock:
                if self._proc is proc:
                    if not self._public_url and not self._error:
                        self._error = f"隧道进程已退出 (code={code})"
                    self._proc = None
                    self._url_event.set()

    def start(self, provider: str = "auto", port: int = 8765) -> dict:
        self.stop()
        cf_bin = _find_cloudflared()
        ssh_bin = shutil.which("ssh")

        chosen = (provider or "auto").strip().lower()
        if chosen == "auto":
            chosen = "cloudflared" if cf_bin else ("ssh" if ssh_bin else "")
        if chosen == "cloudflared":
            if not cf_bin:
                return self._set_err("未检测到 cloudflared（可点下方「一键安装 cloudflared」获得不换域名、不限速的稳定 HTTPS 隧道）")
            cmd = [cf_bin, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
        elif chosen == "ssh":
            if not ssh_bin:
                return self._set_err("未检测到系统 ssh 客户端，请安装 OpenSSH 或 cloudflared")
            null_dev = "NUL" if sys.platform == "win32" else "/dev/null"
            cmd = [
                ssh_bin,
                "-T",
                "-o", "StrictHostKeyChecking=no",
                "-o", f"UserKnownHostsFile={null_dev}",
                "-o", "ServerAliveInterval=25",
                "-o", "ServerAliveCountMax=3",
                "-o", "ExitOnForwardFailure=yes",
                "-R", f"80:127.0.0.1:{port}",
                "nokey@localhost.run",
            ]
        else:
            return self._set_err("未检测到可用的远程隧道工具（需要 cloudflared 或 ssh）")

        creationflags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        with self._lock:
            self._logs.clear()
            self._public_url = ""
            self._error = ""
            self._provider = chosen
            self._started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._url_event.clear()
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
            except Exception as e:
                self._error = f"启动隧道失败：{e}"
                return self.status()
            self._proc = proc

        t = threading.Thread(target=self._reader, args=(proc,), daemon=True)
        t.start()
        self._url_event.wait(timeout=14.0)
        return self.status()

    def _set_err(self, msg: str) -> dict:
        with self._lock:
            self._error = msg
        return self.status()

    def stop(self) -> dict:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._public_url = ""
            self._error = ""
            self._provider = ""
            self._started_at = ""
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return self.status()

    def status(self) -> dict:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            return {
                "running": running,
                "provider": self._provider if running or self._public_url else "",
                "publicUrl": self._public_url if running else "",
                "startedAt": self._started_at if running else "",
                "error": self._error,
                "logsTail": list(self._logs)[-8:],
            }


_tunnel = _TunnelManager()
atexit.register(_tunnel.stop)


@contextmanager
def file_lock():
    """跨平台跨进程文件锁（Windows 用 msvcrt，POSIX 用 fcntl）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _state_lock, _thread_lock:
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_RDWR)
        try:
            if sys.platform == "win32":
                import msvcrt

                # msvcrt.locking 锁定当前文件指针起的 1 字节，需先 seek(0)
                deadline = time.monotonic() + 15.0
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise TimeoutError("等待聊天室文件锁超时")
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    os.lseek(fd, 0, os.SEEK_SET)
                    try:
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_unlocked() -> list[dict]:
    if not DATA_FILE.exists():
        return []
    try:
        raw = DATA_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, list):
            return data
        return []
    except (json.JSONDecodeError, OSError):
        return []


def _write_unlocked(messages: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # 同目录临时文件 + os.replace 原子替换，避免半截 JSON 被读到
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".msg_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(messages, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, DATA_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _read_members_unlocked() -> dict:
    if not MEMBERS_FILE.exists():
        return {}
    try:
        data = json.loads(MEMBERS_FILE.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _write_members_unlocked(members: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".mem_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(members, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, MEMBERS_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _prune_members_unlocked() -> dict:
    now_ts = time.time()
    raw = _read_members_unlocked()
    active = {
        cid: info
        for cid, info in raw.items()
        if now_ts - float(info.get("ts", 0)) <= MEMBER_TTL_SECONDS
    }
    if len(active) != len(raw):
        _write_members_unlocked(active)
    return active


def _pick_auto_name(used: set[str]) -> str:
    import random

    candidates = list(NICK_POOL)
    random.shuffle(candidates)
    for base in candidates:
        if base not in used:
            return base
    while True:
        cand = f"{random.choice(NICK_POOL)}-{random.randint(100, 999)}"
        if cand not in used:
            return cand


def _claim_name_unlocked(client_id: str, desired: str) -> tuple[str, str]:
    """在持锁状态下认领名字，返回 (最终名字, 提示说明)。同名不同 client_id 视为撞名。"""
    active = _prune_members_unlocked()
    desired = (desired or "").strip()
    own_current = (active.get(client_id) or {}).get("name")

    # 其他 client_id 正在使用的名字集合
    used_by_others = {
        info["name"]
        for cid, info in active.items()
        if cid != client_id
    }

    if not desired:
        if own_current and own_current not in used_by_others:
            final = own_current
            note = f"继续沿用在房间的名字「{final}」。"
        else:
            final = _pick_auto_name(used_by_others)
            note = f"未指定名字，房间已自动为你分配外号「{final}」。"
    else:
        if desired in used_by_others:
            i = 2
            while f"{desired}-{i}" in used_by_others:
                i += 1
            final = f"{desired}-{i}"
            note = f"名字「{desired}」已被房间内其他成员使用，已自动为你改为「{final}」避免混淆。"
        else:
            final = desired
            if own_current and own_current != final:
                note = f"改名成功：你原来的名字「{own_current}」已更新为「{final}」。"
            else:
                note = f"登记成功，你在本聊天室的名字是「{final}」。"

    active[client_id] = {"name": final, "ts": time.time()}
    _write_members_unlocked(active)
    return final, note


def _read_groups_unlocked() -> list[dict]:
    if not GROUPS_FILE.exists():
        return []
    try:
        raw = GROUPS_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _write_groups_unlocked(groups: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".grp_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(groups, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, GROUPS_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _dedupe_names(items: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items or []:
        n = str(raw or "").strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _group_map_unlocked() -> dict[str, dict]:
    return {str(g.get("id")): g for g in _read_groups_unlocked() if g.get("id")}


def _read_profiles_unlocked() -> dict[str, dict]:
    if not PROFILES_FILE.exists():
        return {}
    try:
        raw = PROFILES_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _write_profiles_unlocked(profiles: dict[str, dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".prf_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(profiles, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, PROFILES_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


class ProfileUpdateIn(BaseModel):
    displayName: str | None = Field(default=None, max_length=60)
    role: str | None = Field(default=None, max_length=60)
    suffix: str | None = Field(default=None, max_length=40)
    avatar: str | None = Field(default=None, max_length=1000)
    proactive: bool | None = Field(default=None)
    resetAvatar: bool = Field(default=False)


class AvatarUploadIn(BaseModel):
    data_url: str = Field(..., min_length=20, max_length=8_000_000)


def _read_conv_names_unlocked() -> dict[str, str]:
    if not CONV_NAMES_FILE.exists():
        return {}
    try:
        raw = CONV_NAMES_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if str(k).strip() and str(v).strip()}
    except (json.JSONDecodeError, OSError):
        return {}


def _write_conv_names_unlocked(names: dict[str, str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".cnm_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONV_NAMES_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


class GroupRenameIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class ConvNameIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=200)
    name: str = Field(default="", max_length=60)


class SentinelUpdateIn(BaseModel):
    enabled: bool | None = None
    triggers: list[str] | None = None
    respondAtAll: bool | None = None
    watchPublic: bool | None = None
    watchGroups: bool | None = None
    watchDms: bool | None = None
    pollIntervalSec: float | None = Field(default=None, ge=0.5, le=120)
    cooldownSec: int | None = Field(default=None, ge=0, le=3600)
    ignoreSenders: list[str] | None = None
    note: str | None = Field(default=None, max_length=200)


class SettingsPatchIn(BaseModel):
    appearance: dict | None = None
    notifications: dict | None = None
    input: dict | None = None
    proactive: dict | None = None
    sentinels: dict | None = None


def _default_sentinel_cfg(bot_id: str) -> dict:
    return {
        "enabled": True,
        "triggers": [f"@{bot_id}"],
        "respondAtAll": True,
        "watchPublic": True,
        "watchGroups": True,
        "watchDms": True,
        "pollIntervalSec": 2,
        "cooldownSec": 0,
        "ignoreSenders": ["系统"],
        "note": "",
    }


def _normalize_sentinel_cfg(bot_id: str, raw: dict | None) -> dict:
    base = _default_sentinel_cfg(bot_id)
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    if isinstance(raw.get("triggers"), list):
        out["triggers"] = _dedupe_names([str(x) for x in raw["triggers"]])
    if "respondAtAll" in raw:
        out["respondAtAll"] = bool(raw["respondAtAll"])
    if "watchPublic" in raw:
        out["watchPublic"] = bool(raw["watchPublic"])
    if "watchGroups" in raw:
        out["watchGroups"] = bool(raw["watchGroups"])
    if "watchDms" in raw:
        out["watchDms"] = bool(raw["watchDms"])
    if "pollIntervalSec" in raw:
        try:
            v = float(raw["pollIntervalSec"])
            out["pollIntervalSec"] = max(0.5, min(120.0, round(v, 1)))
        except (TypeError, ValueError):
            pass
    if "cooldownSec" in raw:
        try:
            v = int(raw["cooldownSec"])
            out["cooldownSec"] = max(0, min(3600, v))
        except (TypeError, ValueError):
            pass
    if isinstance(raw.get("ignoreSenders"), list):
        out["ignoreSenders"] = _dedupe_names([str(x) for x in raw["ignoreSenders"]])
    if "note" in raw and raw["note"] is not None:
        out["note"] = str(raw["note"]).strip()[:200]
    return out


def _default_proactive_bot_cfg(bot_id: str) -> dict:
    default_kw = {
        "零重力喵": ["报错", "bug", "上线", "崩溃", "部署"],
        "Kimi": ["审单", "代码审查", "架构", "逻辑"],
        "肥鱼工程师": ["编码", "脚本", "重构", "接口"],
        "豆包": ["巡检", "复盘", "总结", "节奏"],
        "画基米": ["画图", "封面", "海报", "配色", "立绘"],
        "拾": ["公告", "发帖", "文案", "通知"],
    }.get(bot_id, [])
    return {
        "modes": {
            "topicChime": True,
            "scheduledCheck": False,
            "idleIcebreak": False,
        },
        "interestKeywords": list(default_kw),
        "casualChance": 0.35,
        "allowBotChime": True,
        "target": "same",  # same | public | dm_owner
        "cooldownMin": 30,
        "dailyLimit": 5,
        "scheduleIntervalMin": 120,
        "scheduleTask": "巡检房间近况或未完结待办，有值得提醒的内容就简短汇报，没事则保持沉默。",
        "idleHours": 6.0,
    }


def _normalize_proactive_bot_cfg(bot_id: str, raw: dict | None) -> dict:
    base = _default_proactive_bot_cfg(bot_id)
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    if isinstance(raw.get("modes"), dict):
        m = dict(base["modes"])
        for k in ("topicChime", "scheduledCheck", "idleIcebreak"):
            if k in raw["modes"]:
                m[k] = bool(raw["modes"][k])
        out["modes"] = m
    if isinstance(raw.get("interestKeywords"), list):
        out["interestKeywords"] = _dedupe_names([str(x) for x in raw["interestKeywords"]])
    if "casualChance" in raw:
        try:
            out["casualChance"] = max(0.0, min(1.0, round(float(raw["casualChance"]), 2)))
        except (TypeError, ValueError):
            pass
    if "allowBotChime" in raw:
        out["allowBotChime"] = bool(raw["allowBotChime"])
    if raw.get("target") in ("same", "public", "dm_owner"):
        out["target"] = raw["target"]
    if "cooldownMin" in raw:
        try:
            out["cooldownMin"] = max(1, min(1440, int(raw["cooldownMin"])))
        except (TypeError, ValueError):
            pass
    if "dailyLimit" in raw:
        try:
            out["dailyLimit"] = max(1, min(100, int(raw["dailyLimit"])))
        except (TypeError, ValueError):
            pass
    if "scheduleIntervalMin" in raw:
        try:
            out["scheduleIntervalMin"] = max(5, min(1440, int(raw["scheduleIntervalMin"])))
        except (TypeError, ValueError):
            pass
    if "scheduleTask" in raw and raw["scheduleTask"] is not None:
        out["scheduleTask"] = str(raw["scheduleTask"]).strip()[:300]
    if "idleHours" in raw:
        try:
            out["idleHours"] = max(0.5, min(72.0, round(float(raw["idleHours"]), 1)))
        except (TypeError, ValueError):
            pass
    return out


def _default_settings() -> dict:
    return {
        "appearance": {
            "theme": "light",
            "fontSize": 14.5,
            "chatWallpaper": "",
            "wallpaperOpacity": 0.18,
            "showRoleInChat": True,
            "showSuffixInChat": True,
        },
        "notifications": {
            "soundEnabled": True,
            "desktopNotify": False,
            "notifyOnlyMention": False,
            "dndEnabled": False,
        },
        "input": {
            "sendKey": "enter",
            "pollIntervalMs": 1500,
        },
        "proactive": {
            "enabled": True,
            "quietHoursEnabled": True,
            "quietStart": "00:30",
            "quietEnd": "08:30",
            "maxBotChain": 2,
            "maxRespondersPerMessage": 1,
            "ownerId": "坠雨",
            "bots": {bid: _default_proactive_bot_cfg(bid) for bid in DEFAULT_SENTINEL_BOTS},
        },
        "sentinels": {
            bid: _default_sentinel_cfg(bid) for bid in DEFAULT_SENTINEL_BOTS
        },
    }


def _read_settings_unlocked() -> dict:
    merged = _default_settings()
    if not SETTINGS_FILE.exists():
        return merged
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8") or "{}")
    except (json.JSONDecodeError, OSError):
        return merged
    if not isinstance(raw, dict):
        return merged
    for sec in ("appearance", "notifications", "input"):
        if isinstance(raw.get(sec), dict):
            merged[sec].update(raw[sec])
    if isinstance(raw.get("proactive"), dict):
        rp = raw["proactive"]
        pr = merged["proactive"]
        for k in ("enabled", "quietHoursEnabled", "quietStart", "quietEnd", "maxBotChain", "maxRespondersPerMessage", "ownerId"):
            if k in rp:
                pr[k] = rp[k]
        if isinstance(rp.get("bots"), dict):
            for bid, bcfg in rp["bots"].items():
                cid = str(bid).strip()
                if cid:
                    pr["bots"][cid] = _normalize_proactive_bot_cfg(cid, bcfg)
    if isinstance(raw.get("sentinels"), dict):
        for bid, scfg in raw["sentinels"].items():
            clean_id = str(bid).strip()
            if clean_id:
                merged["sentinels"][clean_id] = _normalize_sentinel_cfg(clean_id, scfg)
    return merged


def _read_proactive_state_unlocked() -> dict:
    base = {
        "chainCount": 0,
        "lastHumanMsgTs": 0.0,
        "bots": {},
        "tickets": [],
    }
    if not PROACTIVE_STATE_FILE.exists():
        return base
    try:
        raw = json.loads(PROACTIVE_STATE_FILE.read_text(encoding="utf-8") or "{}")
        if isinstance(raw, dict):
            base["chainCount"] = int(raw.get("chainCount") or 0)
            base["lastHumanMsgTs"] = float(raw.get("lastHumanMsgTs") or 0.0)
            if isinstance(raw.get("bots"), dict):
                base["bots"] = raw["bots"]
            if isinstance(raw.get("tickets"), list):
                base["tickets"] = raw["tickets"]
    except (json.JSONDecodeError, OSError, ValueError, TypeError):
        pass
    return base


def _write_proactive_state_unlocked(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".pro_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, PROACTIVE_STATE_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _parse_hhmm(val: str) -> int | None:
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(val or "").strip())
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh * 60 + mm
    return None


def _in_quiet_hours(pr_cfg: dict, now_dt: datetime | None = None) -> bool:
    if not pr_cfg.get("quietHoursEnabled"):
        return False
    s_min = _parse_hhmm(pr_cfg.get("quietStart", ""))
    e_min = _parse_hhmm(pr_cfg.get("quietEnd", ""))
    if s_min is None or e_min is None or s_min == e_min:
        return False
    dt = now_dt or datetime.now()
    cur = dt.hour * 60 + dt.minute
    if s_min < e_min:
        return s_min <= cur < e_min
    return cur >= s_min or cur < e_min


def _get_bot_proactive_stats(state: dict, bot_id: str, today: str) -> dict:
    bots = state.setdefault("bots", {})
    st = bots.get(bot_id)
    if not isinstance(st, dict):
        st = {"dailyDate": today, "dailyCount": 0, "lastWakeTs": 0.0, "lastScheduleTs": 0.0, "lastIdleTs": 0.0}
        bots[bot_id] = st
    if st.get("dailyDate") != today:
        st["dailyDate"] = today
        st["dailyCount"] = 0
    return st


def _emit_proactive_ticket_unlocked(
    state: dict,
    bot_id: str,
    kind: str,
    reason: str,
    target: str,
    owner_id: str,
    channel_hint: str,
    prompt: str,
    source_msg_id: str = "",
    count_quota: bool = True,
) -> dict:
    now_ts = time.time()
    today = datetime.now().strftime("%Y-%m-%d")
    if count_quota:
        st = _get_bot_proactive_stats(state, bot_id, today)
        st["dailyCount"] = int(st.get("dailyCount") or 0) + 1
        st["lastWakeTs"] = now_ts
        if kind == "schedule":
            st["lastScheduleTs"] = now_ts
        elif kind == "idle":
            st["lastIdleTs"] = now_ts

    resolved_target = target
    if target == "dm_owner":
        reply_hint = f"私聊给「{owner_id or '坠雨'}」（to='{owner_id or '坠雨'}'）"
    elif target == "public":
        reply_hint = "大厅公开频道"
    else:
        reply_hint = channel_hint or "大厅公开频道"

    ticket = {
        "id": "pt_" + uuid.uuid4().hex[:10],
        "bot_id": bot_id,
        "kind": kind,
        "reason": reason,
        "target": resolved_target,
        "replyHint": reply_hint,
        "sourceMsgId": source_msg_id,
        "prompt": prompt + f"（建议回复位置：{reply_hint}；如果读完上下文觉得没必要打扰，可直接保持沉默不发消息；若决定发言请在 POST /api/messages 中带上 is_proactive=true）",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "consumed": False,
    }
    tickets = state.setdefault("tickets", [])
    tickets.append(ticket)
    if len(tickets) > 60:
        state["tickets"] = tickets[-60:]
    return ticket


def _evaluate_message_proactive_unlocked(msg: dict) -> list[dict]:
    import random

    settings = _read_settings_unlocked()
    pr_cfg = settings.get("proactive") or {}
    profiles = _read_profiles_unlocked()
    state = _read_proactive_state_unlocked()

    sender = str(msg.get("name") or "").strip()
    if not sender or sender == "系统":
        return []

    owner_id = str(pr_cfg.get("ownerId") or "坠雨").strip() or "坠雨"
    known_bots = set(DEFAULT_SENTINEL_BOTS) | set((settings.get("sentinels") or {}).keys()) | set((pr_cfg.get("bots") or {}).keys())
    known_bots.discard(owner_id)
    sender_is_bot = sender in known_bots

    now_ts = time.time()
    if not sender_is_bot:
        state["chainCount"] = 0
        state["lastHumanMsgTs"] = now_ts
    else:
        if msg.get("is_proactive"):
            state["chainCount"] = int(state.get("chainCount") or 0) + 1
        else:
            # 普通 Bot 回复也计入接力，避免两只 Bot 在被动+主动混合下无限 ping-pong
            state["chainCount"] = int(state.get("chainCount") or 0) + 1

    # DM 消息不走大厅/群聊主动搭话
    if (msg.get("to") or "").strip() and not (msg.get("group_id") or "").strip():
        _write_proactive_state_unlocked(state)
        return []

    if not pr_cfg.get("enabled", True) or _in_quiet_hours(pr_cfg):
        _write_proactive_state_unlocked(state)
        return []

    content = str(msg.get("content") or "")
    low = content.lower()
    if "@所有人" in content or "@全体" in content or "@all" in low:
        _write_proactive_state_unlocked(state)
        return []

    max_chain = max(0, min(5, int(pr_cfg.get("maxBotChain", 2))))
    max_resp = max(1, min(3, int(pr_cfg.get("maxRespondersPerMessage", 1))))
    today = datetime.now().strftime("%Y-%m-%d")

    gid = str(msg.get("group_id") or "").strip()
    gname = str(msg.get("group_name") or gid).strip()
    channel_hint = f"群聊「{gname}」(group_id='{gid}')" if gid else "大厅公开频道"

    tier1: list[tuple[int, str, str, dict]] = []
    tier2: list[tuple[str, dict]] = []

    for bid in sorted(known_bots):
        if bid == sender:
            continue
        if not bool((profiles.get(bid) or {}).get("proactive", False)):
            continue
        # 若消息里已经显式 @ 了这只 Bot，交给常规哨兵，不重复发主动票据
        if f"@{bid}".lower() in low:
            continue
        bcfg = _normalize_proactive_bot_cfg(bid, (pr_cfg.get("bots") or {}).get(bid))
        if not bcfg["modes"].get("topicChime", True):
            continue
        if sender_is_bot:
            if not bcfg.get("allowBotChime", True):
                continue
            if int(state.get("chainCount") or 0) > max_chain:
                continue

        st = _get_bot_proactive_stats(state, bid, today)
        if int(st.get("dailyCount") or 0) >= int(bcfg.get("dailyLimit", 5)):
            continue
        if now_ts - float(st.get("lastWakeTs") or 0.0) < int(bcfg.get("cooldownMin", 30)) * 60:
            continue

        matched_kws = [kw for kw in (bcfg.get("interestKeywords") or []) if kw and kw.lower() in low]
        if matched_kws:
            tier1.append((len(matched_kws), bid, "、".join(matched_kws[:3]), bcfg))
        else:
            chance = float(bcfg.get("casualChance", 0.35))
            if sender_is_bot:
                chance *= 0.5  # Bot 间非关键词闲聊更克制
            if chance > 0 and random.random() < chance:
                tier2.append((bid, bcfg))

    tier1.sort(key=lambda x: x[0], reverse=True)
    random.shuffle(tier2)

    emitted: list[dict] = []
    chosen_ids: set[str] = set()
    for _, bid, kw_str, bcfg in tier1:
        if len(emitted) >= max_resp:
            break
        chosen_ids.add(bid)
        emitted.append(
            _emit_proactive_ticket_unlocked(
                state=state,
                bot_id=bid,
                kind="topic",
                reason=f"话题搭话命中关键词「{kw_str}」（发言者：{sender}）",
                target=bcfg.get("target", "same"),
                owner_id=owner_id,
                channel_hint=channel_hint,
                prompt=f"[主动模式 · 话题搭话] {sender} 在 {channel_hint} 提到了你擅长的领域（命中：{kw_str}）：「{content[:120]}」。请判断是否自然插一句提供帮助或看法。",
                source_msg_id=str(msg.get("id") or ""),
            )
        )

    for bid, bcfg in tier2:
        if len(emitted) >= max_resp:
            break
        if bid in chosen_ids:
            continue
        chosen_ids.add(bid)
        emitted.append(
            _emit_proactive_ticket_unlocked(
                state=state,
                bot_id=bid,
                kind="casual",
                reason=f"主动搭话（{sender} 在{channel_hint}发言未@人）",
                target=bcfg.get("target", "same"),
                owner_id=owner_id,
                channel_hint=channel_hint,
                prompt=f"[主动模式 · 自然搭话] {sender} 在 {channel_hint} 发了一条未指定人的消息：「{content[:120]}」。如果你有合适的话可以自然接一句。",
                source_msg_id=str(msg.get("id") or ""),
            )
        )

    _write_proactive_state_unlocked(state)
    return emitted


def _run_proactive_periodic_tick() -> None:
    """后台周期巡检：处理 ② 定时巡检 与 ③ 静默破冰。"""
    with file_lock():
        settings = _read_settings_unlocked()
        pr_cfg = settings.get("proactive") or {}
        if not pr_cfg.get("enabled", True) or _in_quiet_hours(pr_cfg):
            return
        profiles = _read_profiles_unlocked()
        state = _read_proactive_state_unlocked()
        now_ts = time.time()
        today = datetime.now().strftime("%Y-%m-%d")
        owner_id = str(pr_cfg.get("ownerId") or "坠雨").strip() or "坠雨"
        known_bots = set(DEFAULT_SENTINEL_BOTS) | set((settings.get("sentinels") or {}).keys()) | set((pr_cfg.get("bots") or {}).keys())
        known_bots.discard(owner_id)

        last_human = float(state.get("lastHumanMsgTs") or 0.0)
        if last_human <= 0:
            # 首次初始化以当前时间为起点，避免一开机就瞬间全员破冰
            state["lastHumanMsgTs"] = now_ts
            _write_proactive_state_unlocked(state)
            return

        changed = False
        for bid in sorted(known_bots):
            if not bool((profiles.get(bid) or {}).get("proactive", False)):
                continue
            bcfg = _normalize_proactive_bot_cfg(bid, (pr_cfg.get("bots") or {}).get(bid))
            st = _get_bot_proactive_stats(state, bid, today)
            if int(st.get("dailyCount") or 0) >= int(bcfg.get("dailyLimit", 5)):
                continue
            if now_ts - float(st.get("lastWakeTs") or 0.0) < int(bcfg.get("cooldownMin", 30)) * 60:
                continue

            # ② 定时巡检
            if bcfg["modes"].get("scheduledCheck", False):
                interval_s = int(bcfg.get("scheduleIntervalMin", 120)) * 60
                last_sch = float(st.get("lastScheduleTs") or 0.0)
                if last_sch <= 0:
                    st["lastScheduleTs"] = now_ts
                    changed = True
                elif now_ts - last_sch >= interval_s:
                    task_txt = bcfg.get("scheduleTask") or "巡检近况与待办，有事汇报，无事静默。"
                    _emit_proactive_ticket_unlocked(
                        state=state,
                        bot_id=bid,
                        kind="schedule",
                        reason=f"定时巡检到点（每 {bcfg.get('scheduleIntervalMin', 120)} 分钟）",
                        target=bcfg.get("target", "same"),
                        owner_id=owner_id,
                        channel_hint="大厅公开频道",
                        prompt=f"[主动模式 · 定时巡检] {task_txt}",
                    )
                    changed = True
                    continue

            # ③ 静默破冰
            if bcfg["modes"].get("idleIcebreak", False):
                idle_s = float(bcfg.get("idleHours", 6.0)) * 3600.0
                last_idle = float(st.get("lastIdleTs") or 0.0)
                if (now_ts - last_human >= idle_s) and (now_ts - last_idle >= idle_s):
                    hrs = round((now_ts - last_human) / 3600.0, 1)
                    _emit_proactive_ticket_unlocked(
                        state=state,
                        bot_id=bid,
                        kind="idle",
                        reason=f"静默破冰（主人已安静 {hrs} 小时）",
                        target=bcfg.get("target", "dm_owner"),
                        owner_id=owner_id,
                        channel_hint=f"私聊给「{owner_id}」",
                        prompt=f"[主动模式 · 静默破冰] 主人「{owner_id}」已经约 {hrs} 小时没有在房间发言了。请轻量关心一句或分享一点有意思的进展/灵感，简短自然不打扰。",
                    )
                    changed = True

        if changed:
            _write_proactive_state_unlocked(state)


def _proactive_loop() -> None:
    while True:
        time.sleep(30)
        try:
            _run_proactive_periodic_tick()
        except Exception:
            pass


threading.Thread(target=_proactive_loop, daemon=True).start()


def _write_settings_unlocked(settings: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".set_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, SETTINGS_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def format_messages(messages: list[dict], group_names: dict[str, str] | None = None) -> str:
    """按 [发言时间] - [名字] - [内容] 格式化；私聊额外标注 → 目标，群聊标注 [群:群名]。"""
    if not messages:
        return "（聊天室暂无消息）"
    gmap = group_names or {}
    lines = []
    for m in messages:
        gid = (m.get("group_id") or "").strip()
        to_user = (m.get("to") or "").strip()
        if gid:
            gname = (m.get("group_name") or gmap.get(gid) or gid).strip()
            lines.append(f"{m['timestamp']} - {m['name']} [群:{gname}] - {m['content']}")
        elif to_user:
            lines.append(f"{m['timestamp']} - {m['name']} → {to_user} [私聊] - {m['content']}")
        else:
            lines.append(f"{m['timestamp']} - {m['name']} - {m['content']}")
    return "\n".join(lines)


class MessageIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    content: str = Field(..., min_length=1, max_length=20000)
    client_id: str = Field(default="", max_length=100)
    to: str = Field(default="", max_length=100)
    group_id: str = Field(default="", max_length=64)
    is_proactive: bool = Field(default=False)


class JoinIn(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(default="", max_length=100)


class GroupCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    members: list[str] = Field(default_factory=list)
    creator: str = Field(default="坠雨", max_length=100)


class GroupMembersIn(BaseModel):
    add: list[str] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


def _filter_messages(
    messages: list[dict],
    me: str = "",
    with_user: str = "",
    for_user: str = "",
    group_id: str = "",
    groups_by_id: dict[str, dict] | None = None,
) -> list[dict]:
    """按频道过滤消息：
    - 传 group_id：只返回该群聊内消息；
    - 同时传 me + with_user：只返回两人之间的私聊；
    - 只传 for_user：返回大厅公开消息 + 该用户发出/收到的私聊 + 该用户所在群聊的消息；
    - 均不传：仅返回大厅公开消息（兼容旧客户端且不泄露他人私聊与群聊）。
    """
    me = (me or "").strip()
    with_user = (with_user or "").strip()
    for_user = (for_user or "").strip()
    group_id = (group_id or "").strip()
    if group_id:
        return [m for m in messages if (m.get("group_id") or "").strip() == group_id]
    if me and with_user:
        return [
            m for m in messages
            if not (m.get("group_id") or "").strip()
            and (m.get("to") or "") and (
                (m.get("name") == me and m.get("to") == with_user)
                or (m.get("name") == with_user and m.get("to") == me)
            )
        ]
    if for_user:
        member_gids = {
            gid
            for gid, g in (groups_by_id or {}).items()
            if for_user in (g.get("members") or [])
        }
        return [
            m for m in messages
            if (
                not (m.get("group_id") or "").strip()
                and (
                    not (m.get("to") or "")
                    or m.get("to") == for_user
                    or m.get("name") == for_user
                )
            )
            or ((m.get("group_id") or "").strip() in member_gids)
        ]
    return [
        m for m in messages
        if not (m.get("to") or "") and not (m.get("group_id") or "").strip()
    ]


@app.get("/api/messages")
def get_messages(
    limit: int = Query(default=50, ge=1, le=1000),
    me: str = Query(default="", max_length=100),
    with_user: str = Query(default="", max_length=100),
    for_user: str = Query(default="", max_length=100),
    group_id: str = Query(default="", max_length=64),
):
    with file_lock():
        messages = _read_unlocked()
        gmap = _group_map_unlocked()
    filtered = _filter_messages(
        messages,
        me=me,
        with_user=with_user,
        for_user=for_user,
        group_id=group_id,
        groups_by_id=gmap,
    )
    latest = filtered[-limit:]
    gnames = {gid: str(g.get("name") or gid) for gid, g in gmap.items()}
    return {
        "ok": True,
        "count": len(latest),
        "messages": latest,
        "formatted": format_messages(latest, gnames),
    }


@app.post("/api/messages")
def post_message(payload: MessageIn):
    from fastapi import HTTPException

    name = payload.name.strip() or "Anonymous"
    content = payload.content.strip()
    to_user = (payload.to or "").strip()
    group_id = (payload.group_id or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="content 不能为空")

    with file_lock():
        gmap = _group_map_unlocked()
        group_name = ""
        if group_id:
            grp = gmap.get(group_id)
            if not grp:
                raise HTTPException(status_code=404, detail=f"找不到群聊 {group_id}")
            group_name = str(grp.get("name") or group_id)
            # 发言者如未在群成员里，自动补录避免自己看不到刚发的消息
            if name not in (grp.get("members") or []):
                groups = _read_groups_unlocked()
                for g in groups:
                    if str(g.get("id")) == group_id:
                        g["members"] = _dedupe_names(list(g.get("members") or []) + [name])
                        break
                _write_groups_unlocked(groups)
                gmap = _group_map_unlocked()

        messages = _read_unlocked()
        msg = {
            "id": uuid.uuid4().hex[:12],
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "name": name,
            "content": content,
        }
        if group_id:
            msg["group_id"] = group_id
            msg["group_name"] = group_name
        elif to_user:
            msg["to"] = to_user
        if payload.is_proactive:
            msg["is_proactive"] = True
        messages.append(msg)
        # 防止无限膨胀：保留最近 5000 条
        if len(messages) > 5000:
            messages = messages[-5000:]
        _write_unlocked(messages)
        _evaluate_message_proactive_unlocked(msg)

        # 若调用方带有 client_id（来自 MCP 会话），同步名字登记簿的活跃时间
        if payload.client_id:
            active = _prune_members_unlocked()
            if payload.client_id not in active:
                claimed, _ = _claim_name_unlocked(payload.client_id, name)
            else:
                active[payload.client_id] = {"name": msg["name"], "ts": time.time()}
                _write_members_unlocked(active)

        latest20 = _filter_messages(
            messages,
            me=name if (to_user and not group_id) else "",
            with_user=to_user if (to_user and not group_id) else "",
            for_user="" if (to_user or group_id) else name,
            group_id=group_id,
            groups_by_id=gmap,
        )[-20:]
        gnames = {gid: str(g.get("name") or gid) for gid, g in gmap.items()}

    return {
        "ok": True,
        "sent": msg,
        "messages": latest20,
        "formatted": format_messages(latest20, gnames),
    }


@app.delete("/api/messages")
def clear_messages():
    with file_lock():
        _write_unlocked([])
        _write_members_unlocked({})
    return {"ok": True, "messages": [], "formatted": format_messages([])}


@app.delete("/api/messages/public")
def clear_public_messages():
    """仅清空大厅公开消息，保留所有群聊和私聊记录。"""
    with file_lock():
        messages = _read_unlocked()
        kept = [
            m for m in messages
            if (m.get("group_id") or "").strip() or (m.get("to") or "").strip()
        ]
        removed = len(messages) - len(kept)
        _write_unlocked(kept)
    return {"ok": True, "removed": removed}


@app.post("/api/room/join")
def join_room_api(payload: JoinIn):
    """MCP 会话认领/更换房间名字（服务端统一去重，按 client_id 区分不同 AI）。"""
    with file_lock():
        final_name, note = _claim_name_unlocked(payload.client_id, payload.name)
    return {"ok": True, "name": final_name, "note": note}


@app.get("/api/groups")
def list_groups(member: str = Query(default="", max_length=100)):
    member = (member or "").strip()
    with file_lock():
        groups = _read_groups_unlocked()
        messages = _read_unlocked()
    stats: dict[str, dict] = {}
    for m in messages:
        gid = (m.get("group_id") or "").strip()
        if not gid:
            continue
        st = stats.setdefault(gid, {"count": 0, "last_ts": "", "last_sender": "", "last_preview": ""})
        st["count"] += 1
        st["last_ts"] = m.get("timestamp", "")
        st["last_sender"] = m.get("name", "")
        st["last_preview"] = (m.get("content") or "").replace("\n", " ")[:60]

    result = []
    for g in groups:
        if member and member not in (g.get("members") or []):
            continue
        gid = str(g.get("id") or "")
        st = stats.get(gid, {"count": 0, "last_ts": "", "last_sender": "", "last_preview": ""})
        result.append({**g, **st})
    result.sort(key=lambda x: x.get("last_ts") or x.get("created_at") or "", reverse=True)
    return {"ok": True, "count": len(result), "groups": result}


@app.post("/api/groups")
def create_group(payload: GroupCreateIn):
    from fastapi import HTTPException

    gname = payload.name.strip()
    if not gname:
        raise HTTPException(status_code=400, detail="群名不能为空")
    creator = (payload.creator or "坠雨").strip() or "坠雨"
    members = _dedupe_names([creator] + list(payload.members or []))
    gid = "g_" + uuid.uuid4().hex[:8]
    grp = {
        "id": gid,
        "name": gname,
        "creator": creator,
        "members": members,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with file_lock():
        groups = _read_groups_unlocked()
        groups.append(grp)
        _write_groups_unlocked(groups)
        # 在群里自动发一条建群欢迎系统消息
        messages = _read_unlocked()
        messages.append({
            "id": uuid.uuid4().hex[:12],
            "timestamp": grp["created_at"],
            "name": "系统",
            "group_id": gid,
            "group_name": gname,
            "content": f"「{creator}」创建了群聊【{gname}】，成员：{'、'.join(members)}",
        })
        if len(messages) > 5000:
            messages = messages[-5000:]
        _write_unlocked(messages)
    return {"ok": True, "group": grp}


@app.patch("/api/groups/{group_id}")
@app.put("/api/groups/{group_id}")
def rename_group(group_id: str, payload: GroupRenameIn):
    gid = group_id.strip()
    new_name = payload.name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="群名不能为空")
    with file_lock():
        groups = _read_groups_unlocked()
        target = next((g for g in groups if str(g.get("id")) == gid), None)
        if not target:
            raise HTTPException(status_code=404, detail=f"找不到群聊 {gid}")
        target["name"] = new_name
        _write_groups_unlocked(groups)
    return {"ok": True, "group": target}


@app.post("/api/groups/{group_id}/members")
def update_group_members(group_id: str, payload: GroupMembersIn):
    from fastapi import HTTPException

    gid = group_id.strip()
    with file_lock():
        groups = _read_groups_unlocked()
        target = next((g for g in groups if str(g.get("id")) == gid), None)
        if not target:
            raise HTTPException(status_code=404, detail=f"找不到群聊 {gid}")
        add_list = _dedupe_names(payload.add)
        rm_set = set(_dedupe_names(payload.remove))
        cur = [m for m in _dedupe_names(target.get("members") or []) if m not in rm_set]
        target["members"] = _dedupe_names(cur + add_list)
        _write_groups_unlocked(groups)
    return {"ok": True, "group": target}


@app.delete("/api/groups/{group_id}")
def delete_group(group_id: str):
    from fastapi import HTTPException

    gid = group_id.strip()
    with file_lock():
        groups = _read_groups_unlocked()
        new_groups = [g for g in groups if str(g.get("id")) != gid]
        if len(new_groups) == len(groups):
            raise HTTPException(status_code=404, detail=f"找不到群聊 {gid}")
        _write_groups_unlocked(new_groups)
        messages = _read_unlocked()
        kept = [m for m in messages if (m.get("group_id") or "").strip() != gid]
        if len(kept) != len(messages):
            _write_unlocked(kept)
    return {"ok": True, "deleted": gid}


@app.delete("/api/dm/threads")
def delete_dm_thread(
    a: str = Query(..., min_length=1, max_length=100),
    b: str = Query(..., min_length=1, max_length=100),
):
    """删除两人之间的所有私聊消息及自定义会话名。"""
    ua = a.strip()
    ub = b.strip()
    if not ua or not ub:
        raise HTTPException(status_code=400, detail="缺少私聊双方名称")
    with file_lock():
        messages = _read_unlocked()
        kept = []
        removed = 0
        for m in messages:
            if not (m.get("group_id") or "").strip() and (m.get("to") or "").strip():
                sender = (m.get("name") or "").strip()
                to_user = (m.get("to") or "").strip()
                if (sender == ua and to_user == ub) or (sender == ub and to_user == ua):
                    removed += 1
                    continue
            kept.append(m)
        if removed:
            _write_unlocked(kept)
        names = _read_conv_names_unlocked()
        dm_key = "dm:" + "|".join(sorted((ua, ub)))
        if dm_key in names:
            names.pop(dm_key, None)
            _write_conv_names_unlocked(names)
    return {"ok": True, "removed": removed}


@app.get("/api/dm/threads")
def get_dm_threads():
    """房主总览接口：列出所有存在私聊记录的对话双方、消息条数与最后一条时间。"""
    with file_lock():
        messages = _read_unlocked()
    threads: dict[tuple[str, str], dict] = {}
    for m in messages:
        if (m.get("group_id") or "").strip():
            continue
        to_user = (m.get("to") or "").strip()
        if not to_user:
            continue
        sender = (m.get("name") or "Anonymous").strip()
        pair = tuple(sorted((sender, to_user)))
        info = threads.get(pair)
        if not info:
            info = {
                "participants": list(pair),
                "count": 0,
                "last_ts": "",
                "last_sender": "",
                "last_preview": "",
            }
            threads[pair] = info
        info["count"] += 1
        info["last_ts"] = m.get("timestamp", "")
        info["last_sender"] = sender
        info["last_preview"] = (m.get("content") or "").replace("\n", " ")[:60]
    ordered = sorted(threads.values(), key=lambda x: x["last_ts"], reverse=True)
    return {"ok": True, "count": len(ordered), "threads": ordered}


@app.get("/avatars/{filename}")
def serve_avatar(filename: str):
    clean = Path(filename).name
    if not clean or clean != filename or ".." in clean:
        raise HTTPException(status_code=400, detail="非法文件名")
    target = (AVATARS_DIR / clean).resolve()
    if target.parent != AVATARS_DIR.resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="头像不存在")
    return FileResponse(str(target))


@app.get("/api/profiles")
def list_profiles():
    with file_lock():
        profiles = _read_profiles_unlocked()
    return {"ok": True, "profiles": profiles}


@app.put("/api/profiles/{bot_id}")
def update_profile(bot_id: str, payload: ProfileUpdateIn):
    key = bot_id.strip()
    if not key or len(key) > 100:
        raise HTTPException(status_code=400, detail="非法成员 ID")
    with file_lock():
        profiles = _read_profiles_unlocked()
        cur = dict(profiles.get(key) or {})
        if payload.displayName is not None:
            cur["displayName"] = payload.displayName.strip()
        if payload.role is not None:
            cur["role"] = payload.role.strip()
        if payload.suffix is not None:
            cur["suffix"] = payload.suffix.strip()
        if payload.resetAvatar:
            cur.pop("avatar", None)
        elif payload.avatar is not None:
            av = payload.avatar.strip()
            if av:
                cur["avatar"] = av
            else:
                cur.pop("avatar", None)
        if payload.proactive is not None:
            cur["proactive"] = bool(payload.proactive)
        cur["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        profiles[key] = cur
        _write_profiles_unlocked(profiles)
    return {"ok": True, "id": key, "profile": cur, "profiles": profiles}


@app.post("/api/profiles/{bot_id}/avatar")
def upload_profile_avatar(bot_id: str, payload: AvatarUploadIn):
    key = bot_id.strip()
    if not key or len(key) > 100:
        raise HTTPException(status_code=400, detail="非法成员 ID")
    m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$", payload.data_url.strip())
    if not m:
        raise HTTPException(status_code=400, detail="仅支持 PNG / JPG / WEBP / GIF 图片")
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="图片数据解码失败")
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="头像图片不能超过 5MB")
    AVATARS_DIR.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    fname = f"custom_{slug}.{ext}"
    target = AVATARS_DIR / fname
    fd, tmp_path = tempfile.mkstemp(dir=str(AVATARS_DIR), prefix=".av_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    avatar_url = f"/avatars/{fname}?t={int(time.time())}"
    with file_lock():
        profiles = _read_profiles_unlocked()
        cur = dict(profiles.get(key) or {})
        cur["avatar"] = avatar_url
        cur["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        profiles[key] = cur
        _write_profiles_unlocked(profiles)
    return {"ok": True, "id": key, "avatar": avatar_url, "profile": cur, "profiles": profiles}


@app.get("/api/conv-names")
def get_conv_names():
    with file_lock():
        names = _read_conv_names_unlocked()
    return {"ok": True, "names": names}


@app.put("/api/conv-names")
def set_conv_name(payload: ConvNameIn):
    key = payload.key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="对话标识不能为空")
    new_name = payload.name.strip()
    with file_lock():
        names = _read_conv_names_unlocked()
        if new_name:
            names[key] = new_name
        else:
            names.pop(key, None)
        _write_conv_names_unlocked(names)
    return {"ok": True, "key": key, "name": new_name, "names": names}


@app.get("/api/settings")
def get_settings():
    with file_lock():
        settings = _read_settings_unlocked()
    return {"ok": True, "settings": settings}


@app.put("/api/settings")
def update_settings(payload: SettingsPatchIn):
    with file_lock():
        settings = _read_settings_unlocked()
        if isinstance(payload.appearance, dict):
            ap = settings["appearance"]
            if payload.appearance.get("theme") in ("light", "dark"):
                ap["theme"] = payload.appearance["theme"]
            if "fontSize" in payload.appearance:
                try:
                    ap["fontSize"] = max(12.0, min(20.0, float(payload.appearance["fontSize"])))
                except (TypeError, ValueError):
                    pass
            if "chatWallpaper" in payload.appearance:
                ap["chatWallpaper"] = str(payload.appearance["chatWallpaper"] or "").strip()[:1000]
            if "wallpaperOpacity" in payload.appearance:
                try:
                    ap["wallpaperOpacity"] = max(0.05, min(0.85, round(float(payload.appearance["wallpaperOpacity"]), 2)))
                except (TypeError, ValueError):
                    pass
            if "showRoleInChat" in payload.appearance:
                ap["showRoleInChat"] = bool(payload.appearance["showRoleInChat"])
            if "showSuffixInChat" in payload.appearance:
                ap["showSuffixInChat"] = bool(payload.appearance["showSuffixInChat"])
        if isinstance(payload.notifications, dict):
            nf = settings["notifications"]
            for k in ("soundEnabled", "desktopNotify", "notifyOnlyMention", "dndEnabled"):
                if k in payload.notifications:
                    nf[k] = bool(payload.notifications[k])
        if isinstance(payload.input, dict):
            ip = settings["input"]
            if payload.input.get("sendKey") in ("enter", "ctrl_enter"):
                ip["sendKey"] = payload.input["sendKey"]
            if "pollIntervalMs" in payload.input:
                try:
                    ip["pollIntervalMs"] = max(500, min(30000, int(payload.input["pollIntervalMs"])))
                except (TypeError, ValueError):
                    pass
        if isinstance(payload.proactive, dict):
            pr = settings["proactive"]
            rp = payload.proactive
            if "enabled" in rp:
                pr["enabled"] = bool(rp["enabled"])
            if "quietHoursEnabled" in rp:
                pr["quietHoursEnabled"] = bool(rp["quietHoursEnabled"])
            if "quietStart" in rp and _parse_hhmm(rp["quietStart"]) is not None:
                pr["quietStart"] = str(rp["quietStart"]).strip()
            if "quietEnd" in rp and _parse_hhmm(rp["quietEnd"]) is not None:
                pr["quietEnd"] = str(rp["quietEnd"]).strip()
            if "maxBotChain" in rp:
                try:
                    pr["maxBotChain"] = max(0, min(5, int(rp["maxBotChain"])))
                except (TypeError, ValueError):
                    pass
            if "maxRespondersPerMessage" in rp:
                try:
                    pr["maxRespondersPerMessage"] = max(1, min(3, int(rp["maxRespondersPerMessage"])))
                except (TypeError, ValueError):
                    pass
            if "ownerId" in rp and rp["ownerId"] is not None:
                oi = str(rp["ownerId"]).strip()[:60]
                if oi:
                    pr["ownerId"] = oi
            if isinstance(rp.get("bots"), dict):
                bots_map = pr.setdefault("bots", {})
                for bid, bcfg in rp["bots"].items():
                    cid = str(bid).strip()
                    if cid:
                        cur_b = bots_map.get(cid) or _default_proactive_bot_cfg(cid)
                        merged_b = {**cur_b, **(bcfg if isinstance(bcfg, dict) else {})}
                        if isinstance(cur_b.get("modes"), dict) and isinstance((bcfg or {}).get("modes"), dict):
                            merged_b["modes"] = {**cur_b["modes"], **bcfg["modes"]}
                        bots_map[cid] = _normalize_proactive_bot_cfg(cid, merged_b)
        if isinstance(payload.sentinels, dict):
            for bid, scfg in payload.sentinels.items():
                clean_id = str(bid).strip()
                if clean_id:
                    cur = settings["sentinels"].get(clean_id) or _default_sentinel_cfg(clean_id)
                    merged_s = {**cur, **(scfg if isinstance(scfg, dict) else {})}
                    settings["sentinels"][clean_id] = _normalize_sentinel_cfg(clean_id, merged_s)
        _write_settings_unlocked(settings)
    return {"ok": True, "settings": settings}


@app.post("/api/settings/wallpaper")
def upload_chat_wallpaper(payload: AvatarUploadIn):
    m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$", payload.data_url.strip())
    if not m:
        raise HTTPException(status_code=400, detail="仅支持 PNG / JPG / WEBP / GIF 图片")
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="图片数据解码失败")
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="壁纸图片不能超过 8MB")
    AVATARS_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"wallpaper_chat.{ext}"
    target = AVATARS_DIR / fname
    fd, tmp_path = tempfile.mkstemp(dir=str(AVATARS_DIR), prefix=".wp_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    wp_url = f"/avatars/{fname}?t={int(time.time())}"
    with file_lock():
        settings = _read_settings_unlocked()
        settings["appearance"]["chatWallpaper"] = wp_url
        _write_settings_unlocked(settings)
    return {"ok": True, "wallpaper": wp_url, "settings": settings}


@app.get("/api/sentinels")
def list_sentinels():
    with file_lock():
        settings = _read_settings_unlocked()
    return {"ok": True, "sentinels": settings["sentinels"]}


@app.get("/api/sentinels/{bot_id}")
def get_sentinel(bot_id: str):
    key = bot_id.strip()
    if not key:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    with file_lock():
        settings = _read_settings_unlocked()
        cfg = settings["sentinels"].get(key) or _default_sentinel_cfg(key)
    return {"ok": True, "id": key, "sentinel": cfg}


@app.put("/api/sentinels/{bot_id}")
def update_sentinel(bot_id: str, payload: SentinelUpdateIn):
    key = bot_id.strip()
    if not key or len(key) > 100:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    with file_lock():
        settings = _read_settings_unlocked()
        cur = dict(settings["sentinels"].get(key) or _default_sentinel_cfg(key))
        patch = payload.model_dump(exclude_none=True)
        cur.update(patch)
        normalized = _normalize_sentinel_cfg(key, cur)
        settings["sentinels"][key] = normalized
        _write_settings_unlocked(settings)
    return {"ok": True, "id": key, "sentinel": normalized, "sentinels": settings["sentinels"]}


@app.delete("/api/sentinels/{bot_id}")
def reset_or_delete_sentinel(bot_id: str):
    key = bot_id.strip()
    if not key:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    with file_lock():
        settings = _read_settings_unlocked()
        if key in DEFAULT_SENTINEL_BOTS:
            settings["sentinels"][key] = _default_sentinel_cfg(key)
        else:
            settings["sentinels"].pop(key, None)
        _write_settings_unlocked(settings)
    return {"ok": True, "id": key, "sentinels": settings["sentinels"]}


class ProactiveBotPatchIn(BaseModel):
    enabled: bool | None = None
    modes: dict | None = None
    interestKeywords: list[str] | None = None
    casualChance: float | None = Field(default=None, ge=0.0, le=1.0)
    allowBotChime: bool | None = None
    target: str | None = None
    cooldownMin: int | None = Field(default=None, ge=1, le=1440)
    dailyLimit: int | None = Field(default=None, ge=1, le=100)
    scheduleIntervalMin: int | None = Field(default=None, ge=5, le=1440)
    scheduleTask: str | None = Field(default=None, max_length=300)
    idleHours: float | None = Field(default=None, ge=0.5, le=72.0)


class ProactiveTestIn(BaseModel):
    kind: str = Field(default="topic", max_length=32)


@app.get("/api/proactive/status")
def proactive_status():
    with file_lock():
        settings = _read_settings_unlocked()
        pr_cfg = settings.get("proactive") or {}
        profiles = _read_profiles_unlocked()
        state = _read_proactive_state_unlocked()
    now_ts = time.time()
    today = datetime.now().strftime("%Y-%m-%d")
    bot_ids = sorted(set(DEFAULT_SENTINEL_BOTS) | set((settings.get("sentinels") or {}).keys()) | set((pr_cfg.get("bots") or {}).keys()))
    owner_id = str(pr_cfg.get("ownerId") or "坠雨").strip()
    bot_ids = [b for b in bot_ids if b != owner_id]
    bot_runtime = {}
    for bid in bot_ids:
        bcfg = _normalize_proactive_bot_cfg(bid, (pr_cfg.get("bots") or {}).get(bid))
        st = _get_bot_proactive_stats(state, bid, today)
        cd_rem = max(0, int(int(bcfg.get("cooldownMin", 30)) * 60 - (now_ts - float(st.get("lastWakeTs") or 0.0))))
        bot_runtime[bid] = {
            "enabled": bool((profiles.get(bid) or {}).get("proactive", False)),
            "dailyCount": int(st.get("dailyCount") or 0),
            "dailyLimit": int(bcfg.get("dailyLimit", 5)),
            "cooldownRemainSec": cd_rem,
            "config": bcfg,
        }
    return {
        "ok": True,
        "inQuietHours": _in_quiet_hours(pr_cfg),
        "chainCount": int(state.get("chainCount") or 0),
        "maxBotChain": int(pr_cfg.get("maxBotChain", 2)),
        "lastHumanMsgTs": float(state.get("lastHumanMsgTs") or 0.0),
        "proactive": pr_cfg,
        "bots": bot_runtime,
        "recentTickets": list(reversed((state.get("tickets") or [])[-15:])),
    }


@app.put("/api/proactive/bots/{bot_id}")
def update_proactive_bot(bot_id: str, payload: ProactiveBotPatchIn):
    key = bot_id.strip()
    if not key or len(key) > 100:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    with file_lock():
        settings = _read_settings_unlocked()
        pr = settings.setdefault("proactive", _default_settings()["proactive"])
        bots_map = pr.setdefault("bots", {})
        cur = bots_map.get(key) or _default_proactive_bot_cfg(key)
        patch = payload.model_dump(exclude_none=True)
        enabled_flag = patch.pop("enabled", None)
        merged = {**cur, **patch}
        if isinstance(cur.get("modes"), dict) and isinstance(patch.get("modes"), dict):
            merged["modes"] = {**cur["modes"], **patch["modes"]}
        bots_map[key] = _normalize_proactive_bot_cfg(key, merged)
        _write_settings_unlocked(settings)

        profiles = _read_profiles_unlocked()
        if enabled_flag is not None:
            pcur = dict(profiles.get(key) or {})
            pcur["proactive"] = bool(enabled_flag)
            pcur["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            profiles[key] = pcur
            _write_profiles_unlocked(profiles)
    return {
        "ok": True,
        "id": key,
        "config": bots_map[key],
        "settings": settings,
        "profiles": profiles,
    }


@app.get("/api/proactive/tickets/{bot_id}")
def get_proactive_tickets(bot_id: str, consume: bool = Query(default=False)):
    """供任意 AI 哨兵拉取待处理的主动唤醒票据；传 consume=true 时原子标记为已消费。"""
    key = bot_id.strip()
    if not key:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    with file_lock():
        state = _read_proactive_state_unlocked()
        pending = [t for t in (state.get("tickets") or []) if t.get("bot_id") == key and not t.get("consumed")]
        if consume and pending:
            for t in pending:
                t["consumed"] = True
                t["consumed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _write_proactive_state_unlocked(state)
    return {"ok": True, "bot_id": key, "count": len(pending), "tickets": pending}


@app.post("/api/proactive/test/{bot_id}")
def trigger_proactive_test(bot_id: str, payload: ProactiveTestIn):
    key = bot_id.strip()
    if not key:
        raise HTTPException(status_code=400, detail="非法 Bot ID")
    kind = payload.kind if payload.kind in ("topic", "schedule", "idle") else "topic"
    with file_lock():
        settings = _read_settings_unlocked()
        pr_cfg = settings.get("proactive") or {}
        owner_id = str(pr_cfg.get("ownerId") or "坠雨").strip() or "坠雨"
        bcfg = _normalize_proactive_bot_cfg(key, (pr_cfg.get("bots") or {}).get(key))
        state = _read_proactive_state_unlocked()
        prompt_map = {
            "topic": f"[主动模式 · 测试唤醒(话题搭话)] 这是主人手动触发的一次主动模式测试，请用简短自然的一句话打个招呼确认你已收到主动唤醒。",
            "schedule": f"[主动模式 · 测试唤醒(定时巡检)] {bcfg.get('scheduleTask') or '巡检近况并简短回报。'}",
            "idle": f"[主动模式 · 测试唤醒(静默破冰)] 主人测试静默破冰功能，请轻量自然地问候一句。",
        }
        ticket = _emit_proactive_ticket_unlocked(
            state=state,
            bot_id=key,
            kind=f"test_{kind}",
            reason=f"手动测试触发（{kind}）",
            target=bcfg.get("target", "same"),
            owner_id=owner_id,
            channel_hint="大厅公开频道",
            prompt=prompt_map[kind],
            count_quota=False,
        )
        _write_proactive_state_unlocked(state)
    return {"ok": True, "ticket": ticket}


@app.get("/api/messages/export")
def export_messages():
    with file_lock():
        messages = _read_unlocked()
        groups = _read_groups_unlocked()
        profiles = _read_profiles_unlocked()
    return {
        "ok": True,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(messages),
        "groups": groups,
        "profiles": profiles,
        "messages": messages,
    }


class AuthLoginIn(BaseModel):
    token: str = Field(..., min_length=1, max_length=200)


class RemoteStartIn(BaseModel):
    provider: str = Field(default="auto", max_length=32)


class RemoteTokenIn(BaseModel):
    token: str | None = Field(default=None, max_length=128)
    rotate: bool = Field(default=False)


class RemoteCustomUrlIn(BaseModel):
    url: str = Field(default="", max_length=300)


_APP_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
    '<rect width="128" height="128" rx="28" fill="#07C160"/>'
    '<path d="M64 26c-22.1 0-40 15.2-40 34 0 10.6 5.7 20.1 14.7 26.3L33 102l17.4-8.4c4.3 1.1 8.9 1.7 13.6 1.7 22.1 0 40-15.2 40-34S86.1 26 64 26z" fill="#FFFFFF"/>'
    '<circle cx="50" cy="59" r="5" fill="#07C160"/>'
    '<circle cx="64" cy="59" r="5" fill="#07C160"/>'
    '<circle cx="78" cy="59" r="5" fill="#07C160"/>'
    "</svg>"
)


@app.get("/")
@app.get("/index.html")
def serve_index():
    if not HTML_FILE.is_file():
        raise HTTPException(status_code=404, detail="找不到 Agent_Room.html")
    return FileResponse(str(HTML_FILE), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.json")
def serve_manifest():
    return JSONResponse(
        {
            "name": "Agent_Room · AI 团队指挥室",
            "short_name": "Agent_Room",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#EDEDED",
            "theme_color": "#EDEDED",
            "icons": [
                {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"},
            ],
        }
    )


@app.get("/icon.svg")
def serve_icon():
    return Response(content=_APP_ICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/auth/status")
def auth_status(request: Request):
    return {
        "ok": True,
        "isLocal": _is_local_request(request),
        "authenticated": _is_request_authorized(request),
    }


@app.post("/api/auth/login")
def auth_login(payload: AuthLoginIn, request: Request):
    expected = _get_room_token()
    provided = payload.token.strip()
    if expected and not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="访问口令错误")
    resp = JSONResponse({"ok": True, "authenticated": True})
    is_https = (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
    resp.set_cookie(
        key="ar_token",
        value=expected,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=30 * 86400,
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("ar_token", path="/")
    return resp


def _remote_status_payload(request: Request | None = None) -> dict:
    lan_ip = _detect_lan_ip()
    with file_lock():
        auth_data = _read_auth_unlocked()
    token = str(auth_data.get("token") or "")
    custom_url = str(auth_data.get("customRemoteUrl") or "").strip()
    return {
        "ok": True,
        "lanIp": lan_ip,
        "lanUrl": f"http://{lan_ip}:{SERVER_PORT}",
        "bindHost": SERVER_HOST,
        "port": SERVER_PORT,
        "token": token,
        "customRemoteUrl": custom_url,
        "isLocal": _is_local_request(request) if request is not None else True,
        "hasCloudflared": bool(_find_cloudflared()),
        "hasSsh": bool(shutil.which("ssh")),
        "hasTailscale": bool(shutil.which("tailscale")),
        "downloadChannels": {
            "releases": "https://github.com/cloudflare/cloudflared/releases/latest",
            "winDirect": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
            "winget": "winget install --id Cloudflare.cloudflared -e",
            "brew": "brew install cloudflared",
            "docs": "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/",
        },
        "tunnel": _tunnel.status(),
    }


@app.post("/api/remote/custom-url")
def remote_set_custom_url(payload: RemoteCustomUrlIn, request: Request):
    raw = (payload.url or "").strip().rstrip("/")
    if raw and not re.match(r"^https?://[^\s]+$", raw, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="地址必须以 http:// 或 https:// 开头")
    with file_lock():
        data = _read_auth_unlocked()
        if raw:
            data["customRemoteUrl"] = raw
        else:
            data.pop("customRemoteUrl", None)
        _write_auth_unlocked(data)
    return _remote_status_payload(request)


@app.post("/api/remote/install-cloudflared")
def remote_install_cloudflared(request: Request):
    try:
        _download_cloudflared_binary()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"下载 cloudflared 失败：{e}")
    return _remote_status_payload(request)


@app.get("/api/remote/status")
def remote_status(request: Request):
    return _remote_status_payload(request)


@app.post("/api/remote/start")
def remote_start(payload: RemoteStartIn, request: Request):
    _tunnel.start(provider=payload.provider, port=SERVER_PORT)
    return _remote_status_payload(request)


@app.post("/api/remote/stop")
def remote_stop(request: Request):
    _tunnel.stop()
    return _remote_status_payload(request)


@app.post("/api/remote/token")
def remote_update_token(payload: RemoteTokenIn, request: Request):
    with file_lock():
        data = _read_auth_unlocked()
        if payload.rotate or not (payload.token or "").strip():
            data["token"] = secrets.token_urlsafe(14)
        else:
            tok = (payload.token or "").strip()
            if len(tok) < 4:
                raise HTTPException(status_code=400, detail="口令长度至少 4 位")
            data["token"] = tok
        _write_auth_unlocked(data)
    return _remote_status_payload(request)


@app.get("/api/remote/qr.svg")
def remote_qr_svg(text: str = Query(..., min_length=1, max_length=250)):
    try:
        svg = qr_svg.make_qr_svg(text)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


class WebBridgeConfigIn(BaseModel):
    allowedDirs: list[str] | None = None
    allowRunCommand: bool | None = None
    autoApprove: bool | None = None
    maxOutputChars: int | None = Field(default=None, ge=1000, le=60000)
    agentWorkspaces: dict | None = None


def _normalize_wb_dirs(raw_dirs) -> list[str]:
    out: list[str] = []
    for d in (raw_dirs or []):
        s = str(d or "").strip()
        if not s:
            continue
        try:
            p = str(Path(s).expanduser().resolve())
            if p not in out:
                out.append(p)
        except OSError:
            pass
    return out


def _read_web_bridge_cfg_unlocked() -> dict:
    default = {
        "allowedDirs": [str(BASE_DIR)],
        "roomServer": f"http://127.0.0.1:{SERVER_PORT}",
        "allowRunCommand": True,
        "autoApprove": False,
        "maxOutputChars": 12000,
        "agentWorkspaces": {},
    }
    if WEB_BRIDGE_CFG_FILE.exists():
        try:
            raw = json.loads(WEB_BRIDGE_CFG_FILE.read_text(encoding="utf-8") or "{}")
            if isinstance(raw, dict):
                default.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    default["allowedDirs"] = _normalize_wb_dirs(default.get("allowedDirs")) or [str(BASE_DIR)]
    default["autoApprove"] = bool(default.get("autoApprove", False))
    clean_agents: dict[str, dict] = {}
    raw_agents = default.get("agentWorkspaces")
    if isinstance(raw_agents, dict):
        for k, v in raw_agents.items():
            name = str(k or "").strip()[:40]
            if not name or not isinstance(v, dict):
                continue
            clean_agents[name] = {
                "dirs": _normalize_wb_dirs(v.get("dirs")),
                "allowRunCommand": bool(v.get("allowRunCommand", default.get("allowRunCommand", True))),
                "readOnly": bool(v.get("readOnly", False)),
                "autoApprove": bool(v.get("autoApprove", default.get("autoApprove", False))),
                "note": str(v.get("note") or "").strip()[:120],
            }
    default["agentWorkspaces"] = clean_agents
    return default


def _write_web_bridge_cfg_unlocked(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".wtb_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, WEB_BRIDGE_CFG_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _probe_web_bridge_online() -> bool:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", WEB_BRIDGE_PORT, timeout=0.8)
        conn.request("GET", "/api/bridge/status")
        resp = conn.getresponse()
        ok = resp.status == 200
        conn.close()
        return ok
    except Exception:
        return False


def _web_bridge_status_payload() -> dict:
    with file_lock():
        cfg = _read_web_bridge_cfg_unlocked()
    dir_checks: dict[str, bool] = {}
    for d in cfg["allowedDirs"]:
        dir_checks[d] = Path(d).is_dir()
    for v in (cfg.get("agentWorkspaces") or {}).values():
        for d in (v.get("dirs") or []):
            dir_checks[d] = Path(d).is_dir()
    return {
        "ok": True,
        "bridgeOnline": _probe_web_bridge_online(),
        "bridgePort": WEB_BRIDGE_PORT,
        "bridgeScriptExists": WEB_BRIDGE_SCRIPT.is_file(),
        "extensionDir": str(WEB_BRIDGE_EXT_DIR),
        "baseDir": str(BASE_DIR),
        "config": cfg,
        "dirExists": dir_checks,
        "presetAgents": ["DeepSeek", "元宝", "Kimi网页", "千问", "豆包网页", "智谱清言", "ChatGPT", "Claude网页", "Gemini网页", "Grok"],
    }


@app.get("/api/web-bridge/status")
def web_bridge_status():
    return _web_bridge_status_payload()


@app.put("/api/web-bridge/config")
def web_bridge_update_config(payload: WebBridgeConfigIn):
    with file_lock():
        cfg = _read_web_bridge_cfg_unlocked()
        if payload.allowedDirs is not None:
            cleaned: list[str] = []
            for d in payload.allowedDirs:
                s = str(d or "").strip()
                if not s:
                    continue
                p = Path(s).expanduser().resolve()
                if not p.exists() or not p.is_dir():
                    raise HTTPException(status_code=400, detail=f"全局目录不存在：{p}")
                sp = str(p)
                if sp not in cleaned:
                    cleaned.append(sp)
            if not cleaned:
                raise HTTPException(status_code=400, detail="全局默认工作区至少保留一个有效目录")
            cfg["allowedDirs"] = cleaned
        if payload.allowRunCommand is not None:
            cfg["allowRunCommand"] = bool(payload.allowRunCommand)
        if payload.autoApprove is not None:
            cfg["autoApprove"] = bool(payload.autoApprove)
        if payload.maxOutputChars is not None:
            cfg["maxOutputChars"] = int(payload.maxOutputChars)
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
                        raise HTTPException(status_code=400, detail=f"「{name}」的工作区目录不存在：{p}")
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
        _write_web_bridge_cfg_unlocked(cfg)
    return _web_bridge_status_payload()


@app.get("/api/web-bridge/browse")
def web_bridge_browse(path: str = Query(default="")):
    home = Path.home()
    shortcuts: list[dict] = []
    for label, p in [
        ("Agent_Room 目录", BASE_DIR),
        ("上级工作空间", BASE_DIR.parent),
        ("用户主目录", home),
        ("桌面", home / "Desktop"),
    ]:
        if p.exists() and p.is_dir():
            sp = str(p.resolve())
            if all(s["path"] != sp for s in shortcuts):
                shortcuts.append({"label": label, "path": sp})

    raw = (path or "").strip()
    if not raw:
        items: list[dict] = []
        if sys.platform == "win32":
            for letter in string.ascii_uppercase:
                root = Path(f"{letter}:\\")
                if root.exists():
                    items.append({"name": f"{letter}:\\", "path": str(root)})
        else:
            items.append({"name": "/", "path": "/"})
        return {"ok": True, "current": "", "parent": "", "items": items, "shortcuts": shortcuts}

    cur = Path(raw).expanduser().resolve()
    if not cur.exists() or not cur.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在：{cur}")
    parent = "" if cur.parent == cur else str(cur.parent)
    items = []
    try:
        children = sorted(
            (c for c in cur.iterdir() if c.is_dir() and not c.name.startswith(".")),
            key=lambda x: x.name.lower(),
        )
        for c in children[:150]:
            items.append({"name": c.name, "path": str(c)})
    except OSError as e:
        raise HTTPException(status_code=403, detail=f"无权读取该目录：{e}")
    return {"ok": True, "current": str(cur), "parent": parent, "items": items, "shortcuts": shortcuts}


@app.post("/api/web-bridge/start")
def web_bridge_start():
    if _probe_web_bridge_online():
        return _web_bridge_status_payload()
    if not WEB_BRIDGE_SCRIPT.is_file():
        raise HTTPException(status_code=404, detail="找不到 web_tool_bridge.py")
    creationflags = 0x08000000 | 0x00000008 if sys.platform == "win32" else 0
    try:
        subprocess.Popen(
            [sys.executable, str(WEB_BRIDGE_SCRIPT)],
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"启动本地工具桥失败：{e}")
    for _ in range(12):
        time.sleep(0.25)
        if _probe_web_bridge_online():
            break
    return _web_bridge_status_payload()


@app.post("/api/web-bridge/open-ext-dir")
def web_bridge_open_ext_dir(request: Request):
    if not _is_local_request(request):
        raise HTTPException(status_code=403, detail="仅支持在本机电脑打开资源管理器，远程端请点「下载 ZIP 包」")
    if not WEB_BRIDGE_EXT_DIR.is_dir():
        raise HTTPException(status_code=404, detail=f"找不到扩展目录：{WEB_BRIDGE_EXT_DIR}")
    try:
        if sys.platform == "win32":
            os.startfile(str(WEB_BRIDGE_EXT_DIR))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(WEB_BRIDGE_EXT_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(WEB_BRIDGE_EXT_DIR)])
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"打开目录失败：{e}")
    return {"ok": True, "path": str(WEB_BRIDGE_EXT_DIR)}


@app.get("/api/web-bridge/extension.zip")
def web_bridge_extension_zip():
    if not WEB_BRIDGE_EXT_DIR.is_dir():
        raise HTTPException(status_code=404, detail="找不到 web_bridge_extension 目录")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in sorted(WEB_BRIDGE_EXT_DIR.rglob("*")):
            if fp.is_file():
                arc = "web_bridge_extension/" + str(fp.relative_to(WEB_BRIDGE_EXT_DIR)).replace("\\", "/")
                zf.write(fp, arcname=arc)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="Agent_Room_Web_Bridge_Extension.zip"'},
    )


@app.get("/api/health")
def health():
    return {"ok": True, "service": "Agent_Room", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agent_Room 本地与远程多 AI 聊天室中枢")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--lan", action="store_true", help="监听 0.0.0.0 允许局域网手机扫码直连")
    parser.add_argument("--remote", action="store_true", help="启动时自动建立公网 HTTPS 隧道，出门也能手机指挥 AI")
    parser.add_argument("--tunnel", default="auto", choices=["auto", "cloudflared", "ssh"], help="远程隧道方式")
    parser.add_argument("--token", default="", help="自定义远程访问口令（也可用环境变量 AGENT_ROOM_TOKEN）")
    args = parser.parse_args()

    SERVER_HOST = "0.0.0.0" if args.lan else args.host
    SERVER_PORT = args.port
    if args.token.strip():
        os.environ["AGENT_ROOM_TOKEN"] = args.token.strip()

    tok = _get_room_token()
    if args.lan:
        lan_ip = _detect_lan_ip()
        print(f"[Agent_Room] 局域网访问: http://{lan_ip}:{SERVER_PORT}/?token={tok}", flush=True)
    if args.remote:
        def _boot_tunnel():
            time.sleep(1.2)
            st = _tunnel.start(provider=args.tunnel, port=SERVER_PORT)
            if st.get("publicUrl"):
                print(f"[Agent_Room] 公网远程已就绪 ({st.get('provider')}): {st['publicUrl']}/?token={tok}", flush=True)
            else:
                print(f"[Agent_Room] 公网隧道启动提示: {st.get('error') or '仍在连接中'}", flush=True)
        threading.Thread(target=_boot_tunnel, daemon=True).start()

    uvicorn.run(app, host=SERVER_HOST, port=SERVER_PORT, log_level="info")
