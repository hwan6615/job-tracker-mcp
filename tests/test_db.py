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


# --- update_application / delete_application ---------------------------------


def test_update_application_partial(conn):
    a = db.add_application(conn, "카카오", "백엔드", url="https://a", deadline="2026-12-20", memo="메모")
    u = db.update_application(conn, a["id"], position="서버 개발자", memo="새 메모")
    assert u["position"] == "서버 개발자" and u["memo"] == "새 메모"
    assert u["company"] == "카카오" and u["url"] == "https://a" and u["deadline"] == "2026-12-20"  # 안 준 값은 그대로
    assert u["updated_at"] >= a["updated_at"]


def test_update_application_empty_string_clears(conn):
    a = db.add_application(conn, "카카오", "백엔드", url="https://a", deadline="2026-12-20", memo="메모")
    u = db.update_application(conn, a["id"], url="", deadline="", memo="  ")
    assert u["url"] is None and u["deadline"] is None and u["memo"] is None


def test_update_application_cannot_change_status(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    with pytest.raises(TypeError):  # status 인자 자체가 없다. 상태는 update_status로만 바꾼다
        db.update_application(conn, a["id"], status="지원")


def test_update_application_validation(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    with pytest.raises(db.TrackerError, match="변경할 값이 없습니다"):
        db.update_application(conn, a["id"])
    with pytest.raises(db.TrackerError, match="비울 수 없습니다"):
        db.update_application(conn, a["id"], company="  ")
    with pytest.raises(db.TrackerError, match="YYYY-MM-DD"):
        db.update_application(conn, a["id"], deadline="12/20")
    with pytest.raises(db.TrackerError, match="없습니다"):
        db.update_application(conn, 999, memo="x")


def test_update_application_unique_conflict(conn):
    db.add_application(conn, "카카오", "백엔드")
    b = db.add_application(conn, "카카오", "서버")
    with pytest.raises(db.TrackerError, match="이미 등록"):
        db.update_application(conn, b["id"], position="백엔드")
    assert db.list_applications(conn, company="카카오")[1]["position"] == "서버"  # 실패하면 바뀌지 않는다


def test_update_application_applied_at_rules(conn):
    interest = db.add_application(conn, "A", "x")  # 관심
    applied = db.add_application(conn, "B", "x", status="지원", applied_at="2026-11-01")
    with pytest.raises(db.TrackerError, match="관심"):
        db.update_application(conn, interest["id"], applied_at="2026-11-01")
    with pytest.raises(db.TrackerError, match="비울 수 없습니다"):
        db.update_application(conn, applied["id"], applied_at="")
    with pytest.raises(db.TrackerError, match="오늘 이후"):
        db.update_application(conn, applied["id"], applied_at="2999-01-01")
    assert db.update_application(conn, applied["id"], applied_at="2026-10-05")["applied_at"] == "2026-10-05"
    assert db.update_application(conn, interest["id"], applied_at="")["applied_at"] is None  # 관심의 빈 지원일은 그대로 OK


def test_update_application_does_not_touch_other_rows(conn):
    a = db.add_application(conn, "A", "x")
    b = db.add_application(conn, "B", "y", memo="그대로")
    db.update_application(conn, a["id"], memo="바뀜")
    assert [r["memo"] for r in db.list_applications(conn)] == ["바뀜", "그대로"]
    assert b["memo"] == "그대로"


def test_delete_application_removes_events_and_history(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    b = db.add_application(conn, "네이버", "서버", status="지원")
    db.update_status(conn, a["id"], "지원")
    db.add_event(conn, a["id"], "코테", "2026-12-10 14:00")
    db.add_event(conn, a["id"], "면접", "2026-12-15")
    r = db.delete_application(conn, a["id"], "카카오")
    assert r["deleted"]["company"] == "카카오"
    assert r["deleted_events"] == 2 and r["deleted_status_history"] == 2  # 등록 + 지원
    assert [x["company"] for x in db.list_applications(conn)] == ["네이버"]
    # 딸린 일정/이력이 남아 있지 않다 (고아 레코드 없음)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE application_id = ?", (a["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM status_history WHERE application_id = ?", (a["id"],)).fetchone()[0] == 0
    # 다른 건의 이력은 그대로
    assert conn.execute("SELECT COUNT(*) FROM status_history WHERE application_id = ?", (b["id"],)).fetchone()[0] == 1


def test_delete_application_requires_matching_company(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    for wrong in ["네이버", "", "카카", "카카오x", "카카오 백엔드"]:
        with pytest.raises(db.TrackerError, match="삭제하지 않았습니다"):
            db.delete_application(conn, a["id"], wrong)
    assert len(db.list_applications(conn)) == 1  # 거부되면 아무것도 지워지지 않는다
    db.delete_application(conn, a["id"], "  카카오  ")  # 앞뒤 공백은 허용
    assert db.list_applications(conn) == []


def test_delete_application_not_found(conn):
    with pytest.raises(db.TrackerError, match="없습니다"):
        db.delete_application(conn, 999, "카카오")


def test_delete_then_reregister_same_company(conn):
    a = db.add_application(conn, "카카오", "백엔드")
    db.delete_application(conn, a["id"], "카카오")
    again = db.add_application(conn, "카카오", "백엔드")  # UNIQUE 충돌 없이 다시 등록 가능
    assert again["id"] > a["id"]  # AUTOINCREMENT라 삭제된 id가 재사용되지 않는다
    assert [r["company"] for r in db.list_applications(conn)] == ["카카오"]


# --- stage_stats (단계별 통과율) ---------------------------------------------


def _walk(conn, company, *statuses, applied_at="2026-10-01"):
    """첫 상태로 등록하고 나머지 상태를 차례로 거친다."""
    a = db.add_application(conn, company, "x", status=statuses[0], applied_at=applied_at if statuses[0] != "관심" else None)
    for s in statuses[1:]:
        db.update_status(conn, a["id"], s)
    return a


def _funnel_fixture(conn):
    _walk(conn, "A", "지원")  # 지원 단계에서 대기
    _walk(conn, "B", "지원", "탈락")  # 서류 탈락
    _walk(conn, "C", "지원", "서류통과", "탈락")
    _walk(conn, "D", "지원", "서류통과", "코테", "면접", "최종합격")
    _walk(conn, "E", "지원", "서류통과", "면접")  # 코테 건너뜀, 면접 대기
    _walk(conn, "F", "탈락")  # 탈락으로만 기록 -> 단계 모름
    _walk(conn, "G", "관심")  # 지원 안 함 -> 제외
    _walk(conn, "H", "지원", "서류통과", "코테", "탈락")


def test_stage_stats_funnel(conn):
    _funnel_fixture(conn)
    s = db.stage_stats(conn)
    assert (s["applied"], s["final_pass"], s["rejected"], s["pending"]) == (6, 1, 3, 2)
    assert s["rejected_unknown_stage"] == 1
    by = {x["from"]: x for x in s["stages"]}
    assert [x["from"] for x in s["stages"]] == ["지원", "서류통과", "코테", "면접"]
    assert (by["지원"]["reached"], by["지원"]["advanced"], by["지원"]["eliminated"], by["지원"]["pending"]) == (6, 4, 1, 1)
    assert by["지원"]["pass_rate"] == 0.8  # 4 / (4 + 1): 대기 중인 A는 분모에서 빠진다
    assert (by["서류통과"]["reached"], by["서류통과"]["advanced"], by["서류통과"]["eliminated"]) == (4, 3, 1)
    assert by["서류통과"]["pass_rate"] == 0.75
    assert (by["코테"]["reached"], by["코테"]["advanced"], by["코테"]["eliminated"]) == (3, 2, 1)  # E는 코테를 통과한 것으로 센다
    assert (by["면접"]["reached"], by["면접"]["advanced"], by["면접"]["pending"]) == (2, 1, 1)
    assert by["면접"]["pass_rate"] == 1.0


def test_stage_stats_stage_counts_are_consistent(conn):
    _funnel_fixture(conn)
    for x in db.stage_stats(conn)["stages"]:
        assert x["reached"] == x["advanced"] + x["eliminated"] + x["pending"]


def test_stage_stats_pending_is_not_counted_as_rejection(conn):
    _walk(conn, "A", "지원")
    _walk(conn, "B", "지원", "서류통과")
    s = db.stage_stats(conn)
    assert s["rejected"] == 0 and s["pending"] == 2
    assert s["stages"][0]["pass_rate"] == 1.0  # B만 결과가 났고 통과
    assert s["stages"][1]["pass_rate"] is None  # 결과 난 건이 없으면 비율을 만들지 않는다


def test_stage_stats_empty(conn):
    s = db.stage_stats(conn)
    assert s["applied"] == 0 and s["rejected_unknown_stage"] == 0
    assert all(x["reached"] == 0 and x["pass_rate"] is None for x in s["stages"])


def test_stage_stats_uses_highest_stage_ever_reached(conn):
    a = _walk(conn, "A", "지원", "서류통과", "코테")
    db.update_status(conn, a["id"], "서류통과")  # 정정이 아니라 그냥 되돌리면 코테에 도달했던 기록은 남는다
    db.update_status(conn, a["id"], "탈락")
    stage = {x["from"]: x for x in db.stage_stats(conn)["stages"]}
    assert stage["코테"]["eliminated"] == 1 and stage["서류통과"]["eliminated"] == 0


# --- 잘못 입력한 상태 바로잡기 (update_status correction=True) ----------------


def _statuses(conn, app):
    return [h["status"] for h in db.history(conn, app["id"])]


def _reached(conn):
    return {x["from"]: x["reached"] for x in db.stage_stats(conn)["stages"]}


def test_correction_removes_mistaken_stage_from_stats(conn):
    a = _walk(conn, "A", "지원", "서류통과", "면접")
    u = db.update_status(conn, a["id"], "서류통과", correction=True)
    assert u["status"] == "서류통과" and _statuses(conn, a) == ["지원", "서류통과"]
    assert [c["status"] for c in u["corrected"]] == ["면접"]
    assert _reached(conn) == {"지원": 1, "서류통과": 1, "코테": 0, "면접": 0}


def test_correction_to_a_status_not_yet_in_history_keeps_the_time_of_the_mistake(conn):
    a = _walk(conn, "A", "지원", "면접")  # 서류통과인데 면접이라고 입력
    conn.execute("UPDATE status_history SET changed_at = '2026-10-05T09:00:00' WHERE status = '면접'")
    db.update_status(conn, a["id"], "서류통과", correction=True)
    last = db.history(conn, a["id"])[-1]
    assert (last["status"], last["note"], last["changed_at"]) == ("서류통과", "정정", "2026-10-05T09:00:00")
    assert _reached(conn)["코테"] == 0


def test_correction_after_plain_rollback_removes_the_leftover_stage(conn):
    """이미 그냥 되돌려 놓은 건(현재 상태는 맞고 이력만 틀림)도 고칠 수 있다."""
    a = _walk(conn, "A", "지원", "서류통과", "면접", "서류통과")
    db.update_status(conn, a["id"], "서류통과", correction=True)
    assert _statuses(conn, a) == ["지원", "서류통과", "서류통과"] and _reached(conn)["면접"] == 0


def test_correction_removes_several_mistakes_at_once(conn):
    a = _walk(conn, "A", "지원", "면접", "최종합격")
    db.update_status(conn, a["id"], "지원", correction=True)
    assert _statuses(conn, a) == ["지원"] and db.stage_stats(conn)["final_pass"] == 0


def test_correction_of_mistaken_rejection(conn):
    a = _walk(conn, "A", "지원", "서류통과", "탈락")
    db.update_status(conn, a["id"], "서류통과", correction=True)
    assert _statuses(conn, a) == ["지원", "서류통과"]
    assert db.stage_stats(conn)["rejected"] == 0


def test_correction_to_rejected_only_replaces_the_last_entry(conn):
    a = _walk(conn, "A", "지원", "서류통과", "최종합격")  # 최종합격이 아니라 탈락
    db.update_status(conn, a["id"], "탈락", correction=True)
    assert _statuses(conn, a) == ["지원", "서류통과", "탈락"]
    s = db.stage_stats(conn)
    assert s["final_pass"] == 0 and s["stages"][1]["eliminated"] == 1


def test_correction_of_registration_status_rewrites_first_entry(conn):
    a = db.add_application(conn, "A", "x", status="면접", applied_at="2026-10-01")
    conn.execute("UPDATE status_history SET changed_at = '2026-11-30T09:00:00'")
    db.update_status(conn, a["id"], "지원", correction=True)
    assert [(h["status"], h["note"], h["changed_at"]) for h in db.history(conn, a["id"])] == [("지원", "등록", "2026-11-30T09:00:00")]
    assert _reached(conn)["서류통과"] == 0
    # 첫 이력은 여전히 '등록'이라 새 소식으로 세지 않는다
    assert db.stale_applications(conn, 30, today=date(2026, 12, 5))["stale"][0]["last_activity"] == "2026-10-01"


def test_correction_back_to_interest_clears_applied_date(conn):
    a = _walk(conn, "A", "관심", "지원", "면접")  # 지원한 적 없는데 지원, 면접으로 입력
    u = db.update_status(conn, a["id"], "관심", correction=True)
    assert u["applied_at"] is None and _statuses(conn, a) == ["관심"]
    assert db.stage_stats(conn)["applied"] == 0


def test_correction_keeps_the_known_applied_date_and_leaves_others_alone(conn):
    a = _walk(conn, "A", "지원", "면접", applied_at="2026-09-01")
    b = _walk(conn, "B", "지원", "면접")
    u = db.update_status(conn, a["id"], "지원", correction=True)
    assert u["applied_at"] == "2026-09-01"
    assert _statuses(conn, b) == ["지원", "면접"]


def test_correction_with_nothing_to_fix_is_an_error_and_changes_nothing(conn):
    a = _walk(conn, "A", "지원", "서류통과")
    with pytest.raises(db.TrackerError, match="바로잡을 기록이 없습니다"):
        db.update_status(conn, a["id"], "서류통과", correction=True)
    assert _statuses(conn, a) == ["지원", "서류통과"]


def test_stage_stats_since_filters_by_applied_at(conn):
    _walk(conn, "OLD", "지원", "탈락", applied_at="2025-10-01")
    _walk(conn, "NEW1", "지원", "서류통과", applied_at="2026-10-01")
    _walk(conn, "NEW2", "지원", "탈락", applied_at="2026-10-02")
    assert db.stage_stats(conn)["applied"] == 3
    s = db.stage_stats(conn, since="2026-01-01")
    assert s["applied"] == 2 and s["since"] == "2026-01-01"
    assert s["rejected"] == 1
    with pytest.raises(db.TrackerError, match="YYYY-MM-DD"):
        db.stage_stats(conn, since="작년")


def test_stage_stats_does_not_modify_data(conn):
    _funnel_fixture(conn)
    before = [dict(r) for r in conn.execute("SELECT * FROM applications ORDER BY id")]
    db.stage_stats(conn)
    assert [dict(r) for r in conn.execute("SELECT * FROM applications ORDER BY id")] == before


def test_stage_stats_excludes_application_moved_back_to_interest(conn):
    _walk(conn, "A", "지원", "관심")  # 지원했다가 다시 관심으로 돌린 건은 지원한 건으로 세지 않는다
    s = db.stage_stats(conn)
    assert s["applied"] == 0 and s["stages"][0]["reached"] == 0


# --- stale_applications (오래 소식 없는 건) -----------------------------------

NOW = date(2026, 12, 5)


def _stale(conn, days=30):
    return db.stale_applications(conn, days, today=NOW)


def _waiting(conn, company, *statuses, applied_at):
    """_walk와 같지만 상태 이력 시각을 지원일로 되돌린다(update_status가 실제 현재 시각을 남겨서
    테스트가 실행 날짜에 따라 달라지는 것을 막는다)."""
    a = _walk(conn, company, *statuses, applied_at=applied_at)
    conn.execute("UPDATE status_history SET changed_at = ? WHERE application_id = ?", (applied_at + "T09:00:00", a["id"]))
    return a


def test_stale_lists_only_waiting_applications_oldest_first(conn):
    _waiting(conn, "오래", "지원", applied_at="2026-09-01")  # 95일
    _waiting(conn, "더오래", "지원", "서류통과", applied_at="2026-08-01")  # 126일
    _waiting(conn, "최근", "지원", applied_at="2026-11-20")  # 15일
    old_interest = _walk(conn, "관심", "관심")
    conn.execute("UPDATE applications SET created_at = '2026-01-01T09:00:00' WHERE id = ?", (old_interest["id"],))  # 오래 둔 관심 건
    _waiting(conn, "탈락", "지원", "탈락", applied_at="2026-01-01")
    _waiting(conn, "합격", "지원", "최종합격", applied_at="2026-01-01")
    r = _stale(conn)
    assert [x["company"] for x in r["stale"]] == ["더오래", "오래"]  # 오래된 순, 관심/종료/최근은 제외
    assert r["count"] == 2 and r["days"] == 30 and r["today"] == "2026-12-05"
    first = r["stale"][0]
    assert (first["status"], first["days_idle"], first["last_activity"]) == ("서류통과", 126, "2026-08-01")


def test_stale_threshold_is_exclusive(conn):
    _waiting(conn, "딱30일", "지원", applied_at="2026-11-05")  # 정확히 30일
    _waiting(conn, "31일", "지원", applied_at="2026-11-04")
    assert [x["company"] for x in _stale(conn, 30)["stale"]] == ["31일"]
    assert {x["company"] for x in _stale(conn, 29)["stale"]} == {"딱30일", "31일"}


def test_stale_ignores_creation_history_timestamp(conn):
    """과거 건을 가져오면 첫 이력 시각이 가져온 시점이다. 그게 마지막 움직임이 되면 안 된다."""
    a = _waiting(conn, "가져옴", "지원", applied_at="2026-09-01")
    conn.execute("UPDATE status_history SET changed_at = '2026-12-04T19:58:02' WHERE application_id = ?", (a["id"],))
    r = _stale(conn)["stale"]
    assert len(r) == 1 and r[0]["last_activity"] == "2026-09-01" and r[0]["last_activity_source"] == "지원일"


def test_stale_status_change_after_registration_counts(conn):
    a = _waiting(conn, "진행", "지원", "서류통과", applied_at="2026-09-01")
    conn.execute(
        "UPDATE status_history SET changed_at = '2026-11-28T10:00:00' WHERE application_id = ? AND status = '서류통과'",
        (a["id"],),
    )
    assert _stale(conn)["stale"] == []  # 7일 전에 서류통과로 바뀜
    r = _stale(conn, 5)["stale"]
    assert r[0]["last_activity"] == "2026-11-28" and r[0]["last_activity_source"] == "상태 변경"


def test_stale_past_event_counts_and_future_event_excludes(conn):
    a = _waiting(conn, "면접본", "지원", "면접", applied_at="2026-09-01")
    db.add_event(conn, a["id"], "면접", "2026-11-25 14:00")  # 10일 전에 봤다
    b = _waiting(conn, "면접예정", "지원", "면접", applied_at="2026-09-01")
    db.add_event(conn, b["id"], "면접", "2026-12-10")  # 앞으로 잡힌 일정
    c = _waiting(conn, "오늘일정", "지원", applied_at="2026-09-01")
    db.add_event(conn, c["id"], "코테", "2026-12-05 10:00")  # 오늘은 아직 지난 게 아니다
    assert _stale(conn)["stale"] == []
    r = _stale(conn, 5)["stale"]
    assert [x["company"] for x in r] == ["면접본"] and r[0]["last_activity_source"] == "일정"


def test_stale_falls_back_to_created_at_without_applied_at(conn):
    a = _walk(conn, "지원일없음", "지원")
    conn.execute("UPDATE applications SET applied_at = NULL, created_at = '2026-09-01T09:00:00' WHERE id = ?", (a["id"],))
    r = _stale(conn)["stale"]
    assert r[0]["last_activity"] == "2026-09-01" and r[0]["applied_at"] is None


def test_stale_validates_days_and_does_not_modify_data(conn):
    _waiting(conn, "오래", "지원", applied_at="2026-09-01")
    with pytest.raises(db.TrackerError, match="days"):
        db.stale_applications(conn, -1, today=NOW)
    before = [dict(r) for r in conn.execute("SELECT * FROM applications")]
    history = conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0]
    _stale(conn)
    assert [dict(r) for r in conn.execute("SELECT * FROM applications")] == before
    assert conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0] == history


def test_stale_empty(conn):
    assert _stale(conn) == {"today": "2026-12-05", "days": 30, "count": 0, "stale": []}


# --- stage_stats(group_by="month") (월별 통계) ---------------------------------


def _month_fixture(conn):
    _walk(conn, "A", "지원", "탈락", applied_at="2026-09-30")  # 9월, 서류 탈락
    _walk(conn, "B", "지원", "서류통과", applied_at="2026-09-05")  # 9월, 코테 대기
    _walk(conn, "C", "지원", applied_at="2026-10-01")  # 10월, 서류 대기(월 경계)
    _walk(conn, "D", "지원", "서류통과", "코테", "면접", "최종합격", applied_at="2026-10-20")
    _walk(conn, "E", "탈락", applied_at="2026-11-02")  # 11월, 단계를 모르는 탈락
    _walk(conn, "F", "관심")  # 지원 안 함 -> 제외


def _by_month(result):
    return {m["month"]: m for m in result["months"]}


def test_stage_stats_group_by_month(conn):
    _month_fixture(conn)
    r = db.stage_stats(conn, group_by="month")
    assert r["group_by"] == "month" and r["since"] is None
    assert [m["month"] for m in r["months"]] == ["2026-09", "2026-10", "2026-11"]  # 오래된 달부터
    sep, octo, nov = r["months"]
    assert (sep["applied"], sep["rejected"], sep["pending"], sep["final_pass"]) == (2, 1, 1, 0)
    assert (sep["stages"][0]["advanced"], sep["stages"][0]["eliminated"], sep["stages"][0]["pass_rate"]) == (1, 1, 0.5)
    assert (octo["applied"], octo["final_pass"], octo["pending"]) == (2, 1, 1)
    assert (octo["stages"][0]["pending"], octo["stages"][0]["pass_rate"]) == (1, 1.0)  # 서류 대기 1건은 분모에서 빠진다
    assert (nov["applied"], nov["rejected_unknown_stage"]) == (0, 1)  # 단계를 모르는 탈락은 따로 센다
    assert nov["stages"][0]["pass_rate"] is None


def test_stage_stats_months_add_up_to_overall(conn):
    _month_fixture(conn)
    total = db.stage_stats(conn)
    months = db.stage_stats(conn, group_by="month")["months"]
    for key in ("applied", "final_pass", "rejected", "pending", "rejected_unknown_stage"):
        assert sum(m[key] for m in months) == total[key], key
    for i, stage in enumerate(total["stages"]):
        for key in ("reached", "advanced", "eliminated", "pending"):
            assert sum(m["stages"][i][key] for m in months) == stage[key], (stage["from"], key)


def test_stage_stats_group_by_month_respects_since_and_empty(conn):
    assert db.stage_stats(conn, group_by="month")["months"] == []
    _month_fixture(conn)
    r = db.stage_stats(conn, since="2026-10-01", group_by="month")
    assert [m["month"] for m in r["months"]] == ["2026-10", "2026-11"] and r["since"] == "2026-10-01"


def test_stage_stats_group_by_month_puts_undated_last(conn):
    _month_fixture(conn)
    a = _walk(conn, "G", "지원", applied_at="2026-09-10")
    conn.execute("UPDATE applications SET applied_at = NULL WHERE id = ?", (a["id"],))
    months = [m["month"] for m in db.stage_stats(conn, group_by="month")["months"]]
    assert months == ["2026-09", "2026-10", "2026-11", None]


def test_stage_stats_rejects_unknown_group_by_and_default_shape_unchanged(conn):
    with pytest.raises(db.TrackerError, match="month"):
        db.stage_stats(conn, group_by="week")
    plain = db.stage_stats(conn)
    assert "months" not in plain and "group_by" not in plain
    assert set(plain) == {"since", "applied", "final_pass", "rejected", "pending", "rejected_unknown_stage", "stages"}


def test_stage_stats_group_by_month_does_not_modify_data(conn):
    _month_fixture(conn)
    before = [dict(r) for r in conn.execute("SELECT * FROM applications")]
    history = [dict(r) for r in conn.execute("SELECT * FROM status_history")]
    db.stage_stats(conn, group_by="month")
    assert [dict(r) for r in conn.execute("SELECT * FROM applications")] == before
    assert [dict(r) for r in conn.execute("SELECT * FROM status_history")] == history
