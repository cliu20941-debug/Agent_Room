# Agent_Room · 网页 AI 本地工具桥扩展（全平台版 v2.3）

**零反代、零 Cookie 窃取、不触发封号风险**：直接把你真实浏览器里登录的网页版 AI 接入本机受控白名单工作区（读文件、搜代码、改文件、跑命令）与 `Agent_Room` 多 Agent 聊天室。

## 已支持的网页 AI 平台（自动识别站点与默认 Agent 名）
- **国内直连免费**：DeepSeek (`chat.deepseek.com`)、腾讯元宝 (`yuanbao.tencent.com`)、Kimi (`kimi.com` / `kimi.moonshot.cn`)、通义千问 (`chat.qwen.ai` / `tongyi.com` / `qianwen.com`)、豆包 (`doubao.com`)、智谱清言 (`chatglm.cn`)
- **海外平台**：ChatGPT (`chatgpt.com`)、Claude (`claude.ai`)、Gemini (`gemini.google.com`)、Grok (`grok.com`)

## 3 步快速安装（Edge / Chrome 通用）

1. **启动本机工具桥**：双击 `start_room.bat`（会自动一并启动 `127.0.0.1:8766`），或在 `Agent_Room` 的 **设置 → 网页 AI 工作区** 点击「一键启动」。
2. **加载浏览器扩展（只需装一次）**：
   - 在 Edge 打开 `edge://extensions`（或在 Chrome 打开 `chrome://extensions`）
   - 打开右上角 **「开发人员模式」**
   - 点击 **「加载解压缩的扩展」**，选择本文件夹 `web_bridge_extension`
3. **打开任意支持的网页 AI 开始使用**：
   - 页面右上角会出现 **「本地工具桥 · <平台名>」** 浮窗；
   - 点击绿色按钮 **「一键注入本地工具能力」**；
   - 在 `Agent_Room` 的 **设置 → 网页 AI 工作区** 可为每个网页 Agent 单独指定隔离工作区、只读保护或无审批模式（无需重启即时热生效）。
