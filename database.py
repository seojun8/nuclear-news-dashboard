"""SQLite 기사 저장소: data/articles.db"""

import os
import sqlite3
from typing import Any

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "articles.db")

_CREATE_ARTICLES_SQL = """
CREATE TABLE articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL UNIQUE,
    published_date TEXT,
    country TEXT,
    summary_ko TEXT,
    translated_title TEXT,
    translated_content TEXT
)
"""


def _ensure_data_dir() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def get_connection() -> sqlite3.Connection:
    _ensure_data_dir()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn: sqlite3.Connection, table: str = "articles") -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def _migrate_schema(conn: sqlite3.Connection) -> None:
    cols = _table_columns(conn)
    if "summary_ko" in cols:
        return

    conn.execute("ALTER TABLE articles RENAME TO articles_legacy")
    conn.executescript(_CREATE_ARTICLES_SQL)
    conn.execute(
        """
        INSERT INTO articles
            (id, source, title, link, published_date, country, summary_ko, translated_title, translated_content)
        SELECT id, source, title, link, published_date, country, '', translated_title, translated_content
        FROM articles_legacy
        """
    )
    conn.execute("DROP TABLE articles_legacy")


def init_db(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    if own:
        conn = get_connection()
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='articles'"
        ).fetchone()
        if not exists:
            conn.executescript(_CREATE_ARTICLES_SQL)
        else:
            _migrate_schema(conn)
        conn.commit()
    finally:
        if own:
            conn.close()


def insert_article(
    conn: sqlite3.Connection,
    source: str,
    title: str,
    link: str,
    published_date: str | None,
    country: str | None,
    summary_ko: str | None,
    translated_title: str | None = None,
    translated_content: str | None = None,
) -> int | None:
    """
    기사 1건 삽입. 동일 link가 이미 있으면 무시하고 None 반환.
    """
    try:
        cur = conn.execute(
            """
            INSERT INTO articles
            (source, title, link, published_date, country, summary_ko, translated_title, translated_content)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source,
                title,
                link,
                published_date,
                country,
                summary_ko,
                translated_title,
                translated_content,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        conn.rollback()
        return None


def update_full_translation(
    conn: sqlite3.Connection,
    article_id: int,
    translated_title: str,
    translated_content: str,
) -> None:
    conn.execute(
        """
        UPDATE articles
        SET translated_title = ?, translated_content = ?
        WHERE id = ?
        """,
        (translated_title, translated_content, article_id),
    )
    conn.commit()


def update_summary_ko(
    conn: sqlite3.Connection, article_id: int, summary_ko: str
) -> None:
    conn.execute(
        "UPDATE articles SET summary_ko = ? WHERE id = ?",
        (summary_ko, article_id),
    )
    conn.commit()


def update_published_date(
    conn: sqlite3.Connection, article_id: int, published_date: str | None
) -> None:
    conn.execute(
        "UPDATE articles SET published_date = ? WHERE id = ?",
        (published_date, article_id),
    )
    conn.commit()


def get_article_by_id(conn: sqlite3.Connection, article_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM articles WHERE id = ?", (article_id,)
    ).fetchone()
    return dict(row) if row else None


def link_exists(conn: sqlite3.Connection, link: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM articles WHERE link = ? LIMIT 1", (link,)
    ).fetchone()
    return row is not None


def get_all_articles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM articles ORDER BY published_date DESC, id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def search_articles(
    articles: list[dict[str, Any]], query: str
) -> list[dict[str, Any]]:
    """공백으로 나눈 각 단어가 제목·요약·번역·국가 필드에 모두 포함될 때 매칭(AND)."""
    q = query.strip()
    if not q:
        return articles
    tokens = [t.lower() for t in q.split() if t.strip()]
    if not tokens:
        return articles

    out: list[dict[str, Any]] = []
    for a in articles:
        hay = " ".join(
            [
                str(a.get("title") or ""),
                str(a.get("summary_ko") or ""),
                str(a.get("translated_title") or ""),
                str(a.get("translated_content") or ""),
                str(a.get("country") or ""),
            ]
        ).lower()
        if all(tok in hay for tok in tokens):
            out.append(a)
    return out
