"""
deep-translator(Google) — 수집 시 제목·3줄 요약 저장, 본문 전체 번역만 UI 버튼.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from deep_translator import GoogleTranslator

import database as db
from scraper import fetch_article_page, fetch_article_paragraphs, scrape_all_rss

# 신규 수집 시 이 연도 미만은 넣지 않음(목록 날짜 또는 원문 메타 기준).
WNN_MIN_ARTICLE_YEAR = 2023


def _year_from_published(s: str | None) -> int | None:
    if not s or len(s) < 4:
        return None
    try:
        return int(s[:4])
    except ValueError:
        return None


_COUNTRY_KEYWORDS: dict[str, list[str]] = {
    "체코": [
        "czech",
        "česk",
        "cez",
        "dukovany",
        "temelín",
        "temelin",
        "škoda",
        "skoda",
        "doosan škoda",
        "prague",
        "prah",
    ],
    "미국": [
        "united states",
        "u.s.",
        "usa",
        "us ",
        " us.",
        "america",
        "westinghouse",
        "nrc",
        "department of energy",
        "doe ",
    ],
    "영국": ["uk", "united kingdom", "britain", "british", "hinkley", "sellafield"],
    "프랑스": ["france", "french", "edf", "orano", "framatome", "méhari"],
    "중국": ["china", "chinese", "cnnp", "cgn", "中國", "中国"],
    "러시아": ["russia", "russian", "rosatom", "rosenergoatom", "калинин"],
    "한국": [
        "korea",
        "korean",
        "south korea",
        "khnp",
        "한국",
        "대한민국",
        "울진",
        "새울",
        "월성",
    ],
}

_MAX_TRANSLATE_CHARS = 4500


def classify_country(text: str) -> str:
    """키워드 기반 국가 태그 (검색용)."""
    if not text or not text.strip():
        return "기타"
    low = text.lower()
    for country, keys in _COUNTRY_KEYWORDS.items():
        for k in keys:
            if k.lower() in low:
                return country
    return "기타"


def _translator() -> GoogleTranslator:
    return GoogleTranslator(source="auto", target="ko")


def _translate_plain(text: str, translator: GoogleTranslator | None = None) -> str:
    text = text.strip()
    if not text:
        return ""
    tr = translator or _translator()
    if len(text) <= _MAX_TRANSLATE_CHARS:
        return tr.translate(text)
    chunks: list[str] = []
    for i in range(0, len(text), _MAX_TRANSLATE_CHARS):
        chunk = text[i : i + _MAX_TRANSLATE_CHARS]
        chunks.append(tr.translate(chunk))
    return "".join(chunks)


def _paragraph_batches_for_translate(paragraphs: list[str]) -> list[str]:
    sep = "\n\n"
    cleaned = [p.strip() for p in paragraphs if p and p.strip()]
    if not cleaned:
        return []

    batches: list[str] = []
    cur: list[str] = []
    cur_len = 0

    for p in cleaned:
        if len(p) > _MAX_TRANSLATE_CHARS:
            if cur:
                batches.append(sep.join(cur))
                cur = []
                cur_len = 0
            for i in range(0, len(p), _MAX_TRANSLATE_CHARS):
                batches.append(p[i : i + _MAX_TRANSLATE_CHARS])
            continue

        add = len(p) + (len(sep) if cur else 0)
        if cur_len + add > _MAX_TRANSLATE_CHARS:
            batches.append(sep.join(cur))
            cur = [p]
            cur_len = len(p)
        else:
            cur.append(p)
            cur_len += add

    if cur:
        batches.append(sep.join(cur))
    return batches


def translate_article_paragraphs(paragraphs: list[str]) -> str:
    batches = _paragraph_batches_for_translate(paragraphs)
    if not batches:
        return ""
    tr = _translator()
    translated = [tr.translate(batch) for batch in batches]
    return "\n\n".join(translated)


def translate_title(title: str) -> str:
    return _translate_plain(title or "")


def _to_three_lines(korean_text: str) -> str:
    """번역된 짧은 본문에서 최대 3줄 요약 형태로 정리."""
    t = korean_text.strip()
    if not t:
        return "요약을 만들 수 없습니다."

    lines = [x.strip() for x in t.splitlines() if x.strip()]
    if len(lines) >= 3:
        return "\n".join(lines[:3])

    parts = re.split(r"(?<=[\.\!\?。])\s+", t.replace("。", "."))
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) >= 3:
        return "\n".join(parts[:3])

    if len(lines) == 2:
        return "\n".join(lines + [lines[-1][:120] + "…"])
    if len(parts) == 2:
        return "\n".join(parts + [parts[-1][:120] + "…"])

    if len(parts) == 1 and len(parts[0]) > 80:
        one = parts[0]
        step = max(len(one) // 3, 40)
        return "\n".join([one[i : i + step] for i in range(0, min(len(one), step * 3), step)][:3])

    return t[:400] + ("…" if len(t) > 400 else "")


def _excerpt_for_summary(
    title: str, paragraphs: list[str], feed_summary: str
) -> str:
    """3줄 요약용 짧은 원문(번역 1회)."""
    prev = " ".join(paragraphs[:5])[:2800] if paragraphs else ""
    if not prev and feed_summary:
        prev = feed_summary[:2800]
    block = f"{title.strip()}\n\n{prev}".strip()
    return block[:3500]


def normalize_summary_text(text: str | None) -> str:
    """DB/HTML에서 온 빈 값·제로폭 문자 정리."""
    if not text:
        return ""
    t = str(text).replace("\u200b", "").replace("\ufeff", "").strip()
    return t


def make_three_line_summary(
    title: str, paragraphs: list[str], feed_summary: str
) -> str:
    excerpt = _excerpt_for_summary(title, paragraphs, feed_summary)
    if not excerpt:
        return "본문을 가져오지 못했습니다."
    try:
        translated = _translate_plain(excerpt)
    except Exception as e:
        return f"(요약 번역 실패: {e!s})"
    out = _to_three_lines(translated)
    return out if normalize_summary_text(out) else "(번역 결과가 비어 있습니다. 잠시 후 다시 시도해 주세요.)"


def translate_and_save_detail_summary(conn: sqlite3.Connection, article_id: int) -> None:
    """본문 일부를 읽어 3줄 요약을 DB에 저장 (빈 요약 보강용)."""
    row = db.get_article_by_id(conn, article_id)
    if not row:
        return
    link = row["link"]
    title_en = row.get("title") or ""
    paragraphs = fetch_article_paragraphs(link)
    time.sleep(0.3)
    summary_ko = make_three_line_summary(title_en, paragraphs, "")
    summary_ko = normalize_summary_text(summary_ko) or (
        "(요약 결과가 비었습니다. 잠시 후 다시 시도해 주세요.)"
    )
    db.update_summary_ko(conn, article_id, summary_ko)


def translate_and_save_full_article(conn: sqlite3.Connection, article_id: int) -> None:
    """버튼 클릭 시: 제목·본문 전체 번역 후 DB 반영."""
    row = db.get_article_by_id(conn, article_id)
    if not row:
        return
    link = row["link"]
    title_en = row.get("title") or ""

    paragraphs = fetch_article_paragraphs(link)
    if not paragraphs:
        body = _translate_plain(row.get("title") or "")
        db.update_full_translation(
            conn, article_id, translate_title(title_en), body
        )
        return

    t_title = translate_title(title_en)
    t_body = translate_article_paragraphs(paragraphs)
    db.update_full_translation(conn, article_id, t_title, t_body)


def process_new_articles(
    max_items: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """WNN 신규 기사: 제목 번역 + 본문 일부로 3줄 요약 저장. 본문 전체 번역만 UI 버튼."""
    db.init_db()
    items = scrape_all_rss()
    conn = db.get_connection()
    stats: dict[str, Any] = {
        "scraped": len(items),
        "inserted": 0,
        "skipped_duplicate": 0,
        "skipped_too_old": 0,
    }

    existing_links = {
        row[0]
        for row in conn.execute("SELECT link FROM articles").fetchall()
    }
    pending: list[dict[str, Any]] = []
    for it in items:
        if it["link"] in existing_links:
            stats["skipped_duplicate"] += 1
            continue
        ly = _year_from_published(it.get("published_date"))
        if ly is not None and ly < WNN_MIN_ARTICLE_YEAR:
            stats["skipped_too_old"] += 1
            continue
        pending.append(it)

    pending.sort(
        key=lambda it: it.get("published_date") or "0000-01-01T00:00:00",
        reverse=True,
    )

    if max_items is not None:
        pending = pending[:max_items]

    total_pending = len(pending)
    for idx, it in enumerate(pending):
        link = it["link"]
        if progress_callback:
            progress_callback(
                idx + 1,
                total_pending,
                f"WNN: {(it.get('title') or '')[:50]}…",
            )

        title_en = it.get("title") or ""
        fs = (it.get("feed_summary") or "").strip()
        paragraphs, pub_page = fetch_article_page(link)
        pub_final = pub_page or it.get("published_date")
        y_article = _year_from_published(pub_final)
        if y_article is not None and y_article < WNN_MIN_ARTICLE_YEAR:
            stats["skipped_too_old"] += 1
            continue

        flat = (
            " ".join(paragraphs)
            if paragraphs
            else (fs or title_en)
        )
        country = classify_country(flat + " " + title_en)

        t_title_ko = ""
        try:
            t_title_ko = translate_title(title_en)
        except Exception:
            t_title_ko = ""
        time.sleep(0.35)
        try:
            summary_ko = make_three_line_summary(title_en, paragraphs, fs)
        except Exception as e:
            summary_ko = f"(요약 생성 실패: {e!s})"
        summary_ko = normalize_summary_text(summary_ko) or (
            "요약을 만들지 못했습니다. 항목에서 「3줄 요약 만들기」를 눌러 주세요."
        )

        row_id = db.insert_article(
            conn,
            source="WNN",
            title=it["title"],
            link=link,
            published_date=pub_final,
            country=country,
            summary_ko=summary_ko,
            translated_title=t_title_ko or None,
            translated_content=None,
        )
        if row_id is not None:
            stats["inserted"] += 1
        else:
            stats["skipped_duplicate"] += 1

        time.sleep(0.5)

    conn.close()
    return stats
