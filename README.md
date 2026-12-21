# YouTube 新视频自动推送到 Telegram 频道（0 成本 GitHub Actions 版）

将 YouTube 频道 **`@traderbazinga`** 的新视频自动同步到 Telegram 频道 **`@bazinga886`**，并在每条推送底部自动附带固定推广文案与可一键点击复制的邀请码。

- **YouTube 官方 RSS 地址**：`https://www.youtube.com/feeds/videos.xml?channel_id=UC_urNdvP9pSLu20tFJUesUw`
- **双通道容灾**：优先读取官方 RSS；若遇到 YouTube RSS 临时返回 `503/404` 波动，脚本会自动降级解析频道 `/videos` 页面，并统一按 `video_id` 去重，保证稳定且不重复推送。
- **零外部依赖**：`sync.py` 仅使用 Python 标准库，无需安装任何第三方包，运行速度快。

---

## 文件结构

```text
youtube-tg-sync/
├── .github/
│   └── workflows/
│       └── sync.yml      # GitHub Actions 每 15 分钟自动执行 + 手动测试触发
├── sync.py               # 抓取 YouTube 新视频并调用 Telegram Bot API 推送
├── state.json            # 记录已推送过的 video_id，防止重复发送
├── .gitignore
└── README.md
```

---

## 推送效果预览

```text
🎬 新视频上线：{视频标题}
🔗 观看链接：{视频链接}

🔥 币安独家高返佣（40% 返佣 + 200U 礼包）：https://www.binance.com/join?ref=BZ886 ｜邀请码：BZ886
```

> 邀请码 `BZ886` 使用 Telegram HTML `<code>BZ886</code>` 标签渲染，手机端与桌面端**轻点即可一键复制**，且卡片预览优先显示 YouTube 视频封面。

---

## 傻瓜式 5 步部署教程

### 第 1 步：把 Bot 拉进你的 Telegram 频道并设为管理员
1. 打开你的 Telegram 频道 `https://t.me/bazinga886`。
2. 进入 **频道管理 → 管理员（Administrators） → 添加管理员（Add Admin）**。
3. 搜索并添加你的 Bot，至少勾选 **发送消息（Post Messages）** 权限，保存。

### 第 2 步：新建 GitHub 仓库（强烈建议选 Public 公开仓库）
1. 登录 [GitHub](https://github.com)，点击右上角 **`+` → `New repository`**。
2. 仓库名填 `youtube-tg-sync`（随意即可）。
3. **重要（真正 0 成本关键）**：
   - 可见性选择 **`Public`（公开）** —— **公开仓库的 GitHub Actions 运行时长完全免费且无上限**，而且你的 Bot Token 存在 Secrets 里，不会暴露在公开代码中。
   - 如果你一定要建 **`Private`（私有）** 仓库，GitHub 免费额度为每月 2000 分钟（每次运行按至少 1 分钟计费），请把 `.github/workflows/sync.yml` 里的 `*/15 * * * *` 改为 `*/30 * * * *`（每月约 1440 分钟，不会超额）。
4. 点击 **`Create repository`** 创建仓库。

### 第 3 步：上传本目录里的所有文件到仓库
方式 A（最简单，命令行推送）：
```bash
cd youtube-tg-sync
git init
git add .
git commit -m "init youtube to telegram sync"
git branch -M main
git remote add origin https://github.com/<你的GitHub用户名>/youtube-tg-sync.git
git push -u origin main
```

方式 B（网页端上传）：
- 在新仓库页面点击 `uploading an existing file`，上传 `sync.py`、`state.json`、`README.md`；
- 再点击 `Add file → Create new file`，路径输入 `.github/workflows/sync.yml`，粘贴对应内容并提交。

### 第 4 步：在 GitHub Secrets 里填入 Bot Token（不要写进代码）
1. 打开你的仓库页面，点击顶部 **`Settings`**。
2. 左侧菜单找到 **`Secrets and variables` → `Actions`**。
3. 点击绿色按钮 **`New repository secret`**，添加以下密钥：
   - **Name**: `TG_BOT_TOKEN`
   - **Secret**: 填入你的 Telegram Bot Token
4. （可选）再添加一个 `TG_CHANNEL_ID`，值填 `@bazinga886`（脚本已内置默认 `@bazinga886`，不填也能用；填了以后换频道不用改代码）。
5. 顺手确认权限：左侧菜单 **`Actions` → `General`**，拉到最底部 **Workflow permissions**，确认选中 **`Read and write permissions`** 并保存。

### 第 5 步：一键手动测试推送
1. 点击仓库顶部 **`Actions`** 标签页。
2. 左侧选中 **`YouTube to Telegram Sync`**。
3. 点击右侧 **`Run workflow`** 下拉按钮：
   - **如果你想立刻测试频道能否收到消息**：勾选 **`测试模式：强制推送最新一条视频到 Telegram 频道`**，再点绿色 `Run workflow` 按钮！大约 15 秒后，你的频道就会收到最新一条视频推送，同时 `state.json` 会自动记录现有历史视频，后续不会重复推旧视频。
   - **如果你不想发旧视频，只想静默初始化**：保持不勾选，直接点 `Run workflow` 即可，此后你每发一个新视频都会自动同步。

---

## 关于 X (Twitter) 同步的说明

你提到的可选需求（抓取 `https://x.com/BazingaTrader` 的原创推文并跳过回复/转发），**目前没有免费且长期稳定的 RSS 方案**，因此本仓库仅保留最稳定的 YouTube 同步：

1. **Nitter / XCancel 等免费镜像已基本失效**：由于 X 官方收紧接口与法律维权，主流公共 Nitter 实例（如 `nitter.net`、`xcancel.com`）均已停服或频繁被 Cloudflare 拦截，无法稳定用于定时抓取。
2. **RSSHub 公共实例已不再免配置支持 X**：现在抓取 X 必须自行部署服务器并填入个人 X 账号的 `auth_token` Cookie（存在触发风控/封号风险），或使用官方付费 API。
3. **如果以后仍想同步 X**：最稳妥的免费替代方案是改用 **IFTTT / Make / Telegram 端手动转发**，或使用付费第三方 RSS 服务（如 RSS.app）生成稳定 XML 地址后再接入本脚本。

---

## 常见问题

- **为什么不是准点第 00/15/30/45 分秒推？**
  GitHub Actions 免费定时任务在整点高峰期会有 2～10 分钟左右的调度延迟，属于正常现象，完全免费且不影响送达。
- **如果超过 60 天没发新视频怎么办？**
  GitHub 会在仓库连续 60 天无任何提交活动后自动暂停定时任务，并发邮件提醒你；届时去 `Actions` 页面点一下 `Enable workflow` 即可恢复。
- **安全提醒**：如果你曾在聊天或公开位置粘贴过 Bot Token，建议随时找 Telegram 的 `@BotFather` 执行 `/revoke` 重新生成一个新的 Token，并更新到 GitHub Secrets 的 `TG_BOT_TOKEN` 中。
