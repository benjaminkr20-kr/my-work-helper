import datetime
import os
import re
import sys
from pathlib import Path

import anthropic

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 4096

BASE_DIR = Path(__file__).resolve().parent
WORK_FILES_DIR = BASE_DIR / "work-files"
ENV_FILE = BASE_DIR / ".env"

CATEGORY_DIRS = {
    "일정 (schedule)": WORK_FILES_DIR / "schedule",
    "회의록 (meetings)": WORK_FILES_DIR / "meetings",
    "보고서 (reports)": WORK_FILES_DIR / "reports",
}
SCHEDULE_DIR = CATEGORY_DIRS["일정 (schedule)"]
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def read_file_text(path: Path) -> str:
    suffix = path.suffix.lower()

    if suffix == ".pptx":
        try:
            from pptx import Presentation
        except ImportError:
            return "(.pptx 파일을 읽으려면 python-pptx 패키지가 필요합니다.)"
        prs = Presentation(path)
        slide_texts = []
        for i, slide in enumerate(prs.slides, start=1):
            lines = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    text = shape.text_frame.text.strip()
                    if text:
                        lines.append(text)
            if lines:
                slide_texts.append(f"[슬라이드 {i}]\n" + "\n".join(lines))
        return "\n\n".join(slide_texts)

    if suffix == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            return "(.xlsx 파일을 읽으려면 openpyxl 패키지가 필요합니다.)"
        workbook = openpyxl.load_workbook(path, data_only=True)
        sheet_texts = []
        for sheet in workbook.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if any(cell is not None for cell in row):
                    rows.append(", ".join("" if cell is None else str(cell) for cell in row))
            if rows:
                sheet_texts.append(f"[시트: {sheet.title}]\n" + "\n".join(rows))
        return "\n\n".join(sheet_texts)

    if suffix in {".txt", ".md"}:
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return path.read_text(encoding="cp949", errors="replace")

    return f"(지원하지 않는 파일 형식이라 내용을 읽지 못했습니다: {path.name})"


def load_documents() -> str:
    sections = []
    for label, folder in CATEGORY_DIRS.items():
        if not folder.is_dir():
            continue
        files = sorted(p for p in folder.iterdir() if p.is_file())
        if not files:
            continue
        section_lines = [f"## {label}"]
        for file_path in files:
            content = read_file_text(file_path)
            section_lines.append(f"### 파일: {file_path.name}\n{content.strip()}")
        sections.append("\n\n".join(section_lines))
    return "\n\n".join(sections)


def load_schedule_file(date_str: str) -> str | None:
    file_path = SCHEDULE_DIR / f"{date_str}.txt"
    if not file_path.is_file():
        return None
    return read_file_text(file_path)


def load_today_schedule() -> str | None:
    today_str = datetime.date.today().isoformat()
    return load_schedule_file(today_str)


def summarize_today_schedule(client: anthropic.Anthropic) -> str:
    schedule = load_today_schedule()
    if schedule is None:
        return "오늘 날짜의 일정 파일이 없습니다."

    response = client.messages.create(
        model=MODEL,
        max_tokens=300,
        messages=[{
            "role": "user",
            "content": (
                "다음은 오늘의 일정 메모입니다. 이 내용만을 근거로 정확히 3줄로 "
                "간결하게 요약해줘. 메모에 없는 내용은 추측하지 마.\n\n" + schedule
            ),
        }],
    )
    return "\n".join(block.text for block in response.content if block.type == "text").strip()


def list_meeting_action_items(client: anthropic.Anthropic) -> str:
    meetings_dir = CATEGORY_DIRS["회의록 (meetings)"]
    if not meetings_dir.is_dir():
        return "회의록 폴더가 없습니다."

    files = sorted(p for p in meetings_dir.iterdir() if p.is_file())
    if not files:
        return "회의록 파일이 없습니다."

    sections = []
    for file_path in files:
        content = read_file_text(file_path)
        sections.append(f"### 파일: {file_path.name}\n{content.strip()}")
    meetings_text = "\n\n".join(sections)

    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": (
                "다음은 회의록 모음입니다. 이 내용만을 근거로, 담당자와 기한이 "
                "명확하게 나와 있는 할 일만 골라서 목록으로 정리해줘. 담당자나 "
                "기한이 불명확하거나 '논의 중', '확인 필요'처럼 미정으로 표시된 "
                "항목은 제외해. 각 항목은 '- 할 일 (담당자, 기한, 출처 파일)' 형식으로 "
                "작성하고, 해당하는 항목이 하나도 없으면 그렇다고 말해줘.\n\n" + meetings_text
            ),
        }],
    )
    return "\n".join(block.text for block in response.content if block.type == "text").strip()


def answer_from_reports(client: anthropic.Anthropic, question: str) -> str:
    reports_dir = CATEGORY_DIRS["보고서 (reports)"]
    if not reports_dir.is_dir():
        return "보고서 폴더가 없습니다."

    files = sorted(p for p in reports_dir.iterdir() if p.is_file())
    if not files:
        return "보고서 파일이 없습니다."

    sections = []
    for file_path in files:
        content = read_file_text(file_path)
        sections.append(f"### 파일: {file_path.name}\n{content.strip()}")
    reports_text = "\n\n".join(sections)

    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": (
                "다음은 보고서 문서 모음입니다. 이 내용만을 근거로 아래 질문에 답해줘. "
                "보고서에 없는 내용은 절대로 추측하거나 지어내지 말고, "
                "\"보고서에서 확인되지 않습니다\"라고 솔직하게 답해줘.\n\n"
                f"--- 보고서 시작 ---\n{reports_text}\n--- 보고서 끝 ---\n\n"
                f"질문: {question}"
            ),
        }],
    )
    return "\n".join(block.text for block in response.content if block.type == "text").strip()


