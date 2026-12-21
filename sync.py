#!/usr/bin/env python3
"""
YouTube -> Telegram 广播频道自动同步脚本（零外部依赖，仅使用 Python 标准库）

功能特性：
1. 优先抓取 YouTube 官方 RSS；若遇到 YouTube RSS 临时 503/404 波动，自动降级解析频道 /videos 页面。
2. 通过 state.json 按 video_id 去重，切换抓取通道也不会重复推送。
3. 首次运行自动初始化历史记录，不会一次性刷屏历史旧视频；支持手动触发「测试推送最新一条」。
4. 推送消息使用 Telegram HTML 格式，自动转义标题特殊字符，邀请码使用 <code> 标签支持手机端一键点击复制。
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# ======================== 基础配置 ========================
# 可通过环境变量 / GitHub Secrets 覆盖，严禁在代码中硬编码 TG_BOT_TOKEN
YOUTUBE_CHANNEL_ID = os.getenv("YOUTUBE_CHANNEL_ID", "UC_urNdvP9pSLu20tFJUesUw").strip()
YOUTUBE_RSS_URL = os.getenv(
    "YOUTUBE_RSS_URL",
    f"https://www.youtube.com/feeds/videos.xml?channel_id={YOUTUBE_CHANNEL_ID}",
).strip()

TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "").strip()
TG_CHANNEL_ID_RAW = os.getenv("TG_CHANNEL_ID", "@bazinga886").strip()

# 底部固定推广信息
AD_URL = "https://www.binance.com/join?ref=BZ886"
AD_REF_CODE = "BZ886"

# 运行模式开关
DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")
SEND_LATEST_TEST = os.getenv("SEND_LATEST_TEST", "false").lower() in ("1", "true", "yes")

STATE_FILE = Path(__file__).resolve().parent / "state.json"
MAX_PUSHED_IDS = 500
MAX_HISTORY_ITEMS = 100
FALLBACK_MAX_CANDIDATES = 5

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# ======================== 工具函数 ========================
def normalize_channel_id(raw: str) -> str:
    """支持传入 @bazinga886、https://t.me/bazinga886、bazinga886 或数字群组 ID (-100xxx)。"""
    value = raw.strip().rstrip("/")
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        # 提取 https://t.me/bazinga886 最后一段
        slug = value.rsplit("/", 1)[-1]
        if slug and not slug.startswith("@"):
            return f"@{slug}"
        return slug
    if value.startswith(("@", "-")):
        return value
    if value.isdigit():
        return value
    return f"@{value}"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_post_json(url: str, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {err_body}") from exc


# ======================== 状态读写 ========================
def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {
            "initialized": False,
            "initialized_at": None,
            "pushed_ids": [],
            "history": [],
        }
    with STATE_FILE.open("r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("initialized", False)
    data.setdefault("initialized_at", None)
    data.setdefault("pushed_ids", [])
    data.setdefault("history", [])
    return data


def save_state(state: dict[str, Any]) -> None:
    # 保持顺序去重并限制体积
    seen: set[str] = set()
    deduped_ids: list[str] = []
    for vid in state["pushed_ids"]:
        if vid not in seen:
            seen.add(vid)
            deduped_ids.append(vid)
    state["pushed_ids"] = deduped_ids[-MAX_PUSHED_IDS:]
    state["history"] = state["history"][-MAX_HISTORY_ITEMS:]

    with STATE_FILE.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")


# ======================== YouTube 抓取 ========================
def fetch_from_rss(rss_url: str, retries: int = 3) -> list[dict[str, Any]]:
    """优先从 YouTube 官方 Atom RSS 抓取最新视频列表（按发布时间由新到旧）。"""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            raw_xml = http_get(rss_url, timeout=15)
            root = ET.fromstring(raw_xml)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
            }
            videos: list[dict[str, Any]] = []
            for entry in root.findall("atom:entry", ns):
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                link_el = entry.find("atom:link", ns)
                pub_el = entry.find("atom:published", ns)

                video_id = (vid_el.text or "").strip() if vid_el is not None else ""
                title = (title_el.text or "").strip() if title_el is not None else ""
                link = (
                    link_el.attrib.get("href", "").strip()
                    if link_el is not None
                    else f"https://www.youtube.com/watch?v={video_id}"
                )
                published = (pub_el.text or "").strip() if pub_el is not None else None

                if video_id and title:
                    videos.append(
                        {
                            "video_id": video_id,
                            "title": title,
                            "link": link,
                            "published": published,
                            "source": "rss",
                        }
                    )
            return videos
        except Exception as exc:
            last_err = exc
            print(f"[WARN] RSS 第 {attempt}/{retries} 次抓取失败: {exc}")
            if attempt < retries:
                time.sleep(2 * attempt)

    raise RuntimeError(f"YouTube 官方 RSS 连续 {retries} 次失败: {last_err}")


def fetch_from_channel_page(channel_id: str) -> list[dict[str, Any]]:
    """
    备用通道：当 YouTube 官方 RSS 临时返回 503/404 时，
    直接抓取频道 /videos 页面中的 ytInitialData（兼容新版 lockupViewModel 与旧版 videoRenderer）。
    """
    url = f"https://www.youtube.com/channel/{channel_id}/videos"
    page_html = http_get(
        url,
        headers={
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Cookie": "CONSENT=YES+cb",
        },
        timeout=20,
    ).decode("utf-8", errors="ignore")

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", page_html)
    if not match:
        raise RuntimeError("未能从频道页面提取 ytInitialData")

    data = json.loads(match.group(1))
    tabs = (
        data.get("contents", {})
        .get("twoColumnBrowseResultsRenderer", {})
        .get("tabs", [])
    )

    videos: list[dict[str, Any]] = []
    seen: set[str] = set()

    for tab in tabs:
        tr = tab.get("tabRenderer", {})
        if not tr.get("selected"):
            continue
        grid_contents = (
            tr.get("content", {})
            .get("richGridRenderer", {})
            .get("contents", [])
        )
        for item in grid_contents:
            content = item.get("richItemRenderer", {}).get("content", {})

            # 1) 新版 YouTube 结构：lockupViewModel
            lvm = content.get("lockupViewModel")
            if isinstance(lvm, dict):
                video_id = (lvm.get("contentId") or "").strip()
                title = (
                    lvm.get("metadata", {})
                    .get("lockupMetadataViewModel", {})
                    .get("title", {})
                    .get("content", "")
                    .strip()
                )
                # 跳过尚未开播的预约首播（如有 upcoming 标识）
                if _is_upcoming_lockup(lvm):
                    continue
                if video_id and title and video_id not in seen:
                    seen.add(video_id)
                    videos.append(
                        {
                            "video_id": video_id,
                            "title": title,
                            "link": f"https://www.youtube.com/watch?v={video_id}",
                            "published": None,
                            "source": "page_fallback",
                        }
                    )
                continue

            # 2) 旧版 YouTube 结构：videoRenderer
            vr = content.get("videoRenderer")
            if isinstance(vr, dict):
                if "upcomingEventData" in vr:
                    continue
                video_id = (vr.get("videoId") or "").strip()
                title_runs = vr.get("title", {}).get("runs", [])
                title = (
                    "".join(r.get("text", "") for r in title_runs).strip()
                    or vr.get("title", {}).get("simpleText", "").strip()
                )
                if video_id and title and video_id not in seen:
                    seen.add(video_id)
                    videos.append(
                        {
                            "video_id": video_id,
                            "title": title,
                            "link": f"https://www.youtube.com/watch?v={video_id}",
                            "published": None,
                            "source": "page_fallback",
                        }
                    )

    if not videos:
        raise RuntimeError("频道页面解析成功但未找到任何视频条目")
    return videos


def _is_upcoming_lockup(lvm: dict[str, Any]) -> bool:
    """粗略判断 lockupViewModel 是否为尚未发布的预约首播视频。"""
    overlays = (
        lvm.get("contentImage", {})
        .get("thumbnailViewModel", {})
        .get("overlays", [])
    )
    for ov in overlays:
        badges = ov.get("thumbnailBottomOverlayViewModel", {}).get("badges", [])
        for badge in badges:
            style = badge.get("thumbnailBadgeViewModel", {}).get("badgeStyle", "")
            text = badge.get("thumbnailBadgeViewModel", {}).get("text", "").upper()
            if "UPCOMING" in style or text in ("UPCOMING", "PREMIERE"):
                return True
    return False


def fetch_latest_videos() -> tuple[list[dict[str, Any]], str]:
    """优先抓官方 RSS，失败后自动降级抓频道 /videos 页面。"""
    try:
        videos = fetch_from_rss(YOUTUBE_RSS_URL)
        if videos:
            print(f"[INFO] 成功通过官方 RSS 获取 {len(videos)} 条视频")
            return videos, "rss"
        print("[WARN] 官方 RSS 返回 0 条视频，切换至频道页面备用解析")
    except Exception as exc:
        print(f"[WARN] {exc}，自动切换至频道页面备用解析...")

    videos = fetch_from_channel_page(YOUTUBE_CHANNEL_ID)
    print(f"[INFO] 成功通过频道页面备用通道获取 {len(videos)} 条视频")
    return videos, "page_fallback"


# ======================== Telegram 推送 ========================
def format_message(title: str, link: str) -> str:
    """
    使用 Telegram HTML 格式：
    - 避免视频标题中的 _ * - ! ( ) . 等符号破坏 Markdown 解析
    - 邀请码使用 <code> 标签，确保手机端点击即可一键复制
    """
    safe_title = html.escape(title.strip(), quote=False)
    safe_link = html.escape(link.strip(), quote=False)
    return (
        f"🎬 新视频上线：{safe_title}\n"
        f"🔗 观看链接：{safe_link}\n\n"
        f"🔥 币安独家高返佣（40% 返佣 + 200U 礼包）：{AD_URL} ｜邀请码：<code>{AD_REF_CODE}</code>"
    )


def send_telegram_message(bot_token: str, chat_id: str, title: str, link: str) -> None:
    text = format_message(title, link)
    if DRY_RUN:
        print("[DRY_RUN] 将发送以下消息到", chat_id)
        print("-" * 50)
        print(text)
        print("-" * 50)
        return

    if not bot_token:
        raise RuntimeError("缺少环境变量 TG_BOT_TOKEN，请在 GitHub Secrets 中配置！")
    if not chat_id:
        raise RuntimeError("缺少环境变量 TG_CHANNEL_ID，请配置频道 ID（例如 @bazinga886）！")

    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        # 强制让 Telegram 预览卡优先展示 YouTube 视频封面，而不是底部返佣链接
        "link_preview_options": {
            "url": link,
            "prefer_large_media": True,
        },
    }
    resp = http_post_json(api_url, payload)
    if not resp.get("ok"):
        raise RuntimeError(f"Telegram API 返回失败: {resp}")
    msg_id = resp.get("result", {}).get("message_id")
    print(f"[OK] 推送成功 -> {chat_id} (message_id={msg_id}) | {title}")


