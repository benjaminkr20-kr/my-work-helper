import csv
import io
import os
import re

import streamlit as st
from fpdf import FPDF

import agent

st.set_page_config(page_title="업무 도우미", page_icon=":material/folder_open:", layout="centered")

agent.load_env_file(agent.ENV_FILE)

if not os.environ.get("ANTHROPIC_API_KEY"):
    # 로컬 .env가 없는 배포 환경(Streamlit Community Cloud)에서는
    # 대시보드의 Secrets 설정(st.secrets)에서 키를 가져온다.
    try:
        os.environ["ANTHROPIC_API_KEY"] = st.secrets["ANTHROPIC_API_KEY"]
    except Exception:
        pass

if not os.environ.get("ANTHROPIC_API_KEY"):
    st.error(f"ANTHROPIC_API_KEY가 설정되어 있지 않습니다. {agent.ENV_FILE.name} 파일이나 Streamlit Secrets에 키를 넣어주세요.")
    st.stop()

FONT_PATH = agent.BASE_DIR / "assets" / "fonts" / "NotoSansKR-Regular.ttf"

ACTION_ITEM_PATTERN = re.compile(r"^-\s*(.+?)\s*\((.+)\)\s*$")
SEARCH_RESULT_PATTERN = re.compile(r"^(.+?):(\d+): (.*)$")


@st.cache_resource
def get_client() -> agent.anthropic.Anthropic:
    return agent.anthropic.Anthropic()


def make_pdf_bytes(title: str, body: str) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.add_font("NotoSansKR", "", str(FONT_PATH))
    pdf.set_font("NotoSansKR", size=14)
    pdf.multi_cell(0, 10, title)
    pdf.ln(4)
    pdf.set_font("NotoSansKR", size=11)
    pdf.multi_cell(0, 8, body)
    return bytes(pdf.output())


def make_csv_bytes(header: list[str], rows: list[list[str]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def parse_action_items(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        match = ACTION_ITEM_PATTERN.match(line.strip())
        if not match:
            continue
        task = match.group(1)
        parts = [p.strip() for p in match.group(2).split(",")]
        owner = parts[0] if len(parts) > 0 else ""
        deadline = parts[1] if len(parts) > 1 else ""
        source = parts[2] if len(parts) > 2 else ""
        rows.append([task, owner, deadline, source])
    return rows


def parse_search_results(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        match = SEARCH_RESULT_PATTERN.match(line)
        if match:
            rows.append([match.group(1), match.group(2), match.group(3)])
    return rows


client = get_client()

st.title("업무 도우미")
st.caption("일정 · 회의록 · 보고서를 한 곳에서 확인하세요")

col1, col2 = st.columns(2)

with col1:
    st.subheader(":material/calendar_month: 날짜별 일정")
    selected_date = st.date_input("날짜를 고르세요")
    schedule = agent.load_schedule_file(selected_date.isoformat())
    if schedule is None:
        st.caption("그 날짜의 일정 파일이 없습니다.")
    else:
        st.text(schedule)
        st.download_button(
            "PDF로 저장",
            data=make_pdf_bytes(f"{selected_date.isoformat()} 일정", schedule),
            file_name=f"{selected_date.isoformat()}_일정.pdf",
            mime="application/pdf",
            icon=":material/picture_as_pdf:",
            key="download_schedule_pdf",
        )

with col2:
    st.subheader(":material/search: 문서 검색")
    keyword = st.text_input("찾을 단어를 입력하세요")
    if keyword.strip():
        result_text = agent.search_documents(keyword.strip())
        st.text(result_text)
        rows = parse_search_results(result_text)
        if rows:
            st.download_button(
                "CSV로 저장",
                data=make_csv_bytes(["파일명", "줄 번호", "내용"], rows),
                file_name=f"검색결과_{keyword.strip()}.csv",
                mime="text/csv",
                icon=":material/table_chart:",
                key="download_search_csv",
            )

if st.button("오늘 할 일 정리", icon=":material/today:", width="stretch"):
    with st.spinner("오늘 일정을 정리하는 중..."):
        st.session_state.today_summary = agent.summarize_today_schedule(client)

if "today_summary" in st.session_state:
    st.write(st.session_state.today_summary)
    st.download_button(
        "PDF로 저장",
        data=make_pdf_bytes("오늘 할 일 정리", st.session_state.today_summary),
        file_name="오늘_할일_정리.pdf",
        mime="application/pdf",
        icon=":material/picture_as_pdf:",
        key="download_today_pdf",
    )

if st.button("회의록 할 일 뽑기", icon=":material/fact_check:", width="stretch"):
    with st.spinner("회의록을 확인하는 중..."):
        st.session_state.meeting_items = agent.list_meeting_action_items(client)

if "meeting_items" in st.session_state:
    st.write(st.session_state.meeting_items)
    button_col1, button_col2 = st.columns(2)
    with button_col1:
        rows = parse_action_items(st.session_state.meeting_items)
        if rows:
            st.download_button(
                "CSV로 저장",
                data=make_csv_bytes(["할 일", "담당자", "기한", "출처 파일"], rows),
                file_name="회의록_할일_목록.csv",
                mime="text/csv",
                icon=":material/table_chart:",
                key="download_meeting_csv",
            )
    with button_col2:
        st.download_button(
            "PDF로 저장",
            data=make_pdf_bytes("회의록 할 일 목록", st.session_state.meeting_items),
            file_name="회의록_할일_목록.pdf",
            mime="application/pdf",
            icon=":material/picture_as_pdf:",
            key="download_meeting_pdf",
        )

st.subheader(":material/description: 보고서 질문")
report_question = st.text_input("보고서 내용에 대해 질문하세요", key="report_question")
if st.button("질문하기", icon=":material/send:", width="stretch"):
    if not report_question.strip():
        st.warning("질문을 입력해주세요.")
    else:
        with st.spinner("보고서를 확인하는 중..."):
            st.session_state.report_answer = agent.answer_from_reports(client, report_question.strip())

if "report_answer" in st.session_state:
    st.write(st.session_state.report_answer)
    st.download_button(
        "PDF로 저장",
        data=make_pdf_bytes("보고서 질문 답변", st.session_state.report_answer),
        file_name="보고서_질문_답변.pdf",
        mime="application/pdf",
        icon=":material/picture_as_pdf:",
        key="download_report_pdf",
    )
