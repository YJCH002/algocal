#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AlgoCal · 算法竞赛日历数据抓取脚本
抓取平台：Codeforces / AtCoder / 洛谷 / 牛客 / 力扣（不含 ACGO）
并合并官方 CCF GESP 与 CSP-J/S 认证时间表，输出至 data/contests.json
"""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.parse import unquote

import requests
from bs4 import BeautifulSoup

TZ_CN = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
TIMEOUT = 15

NOW_TS = int(time.time())
WINDOW_START = NOW_TS - 30 * 86400
WINDOW_END = NOW_TS + 120 * 86400


def to_iso_cn(ts_seconds: int) -> str:
    return datetime.fromtimestamp(int(ts_seconds), tz=TZ_CN).isoformat()


def classify_tiers(platform: str, name: str) -> list:
    low = name.lower()

    if platform == "codeforces":
        if "div. 4" in low or "div.4" in low:
            return ["CSP-J", "J高分/S组"]
        if "div. 3" in low or "div.3" in low:
            return ["CSP-J", "J高分/S组", "S组高分"]
        if "div. 1 + div. 2" in low or "global" in low:
            return ["S组高分", "NOIP", "NOI"]
        if "div. 1" in low or "div.1" in low:
            return ["NOIP", "NOI"]
        if "div. 2" in low or "div.2" in low or "educational" in low:
            return ["J高分/S组", "S组高分", "NOIP"]
        return ["J高分/S组", "S组高分"]

    if platform == "atcoder":
        if "beginner" in low or re.search(r"\babc\s*\d+", low):
            return ["CSP-J", "J高分/S组", "S组高分"]
        if "regular" in low or re.search(r"\barc\s*\d+", low):
            return ["S组高分", "NOIP", "NOI"]
        if "grand" in low or re.search(r"\bagc\s*\d+", low):
            return ["NOIP", "NOI"]
        if "heuristic" in low or re.search(r"\bahc\s*\d+", low):
            return ["S组高分", "NOIP"]
        return ["J高分/S组", "S组高分"]

    if platform == "luogu":
        if any(k in low for k in ["入门", "普及", "gesp", "csp-j", "j组", "基础"]):
            return ["CSP-J", "J高分/S组"]
        if any(k in low for k in ["div.1", "div1", "省选", "noi", "高阶"]):
            return ["NOIP", "NOI"]
        if any(k in low for k in ["提高", "csp-s", "s组", "noip", "div.2", "div2", "月赛"]):
            return ["J高分/S组", "S组高分", "NOIP"]
        return ["CSP-J", "J高分/S组", "S组高分"]

    if platform == "nowcoder":
        if any(k in low for k in ["小白", "周赛", "入门", "普及", "新生"]):
            return ["CSP-J", "J高分/S组"]
        if any(k in low for k in ["icpc", "ccpc", "多校", "区域赛", "省赛", "邀请赛"]):
            return ["NOIP", "NOI"]
        if any(k in low for k in ["练习赛", "挑战赛", "月赛"]):
            return ["J高分/S组", "S组高分", "NOIP"]
        return ["CSP-J", "J高分/S组"]

    if platform == "leetcode":
        return ["CSP-J", "J高分/S组", "S组高分"]

    return ["CSP-J", "J高分/S组"]


def build_contest(cid, platform, name, start_ts, duration_min, url, tiers=None, is_official=False):
    dur = max(1, int(duration_min))
    item = {
        "id": cid,
        "platform": platform,
        "name": name,
        "startTime": to_iso_cn(start_ts),
        "startTimeMs": int(start_ts) * 1000,
        "duration": dur,
        "durationMinutes": dur,
        "url": url,
        "tiers": tiers if tiers is not None else classify_tiers(platform, name),
    }
    if is_official:
        item["isOfficial"] = True
    return item


def fetch_codeforces():
    """Codeforces 官方 API"""
    url = "https://codeforces.com/api/contest.list?gym=false"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "OK":
        return []

    contests = []
    for item in data.get("result", []):
        start_ts = item.get("startTimeSeconds")
        if not start_ts or not (WINDOW_START <= start_ts <= WINDOW_END):
            continue
        contests.append(
            build_contest(
                cid=f"cf-{item['id']}",
                platform="codeforces",
                name=item["name"],
                start_ts=start_ts,
                duration_min=item.get("durationSeconds", 7200) // 60,
                url=f"https://codeforces.com/contest/{item['id']}",
            )
        )
    return contests


def fetch_atcoder():
    """AtCoder 赛程页 HTML 解析"""
    url = "https://atcoder.jp/contests/"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    contests = []
    seen = set()
    for table_id in ("contest-table-action", "contest-table-upcoming", "contest-table-recent"):
        table = soup.find("div", id=table_id)
        if not table:
            continue
        for row in table.select("tbody tr"):
            cols = row.find_all("td")
            if len(cols) < 3:
                continue
            time_text = cols[0].get_text(strip=True)
            link_tag = cols[1].find("a")
            dur_text = cols[2].get_text(strip=True)
            if not link_tag:
                continue

            try:
                dt = datetime.strptime(time_text, "%Y-%m-%d %H:%M:%S%z")
                start_ts = int(dt.timestamp())
            except ValueError:
                continue

            if not (WINDOW_START <= start_ts <= WINDOW_END):
                continue

            parts = dur_text.split(":")
            duration_min = int(parts[0]) * 60 + int(parts[1]) if len(parts) == 2 else 100

            href = link_tag["href"]
            slug = href.rstrip("/").split("/")[-1]
            if slug in seen:
                continue
            seen.add(slug)

            contests.append(
                build_contest(
                    cid=f"atc-{slug}",
                    platform="atcoder",
                    name=link_tag.get_text(strip=True),
                    start_ts=start_ts,
                    duration_min=duration_min,
                    url=f"https://atcoder.jp{href}",
                )
            )
    return contests


def fetch_luogu():
    """洛谷公开赛：兼容新版 lentille-context 与旧版 _feInjection"""
    headers = {
        **HEADERS,
        "Referer": "https://www.luogu.com.cn/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    resp = requests.get(
        "https://www.luogu.com.cn/contest/list?page=1",
        headers=headers,
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    html_text = resp.text

    items = []
    soup = BeautifulSoup(html_text, "html.parser")
    script_tag = soup.find("script", id="lentille-context")
    if script_tag and script_tag.string:
        data = json.loads(script_tag.string)
        items = data.get("data", {}).get("contests", {}).get("result", [])

    if not items:
        m = re.search(r'decodeURIComponent\("([^"]+)"\)', html_text)
        if m:
            data = json.loads(unquote(m.group(1)))
            items = data.get("currentData", {}).get("contests", {}).get("result", [])

    if not items:
        raise RuntimeError("未从洛谷页面提取到赛程数据（可能触发海外IP验证）")

    contests = []
    for item in items:
        start_ts = item.get("startTime", 0)
        end_ts = item.get("endTime", start_ts)
        if not (WINDOW_START <= start_ts <= WINDOW_END):
            continue
        contests.append(
            build_contest(
                cid=f"lg-{item['id']}",
                platform="luogu",
                name=item["name"],
                start_ts=start_ts,
                duration_min=max(1, (end_ts - start_ts) // 60),
                url=f"https://www.luogu.com.cn/contest/{item['id']}",
            )
        )
    return contests


def fetch_nowcoder():
    """牛客竞赛列表解析"""
    url = "https://ac.nowcoder.com/acm/contest/vip-index"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    contests = []
    seen = set()
    for item in soup.select(".platform-item"):
        raw_json = item.get("data-json")
        if not raw_json:
            continue
        try:
            info = json.loads(unescape(raw_json))
        except json.JSONDecodeError:
            continue

        cid = info.get("contestId")
        start_ms = info.get("contestStartTime")
        end_ms = info.get("contestEndTime")
        if not cid or not start_ms or cid in seen:
            continue

        start_ts = int(start_ms // 1000)
        if not (WINDOW_START <= start_ts <= WINDOW_END):
            continue

        seen.add(cid)
        duration_min = int((end_ms - start_ms) // 60000) if end_ms else 120
        name = info.get("contestName", f"牛客竞赛 #{cid}")
        contests.append(
            build_contest(
                cid=f"nc-{cid}",
                platform="nowcoder",
                name=name,
                start_ts=start_ts,
                duration_min=duration_min,
                url=f"https://ac.nowcoder.com/acm/contest/{cid}",
            )
        )
    return contests


def fetch_leetcode():
    """力扣中国站即将开赛列表"""
    payload = {
        "operationName": "contestUpcomingContests",
        "variables": {},
        "query": """
            query contestUpcomingContests {
                contestUpcomingContests {
                    title
                    titleSlug
                    startTime
                    duration
                }
            }
        """,
    }
    headers = {
        **HEADERS,
        "Content-Type": "application/json",
        "Referer": "https://leetcode.cn/contest/",
    }
    resp = requests.post(
        "https://leetcode.cn/graphql",
        json=payload,
        headers=headers,
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    items = data.get("data", {}).get("contestUpcomingContests") or []

    contests = []
    for item in items:
        start_ts = item.get("startTime")
        slug = item.get("titleSlug")
        if not start_ts or not slug:
            continue
        if not (WINDOW_START <= start_ts <= WINDOW_END):
            continue
        title = item.get("title", slug)
        duration_min = max(1, int(item.get("duration", 5400) // 60))
        contests.append(
            build_contest(
                cid=f"lc-{slug}",
                platform="leetcode",
                name=title,
                start_ts=start_ts,
                duration_min=duration_min,
                url=f"https://leetcode.cn/contest/{slug}/",
            )
        )
    return contests


def get_official_exams():
    """CCF GESP 与 CSP-J/S 官方认证/考试日程"""
    raw_exams = [
        ("gesp-2026-12-low", "gesp", "CCF GESP 第16次认证（1-4级）", "2026-12-26T09:30:00+08:00", 120, "https://gesp.ccf.org.cn/", ["CSP-J"]),
        ("gesp-2026-12-high", "gesp", "CCF GESP 第16次认证（5-8级）", "2026-12-26T13:30:00+08:00", 180, "https://gesp.ccf.org.cn/", ["CSP-J", "J高分/S组"]),
        ("gesp-2027-03-low", "gesp", "CCF GESP 2027年3月认证（1-4级·预计）", "2027-03-27T09:30:00+08:00", 120, "https://gesp.ccf.org.cn/", ["CSP-J"]),
        ("gesp-2027-03-high", "gesp", "CCF GESP 2027年3月认证（5-8级·预计）", "2027-03-27T13:30:00+08:00", 180, "https://gesp.ccf.org.cn/", ["CSP-J", "J高分/S组"]),
        ("csp-2027-r1", "csp", "CSP-J/S 2027 第一轮（初赛·待定）", "2027-09-18T09:30:00+08:00", 120, "https://cspsjtest.noi.cn/", ["CSP-J", "J高分/S组", "S组高分"]),
        ("csp-2027-r2", "csp", "CSP-J/S 2027 第二轮（复赛·待定）", "2027-10-23T08:30:00+08:00", 210, "https://cspsjtest.noi.cn/", ["CSP-J", "J高分/S组", "S组高分", "NOIP"]),
    ]
    exams = []
    for cid, platform, name, iso_str, dur, url, tiers in raw_exams:
        ts = int(datetime.fromisoformat(iso_str).timestamp())
        exams.append(build_contest(cid, platform, name, ts, dur, url, tiers=tiers, is_official=True))
    return exams


def main():
    fetchers = [
        ("codeforces", "Codeforces", fetch_codeforces),
        ("atcoder", "AtCoder", fetch_atcoder),
        ("luogu", "洛谷", fetch_luogu),
        ("nowcoder", "牛客", fetch_nowcoder),
        ("leetcode", "力扣", fetch_leetcode),
    ]

    all_contests = []
    sources = {}

    for key, label, fn in fetchers:
        try:
            items = fn()
            items = [c for c in items if str(c.get("platform", "")).lower() != "acgo"]
            all_contests.extend(items)
            sources[key] = {"label": label, "ok": True, "count": len(items), "error": ""}
            print(f"[OK] {label}: {len(items)} contests")
        except Exception as exc:
            sources[key] = {"label": label, "ok": False, "count": 0, "error": str(exc)[:180]}
            print(f"[WARN] {label} failed: {exc}")

    official = get_official_exams()
    all_contests.extend(official)
    sources["official"] = {"label": "GESP / CSP", "ok": True, "count": len(official), "error": ""}

    dedup = {c["id"]: c for c in all_contests}
    merged = sorted(dedup.values(), key=lambda x: x["startTimeMs"])

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "contests.json")
    payload = {
        "updatedAt": to_iso_cn(int(time.time())),
        "sources": sources,
        "contests": merged,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"Saved {len(merged)} contests to {out_path}")


if __name__ == "__main__":
    main()