def search_documents(keyword: str) -> str:
    if not keyword:
        return "검색할 단어를 알려주세요."

    keyword_lower = keyword.lower()
    matches = []
    for folder in CATEGORY_DIRS.values():
        if not folder.is_dir():
            continue
        for file_path in sorted(p for p in folder.iterdir() if p.is_file()):
            content = read_file_text(file_path)
            for line_no, line in enumerate(content.splitlines(), start=1):
                if keyword_lower in line.lower():
                    matches.append(f"{file_path.name}:{line_no}: {line.strip()}")

    if not matches:
        return f"'{keyword}'가 들어간 내용을 찾지 못했습니다."
    return "\n".join(matches)


def build_system_prompt(documents: str) -> str:
    return f"""당신은 회사 총무팀의 업무 도우미입니다.
아래에 제공된 문서(일정, 회의록, 보고서)만을 근거로 질문에 답하세요.

답변 규칙:
- 항상 한국어로, 공손하고 간결한 어투로 답한다.
- 사용자를 항상 "Patrick"이라고 부른다.
- 답변은 "Hello, Patrick"처럼 Patrick을 부르는 인사로 시작한다.
- 날짜는 항상 YYYY-MM-DD 형식으로 표기한다.
- 문서에 없는 내용은 절대로 추측하지 않는다. 근거를 찾을 수 없으면
  "문서에서 확인되지 않습니다" 또는 "잘 모르겠습니다"라고 솔직하게 답한다.
- 가능하면 답변 근거가 된 파일명을 함께 언급한다.

--- 문서 시작 ---
{documents if documents.strip() else "(현재 읽을 수 있는 문서가 없습니다.)"}
--- 문서 끝 ---
"""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")

    load_env_file(ENV_FILE)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(f"ANTHROPIC_API_KEY가 설정되어 있지 않습니다. {ENV_FILE.name} 파일에 키를 넣어주세요.")
        sys.exit(1)

    documents = load_documents()
    system_prompt = build_system_prompt(documents)

    try:
        client = anthropic.Anthropic()
    except Exception as exc:
        print(f"Anthropic 클라이언트를 초기화하지 못했습니다: {exc}")
        sys.exit(1)

    print("Hello, Patrick! work-files 문서를 바탕으로 답변해 드립니다.")
    print("종료하려면 '종료', 'exit', 'quit' 중 하나를 입력하세요.\n")

    today_schedule = load_today_schedule()
    if today_schedule is None:
        print("오늘 날짜의 일정 파일이 없습니다.")
    else:
        print("[오늘의 일정]")
        print(today_schedule.strip())
    print()

    messages = []

    while True:
        try:
            question = input("질문> ").replace("﻿", "").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n종료합니다.")
            break

        if not question:
            continue
        if question.lower() in {"종료", "exit", "quit"}:
            print("종료합니다.")
            break

        if "검색" in question:
            keyword = question.replace("검색", "").strip()
            for suffix in ("해줘", "보여줘", "줘", ":"):
                if keyword.endswith(suffix):
                    keyword = keyword[: -len(suffix)].strip()
            print(f"\n[검색 결과: '{keyword}']")
            print(search_documents(keyword))
            print()
            continue

        date_match = DATE_PATTERN.search(question)
        if date_match and "일정" in question:
            date_str = date_match.group(0)
            schedule = load_schedule_file(date_str)
            if schedule is None:
                print("\n그 날짜의 일정 파일이 없습니다.\n")
            else:
                print(f"\n[{date_str} 일정]")
                print(schedule.strip())
                print()
            continue

        if "회의" in question and ("할 일" in question or "할일" in question):
            print("\n[회의록 할 일 목록]")
            print(list_meeting_action_items(client))
            print()
            continue

        if "보고서" in question:
            print("\n[보고서 기반 답변]")
            print(answer_from_reports(client, question))
            print()
            continue

        if "오늘" in question and "일정" in question and "요약" in question:
            print("\n[오늘 일정 3줄 요약]")
            print(summarize_today_schedule(client))
            print()
            continue

        if "오늘" in question and "일정" in question:
            today_schedule = load_today_schedule()
            if today_schedule is None:
                print("\n오늘 날짜의 일정 파일이 없습니다.\n")
            else:
                print("\n[오늘의 일정]")
                print(today_schedule.strip())
                print()
            continue

        messages.append({"role": "user", "content": question})

        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=system_prompt,
                messages=messages,
            )
        except anthropic.APIError as exc:
            print(f"[오류] 답변을 가져오지 못했습니다: {exc}")
            messages.pop()
            continue

        answer_parts = [block.text for block in response.content if block.type == "text"]
        answer = "\n".join(answer_parts).strip()
        print(f"\n{answer}\n")

        messages.append({"role": "assistant", "content": response.content})


if __name__ == "__main__":
    main()
