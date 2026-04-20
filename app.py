"""
원자력 전문 매체 인텔리전스 대시보드 (Streamlit) — WNN 전용
"""

from __future__ import annotations

import streamlit as st

import database as db
from processor import (
    WNN_MIN_ARTICLE_YEAR,
    normalize_summary_text,
    process_new_articles,
    translate_and_save_detail_summary,
    translate_and_save_full_article,
)

st.set_page_config(
    page_title="원자력 인텔리전스 대시보드",
    page_icon="⚛️",
    layout="wide",
)


def _article_meets_min_year(a: dict, min_year: int) -> bool:
    """published_date 연도가 min_year 이상이거나 날짜가 없으면 표시."""
    d = (a.get("published_date") or "").strip()
    if len(d) < 4:
        return True
    try:
        return int(d[:4]) >= min_year
    except ValueError:
        return True


def _article_list_label(a: dict) -> str:
    """목록 한 줄(라디오·너무 길면 잘라 표시)."""
    pub = (a.get("published_date") or "")[:10] or "—"
    t = normalize_summary_text(a.get("translated_title")) or (
        a.get("title") or "(제목 없음)"
    )
    t = t.replace("\n", " ")
    if len(t) > 80:
        t = t[:78] + "…"
    return f"{pub} · {t}"


def main() -> None:
    db.init_db()

    st.title("⚛️ 원자력 전문 매체 인텔리전스")
    st.caption(
        "왼쪽 **목록에서 기사 선택** → 오른쪽에 **3줄 요약**(없으면 자동 생성). 전체 본문은 버튼."
    )

    with st.sidebar:
        st.header("수집")
        max_new = st.number_input(
            "이번 실행에서 저장할 신규 WNN 기사 최대 개수",
            min_value=1,
            max_value=200,
            value=15,
            help=(
                "2023년 미만 기사는 수집하지 않습니다. "
                "같은 실행 안에서는 최신(2026→2025→2024→2023) 순으로 먼저 저장됩니다."
            ),
        )
        if st.button("최신 WNN 기사 수집 (제목·3줄 요약)", type="primary", use_container_width=True):
            prog = st.progress(0, text="WNN 수집 중…")
            status = st.empty()

            def _on_progress(done: int, total: int, label: str) -> None:
                if total <= 0:
                    prog.progress(1.0, text="새 기사 없음")
                    return
                prog.progress(min(done / total, 1.0), text=f"{done}/{total} · {label}")
                status.caption(label)

            try:
                stats = process_new_articles(
                    max_items=max_new,
                    progress_callback=_on_progress,
                )
                prog.empty()
                status.empty()
                st.success(
                    f"스크랩 {stats['scraped']}건 · "
                    f"신규 저장 {stats['inserted']}건 · "
                    f"건너뜀(중복) {stats['skipped_duplicate']}건 · "
                    f"건너뜀(2023년 미만) {stats.get('skipped_too_old', 0)}건"
                )
            except Exception as e:
                prog.empty()
                status.empty()
                st.error(f"처리 중 오류: {e}")

        st.divider()
        st.subheader("검색")
        st.text_input(
            "키워드 (공백으로 여러 단어, 모두 포함)",
            placeholder="예: UK 영국 Czech",
            key="search_keywords",
        )
        st.caption(
            f"목록·검색 결과는 **{WNN_MIN_ARTICLE_YEAR}년 미만** 게시일 기사는 보이지 않습니다."
        )

    search_q = st.session_state.get("search_keywords", "")

    conn = db.get_connection()
    try:
        all_rows = db.get_all_articles(conn)
    finally:
        conn.close()

    articles = db.search_articles(all_rows, search_q)
    articles = [a for a in articles if _article_meets_min_year(a, WNN_MIN_ARTICLE_YEAR)]

    if not articles:
        st.info(
            "기사가 없거나 검색 조건에 맞는 항목이 없습니다. "
            "검색어를 비우거나 사이드바에서 WNN 수집을 실행해 보세요."
        )
        return

    ids = [int(a["id"]) for a in articles]
    by_id = {int(a["id"]): a for a in articles}

    # 검색 등으로 목록이 바뀌면 선택 값이 목록에 없을 수 있음 → 라디오 생성 전에 맞춤
    _pick_key = "wnn_article_pick"
    if _pick_key not in st.session_state or st.session_state[_pick_key] not in ids:
        st.session_state[_pick_key] = ids[0]

    col_pick, col_read = st.columns([0.38, 0.62], gap="large")

    with col_pick:
        st.markdown(f"##### 기사 목록 ({len(articles)}건)")
        st.caption("사이드바 검색으로 목록을 줄일 수 있습니다.")

        sel_id = st.radio(
            "기사",
            options=ids,
            format_func=lambda i: _article_list_label(by_id[i]),
            key=_pick_key,
            label_visibility="collapsed",
        )

    conn = db.get_connection()
    a = db.get_article_by_id(conn, sel_id) if sel_id is not None else None
    conn.close()

    with col_read:
        if not a:
            st.error("선택한 기사를 불러올 수 없습니다.")
            return

        summary_ko = normalize_summary_text(a.get("summary_ko"))
        if not summary_ko:
            try:
                with st.spinner("3줄 요약을 만들고 있습니다…"):
                    c = db.get_connection()
                    try:
                        translate_and_save_detail_summary(c, int(sel_id))
                    finally:
                        c.close()
            except Exception as e:
                st.error(f"요약 자동 생성에 실패했습니다: {e}")
                return
            st.rerun()

        conn = db.get_connection()
        a = db.get_article_by_id(conn, sel_id)
        conn.close()
        if not a:
            return

        summary_ko = normalize_summary_text(a.get("summary_ko"))
        title_en = (a.get("title") or "(no title)").strip()
        ttitle = normalize_summary_text(a.get("translated_title"))

        with st.container(border=True):
            st.markdown("### 한글 3줄 요약")
            st.markdown(summary_ko if summary_ko else "_요약 없음_")

        st.markdown("---")
        st.caption("원문 제목")
        st.markdown(title_en)
        if ttitle:
            st.caption("한글 제목")
            st.markdown(f"**{ttitle}**")
        if a.get("country"):
            st.caption(f"태그 · {a.get('country')}")

        full = (a.get("translated_content") or "").strip()
        show_full_key = f"show_full_body_{sel_id}"
        if show_full_key not in st.session_state:
            st.session_state[show_full_key] = False

        st.markdown("---")
        if full:
            if st.session_state[show_full_key]:
                st.markdown("##### 본문 전체 번역")
                st.markdown(full)
                if st.button("본문 접기", key=f"hide_full_{sel_id}"):
                    st.session_state[show_full_key] = False
                    st.rerun()
            else:
                if st.button(
                    "전체 본문 보기 (번역됨)",
                    key=f"reveal_full_{sel_id}",
                ):
                    st.session_state[show_full_key] = True
                    st.rerun()
        else:
            if st.button(
                "본문 전체 번역하기 (Google)",
                key=f"full_tr_{sel_id}",
            ):
                with st.spinner("전체 번역 중…"):
                    c = db.get_connection()
                    try:
                        translate_and_save_full_article(c, int(sel_id))
                    finally:
                        c.close()
                st.session_state[show_full_key] = True
                st.rerun()

        link = a.get("link") or ""
        if link:
            st.link_button(
                "👉 WNN 원문 보러가기",
                url=link,
                use_container_width=False,
            )


if __name__ == "__main__":
    main()
