import json
import os
import re
from datetime import datetime, timezone, timedelta
from html import unescape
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


def to_iso_cn(ts_seconds: int) -> str:
    return datetime.fromtimestamp(ts_seconds, tz=TZ_CN).isoformat()


def fetch_codeforces():
    """Codeforces 官方 API"""
    url = "https://codeforces.com/api/contest.list?gym=false"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "OK":
        return []

    now_ts = int(datetime.now(timezone.utc).timestamp())
    # 保留过去 15 天到未来所有已公布的比赛，方便查看完整月历
    min_ts = now_ts - 15 * 86400
    contests = []
    for item in data.get("result", []):
        start_ts = item.get("startTimeSeconds")
        if not start_ts or start_ts < min_ts:
            continue
        contests.append({
            "id": f"cf-{item['id']}",
            "platform": "codeforces",
            "name": item["name"],
            "startTime": to_iso_cn(start_ts),
            "startTimeMs": start_ts * 1000,
            "durationMinutes": item.get("durationSeconds", 7200) // 60,
            "url": f"https://codeforces.com/contest/{item['id']}",
        })
    return contests


def fetch_atcoder():
    """AtCoder 赛程页 HTML 解析"""
    url = "https://atcoder.jp/contests/"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    contests = []
    # 同时解析进行中与即将开始的比赛表
    for table_id in ("contest-table-action", "contest-table-upcoming"):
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

            # 格式示例: 2026-12-05 21:00:00+0900
            dt = datetime.strptime(time_text, "%Y-%m-%d %H:%M:%S%z")
            start_ts = int(dt.timestamp())

            # 时长格式示例: 01:40
            h, m = map(int, dur_text.split(":"))
            duration_min = h * 60 + m

            href = link_tag["href"]
            slug = href.rstrip("/").split("/")[-1]
            contests.append({
                "id": f"atc-{slug}",
                "platform": "atcoder",
                "name": link_tag.get_text(strip=True),
                "startTime": to_iso_cn(start_ts),
                "startTimeMs": start_ts * 1000,
                "durationMinutes": duration_min,
                "url": f"https://atcoder.jp{href}",
            })
    return contests


