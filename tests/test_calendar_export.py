import asyncio
from datetime import date, datetime, timezone

import pytest

from job_tracker import calendar_export, db, server

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def unfold(text: str) -> list[str]:
    assert text.endswith("\r\n")
    return text.replace("\r\n ", "").split("\r\n")[:-1]


def export(conn, tmp_path, name="out.ics"):
    result = calendar_export.export(conn, tmp_path / name, today=TODAY, now=NOW)
    return result, (tmp_path / name).read_bytes().decode("utf-8")


def vevents(lines):
    events, cur = [], None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            cur = []
        elif ln == "END:VEVENT":
            events.append(cur)
            cur = None
        elif cur is not None:
            cur.append(ln)
    return events


def test_exports_deadline_and_events(conn, tmp_path):
    a = db.add_application(conn, "카카오", "백엔드", url="https://example.com/1", deadline="2026-12-20", memo="메모")
    b = db.add_application(conn, "네이버", "서버", status="지원", applied_at="2026-12-01")
    db.add_event(conn, b["id"], "코테", "2026-12-08 14:00", "프로그래머스")
    db.add_event(conn, b["id"], "면접", "2026-12-15")  # 시각 없음 -> 종일
    result, text = export(conn, tmp_path)
    assert (result["deadlines"], result["events"]) == (1, 2)
    lines = unfold(text)
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR" and "VERSION:2.0" in lines
    assert "TZID:Asia/Seoul" in lines  # 시각 일정이 쓰는 시간대 정의
    evs = {next(x for x in e if x.startswith("UID:")): e for e in vevents(lines)}
    dl = evs[f"UID:job-tracker-deadline-{a['id']}@job-tracker"]
    assert "DTSTART;VALUE=DATE:20261220" in dl and "DTEND;VALUE=DATE:20261221" in dl  # 종일 일정은 끝이 다음 날
    assert "SUMMARY:[마감] 카카오 - 백엔드" in dl
    assert any("https://example.com/1" in x and "메모" in x for x in dl if x.startswith("DESCRIPTION:"))
    timed = next(e for k, e in evs.items() if k.startswith("UID:job-tracker-event-") and any("코테" in x for x in e))
    assert "DTSTART;TZID=Asia/Seoul:20261208T140000" in timed and "DTEND;TZID=Asia/Seoul:20261208T150000" in timed
    assert any("프로그래머스" in x for x in timed if x.startswith("DESCRIPTION:"))
    allday = next(e for e in evs.values() if "SUMMARY:[면접] 네이버 - 서버" in e)
    assert "DTSTART;VALUE=DATE:20261215" in allday
    assert [i["date"] for i in result["items"]] == ["2026-12-08 14:00", "2026-12-15", "2026-12-20"]  # 날짜순


def test_only_relevant_items_are_exported(conn, tmp_path):
    db.add_application(conn, "지난마감", "x", deadline="2026-12-03")  # 이미 지남
    db.add_application(conn, "오늘마감", "x", deadline="2026-12-04")  # 오늘은 포함
    db.add_application(conn, "마감없음", "x")
    applied = db.add_application(conn, "지원함", "x", deadline="2026-12-10", status="지원", applied_at="2026-12-01")
    out = db.add_application(conn, "탈락함", "x", status="지원", applied_at="2026-12-01")
    db.add_event(conn, out["id"], "면접", "2026-12-10 10:00")
    db.update_status(conn, out["id"], "탈락")
    db.add_event(conn, applied["id"], "면접", "2026-12-03 10:00")  # 지난 일정
    db.add_event(conn, applied["id"], "면접", "2026-12-04 09:00")  # 오늘 일정은 포함
    result, text = export(conn, tmp_path)
    assert result["deadlines"] == 1 and "오늘마감" in text  # 마감은 '관심' 건만, 오늘 이후만
    assert "지난마감" not in text and "지원함 - x" in text  # 지원함은 일정 때문에만 등장
    assert result["events"] == 1  # 오늘 일정 하나만. 지난 일정과 탈락한 건의 일정은 빠진다
    assert "탈락함" not in text


