"""
MongoDB Atlas (pymongo) 기사 저장소.

- 데이터베이스: nuclear_news
- 컬렉션: articles
- 연결 문자열: st.secrets["MONGO_URI"] 또는 환경 변수 MONGO_URI

[Atlas 설정 요약]
1) 클러스터 생성 후 Database Access에서 DB 사용자 생성
2) Network Access에서 IP 허용(로컬은 0.0.0.0/0 또는 현재 IP)
3) Connect → Drivers에서 URI 복사 (mongodb+srv://...)
4) link 필드에 unique 인덱스를 두어 동일 URL 중복 삽입 방지 (init_db에서 생성)
5) 정수 id 발급용 counters 컬렉션(_id: "articles", seq) 사용
"""

from __future__ import annotations

from typing import Any

from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError

DB_NAME = "nuclear_news"
COLLECTION_ARTICLES = "articles"
COLLECTION_COUNTERS = "counters"

_client: MongoClient | None = None


def _get_mongo_uri() -> str:
    """환경 변수 우선(로컬 CLI), 없으면 Streamlit secrets."""
    import os

    u = os.environ.get("MONGO_URI")
    if u:
        return u.strip()
    try:
        import streamlit as st

        return str(st.secrets["MONGO_URI"]).strip()
    except Exception as e:
        raise RuntimeError(
            "MONGO_URI 가 필요합니다. .streamlit/secrets.toml 또는 환경 변수를 설정하세요."
        ) from e


def get_mongo_client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(_get_mongo_uri(), serverSelectionTimeoutMS=10000)
    return _client


def get_collection():
    return get_mongo_client()[DB_NAME][COLLECTION_ARTICLES]


def reset_client_cache() -> None:
    global _client
    _client = None


def _normalize_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    out = dict(doc)
    if "_id" in out:
        out["id"] = int(out.pop("_id"))
    elif "id" in out:
        out["id"] = int(out["id"])
    return out


def _next_article_seq() -> int:
    db = get_mongo_client()[DB_NAME]
    r = db[COLLECTION_COUNTERS].find_one_and_update(
        {"_id": "articles"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    if r is None or "seq" not in r:
        raise RuntimeError("counters 시퀀스를 읽을 수 없습니다.")
    return int(r["seq"])


def verify_mongo_connection() -> None:
    """클러스터 ping 및 articles 컬렉션·인덱스 준비."""
    client = get_mongo_client()
    client.admin.command("ping")
    coll = get_collection()
    coll.create_index("link", unique=True)


def init_db() -> None:
    verify_mongo_connection()


def insert_article(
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
    기사 1건 삽입. 동일 link가 이미 있으면 None 반환.
    (find_one 후 insert + unique 인덱스로 이중 방지)
    """
    coll = get_collection()
    if coll.find_one({"link": link}, projection={"_id": 1}):
        return None

    new_id = _next_article_seq()
    doc: dict[str, Any] = {
        "_id": new_id,
        "id": new_id,
        "source": source,
        "title": title,
        "link": link,
        "published_date": published_date,
        "country": country,
        "summary_ko": summary_ko,
        "translated_title": translated_title,
        "translated_content": translated_content,
    }
    try:
        coll.insert_one(doc)
    except DuplicateKeyError:
        return None
    return new_id


def update_full_translation(
    article_id: int,
    translated_title: str,
    translated_content: str,
) -> None:
    get_collection().update_one(
        {"id": article_id},
        {
            "$set": {
                "translated_title": translated_title,
                "translated_content": translated_content,
            }
        },
    )


def update_summary_ko(article_id: int, summary_ko: str) -> None:
    get_collection().update_one(
        {"id": article_id},
        {"$set": {"summary_ko": summary_ko}},
    )


def update_published_date(article_id: int, published_date: str | None) -> None:
    get_collection().update_one(
        {"id": article_id},
        {"$set": {"published_date": published_date}},
    )


def get_article_by_id(article_id: int) -> dict[str, Any] | None:
    doc = get_collection().find_one({"id": article_id})
    return _normalize_doc(doc)


def link_exists(link: str) -> bool:
    return get_collection().find_one({"link": link}, projection={"_id": 1}) is not None


def fetch_existing_links() -> set[str]:
    out: set[str] = set()
    for d in get_collection().find({}, projection={"link": 1}):
        lk = d.get("link")
        if lk:
            out.add(lk)
    return out


def get_all_articles() -> list[dict[str, Any]]:
    cur = get_collection().find({}).sort(
        [("published_date", -1), ("id", -1)]
    )
    return [x for x in (_normalize_doc(d) for d in cur) if x is not None]


def get_articles_by_country(country: str) -> list[dict[str, Any]]:
    cur = get_collection().find({"country": country}).sort(
        [("published_date", -1), ("id", -1)]
    )
    return [x for x in (_normalize_doc(d) for d in cur) if x is not None]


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
