from datetime import date

import pytest

from job_tracker import db


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def test_add_and_list(conn):
    a = db.add_application(conn, "카카오", "백엔드", deadline="2026-12-20")
    assert a["status"] == "관심"
    assert a["applied_at"] is None
    assert [r["company"] for r in db.list_applications(conn)] == ["카카오"]


def test_add_with_applied_status_sets_applied_at(conn):
    a = db.add_application(conn, "네이버", "서버", status="지원")
    assert a["applied_at"] == date.today().isoformat()


def test_duplicate_rejected(conn):
    db.add_application(conn, "카카오", "백엔드")
    with pytest.raises(db.TrackerError, match="이미 등록"):
        db.add_application(conn, "카카오", "백엔드")


def test_invalid_inputs(conn):
    with pytest.raises(db.TrackerError):
        db.add_application(conn, "  ", "백엔드")
    with pytest.raises(db.TrackerError):
        db.add_application(conn, "A", "B", status="합격?")
    with pytest.raises(db.TrackerError, match="YYYY-MM-DD"):
        db.add_application(conn, "A", "B", deadline="12/20")


def test_update_status_records_history(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    u = db.update_status(conn, a["id"], "지원")
    assert u["status"] == "지원"
    assert u["applied_at"] == date.today().isoformat()
    db.update_status(conn, a["id"], "서류통과", note="서류 합격 메일")
    hist = db.history(conn, a["id"])
    assert [h["status"] for h in hist] == ["관심", "지원", "서류통과"]
    assert hist[-1]["note"] == "서류 합격 메일"


def test_update_status_errors(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    with pytest.raises(db.TrackerError, match="없습니다"):
        db.update_status(conn, 999, "지원")
    with pytest.raises(db.TrackerError, match="이미"):
        db.update_status(conn, a["id"], "관심")


def test_list_filters_and_order(conn):
    db.add_application(conn, "A", "x", deadline="2026-12-30")
    db.add_application(conn, "B", "x", deadline="2026-12-10")
    db.add_application(conn, "C", "x")  # 마감일 없음 -> 맨 뒤
    d = db.add_application(conn, "D", "x", status="지원")
    db.update_status(conn, d["id"], "탈락")
    assert [r["company"] for r in db.list_applications(conn)] == ["B", "A", "C", "D"]
    assert [r["company"] for r in db.list_applications(conn, active_only=True)] == ["B", "A", "C"]
    assert [r["company"] for r in db.list_applications(conn, status="탈락")] == ["D"]
    assert [r["company"] for r in db.list_applications(conn, company="B")] == ["B"]


def test_events_and_upcoming(conn):
    a = db.add_application(conn, "카카오", "백엔드", deadline="2026-12-06")
    b = db.add_application(conn, "네이버", "서버", status="지원")
    db.add_event(conn, b["id"], "코테", "2026-12-08 14:00", "프로그래머스")
    db.add_event(conn, b["id"], "면접", "2026-12-30")  # 범위 밖
    up = db.upcoming(conn, days=7, today=date(2026, 12, 4))
    assert [d["id"] for d in up["deadlines"]] == [a["id"]]
    assert [e["kind"] for e in up["events"]] == ["코테"]


def test_upcoming_includes_last_day_with_time(conn):
    a = db.add_application(conn, "A", "x", status="지원")
    db.add_event(conn, a["id"], "면접", "2026-12-11 15:00")
    up = db.upcoming(conn, days=7, today=date(2026, 12, 4))
    assert len(up["events"]) == 1


def test_upcoming_excludes_deadline_of_already_applied(conn):
    db.add_application(conn, "A", "x", deadline="2026-12-05", status="지원")
    assert db.upcoming(conn, days=7, today=date(2026, 12, 4))["deadlines"] == []


def test_event_validation(conn):
    a = db.add_application(conn, "A", "x")
    with pytest.raises(db.TrackerError):
        db.add_event(conn, a["id"], "파티", "2026-12-08")
    with pytest.raises(db.TrackerError):
        db.add_event(conn, a["id"], "면접", "내일")
    with pytest.raises(db.TrackerError):
        db.add_event(conn, 999, "면접", "2026-12-08")


def test_summary(conn):
    db.add_application(conn, "A", "x")
    db.add_application(conn, "B", "x", status="면접")
    s = db.summary(conn)
    assert s["total"] == 2
    assert s["by_status"]["관심"] == 1 and s["by_status"]["면접"] == 1
    assert s["by_status"]["탈락"] == 0


# --- applied_at (이미 지원한 건을 뒤늦게 등록) ---------------------------------


def test_add_with_explicit_applied_at(conn):
    a = db.add_application(conn, "샘플컴퍼니", "백엔드 엔지니어", status="탈락", applied_at="2025-03-14")
    assert a["applied_at"] == "2025-03-14"  # 오늘이 아니라 실제 지원일
    assert a["status"] == "탈락"


def test_applied_at_defaults_to_today_when_omitted(conn):
    assert db.add_application(conn, "A", "x", status="지원")["applied_at"] == date.today().isoformat()
    assert db.add_application(conn, "B", "x")["applied_at"] is None  # 관심은 지원일 없음


def test_applied_at_validation(conn):
    with pytest.raises(db.TrackerError, match="YYYY-MM-DD"):
        db.add_application(conn, "A", "x", status="지원", applied_at="25.10.09")
    with pytest.raises(db.TrackerError, match="관심"):
        db.add_application(conn, "A", "x", status="관심", applied_at="2025-10-09")
    with pytest.raises(db.TrackerError, match="오늘 이후"):
        db.add_application(conn, "A", "x", status="지원", applied_at="2999-01-01")


def test_applied_at_is_kept_when_status_changes_later(conn):
    a = db.add_application(conn, "A", "x", status="지원", applied_at="2025-10-09")
    u = db.update_status(conn, a["id"], "탈락")
    assert u["applied_at"] == "2025-10-09"  # 상태 변경이 지원일을 덮어쓰지 않는다