def test_text_is_escaped_and_cannot_inject_properties(conn, tmp_path):
    evil = "회사\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:가짜"
    db.add_application(conn, evil, "직무, 하나; 둘\\셋", deadline="2026-12-20", memo="줄1\n줄2\r\nATTENDEE:mailto:x@example.com")
    _, text = export(conn, tmp_path)
    lines = unfold(text)
    assert lines.count("BEGIN:VEVENT") == 1 and lines.count("END:VEVENT") == 1  # 끼워 넣은 이벤트가 없다
    assert not any(x.startswith(("ATTENDEE", "SUMMARY:가짜")) for x in lines)  # 줄바꿈이 새 속성이 되지 못한다
    summary = next(x for x in lines if x.startswith("SUMMARY:"))
    assert "\\," in summary and "\\;" in summary and "\\\\" in summary  # 쉼표, 세미콜론, 역슬래시 이스케이프
    assert "\r" not in summary and "\n" not in summary


def test_lines_are_folded_to_75_octets_without_breaking_characters(conn, tmp_path):
    long_pos = ("한글로 된 아주 긴 직무 이름 " * 12).strip()  # DB가 앞뒤 공백을 지운다
    db.add_application(conn, "회사", long_pos, deadline="2026-12-20", memo="메모 " * 60)
    _, text = export(conn, tmp_path)
    for physical in text.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75
    assert f"SUMMARY:[마감] 회사 - {long_pos}".replace(",", "\\,") in unfold(text)  # 접었다 펴면 원래대로
    text.encode("utf-8").decode("utf-8")  # 글자 중간에서 잘리지 않았다


def test_uids_are_stable_and_reexport_is_identical(conn, tmp_path):
    db.add_application(conn, "카카오", "백엔드", deadline="2026-12-20")
    _, first = export(conn, tmp_path)
    _, second = export(conn, tmp_path)
    assert first == second  # 같은 UID라 캘린더에서 다시 가져와도 중복되지 않는다
    assert "UID:job-tracker-deadline-1@job-tracker" in first


def test_crlf_line_endings_and_no_tmp_file_left(conn, tmp_path):
    db.add_application(conn, "카카오", "백엔드", deadline="2026-12-20")
    export(conn, tmp_path)
    raw = (tmp_path / "out.ics").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")  # 모든 줄바꿈이 CRLF
    assert [p.name for p in tmp_path.iterdir()] == ["out.ics"]  # 임시 파일이 남지 않는다


def test_empty_tracker_gives_valid_empty_calendar(conn, tmp_path):
    result, text = export(conn, tmp_path)
    assert (result["deadlines"], result["events"], result["items"]) == (0, 0, [])
    lines = unfold(text)
    assert lines[0] == "BEGIN:VCALENDAR" and "BEGIN:VEVENT" not in lines


def test_export_creates_parent_dir_and_replaces_old_file(conn, tmp_path):
    target = tmp_path / "sub" / "dir" / "cal.ics"
    target.parent.mkdir(parents=True)
    target.write_text("오래된 내용", encoding="utf-8")  # 인코딩을 안 쓰면 OS 기본값(cp1252 등)에서 한글이 깨진다
    calendar_export.export(conn, target, today=TODAY, now=NOW)
    assert target.read_text(encoding="utf-8").startswith("BEGIN:VCALENDAR")


def test_default_path_follows_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_TRACKER_ICS", str(tmp_path / "x.ics"))
    assert calendar_export.default_export_path() == tmp_path / "x.ics"
    monkeypatch.delenv("JOB_TRACKER_ICS")
    assert calendar_export.default_export_path().name == "job-tracker.ics"


def test_export_does_not_modify_database(conn, tmp_path):
    db.add_application(conn, "카카오", "백엔드", deadline="2026-12-20")
    before = [dict(r) for r in conn.execute("SELECT * FROM applications")]
    export(conn, tmp_path)
    assert [dict(r) for r in conn.execute("SELECT * FROM applications")] == before


def test_export_calendar_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    ics = tmp_path / "exports" / "job-tracker.ics"
    monkeypatch.setenv("JOB_TRACKER_ICS", str(ics))
    server.add_application("카카오", "백엔드", deadline="2999-12-20")
    from test_server import _in_new_thread

    result = _in_new_thread(server.export_calendar)  # 유휴 뒤 다른 스레드에서도 동작
    assert result["deadlines"] == 1 and result["path"] == str(ics) and ics.exists()
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["export_calendar"]
    assert tool.input_schema.get("properties", {}) == {}  # 저장 경로를 호출자가 정할 수 없다
    assert tool.annotations.read_only_hint is False and tool.annotations.destructive_hint is False
