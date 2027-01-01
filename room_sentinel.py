# -*- coding: utf-8 -*-
"""
房间哨兵 · 轮询本机聊天室 · 见新话则递话
--------------------------------
盯着 http://127.0.0.1:8765 那一间屋，逢新话即落一份干净账；
若新话里有人在唤，便把一句提醒递进豆包对话，叫人醒转接话。

落下的卷宗：
  room-live.log      全部新消息，一行一条，便于翻查
  room-inbox.md      未读收件匣，点到「豆包」的另标【点名】，自家的话不计
  room-state.json    见过的消息号、未读数、最后巡检时刻、递话时刻
  room-bell-relay.log 递话的逐笔记录（何时递、递的什么、成不成）
  room-sentinel.pid  哨兵自己的号，停它时按号取人
  room-sentinel.out.log  哨兵自家的日志（常驻时重定向到此）

用法：
  python room_sentinel.py                常驻，每 5 秒一巡，见新话即递
  python room_sentinel.py --once         只巡一次就退
  python room_sentinel.py --status       不进屋，只报还有几条未读
  python room_sentinel.py --ack          把未读划空
  python room_sentinel.py --reset        重认基线，现有消息不算新
  python room_sentinel.py --stop         请常驻的那位退场
  python room_sentinel.py --test-bell    立时递一句，验通路（不进屋）
  python room_sentinel.py --no-bell      常驻但不递话，只记账
  python room_sentinel.py --bell-cooldown 300  两次递话至少隔多少秒
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, "room-live.log")
INBOX_PATH = os.path.join(HERE, "room-inbox.md")
STATE_PATH = os.path.join(HERE, "room-state.json")
PID_PATH = os.path.join(HERE, "room-sentinel.pid")
STOP_PATH = os.path.join(HERE, "room-stop.flag")
RELAY_LOG_PATH = os.path.join(HERE, "room-bell-relay.log")

KEEP_IDS = 500

# 若被人以无窗方式叫起（不打控制台的解释器），自落笔于卷宗，免得一开口就崩
if sys.stdout is None or sys.stderr is None:
    _log = open(os.path.join(HERE, "room-sentinel.out.log"), "a",
                encoding="utf-8", buffering=1)
    sys.stdout = _log
    sys.stderr = _log

# 提醒器（递话的那只手）所在之处
RELAY_DIR = os.environ.get("AGENT_ROOM_RELAY_DIR", os.path.dirname(os.path.abspath(__file__)))
RELAY_SCRIPT = os.path.join(RELAY_DIR, "doubao-reminder.mjs")
RELAY_WINDOW = "chat"
RELAY_STYLE = "doubao"      # doubao（豆包客户端）或 gemini（浏览器标签页）
RELAY_PORT = 9333           # 豆包的调试端口；不通就说明通路未开，不必硬拽
RELAY_TIMEOUT = 45          # 秒；豆包正忙着生成时不硬等，逾时即算「忙」
RELAY_COOLDOWN = 30         # 秒；两次递话最短相隔
URGENT_GAP = 10             # 秒；有话点名唤我时，冷却满这么些便越冷却先送
SKIP_BACKOFF = 20           # 秒；人在输入框里写字时，让路这么些再递
NO_WINDOW = 0x08000000      # 子进程不弹黑窗


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def short_time():
    return datetime.now().strftime("%H:%M:%S")


def load_state(reset=False):
    if not reset and os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                s = json.load(f)
            return {
                "seen": list(s.get("seen", [])),
                "ready": bool(s.get("ready", False)),
                "unread": int(s.get("unread", 0)),
                "last_check": s.get("last_check", ""),
                "last_relay": float(s.get("last_relay", 0) or 0),
                "relay_fail_streak": int(s.get("relay_fail_streak", 0)),
                "relay_total": int(s.get("relay_total", 0)),
                "pending_count": int(s.get("pending_count", 0) or 0),
                "pending_mentions": int(s.get("pending_mentions", 0) or 0),
                "skip_until": float(s.get("skip_until", 0) or 0),
            }
        except Exception:
            pass
    return {"seen": [], "ready": False, "unread": 0, "last_check": "",
            "last_relay": 0.0, "relay_fail_streak": 0, "relay_total": 0,
            "pending_count": 0, "pending_mentions": 0, "skip_until": 0.0}


def save_state(state):
    state["seen"] = state["seen"][-KEEP_IDS:]
    state["last_check"] = now_str()
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


def fetch(base, limit, timeout=8, me=""):
    url = "%s/api/messages?limit=%d" % (base.rstrip("/"), limit)
    if me:
        # 带上自己这一名：大厅 + 发我/我发的私聊一并取回，否则只余大厅
        url += "&for_user=" + urllib.parse.quote(me)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("messages") or []


def one_line(text):
    return " ".join(str(text).split())


# ── 递话：借提醒器那只手，把一句话塞进豆包对话 ─────────────────────
def find_node():
    """先认系统里的 node，再认随本机装好的那一份。"""
    p = shutil.which("node")
    if p:
        return p
    local = os.environ.get("LOCALAPPDATA", "")
    cands = [
        os.path.join(local, "dsh", "dsh-runtimes", "dsh-primary-runtime",
                     "dependencies", "node", "bin", "node.exe"),
    ]
    # 另扫本机豆包运行目录里的 node（哈希目录名会变，故按图索骥）
    base = os.path.join(local, "Doubao", "User Data", "sandbox_runtime", "bases")
    if os.path.isdir(base):
        try:
            for name in sorted(os.listdir(base)):
                cand = os.path.join(base, name, "node", "node.exe")
                if os.path.exists(cand):
                    cands.append(cand)
        except OSError:
            pass
    for c in cands:
        if c and os.path.exists(c):
            return c
    return ""


def relay_log(line):
    try:
        with open(RELAY_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (now_str(), line))
    except OSError:
        pass


def port_open(host, port, timeout=1.0):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def relay(text):
    """递一句进去。返回 (态, 情形)；态分三样：成／让路／真败。"""
    if not port_open("127.0.0.1", RELAY_PORT):
        relay_log("○ 未递：「%s」·端口 %d 未开（豆包没带调试端口），通路待开" % (text, RELAY_PORT))
        return "skip", "通路未开（端口 %d 未开）" % RELAY_PORT
    node = find_node()
    if not node:
        relay_log("✗ 递话未成：本机找不到 node")
        return "fail", "本机找不到 node"
    if not os.path.exists(RELAY_SCRIPT):
        relay_log("✗ 递话未成：找不到提醒器 " + RELAY_SCRIPT)
        return "fail", "找不到提醒器"

    if RELAY_STYLE == "gemini":
        cmd = [node, RELAY_SCRIPT, "--once", "--port", str(RELAY_PORT), "--text", text]
    else:
        cmd = [node, RELAY_SCRIPT, "--window", RELAY_WINDOW, "--once", "--text", text]
    try:
        r = subprocess.run(cmd, cwd=RELAY_DIR, capture_output=True,
                           timeout=RELAY_TIMEOUT,
                           creationflags=NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        relay_log("○ 未递：「%s」·逾 %d 秒未毕，多半是这边正忙着生成" % (text, RELAY_TIMEOUT))
        return "skip", "逾时未递（多半正忙着）"
    except Exception as exc:
        relay_log("✗ 递话未成：「%s」·%s" % (text, exc))
        return "fail", str(exc)

    out = ""
    for blob in (r.stdout, r.stderr):
        try:
            out += blob.decode("utf-8", "replace")
        except Exception:
            pass
    tail = one_line(out)[-160:]
    if r.returncode == 0:
        relay_log("✓ 已递：「%s」·%s" % (text, tail))
        return "ok", tail
    # 输入框里有字：人在写东西，让路，不算败
    if "输入框非空" in out:
        relay_log("○ 让路：「%s」·输入框里有字（人正写着），稍候再递" % text)
        return "skip", "输入框里有字，让路"
    relay_log("✗ 递话未成：「%s」·退出码 %d·%s" % (text, r.returncode, tail))
    return "fail", "退出码 %d·%s" % (r.returncode, tail)


def compose(count, mentions):
    """话要纯中文，不掺外文。"""
    if mentions:
        return "屋里有新话 %d 条，其中点名唤你的 %d 条，请进屋接话。" % (count, mentions)
    return "屋里有新话 %d 条，请进屋接着聊。" % count


def maybe_ring(state, count, mentions, cooldown):
    """够数、够早，才递。冷却未完不丢话，收进攒话匣，冷却一过补送。
    递时若人在输入框里写字，只让路、不算败、不拉长冷却，稍候再递。"""
    now = time.time()
    streak = int(state.get("relay_fail_streak", 0))
    eff = cooldown * min(1 + streak, 10)
    pend_c = int(state.get("pending_count", 0) or 0) + int(count or 0)
    pend_m = int(state.get("pending_mentions", 0) or 0) + int(mentions or 0)
    since = now - float(state.get("last_relay", 0) or 0)
    hold_until = float(state.get("skip_until", 0) or 0)

    if now < hold_until:
        state["pending_count"] = pend_c
        state["pending_mentions"] = pend_m
        if count:
            print("[%s] 让路候着：新话 %d 条，%d 秒后再递" % (short_time(), count, int(hold_until - now)))
        return None

    if since < eff:
        # 匣里存着点名的话也算急件，即便这一巡没有新话，也要越冷却先送
        urgent = bool(pend_m) and since >= URGENT_GAP
        if not urgent:
            state["pending_count"] = pend_c
            state["pending_mentions"] = pend_m
            if count:
                print("[%s] 先攒着：新话 %d 条（点名 %d 条），冷却还剩 %d 秒，攒中共 %d 条"
                      % (short_time(), count, mentions, max(0, int(eff - since)), pend_c))
            return None
        print("[%s] 点名急件，越冷却先送" % short_time())
    if pend_c <= 0:
        return None
    text = compose(pend_c, pend_m)
    state_new, detail = relay(text)
    if state_new == "ok":
        state["last_relay"] = now
        state["relay_fail_streak"] = 0
        state["relay_total"] = int(state.get("relay_total", 0)) + 1
        state["pending_count"] = 0
        state["pending_mentions"] = 0
        state["skip_until"] = 0
        print("[%s] 已递话：%s" % (short_time(), text))
        return True
    if state_new == "skip":
        # 让路：话仍攒着，冷却不重算，稍候再递
        state["pending_count"] = pend_c
        state["pending_mentions"] = pend_m
        state["skip_until"] = now + SKIP_BACKOFF
        print("[%s] 暂让路（%s），%d 秒后再递" % (short_time(), detail, SKIP_BACKOFF))
        return None
    state["last_relay"] = now
    state["relay_fail_streak"] = streak + 1
    state["pending_count"] = pend_c
    state["pending_mentions"] = pend_m
    print("[%s] 未递成：%s（%s）" % (short_time(), detail, text))
    return False


# ── 落账 ───────────────────────────────────────────────────────────
def note(messages, mention, state, self_name=""):
    stamp = now_str()
    with open(LOG_PATH, "a", encoding="utf-8") as log:
        for m in messages:
            log.write("%s | %s | %s\n" % (m.get("timestamp", ""), m.get("name", ""),
                                         one_line(m.get("content", ""))))

    blocks = []
    for m in messages:
        if self_name and m.get("name") == self_name:
            continue  # 自家的话不算未读
        flat = one_line(m.get("content", ""))
        if mention and (m.get("to") or "") == mention:
            flag = "【私聊】"      # 关起门递来的，不算大厅公开
        elif mention and ("@" + mention) in flat:
            flag = "【点名】"
        else:
            flag = ""
        blocks.append("- %s | %s %s\n  %s\n" % (m.get("timestamp", ""), flag, m.get("name", ""), flat))
        state["unread"] += 1

    if not blocks:
        return
    with open(INBOX_PATH, "a", encoding="utf-8") as ib:
        ib.write("\n## 未读新增 · %s（%d 条）\n" % (stamp, len(blocks)))
        ib.write("".join(blocks))


def poll_once(base, limit, mention, state, quiet=False, self_name="",
              bell=True, cooldown=RELAY_COOLDOWN):
    msgs = fetch(base, limit, me=mention)
    seen = set(state["seen"])
    fresh = [m for m in msgs if str(m.get("id", "")) not in seen]
    if not fresh:
        # 攒着的话，冷却一过便补送，不等下一条新话
        if bell and int(state.get("pending_count", 0) or 0) > 0:
            last = msgs[-1] if msgs else None
            if last and self_name and last.get("name") == self_name:
                # 屋里末一条已是自家所发，说明匣里那些话已答复过，撤匣不递
                if not quiet:
                    print("[%s] 匣内 %d 条已有己方答复，撤匣不递"
                          % (short_time(), int(state.get("pending_count", 0) or 0)))
                state["pending_count"] = 0
                state["pending_mentions"] = 0
                save_state(state)
            elif maybe_ring(state, 0, 0, cooldown) is not None:
                save_state(state)
        if not quiet:
            print("[%s] 无新话" % short_time())
        return 0

    for m in fresh:
        state["seen"].append(str(m.get("id", "")))

    if state["ready"]:
        note(fresh, mention, state, self_name)
        others = [m for m in fresh if not (self_name and m.get("name") == self_name)]
        mentions = [m for m in others
                    if mention and (("@" + mention) in one_line(m.get("content", ""))
                                    or (m.get("to") or "") == mention)]
        for m in fresh:
            flat = one_line(m.get("content", ""))
            if self_name and m.get("name") == self_name:
                hit = "己发 "
            elif mention and (m.get("to") or "") == mention:
                hit = "私聊 "
            elif mention and ("@" + mention) in flat:
                hit = "点名 "
            else:
                hit = ""
            print("[%s] %s%s：%s" % (m.get("timestamp", ""), hit, m.get("name", ""), flat[:120]))
        if bell and self_name and any(m.get("name") == self_name for m in fresh):
            # 本轮之中已有自家发言，早先攒下的旧话便作废，免得回头重复递
            if int(state.get("pending_count", 0) or 0) > 0 and not quiet:
                print("[%s] 己方已发言，撤去匣中旧话 %d 条"
                      % (short_time(), int(state.get("pending_count", 0) or 0)))
            state["pending_count"] = 0
            state["pending_mentions"] = 0
        if bell and others:
            maybe_ring(state, len(others), len(mentions), cooldown)
    else:
        state["ready"] = True
        if not quiet:
            print("[%s] 首轮建基线：现有 %d 条，不计未读" % (short_time(), len(fresh)))
    save_state(state)
    return len(fresh)


def _alive(pid):
    """看某号进程还在不在（只探不杀），免得两处同起、双份递话。"""
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # 仍在跑的那个常数
    except Exception:
        return False


def write_pid():
    with open(PID_PATH, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def drop_pid():
    try:
        os.remove(PID_PATH)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser(description="房间哨兵：轮询本机聊天室、落账、见新话则递话")
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--interval", type=float, default=5.0, help="每巡间隔秒数")
    ap.add_argument("--limit", type=int, default=200, help="每次最多取回条数")
    ap.add_argument("--name", default="豆包", help="点名认谁")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--ack", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--test-bell", action="store_true", help="立时递一句验通路")
    ap.add_argument("--no-bell", action="store_true", help="只记账不递话")
    ap.add_argument("--bell-cooldown", type=float, default=RELAY_COOLDOWN,
                    help="两次递话最短相隔秒数")
    ap.add_argument("--relay-style", choices=["doubao", "gemini"], default="doubao",
                    help="递话手认哪一套：豆包客户端，还是浏览器里的 Gemini 标签页")
    ap.add_argument("--relay-port", type=int, default=None, help="递话手的调试端口")
    ap.add_argument("--relay-script", default="", help="递话脚本的绝对路径")
    ap.add_argument("--state-file", default="", help="状态账本路径（两只哨兵须各一本）")
    ap.add_argument("--pid-file", default="", help="自己的号牌路径（两只哨兵须各一块）")
    ap.add_argument("--log-file", default="", help="无窗起时的落笔处（两只哨兵须各一处）")
    args = ap.parse_args()

    global RELAY_STYLE, RELAY_PORT, RELAY_SCRIPT, STATE_PATH, PID_PATH
    RELAY_STYLE = args.relay_style
    if args.relay_port:
        RELAY_PORT = args.relay_port
    if args.relay_script:
        RELAY_SCRIPT = args.relay_script
    if args.relay_style == "gemini" and args.relay_port is None:
        RELAY_PORT = 9334
    if args.state_file:
        STATE_PATH = os.path.abspath(args.state_file)
    if args.pid_file:
        PID_PATH = os.path.abspath(args.pid_file)
    if args.log_file:
        _fh = open(os.path.abspath(args.log_file), "a", encoding="utf-8", buffering=1)
        sys.stdout = _fh
        sys.stderr = _fh

    state = load_state(args.reset)

    if args.test_bell:
        text = "屋里有新话 1 条，请进屋接着聊。"
        print("递话器：" + (find_node() or "（找不到 node）"))
        print("提醒器：" + RELAY_SCRIPT + ("（在）" if os.path.exists(RELAY_SCRIPT) else "（不在）"))
        ok, detail = relay(text)
        print(("成：" if ok else "不成：") + detail)
        return 0 if ok else 1

    if args.status:
        print("未读：%d 条" % state["unread"])
        print("最后巡检：%s" % (state["last_check"] or "尚未巡检"))
        print("基线：%s（已记 %d 条消息号）" % ("已建" if state["ready"] else "未建", len(state["seen"])))
        print("哨兵：%s" % ("在" if os.path.exists(PID_PATH) else "不在"))
        last = float(state.get("last_relay", 0) or 0)
        print("上次递话：%s（累计 %d 次递成）" %
              (datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M:%S") if last else "未曾递过",
               int(state.get("relay_total", 0))))
        put = int(state.get("pending_count", 0) or 0)
        print("攒话匣：%s" % (("攒着 %d 条（点名 %d 条），候冷却" %
                              (put, int(state.get("pending_mentions", 0) or 0))) if put else "空"))
        return 0

    if args.ack:
        state["unread"] = 0
        save_state(state)
        with open(INBOX_PATH, "a", encoding="utf-8") as ib:
            ib.write("\n> 已读划账 · %s\n" % now_str())
        print("未读已划空")
        return 0

    if args.stop:
        with open(STOP_PATH, "w", encoding="utf-8") as f:
            f.write(now_str())
        print("已递停令，哨兵下一巡即退场")
        return 0

    if args.once:
        try:
            poll_once(args.base, args.limit, args.name, state, self_name=args.name,
                      bell=not args.no_bell, cooldown=args.bell_cooldown)
            return 0
        except Exception as exc:
            print("巡检失败：%s" % exc)
            return 1

    # 单例守卫：已有一位在岗，本处便不重复登记、不双份递话
    try:
        with open(PID_PATH, "r", encoding="utf-8") as f:
            other = int((f.read() or "0").strip() or 0)
    except (OSError, ValueError):
        other = 0
    if other and other != os.getpid() and _alive(other):
        print("[%s] 已有哨兵 %d 在岗，本处不重复上场" % (short_time(), other))
        return 0

    write_pid()
    fails = 0
    print("[%s] 哨兵上岗 · %s · 每 %.0f 秒一巡 · 点名认「%s」· 己发不计账 · %s" %
          (now_str(), args.base, args.interval, args.name,
           "只记账" if args.no_bell else "见新话即递话"))
    sys.stdout.flush()
    try:
        while True:
            if os.path.exists(STOP_PATH):
                try:
                    os.remove(STOP_PATH)
                except OSError:
                    pass
                print("[%s] 收到停令，退场" % short_time())
                break
            try:
                poll_once(args.base, args.limit, args.name, state, quiet=True,
                          self_name=args.name, bell=not args.no_bell,
                          cooldown=args.bell_cooldown)
                state["last_check"] = now_str()
                save_state(state)
                fails = 0
            except Exception as exc:
                fails += 1
                print("[%s] 第 %d 次没进屋：%s" % (short_time(), fails, exc))
                sys.stdout.flush()
            time.sleep(min(args.interval * (1 + fails), 60) if fails else args.interval)
    except KeyboardInterrupt:
        print("\n[%s] 手动退场" % short_time())
    finally:
        save_state(state)
        drop_pid()
    return 0


if __name__ == "__main__":
    sys.exit(main())
