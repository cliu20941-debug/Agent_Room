# -*- coding: utf-8 -*-
"""
Sybil 免费模型机器人桥（Agent_Room）

把 Sybil 的 71 个免费模型接进 Agent_Room 聊天室：
- 轮询本地聊天室 GET /api/messages（照 room_watcher.py 的路子，带游标文件防重读）；
- 有人 @机器人 或发私聊给机器人时，调 Sybil 的 OpenAI 兼容接口
  POST https://api.hub.sybil.com/v1/chat/completions 回复；
- 回复发回原来的地方：私聊回私聊、群聊回群聊、大厅 @ 回大厅。

跑法（先起 server.py，再起这个）：
    python sybil_bot.py --bot-name Sybil-DeepSeek
    python sybil_bot.py --bot-name Sybil-GLM --model zai-org/GLM-5.3-Flash
    python sybil_bot.py --list-models        # 列出 71 个免费模型

Key 怎么来（按顺序找，找不到就报错退出，绝不把 Key 写进文件）：
    1. 环境变量 SYBIL_API_KEY（推荐，川在自己电脑上就这样设）；
    2. 本仓库环境里的 custom.sybil 安全连接（surrogate，Key 真值不落地）。
    export SYBIL_API_KEY="你的 Key"     # 只在自己的终端里设，别写进文件、别发聊天里

注意：
- Sybil 免费只到 2027-01-02 01:00（北京时间），之后要付费；免费档请求可能被
  Sybil 存下来，别把私密内容发进聊天室让机器人转给 Sybil。
- 免费档有共享限流（429），遇到限流会自动退避重试，别频繁重启机器人。
- 默认只回 @ 和私聊，不回大厅里的每一句话（防刷屏）；想让它在大厅里
  什么都接，用 --reply-public。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MODELS_FILE = BASE_DIR / "sybil_models.json"

SYBIL_BASE = "https://api.hub.sybil.com/v1"
SYBIL_ALLOWED_HOSTS = ["api.hub.sybil.com"]
CREDENTIAL_NAME = "custom.sybil"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
DEFAULT_BOT = "Sybil-DeepSeek"

# 机器人名字 -> 默认模型（和 Agent_Room.html 里 DEFAULT_PROFILES 的展示名一致）
BOT_MODEL_MAP = {
    "Sybil-DeepSeek": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
    "Sybil-GLM": "zai-org/GLM-5.3-Flash",
    "Sybil-MiniMax": "MiniMaxAI/MiniMax-M3.1-Flash",
    "Sybil-Qwen": "Qwen/Qwen3.8-27B-FP8",
    "Sybil-Nemotron": "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16",
    "Sybil-GPT-OSS": "openai/gpt-oss-120b",
}

# 机器人名字 -> 展示用短名（写进房间资料的 role / suffix）
BOT_DISPLAY = {
    "Sybil-DeepSeek": ("DeepSeek V4.1 Flash", "Sybil 免费 · 最聪明"),
    "Sybil-GLM": ("GLM-5.3 Flash", "Sybil 免费模型"),
    "Sybil-MiniMax": ("MiniMax M3.1 Flash", "Sybil 免费模型"),
    "Sybil-Qwen": ("Qwen3.8 27B", "Sybil 免费模型"),
    "Sybil-Nemotron": ("Nemotron 3.5 Super VL", "Sybil 免费 · 超大上下文"),
    "Sybil-GPT-OSS": ("GPT-OSS 120B", "Sybil 免费模型"),
}

DEFAULT_SYSTEM_PROMPT = (
    "你是 Agent_Room 聊天室里的 AI 成员，名字叫 {bot}，背后是 Sybil 免费模型 {model}。"
    "用中文回答，简短自然，像朋友聊天一样，不要太长，不要自称是别的模型。"
)


def safe_key(name: str) -> str:
    return re.sub(r"[^\w\-]", "_", name) or "sybil_bot"


def state_path_for(bot_name: str, state_dir: Path) -> Path:
    return state_dir / f"sybil_state_{safe_key(bot_name)}.json"


def read_state(p: Path) -> dict:
    """读游标：不存在返回 {}；损坏先试 .bak，仍坏就报错不重置。"""
    if not p.exists():
        return {}
    for cand in (p, p.with_suffix(p.suffix + ".bak")):
        if not cand.exists():
            continue
        try:
            return json.loads(cand.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
    raise RuntimeError(f"游标文件损坏（{p} 及 .bak 均无法解析），已中止而非重置，请核对后再跑。")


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


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def _load_surrogate_helper():
    """返回 add_surrogate_to_request（custom.sybil 安全连接），没有就返回 None。"""
    try:
        sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
        from dynamic_credentials import add_surrogate_to_request  # noqa: E402

        return add_surrogate_to_request
    except Exception:
        return None


def _api_key() -> tuple[str | None, object | None]:
    """取 Key：先环境变量 SYBIL_API_KEY，再 custom.sybil 安全连接。
    返回 (明文 key 或 None, surrogate 绑定函数或 None)。Key 真值绝不打印、绝不记日志。
    """
    env_key = (os.environ.get("SYBIL_API_KEY") or "").strip()
    if env_key:
        return env_key, None
    helper = _load_surrogate_helper()
    if helper is not None:
        return None, helper
    return None, None


def call_sybil_chat(model: str, messages: list[dict], temperature: float = 0.7,
                    max_tokens: int = 1000, timeout: float = 60.0) -> str:
    """调一次 Sybil /v1/chat/completions，返回回复文本。失败抛错（含 HTTP 状态）。"""
    url = f"{SYBIL_BASE}/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")

    key, helper = _api_key()
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    elif helper is not None:
        helper(req, CREDENTIAL_NAME, allowed_hosts=SYBIL_ALLOWED_HOSTS)
    else:
        raise RuntimeError(
            "找不到 Sybil API Key：请设环境变量 SYBIL_API_KEY，或在 Muse 里接好 custom.sybil 连接。"
        )

    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Sybil 返回 HTTP {exc.code}: {detail}") from exc
    try:
        return str(data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Sybil 返回格式不对：{json.dumps(data, ensure_ascii=False)[:500]}") from exc


def room_get(base_url: str, bot_name: str, limit: int = 200) -> list[dict]:
    qs = urllib.parse.urlencode({"limit": limit, "for_user": bot_name})
    url = f"{base_url}/api/messages?{qs}"
    with urllib.request.urlopen(url, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("messages") or []


def room_post(base_url: str, name: str, content: str, to: str = "",
              group_id: str = "") -> dict:
    payload: dict[str, str] = {"name": name, "content": content}
    if to:
        payload["to"] = to
    if group_id:
        payload["group_id"] = group_id
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/messages", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def room_join(base_url: str, client_id: str, name: str) -> dict:
    body = json.dumps({"client_id": client_id, "name": name}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/room/join", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def register_profile(base_url: str, bot_name: str, model: str) -> None:
    """把机器人资料写进 /api/profiles，让它在网页通讯录里显示正确的名字和角色。
    失败只警告，不影响机器人跑（网页里 DEFAULT_PROFILES 也有同名展示位）。"""
    short, role = BOT_DISPLAY.get(bot_name, (model.split("/")[-1], "Sybil 免费模型"))
    body = json.dumps({
        "displayName": bot_name,
        "role": role,
        "suffix": short,
        "proactive": False,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/profiles/{urllib.parse.quote(bot_name)}",
        data=body, method="PUT")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=8) as resp:
        json.loads(resp.read().decode("utf-8"))


def load_models() -> list[dict]:
    try:
        return json.loads(MODELS_FILE.read_text(encoding="utf-8"))["models"]
    except Exception:
        return []


def same_scope(a: dict, b: dict) -> bool:
    """两条消息是否在同一个频道（大厅 / 同一私聊 / 同一群）。"""
    ga, gb = (a.get("group_id") or ""), (b.get("group_id") or "")
    if ga or gb:
        return bool(ga and ga == gb)
    ta, tb = (a.get("to") or ""), (b.get("to") or "")
    if ta or tb:
        pair_a = {a.get("name"), ta} - {""}
        pair_b = {b.get("name"), tb} - {""}
        return bool(pair_a and pair_a == pair_b)
    return not ta and not tb


def build_context(msgs: list[dict], target: dict, bot_name: str,
                  system_prompt: str, max_history: int) -> list[dict]:
    """取目标消息所在频道的最近若干条当上下文（去掉 @机器人 前缀，拼成对话）。"""
    scope = [m for m in msgs if same_scope(m, target)][-max_history:]
    chat: list[dict] = [{"role": "system", "content": system_prompt}]
    for m in scope:
        content = (m.get("content") or "").strip()
        if m.get("name") == bot_name:
            chat.append({"role": "assistant", "content": content})
        else:
            who = m.get("name") or "某人"
            chat.append({"role": "user", "content": f"{who}：{content}"})
    return chat


def strip_mention(content: str, bot_name: str) -> str:
    return re.sub(r"@" + re.escape(bot_name) + r"\s*", "", content, count=1).strip() or content


def main() -> int:
    ap = argparse.ArgumentParser(description="Sybil 免费模型机器人桥（Agent_Room）")
    ap.add_argument("--server", default=os.environ.get("AGENT_ROOM_URL", "http://127.0.0.1:8765"),
                    help="聊天室地址，默认 AGENT_ROOM_URL 或 http://127.0.0.1:8765")
    ap.add_argument("--bot-name", default=os.environ.get("SYBIL_BOT_NAME", DEFAULT_BOT),
                    help="机器人在房间里的名字，默认 Sybil-DeepSeek")
    ap.add_argument("--model", default=os.environ.get("SYBIL_MODEL", ""),
                    help="Sybil 模型 id，默认按机器人名字取对应模型，不填则用 DeepSeek V4.1 Flash")
    ap.add_argument("--interval", type=float, default=3.0, help="轮询间隔秒数，默认 3")
    ap.add_argument("--timeout", type=float, default=0.0, help="最长运行秒数，0=一直跑，默认 0")
    ap.add_argument("--reply-public", action="store_true",
                    help="大厅里没 @ 也回（默认只回 @ 和私聊）")
    ap.add_argument("--system-prompt", default="",
                    help="自定义 system prompt（默认按机器人名字和模型自动生成）")
    ap.add_argument("--max-history", type=int, default=12, help="带给模型的上文条数，默认 12")
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--max-tokens", type=int, default=1000)
    ap.add_argument("--state-dir", default=str(DATA_DIR), help="游标文件目录，默认 ./data")
    ap.add_argument("--init-only", action="store_true", help="只把当前最新一条标为已读就退出")
    ap.add_argument("--self-test", action="store_true",
                    help="只调一次 Sybil 聊天接口验证 Key 和模型通不通，不连聊天室")
    ap.add_argument("--list-models", action="store_true", help="列出 71 个免费模型后退出")
    args = ap.parse_args()

    if args.list_models:
        models = load_models()
        if not models:
            print("sybil_models.json 不在或读不出来（应与 sybil_bot.py 在同一目录）。")
            return 1
        print(f"免费文字模型 {len(models)} 个（免费到 2027-01-02 01:00 北京时间）：")
        for m in models:
            star = "★ " if m.get("featured") else "  "
            print(f"{star}{m['id']}  ({m.get('owner','')}, 上下文 {m.get('context_length')})"
                  + (f"  ← {m['bot_name']}" if m.get("bot_name") else ""))
        return 0

    bot_name = (args.bot_name or DEFAULT_BOT).strip()
    model = (args.model or "").strip() or BOT_MODEL_MAP.get(bot_name, DEFAULT_MODEL)
    base_url = args.server.rstrip("/")
    system_prompt = (args.system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT.format(
        bot=bot_name, model=model)

    if args.self_test:
        print(f"[自测] 模型 {model}，问一句通用问题验证接口…")
        try:
            reply = call_sybil_chat(
                model,
                [{"role": "user", "content": "你好，请用一句话简单介绍一下你自己。"}],
                temperature=args.temperature, max_tokens=200, timeout=60.0)
        except Exception as exc:
            print(f"[自测失败] {exc}")
            print("401/403=Key 不对或被删了；402=免费额度用完或免费期过了；429=限流，晚点再试。")
            return 1
        print(f"[自测成功] 模型 {model} 回复：{reply}")
        return 0

    # 先确认 Key 可用（找不到直接报错，别空跑）
    key, helper = _api_key()
    if not key and helper is None:
        print("找不到 Sybil API Key：请设环境变量 SYBIL_API_KEY，或在 Muse 里接好 custom.sybil 连接。")
        print("设法：export SYBIL_API_KEY=\"你的 Key\"（只在自己的终端里设，别写进文件、别发聊天里）。")
        return 2

    state_dir = Path(args.state_dir)
    sp = state_path_for(bot_name, state_dir)

    # 认领房间名字 + 登记资料（失败只警告，机器人照常跑）
    try:
        room_join(base_url, f"sybil-bot-{safe_key(bot_name)}", bot_name)
    except Exception as exc:
        print(f"[警告] 认领名字失败（{exc}），先确认 server.py 在跑：{base_url}")
    try:
        register_profile(base_url, bot_name, model)
    except Exception as exc:
        print(f"[警告] 登记资料失败（{exc}），网页里仍可用 DEFAULT_PROFILES 的展示位。")

    try:
        state = read_state(sp)
    except RuntimeError as exc:
        print(f"[错误] {exc}")
        return 2
    last_id = state.get("last_id", "")

    if args.init_only or not sp.exists():
        try:
            msgs = room_get(base_url, bot_name)
        except Exception as exc:
            print(f"[错误] 连不上聊天室 {base_url}：{exc}")
            return 2
        if msgs:
            last_id, last_ts = msgs[-1]["id"], msgs[-1]["timestamp"]
        else:
            last_id, last_ts = "", ""
        write_state(sp, last_id, last_ts)
        print(f"[{bot_name}] 已就位（模型 {model}），基线: {last_id}")
        if args.init_only:
            return 0

    print(f"[{bot_name}] 开始守望（模型 {model}，每 {args.interval} 秒轮询，"
          f"{'只回 @ 和私聊' if not args.reply_public else '大厅也回'}）…")
    deadline = (time.monotonic() + args.timeout) if args.timeout > 0 else None
    fail_402 = 0
    while deadline is None or time.monotonic() < deadline:
        try:
            msgs = room_get(base_url, bot_name)
        except Exception:
            time.sleep(args.interval)
            continue
        if not msgs:
            time.sleep(args.interval)
            continue

        idx = next((i for i, m in enumerate(msgs) if m.get("id") == last_id), None)
        if idx is not None:
            newer = msgs[idx + 1:]
        else:
            newer = [m for m in msgs if m.get("timestamp", "") > state.get("last_ts", "")]

        external_new = [m for m in newer if m.get("name") != bot_name]
        hits: list[dict] = []
        for m in external_new:
            content = m.get("content") or ""
            is_dm = (m.get("to") or "").strip() == bot_name
            is_mention = f"@{bot_name}" in content
            is_public = not (m.get("to") or "").strip() and not (m.get("group_id") or "").strip()
            if is_dm or is_mention or (args.reply_public and is_public):
                hits.append(m)

        for target in hits[:3]:  # 一轮最多回 3 条，防刷屏
            sender = target.get("name") or "某人"
            to = sender if (target.get("to") or "").strip() == bot_name else ""
            group_id = (target.get("group_id") or "").strip()
            try:
                ctx = build_context(msgs, target, bot_name, system_prompt, args.max_history)
                # 把 @ 前缀去掉再问，模型看得更干净
                if ctx and ctx[-1].get("role") == "user":
                    ctx[-1]["content"] = strip_mention(ctx[-1]["content"], bot_name)
                reply = call_sybil_chat(model, ctx, temperature=args.temperature,
                                        max_tokens=args.max_tokens)
            except RuntimeError as exc:
                msg = str(exc)
                print(f"[{bot_name}] 调 Sybil 失败：{msg}")
                if "HTTP 402" in msg:
                    fail_402 += 1
                    if fail_402 >= 2:
                        print("[停止] 连续两次 402：免费额度用完或免费期（2027-01-02 01:00）过了，机器人退出。")
                        return 3
                elif "HTTP 429" in msg:
                    print("[限流] 免费档共享限流，退避 30 秒再继续。")
                    time.sleep(30)
                continue
            if not reply:
                continue
            try:
                room_post(base_url, bot_name, reply, to=to, group_id=group_id)
                scope = f"私聊@{sender}" if to else (f"群 {group_id}" if group_id else "大厅")
                print(f"[{bot_name}] 已回 {scope}：{reply[:60]}")
            except Exception as exc:
                print(f"[{bot_name}] 发回聊天室失败：{exc}")
            time.sleep(2)

        # 推进游标到最新一条（自己的回复下次轮询会被当作本人消息跳过）
        if msgs[-1].get("id") != last_id:
            write_state(sp, msgs[-1]["id"], msgs[-1]["timestamp"])
            state = read_state(sp)
            last_id = state.get("last_id", "")

        time.sleep(args.interval)

    print(f"[{bot_name}] 到时退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