# ======================== 主流程 ========================
def main() -> int:
    chat_id = normalize_channel_id(TG_CHANNEL_ID_RAW)
    state = load_state()

    try:
        videos, source = fetch_latest_videos()
    except Exception as exc:
        print(f"[ERROR] 抓取 YouTube 视频失败（主通道与备用通道均失败）: {exc}")
        # 返回 0 避免 GitHub Actions 频繁发失败邮件告警，等待 15 分钟后下次重试
        return 0

    pushed_set = set(state["pushed_ids"])

    # 场景 1：手动测试模式（强制发最新 1 条视频验证推送效果）
    if SEND_LATEST_TEST:
        latest = videos[0]
        print(f"[INFO] 手动测试模式：准备推送最新一条视频 -> {latest['title']}")
        send_telegram_message(TG_BOT_TOKEN, chat_id, latest["title"], latest["link"])
        if not state["initialized"]:
            state["initialized"] = True
            state["initialized_at"] = utc_now().isoformat()
            # 顺便把当前其余旧视频记入已推送列表，避免后续重复刷屏
            for v in reversed(videos):
                if v["video_id"] not in pushed_set:
                    state["pushed_ids"].append(v["video_id"])
                    pushed_set.add(v["video_id"])
            state["history"].append(
                {
                    "video_id": latest["video_id"],
                    "title": latest["title"],
                    "link": latest["link"],
                    "pushed_at": utc_now().isoformat(),
                    "mode": "manual_test",
                }
            )
            if not DRY_RUN:
                save_state(state)
        return 0

    # 场景 2：首次运行自动初始化（只记录现有历史视频，避免一次性刷屏旧视频）
    if not state["initialized"]:
        print(f"[INFO] 首次运行初始化：记录当前 {len(videos)} 条历史视频，不发送旧视频通知。")
        for v in reversed(videos):
            if v["video_id"] not in pushed_set:
                state["pushed_ids"].append(v["video_id"])
                pushed_set.add(v["video_id"])
        state["initialized"] = True
        state["initialized_at"] = utc_now().isoformat()
        if not DRY_RUN:
            save_state(state)
        print("[INFO] 初始化完成！此后新发布的视频将在 15 分钟内自动推送。")
        return 0

    # 场景 3：正常增量检查与推送
    init_time = parse_iso_datetime(state.get("initialized_at"))
    new_videos: list[dict[str, Any]] = []
    state_changed = False

    for idx, v in enumerate(videos):
        vid = v["video_id"]
        if vid in pushed_set:
            continue

        # 保护机制 1：若 RSS 恢复后出现了早于初始化时间 24 小时以上的老视频/旧 Shorts，静默补录不补推
        pub_time = parse_iso_datetime(v.get("published"))
        if pub_time and init_time and pub_time < (init_time - timedelta(hours=24)):
            print(f"[SKIP] 忽略早于初始化时间的历史视频并补录: {v['title']} ({v.get('published')})")
            state["pushed_ids"].append(vid)
            pushed_set.add(vid)
            state_changed = True
            continue

        # 保护机制 2：备用页面通道没有精确发布时间，仅将最顶部 N 条视为潜在新视频，更旧的静默补录
        if source == "page_fallback" and idx >= FALLBACK_MAX_CANDIDATES:
            state["pushed_ids"].append(vid)
            pushed_set.add(vid)
            state_changed = True
            continue

        new_videos.append(v)

    if not new_videos:
        if state_changed and not DRY_RUN:
            save_state(state)
        print("[INFO] 暂无新视频。")
        return 0

    # 按时间从旧到新依次推送，保证频道阅读顺序自然
    new_videos.reverse()
    print(f"[INFO] 发现 {len(new_videos)} 条新视频，开始推送...")

    for v in new_videos:
        send_telegram_message(TG_BOT_TOKEN, chat_id, v["title"], v["link"])
        state["pushed_ids"].append(v["video_id"])
        pushed_set.add(v["video_id"])
        state["history"].append(
            {
                "video_id": v["video_id"],
                "title": v["title"],
                "link": v["link"],
                "pushed_at": utc_now().isoformat(),
                "source": v["source"],
            }
        )
        # 每成功发一条就落盘一次，防止中途异常导致下次重发
        if not DRY_RUN:
            save_state(state)
        time.sleep(1)

    print("[INFO] 本轮同步完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