def fetch_luogu():
    """洛谷公开赛：兼容 JSON 接口、新版 lentille-context 与旧版 _feInjection"""
    from urllib.parse import unquote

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
    html = resp.text

    items = []
    # 方式 1：洛谷新版页面内置 JSON (lentille-context)
    soup = BeautifulSoup(html, "html.parser")
    script_tag = soup.find("script", id="lentille-context")
    if script_tag and script_tag.string:
        data = json.loads(script_tag.string)
        items = data.get("data", {}).get("contests", {}).get("result", [])

    # 方式 2：洛谷旧版页面内置 JSON (window._feInjection)
    if not items:
        m = re.search(r'decodeURIComponent\("([^"]+)"\)', html)
        if m:
            data = json.loads(unquote(m.group(1)))
            items = data.get("currentData", {}).get("contests", {}).get("result", [])

    if not items:
        raise RuntimeError("未从洛谷页面提取到赛程数据（可能触发海外IP验证）")

    now_ts = int(datetime.now(timezone.utc).timestamp())
    min_ts = now_ts - 15 * 86400

    contests = []
    for item in items:
        start_ts = item.get("startTime", 0)
        end_ts = item.get("endTime", start_ts)
        if start_ts < min_ts:
            continue
        contests.append({
            "id": f"lg-{item['id']}",
            "platform": "luogu",
            "name": item["name"],
            "startTime": to_iso_cn(start_ts),
            "startTimeMs": start_ts * 1000,
            "durationMinutes": max(0, (end_ts - start_ts) // 60),
            "url": f"https://www.luogu.com.cn/contest/{item['id']}",
        })
    return contests


def fetch_nowcoder():
    """牛客竞赛列表解析"""
    url = "https://ac.nowcoder.com/acm/contest/vip-index"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    contests = []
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
        if not cid or not start_ms:
            continue

        start_ts = int(start_ms // 1000)
        duration_min = int((end_ms - start_ms) // 60000) if end_ms else 120
        contests.append({
            "id": f"nc-{cid}",
            "platform": "nowcoder",
            "name": info.get("contestName", f"牛客竞赛 #{cid}"),
            "startTime": to_iso_cn(start_ts),
            "startTimeMs": start_ms,
            "durationMinutes": max(0, duration_min),
            "url": f"https://ac.nowcoder.com/acm/contest/{cid}",
        })
    return contests


def fetch_leetcode():
    """力扣 GraphQL 接口"""
    url = "https://leetcode.cn/graphql"
    payload = {
        "query": """
        query {
            contestUpcomingContests {
                title
                titleSlug
                startTime
                duration
            }
        }
        """
    }
    resp = requests.post(
        url,
        json=payload,
        headers={**HEADERS, "Content-Type": "application/json"},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    items = resp.json().get("data", {}).get("contestUpcomingContests", [])

    contests = []
    for item in items:
        start_ts = item["startTime"]
        contests.append({
            "id": f"lc-{item['titleSlug']}",
            "platform": "leetcode",
            "name": item["title"],
            "startTime": to_iso_cn(start_ts),
            "startTimeMs": start_ts * 1000,
            "durationMinutes": item.get("duration", 5400) // 60,
            "url": f"https://leetcode.cn/contest/{item['titleSlug']}/",
        })
    return contests
def fetch_acgo():
    """ACGO 公开竞赛列表（接口变动时自动降级，不影响其他平台）"""
    url = "https://www.acgo.cn/api/v1/contest/list"
    params = {"page": 1, "pageSize": 20}
    resp = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()

    items = payload.get("data", {}).get("list", [])
    now_ts = int(datetime.now(timezone.utc).timestamp())
    min_ts = now_ts - 15 * 86400

    contests = []
    for item in items:
        cid = item.get("id") or item.get("contestId")
        start_raw = item.get("startTime")
        end_raw = item.get("endTime")
        if not cid or not start_raw:
            continue

        # 兼容秒级或毫秒级时间戳
        start_ts = int(start_raw // 1000) if start_raw > 1e12 else int(start_raw)
        end_ts = (
            (int(end_raw // 1000) if end_raw > 1e12 else int(end_raw))
            if end_raw
            else start_ts + 7200
        )
        if start_ts < min_ts:
            continue

        contests.append({
            "id": f"acgo-{cid}",
            "platform": "acgo",
            "name": item.get("title") or item.get("name") or f"ACGO 竞赛 #{cid}",
            "startTime": to_iso_cn(start_ts),
            "startTimeMs": start_ts * 1000,
            "durationMinutes": max(0, (end_ts - start_ts) // 60),
            "url": f"https://www.acgo.cn/contest/{cid}",
        })
    return contests


def load_custom_contests():
    """读取本地维护的 GESP / CSP / 自定义模拟赛排期"""
    path = os.path.join("data", "custom_contests.json")
    if not os.path.exists(path):
        return []

    with open(path, "r", encoding="utf-8") as f:
        raw_list = json.load(f)

    contests = []
    for item in raw_list:
        dt = datetime.fromisoformat(item["startTime"])
        start_ms = int(dt.timestamp() * 1000)
        contests.append({
            "id": item["id"],
            "platform": item["platform"],
            "name": item["name"],
            "startTime": item["startTime"],
            "startTimeMs": start_ms,
            "durationMinutes": item.get("durationMinutes", 120),
            "url": item.get("url", ""),
        })
    return contests

def main():
    fetchers = [
        ("Codeforces", fetch_codeforces),
        ("AtCoder", fetch_atcoder),
        ("洛谷", fetch_luogu),
        ("牛客", fetch_nowcoder),
        ("力扣", fetch_leetcode),
        ("ACGO", fetch_acgo),
        ("GESP/CSP/自定义", load_custom_contests),
    ]

    all_contests = []
    status = {}

    for label, fn in fetchers:
        try:
            res = fn()
            all_contests.extend(res)
            status[label] = {"ok": True, "count": len(res)}
            print(f"[OK] {label}: {len(res)} contests")
        except Exception as e:
            status[label] = {"ok": False, "error": str(e)}
            print(f"[ERR] {label}: {e}")

    # 去重并按开始时间排序
    dedup = {c["id"]: c for c in all_contests}
    sorted_contests = sorted(dedup.values(), key=lambda x: x["startTimeMs"])

    os.makedirs("data", exist_ok=True)
    output = {
        "updatedAt": datetime.now(TZ_CN).isoformat(),
        "sources": status,
        "contests": sorted_contests,
    }
    with open("data/contests.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Total saved: {len(sorted_contests)} contests -> data/contests.json")


if __name__ == "__main__":
    main()



