"""
WNN(World Nuclear News) 목록 페이지 수집 및 기사 본문 추출.
홈 + 섹션별 페이징(?pageNumber=)으로 2024년 무렵 기사까지 포함.
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

WNN_BASE = "https://www.world-nuclear-news.org"

# 목록을 넓게 — 섹션마다 pageNumber=1..N (사이트는 ?page= 가 아니라 ?pageNumber= 사용)
# 앞쪽 섹션이 목록에서 더 빨리 2024·그 이전 분기를 섞어 줌. new-nuclear만 깊게 긁으면 최신만 잔뜩 쌓임.
WNN_LIST_PATHS = [
    "/corporate",
    "/regulation-safety",
    "/nuclear-policies",
    "/energy-environment",
    "/podcasts-features",
    "/new-nuclear",
    "/",
]

# 경로당 pageNumber 상한(안전); 조기 종료로 대부분 이전에 멈춤
WNN_MAX_PAGE_PER_PATH = 45

# 목록 요청 간 간격(초) — 차단 완화
WNN_LIST_DELAY_SEC = 0.2

# 삽입 순 앞 2000건만 반환하면 뒤쪽 깊은 페이징(2024·2023 등)이 처리 대상에서 빠짐 → 상한은 크게 둠
WNN_SCRAPE_SOFT_CAP = 30000

DEFAULT_REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
}

_DATE_LINE_RE = re.compile(
    r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+"
    r"(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"(20\d{2})",
    re.IGNORECASE,
)


def _wnn_listing_url(path: str, page: int) -> str:
    path = (path or "/").strip()
    if path == "/":
        return WNN_BASE.rstrip("/") + "/"
    u = urljoin(WNN_BASE + "/", path.lstrip("/"))
    return u if page <= 1 else f"{u}?pageNumber={page}"


def _parse_wnn_date_line(text: str) -> str | None:
    m = _DATE_LINE_RE.search(text or "")
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(0), "%A, %d %B %Y")
        return dt.isoformat(timespec="seconds")
    except ValueError:
        return None


def _date_near_link(a_tag: Any) -> str | None:
    """목록 카드 밖으로 올라가면 다른 기사/헤더 날짜가 먼저 잡혀 연도가 틀어짐 → a와 직계 부모만."""
    cur: Any = a_tag
    for _ in range(2):
        if cur is None:
            break
        t = cur.get_text(" ", strip=True)
        d = _parse_wnn_date_line(t)
        if d:
            return d
        cur = cur.find_parent()
    return None


def _fetch_soup(url: str) -> BeautifulSoup | None:
    try:
        r = requests.get(url, headers=DEFAULT_REQUEST_HEADERS, timeout=28)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")
    except requests.RequestException:
        return None


def _merge_article_links_from_soup(
    soup: BeautifulSoup,
    acc: OrderedDict[str, tuple[str, str | None]],
) -> None:
    for a in soup.select('a[href*="/articles/"]'):
        href = (a.get("href") or "").strip()
        if not href:
            continue
        full = urljoin(WNN_BASE + "/", href)
        if "/articles/" not in full:
            continue
        title = a.get_text(strip=True)
        if not title:
            continue
        pub = _date_near_link(a)
        if full not in acc:
            acc[full] = (title, pub)
        else:
            old_title, old_pub = acc[full]
            if len(title) > len(old_title):
                acc[full] = (title, pub or old_pub)
            elif pub and not old_pub:
                acc[full] = (old_title, pub)


def scrape_wnn_homepage(max_items: int | None = None) -> list[dict[str, Any]]:
    """
    WNN 여러 섹션·pageNumber 페이징에서 /articles/ 링크 수집.
    max_items 미지정 시 acc 전체를 거의 그대로 반환(상한: WNN_SCRAPE_SOFT_CAP).
    """
    acc: OrderedDict[str, tuple[str, str | None]] = OrderedDict()

    for path in WNN_LIST_PATHS:
        max_page = 1 if path == "/" else WNN_MAX_PAGE_PER_PATH
        for page in range(1, max_page + 1):
            url = _wnn_listing_url(path, page)
            soup = _fetch_soup(url)
            if soup:
                _merge_article_links_from_soup(soup, acc)
            time.sleep(WNN_LIST_DELAY_SEC)

    cap = (
        max_items
        if max_items is not None and max_items > 0
        else WNN_SCRAPE_SOFT_CAP
    )
    out: list[dict[str, Any]] = []
    for link, (title, pub) in acc.items():
        out.append(
            {
                "source": "WNN",
                "title": title,
                "link": link,
                "published_date": pub,
                "feed_summary": "",
            }
        )
        if len(out) >= cap:
            break
    return out


def scrape_all_rss() -> list[dict[str, Any]]:
    """WNN만 수집 (함수명은 하위 호환용)."""
    return scrape_wnn_homepage()


def published_date_from_article_soup(soup: BeautifulSoup) -> str | None:
    """기사 본문 HTML의 공식 게시일(메타·time)."""
    t = soup.find("time", attrs={"itemprop": "datePublished"})
    if t and t.get("datetime"):
        raw = t["datetime"].strip()
    else:
        meta = soup.find("meta", attrs={"property": "article:published_time"})
        raw = (meta.get("content") or "").strip() if meta else ""
    if not raw:
        return None
    raw = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt.isoformat(timespec="seconds")
    except ValueError:
        return None


def fetch_article_page(url: str, timeout: int = 25) -> tuple[list[str], str | None]:
    """한 번 요청으로 문단 + 공식 게시일."""
    try:
        r = requests.get(
            url, headers=DEFAULT_REQUEST_HEADERS, timeout=timeout
        )
        r.raise_for_status()
    except requests.RequestException:
        return [], None

    soup = BeautifulSoup(r.text, "html.parser")
    pub = published_date_from_article_soup(soup)
    parts: list[str] = []
    for p in soup.find_all("p"):
        txt = p.get_text(separator=" ", strip=True)
        if txt:
            parts.append(txt)
    return parts, pub


def fetch_article_content(url: str, timeout: int = 25) -> str:
    """기사 URL HTML에서 모든 <p> 태그 텍스트를 공백으로 이어 붙임."""
    try:
        r = requests.get(
            url, headers=DEFAULT_REQUEST_HEADERS, timeout=timeout
        )
        r.raise_for_status()
    except requests.RequestException:
        return ""

    soup = BeautifulSoup(r.text, "html.parser")
    parts: list[str] = []
    for p in soup.find_all("p"):
        t = p.get_text(separator=" ", strip=True)
        if t:
            parts.append(t)
    return " ".join(parts)


def fetch_article_paragraphs(url: str, timeout: int = 25) -> list[str]:
    """기사 URL HTML에서 각 <p> 태그를 문단 리스트로 반환."""
    paras, _ = fetch_article_page(url, timeout=timeout)
    return paras
