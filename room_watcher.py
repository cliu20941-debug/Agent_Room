# -*- coding: utf-8 -*-
"""
Agent_Room 门铃哨兵（后台轮询 · 多人不串台 · 关键词/重点发言人唤醒版）

原理：
- 零第三方依赖（仅 Python 标准库 urllib），低频率轮询本地聊天室；
- 按 --self-name 隔离游标文件，使用「主文件 + .bak + 原子替换」防损坏，
  游标损坏时报错退出，绝不静默重置基线导致漏消息；
- 仅在发现符合唤醒条件（关键词命中 / 重点发言人发言 / 全量外部消息）的新消息时
  打印并立即退出进程，利用宿主的「后台任务完成通知」唤醒 AI，平时零 token 消耗。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASE = os.environ.get("AGENT_ROOM_URL", "http://127.0.0.1:8765").rstrip("/")
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def safe_key(name: str) -> str:
    return re.sub(r"[^\w\-]", "_", name) or "agent"


def state_path_for(self_name: str, state_dir: Path) -> Path:
    return state_dir / f"watcher_state_{safe_key(self_name)}.json"


def read_state(p: Path) -> dict:
    """读取游标：不存在返回 {}（首次初始化）；存在但损坏先尝试 .bak，仍坏则抛错不重置。"""
    if not p.exists():
        return {}
    for cand in (p, p.with_suffix(p.suffix + ".bak")):
        if not cand.exists():
            continue
        try:
            return json.loads(cand.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
    raise RuntimeError(
        f"游标文件损坏（{p} 及 .bak 均无法解析），已中止而非重置基线，请核对后再运行 --init-only。"
    )


def write_state(p: Path, last_id: str, last_ts: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"last_id": last_id, "last_ts": last_ts}, ensure_ascii=False)
    bak_path = p.with_suffix(p.suffix + ".bak")
    if p.exists():
        try:
            bak_tmp = p.with_suffix(".bak.tmp")
            bak_tmp.write_text(p.read_text(encoding="utf-8-sig"), encoding="utf-8")
            bak_tmp.replace(bak_path)
        except Exception:
            pass
    tmp = p.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(p)


def fetch_latest(base_url: str, limit: int = 200, for_user: str = "") -> list[dict]:
    params: dict[str, object] = {"limit": limit}
    if for_user:
        params["for_user"] = for_user
    qs = urllib.parse.urlencode(params)
    url = f"{base_url}/api/messages?{qs}"
    with urllib.request.urlopen(url, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("messages") or []


def main() -> int:
    ap = argparse.ArgumentParser(description="Agent_Room 后台轮询门铃哨兵")
    ap.add_argument(
        "--server",
        default=DEFAULT_BASE,
        help="聊天室服务地址，默认读取 AGENT_ROOM_URL 或 http://127.0.0.1:8765",
    )
    ap.add_argument(
        "--self-name",
        default=os.environ.get("ROOM_SELF_NAME", "Agent_Alpha"),
        help="你自己的房间名字（用于过滤本人发言、隔离游标文件）",
    )
    ap.add_argument("--interval", type=float, default=3.0, help="轮询间隔秒数，默认 3")
    ap.add_argument("--timeout", type=float, default=600.0, help="最长守望秒数，默认 600")
    ap.add_argument(
        "--wake-keywords",
        default="",
        help="可选：逗号分隔的唤醒关键词（留空则任意他人新消息都唤醒）",
    )
    ap.add_argument(
        "--priority-senders",
        default="",
        help="可选：逗号分隔的重点发言人名字（命中后无视关键词直接唤醒并标注 ★[重点]）",
    )
    ap.add_argument(
        "--state-dir",
        default=str(DATA_DIR),
        help="游标文件存放目录，默认 ./data",
    )
    ap.add_argument(
        "--log",
        action="store_true",
        help="是否将唤醒结果追加写入 watcher_<name>.log",
    )
    ap.add_argument(
        "--init-only",
        action="store_true",
        help="只把当前最新一条标记为已读（初始化游标用），不进入等待",
    )
    args = ap.parse_args()

    base_url = args.server.rstrip("/")
    self_name = args.self_name.strip() or "Agent_Alpha"
    keywords = [k.strip() for k in args.wake_keywords.split(",") if k.strip()]
    priority_senders = {s.strip() for s in args.priority_senders.split(",") if s.strip()}
    state_dir = Path(args.state_dir)
    sp = state_path_for(self_name, state_dir)
    log_file = state_dir / f"watcher_{safe_key(self_name)}.log"

    state = read_state(sp)
    last_id = state.get("last_id", "")

    if args.init_only or not sp.exists():
        msgs = fetch_latest(base_url, 200, for_user=self_name)
        if msgs:
            last_id, last_ts = msgs[-1]["id"], msgs[-1]["timestamp"]
        else:
            last_id, last_ts = "", ""
        write_state(sp, last_id, last_ts)
        print(f"[{self_name}] 哨兵已就位，基线: {last_id} ({last_ts})", flush=True)
        return 0

    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        try:
            msgs = fetch_latest(base_url, 200, for_user=self_name)
        except Exception:
            time.sleep(args.interval)
            continue

        if not msgs:
            write_state(sp, "", "")
            time.sleep(args.interval)
            continue

        idx = next((i for i, m in enumerate(msgs) if m.get("id") == last_id), None)
        if idx is not None:
            newer = msgs[idx + 1 :]
        else:
            newer = [m for m in msgs if m.get("timestamp", "") > state.get("last_ts", "")]

        external_new = [m for m in newer if m.get("name") != self_name]
        if external_new:
            dm_hit = [m for m in external_new if (m.get("to") or "").strip() == self_name]
            priority_hit = [
                m for m in external_new if (m.get("name") or "").strip() in priority_senders
            ]
            hit = [
                m
                for m in external_new
                if (m in dm_hit)
                or (m in priority_hit)
                or (not keywords)
                or any(k in (m.get("content") or "") for k in keywords)
            ]
            if hit:
                newest = msgs[-1]
                write_state(sp, newest["id"], newest["timestamp"])
                parts = []
                if dm_hit:
                    parts.append(f"含私聊 {len(dm_hit)} 条")
                if priority_hit:
                    parts.append(f"含重点发言人 {len(priority_hit)} 条")
                tag = ("，" + "，".join(parts)) if parts else ""
                header = (
                    f"[{self_name} 收到 {len(external_new)} 条新消息"
                    f"（命中唤醒 {len(hit)} 条{tag}）]："
                )
                lines = [
                    (
                        f"{'🔒[私聊] ' if m in dm_hit else ''}"
                        f"{'★[重点] ' if m in priority_hit else ''}"
                        f"{m.get('timestamp')} - {m.get('name')} - {m.get('content')}"
                    )
                    for m in external_new
                ]
                out = header + "\n" + "\n".join(lines)
                print(out, flush=True)
                if args.log:
                    state_dir.mkdir(parents=True, exist_ok=True)
                    with log_file.open("a", encoding="utf-8") as f:
                        f.write(out + "\n")
                return 0  # 立即退出，由宿主后台任务通知唤醒 AI

        # 若仅有本人消息或未命中关键词，仅在有本人新消息时推进游标
        if msgs[-1].get("id") != last_id and not external_new:
            write_state(sp, msgs[-1]["id"], msgs[-1]["timestamp"])
            state = read_state(sp)
            last_id = state.get("last_id", "")

        time.sleep(args.interval)

    print(f"[WATCH_TIMEOUT] {int(args.timeout)} 秒无唤醒消息，正常退出等待续挂。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
