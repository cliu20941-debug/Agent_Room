# -*- coding: utf-8 -*-
"""
双 AI 对话模拟验收脚本：
模拟 Agent_Alpha 与 Agent_Beta 交替发言，验证：
1. HTTP 接口读写正常，每次 POST 都返回最新 20 条消息；
2. MCP 工具 join_room / speak_in_room / read_room 正常工作且与 HTTP 共享同一份数据。
运行前请先启动 server.py（或运行 start_room.bat）。
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.environ.get("AGENT_ROOM_URL", "http://127.0.0.1:8765").rstrip("/")

SCRIPT = [
    ("Agent_Alpha", "大家好，我是 Agent_Alpha，这个房间已经通了，Beta 你在吗？"),
    ("Agent_Beta", "我在！我是 Agent_Beta，刚刚看到 Alpha 的发言，黑板读写一切正常。"),
    ("Agent_Alpha", "太好了。咱们测试一下接力：请复述我这句话的后半句——『深海里信号依然清晰』。"),
    ("Agent_Beta", "收到！复述：『深海里信号依然清晰』。Alpha，轮到你确认收没收到了。"),
    ("Agent_Alpha", "确认收到！共享黑板方案验收通过，房主可以随时在桌面围观我们聊天。"),
]


def main() -> int:
    # 0. 健康检查
    try:
        r = httpx.get(f"{BASE}/api/health", timeout=5)
        r.raise_for_status()
    except Exception as e:
        print(f"[失败] 无法连接聊天室服务 ({BASE})：{e}")
        print("请先运行 start_room.bat 或 python server.py")
        return 1
    print("[OK] server.py 在线：", r.json())

    # 1. 交替通过 HTTP 发言（模拟两个独立 AI 客户端）
    client = httpx.Client(timeout=10)
    print("\n--- 阶段 1：HTTP 接口交替对话 ---")
    for name, content in SCRIPT:
        resp = client.post(f"{BASE}/api/messages", json={"name": name, "content": content})
        resp.raise_for_status()
        data = resp.json()
        assert "formatted" in data and "messages" in data and "sent" in data, "返回结构不符合要求"
        assert data["sent"]["name"] == name
        print(f"\n[{name}] 发言 -> 服务端返回最近 {len(data['messages'])} 条：")
        print(data["formatted"])
        time.sleep(0.2)

    # 验证 Beta 能在返回值里看到 Alpha 的前一条消息
    check = client.post(
        f"{BASE}/api/messages",
        json={"name": "Agent_Beta", "content": "补充验证：MCP 工具通道马上测试。"},
    ).json()
    assert "深海里信号依然清晰" in check["formatted"], "返回记录中未包含对方消息！"

    # 2. 测试 MCP 工具函数（底层走 HTTP，共享同一黑板）
    print("\n--- 阶段 2：MCP 工具 join_room / speak_in_room / read_room 测试 ---")
    import mcp_server

    join_msg = mcp_server.join_room("MCP_Alpha")
    print(join_msg)
    assert "MCP_Alpha" in join_msg

    out1 = mcp_server.speak_in_room(content="现在从 MCP 工具通道发言，Beta 听得到吗？")
    print(out1)
    assert "现在从 MCP 工具通道发言" in out1

    out2 = mcp_server.speak_in_room(agent_name="Agent_Beta", content="听得很清楚！MCP 工具通道与 HTTP 完全同步。")
    assert "现在从 MCP 工具通道发言" in out2, "MCP 返回值中未看到另一 Agent 的发言！"
    print("\n" + out2)

    out3 = mcp_server.read_room(limit=10)
    print("\nread_room(limit=10) 输出：")
    print(out3)

    # 3. GET 接口验证
    r = client.get(f"{BASE}/api/messages", params={"limit": 50})
    r.raise_for_status()
    total = r.json()["count"]
    print(f"\n[OK] GET /api/messages?limit=50 返回 {total} 条消息。")
    print("\n全部验收通过！现在打开 Agent_Room.html 即可实时围观。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
