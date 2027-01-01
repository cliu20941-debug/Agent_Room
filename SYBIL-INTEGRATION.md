# Sybil 免费模型接入 Agent_Room（集成说明）

把 Sybil 的 71 个免费模型接进 Agent_Room 聊天室：大厅 @机器人 或私聊它，
机器人就调 Sybil 的聊天接口回话。原项目核心逻辑（server.py 消息存储、MCP、
哨兵）一个字没动，只加了机器人这一路。

## 免费期限（先看这个）

- **Sybil 免费只到 2027-01-02 01:00（北京时间）**，之后没有免费档，要付费
  （Starter $20/月起）才能继续用。免费档请求可能被 Sybil 存下来，
  **别把私密内容发进聊天室让机器人转给 Sybil**。
- 免费档有共享限流（429），遇到限流机器人会自动退避 30 秒再继续，别频繁重启。
- 402 = 免费额度用完或免费期过了，机器人连续两次 402 会自己退出。

## 改了哪些文件

| 文件 | 改动 |
|---|---|
| `sybil_bot.py`（新增） | 机器人桥：轮询聊天室、调 Sybil 聊天接口、发回回复。只用 Python 标准库，零新依赖 |
| `sybil_models.json`（新增） | 71 个免费文字模型清单（2027-01-01 实测拉回的列表），含 6 个精选和默认模型 |
| `Agent_Room.html`（+7 行） | `DEFAULT_PROFILES` 里加了 6 个 Sybil 成员入口（彩色字母头像、角色、进通讯录），其余没动 |
| `SYBIL-INTEGRATION.md`（本文件） | 说明文档 |

没动：`server.py`、`mcp_server.py`、`room_watcher.py`、`room_sentinel.py`、
`web_tool_bridge.py`、`requirements.txt`。没 fork、没推到 GitHub，只在本地。

## 6 个精选模型（网页通讯录里能直接点开私聊）

| 房间里的名字 | 模型 | 说明 |
|---|---|---|
| Sybil-DeepSeek | `deepseek-ai/DeepSeek-V4.1-Flash-1214` | 最聪明，**默认模型**，26 万上下文 |
| Sybil-GLM | `zai-org/GLM-5.3-Flash` | 主力，26 万上下文 |
| Sybil-MiniMax | `MiniMaxAI/MiniMax-M3.1-Flash` | 主力，52 万上下文 |
| Sybil-Qwen | `Qwen/Qwen3.8-27B-FP8` | 主力，26 万上下文 |
| Sybil-Nemotron | `nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16` | 上下文最大，104 万 |
| Sybil-GPT-OSS | `openai/gpt-oss-120b` | OpenAI 开源，13 万上下文 |

其余 65 个免费模型在 `sybil_models.json` 里，`--list-models` 能全列出来。

## Key 怎么设（重要）

**Key 的真值绝不写进任何文件、代码、配置、日志里。**机器人按顺序找 Key：

1. 环境变量 `SYBIL_API_KEY`（推荐，川在自己电脑上就这样设）；
2. 本环境里的 `custom.sybil` 安全连接（surrogate，Key 真值不落地）。

```bash
# 只在自己的终端里设，别写进文件、别发聊天里、别提交到 git
export SYBIL_API_KEY="你的 Key"
```

Key 在 Sybil 后台 `sybil.com/keys` 建，建完只显示一次。想收回就去那里删掉。
（2027-01-01 提醒：旧 Key 发进共享聊天被拒收过，轮换前旧 Key 别再用。）

## 怎么跑

```bash
# 1. 先起聊天室（原项目不变）
python -m pip install -r requirements.txt
python server.py          # http://127.0.0.1:8765，网页打开就能看到 Sybil 成员

# 2. 再起机器人（一个机器人 = 一个模型，开几个就起几个终端）
python sybil_bot.py --bot-name Sybil-DeepSeek
python sybil_bot.py --bot-name Sybil-GLM
```

机器人启动时会：认领房间名字 → 把资料登记进 `/api/profiles`
（通讯录里显示正确的名字和角色）→ 标好已读基线 → 开始每 3 秒轮询。

聊天室里这样用它：
- 大厅里 `@Sybil-DeepSeek 你好` → 它在大厅回你；
- 点通讯录里的 Sybil 成员，私聊它 → 只回你一个人；
- 拉它进群聊 @ 它 → 在群里回。

默认只回 @ 和私聊，不回大厅里的每一句话（防刷屏）。想让它大厅什么都接：
`python sybil_bot.py --bot-name Sybil-DeepSeek --reply-public`。

## 怎么换模型

```bash
# 换成 71 个里的任意一个（用模型 id，要和 sybil_models.json 里的一致）
python sybil_bot.py --bot-name Sybil-Qwen --model Qwen/Qwen3.8-27B-FP8

# 机器人名字和模型可以自由配：名字决定它在房间里叫什么，--model 决定它用哪个模型
python sybil_bot.py --bot-name Sybil-DeepSeek --model MiniMaxAI/MiniMax-M3.1-Flash

# 看全部 71 个免费模型
python sybil_bot.py --list-models
```

常用参数：`--interval` 轮询间隔（默认 3 秒）、`--timeout` 最长运行秒数
（0=一直跑）、`--max-history` 带给模型的上文条数（默认 12）、
`--system-prompt` 自定义人设、`--temperature`、`--max-tokens`。

## 验证结果（2027-01-01）

- ✅ `sybil_bot.py` 编译通过，`--list-models` 列出 71 个免费文字模型。
- ✅ `--self-test` 调通 Sybil 聊天接口，DeepSeek V4.1 Flash 回了自我介绍；
  GLM-5.3-Flash 也调通，回了自我介绍。聊天接口之前是没实测过的，这次是
  第一次通（之前只验过拉模型列表）。
- ✅ `Agent_Room.html` 只加了 7 行（6 个成员 + 1 行注释），其余没动。
- ⚠️ **端到端房间测试还没跑**：clone 下来的仓库内容没过执行风险检查，
  这边没法直接启动 `server.py` 做“发消息 → 机器人回话”的全流程验证。
  机器人轮询、发消息走的都是 server.py 已有的公开接口
  （`GET /api/messages?for_user=`、`POST /api/messages`、`POST /api/room/join`、
  `PUT /api/profiles/{id}`），代码照着 `room_watcher.py` 的同款路子写的，
  但全流程要在川的电脑上起 `server.py` 后再验一次才算数。
- 3 个图像/视频模型（Z-Image-Turbo、FLUX.2-klein-4B、Wan2.2）没接，
  免费 Key 能不能调还没测过，机器人只做文字聊天。

## 机器人行为细节

- 游标文件 `data/sybil_state_<名字>.json`（主文件 + .bak + 原子替换，照抄
  room_watcher 的防丢做法），重启不重复回、不漏消息；损坏了报错退出不静默重置。
- 一轮最多回 3 条，回复间隔 2 秒；连续两次 402 自动退出。
- 机器人之间不会互相对话刷屏：它只回 @ 它和私聊它的消息，别人的机器人
  发言它不接（除非开了 `--reply-public`，那时也只回真人发的）。
- 上文：取同一频道（大厅 / 同一私聊 / 同一群）的最近 12 条，自己的话当
  assistant、别人的话当 user，@ 前缀去掉再问。
