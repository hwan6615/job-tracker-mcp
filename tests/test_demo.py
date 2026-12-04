import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from job_tracker import db, demo, server

TODAY = date(2026, 12, 5)


@pytest.fixture
def real_home(tmp_path, monkeypatch):
    """실제 트래커 DB가 있는 것처럼 꾸민 가짜 홈. 데모가 여기를 건드리면 안 된다."""
    home = tmp_path / "home"
    (home / ".job-tracker").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.delenv("JOB_TRACKER_DB", raising=False)
    return home


def dump(path):
    conn = sqlite3.connect(str(path))
    try:
        return {
            t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
            for t in ("applications", "status_history", "events")
        }
    finally:
        conn.close()


def make(tmp_path, today=TODAY, name="demo.db"):
    target, info = demo.create(str(tmp_path / name), today=today)
    return target, info


# --- 데이터 ------------------------------------------------------------------


def test_demo_data_definition_is_consistent():
    funnel = db.FUNNEL
    for company, _position, days_ago, stages in demo.APPLICATIONS:
        path = stages.split(">")
        assert path[0] == "지원" and days_ago > 0
        assert all(s in db.STATUSES for s in path), company
        body = [s for s in path if s in funnel]
        assert [funnel.index(s) for s in body] == sorted(funnel.index(s) for s in body), company  # 단계는 앞으로만 간다
        assert "탈락" not in path[:-1] and "최종합격" not in path[:-1], company  # 끝난 건은 마지막에만
    companies = [c for c, *_ in demo.APPLICATIONS] + [c for c, *_ in demo.INTERESTS]
    assert len(companies) == len(set(companies))  # (회사, 직무)가 아니라 회사가 겹치지 않는다
    assert {c for c, *_ in demo.EVENTS} <= set(companies)


def test_build_creates_expected_funnel(tmp_path):
    target, info = make(tmp_path)
    assert info == {"applications": 36, "events": 3}
    conn = db.connect(target)
    try:
        assert db.summary(conn)["by_status"] == {
            "관심": 4, "지원": 5, "서류통과": 2, "코테": 2, "면접": 1, "최종합격": 1, "탈락": 21,
        }
        stats = db.stage_stats(conn)
        assert (stats["applied"], stats["final_pass"], stats["rejected"], stats["pending"]) == (32, 1, 21, 10)
        assert stats["rejected_unknown_stage"] == 0  # 탈락한 건도 어느 단계에서 떨어졌는지 남아 있다
        assert all(a["url"] is None or a["url"].startswith("https://example.com/") for a in db.list_applications(conn))
    finally:
        conn.close()


def test_demo_shows_deadlines_events_and_stale_applications(tmp_path):
    target, _ = make(tmp_path)
    conn = db.connect(target)
    try:
        up = db.upcoming(conn, 14, TODAY)
        assert [d["company"] for d in up["deadlines"]] == ["새봄데이터", "아침소프트", "온새미로"]
        assert [(e["kind"], e["company"]) for e in up["events"]] == [
            ("코테", "도담시스템즈"), ("면접", "누리플랫폼"), ("코테", "헬릭스컴퍼니"),
        ]
        stale = db.stale_applications(conn, 30, TODAY)
        assert [(x["company"], x["days_idle"]) for x in stale["stale"]] == [("코어링크", 74), ("트리온랩스", 45), ("퀀텀웍스", 41)]
        assert "프리즘소프트" not in {x["company"] for x in stale["stale"]}  # 28일째는 아직 기다릴 만하다
        assert "다솜랩스" not in {d["company"] for d in up["deadlines"]}  # 상시 채용은 마감이 없다
    finally:
        conn.close()


# 기준 날짜는 과거여야 한다(DB가 오늘 이후의 지원일을 거부한다). 윤일과 연말 경계를 포함한다.
@pytest.mark.parametrize("today", [date(2024, 2, 29), date(2025, 1, 31), date(2025, 12, 31), date(2026, 12, 5)])
def test_demo_looks_the_same_relative_to_any_day(tmp_path, today):
    """날짜는 오늘 기준이라 언제 만들어도 마감과 일정이 앞으로 남고, 오래 기다린 건이 같다."""
    target, _ = make(tmp_path, today=today)
    conn = db.connect(target)
    try:
        up = db.upcoming(conn, 14, today)
        assert (len(up["deadlines"]), len(up["events"])) == (3, 3)
        assert [x["company"] for x in db.stale_applications(conn, 30, today)["stale"]] == ["코어링크", "트리온랩스", "퀀텀웍스"]
        months = db.stage_stats(conn, group_by="month")["months"]
        assert sum(m["applied"] for m in months) == 32
    finally:
        conn.close()


def test_same_day_gives_identical_database(tmp_path):
    a, _ = make(tmp_path, name="a.db")
    b, _ = make(tmp_path, name="b.db")
    assert dump(a) == dump(b)  # 현재 시각에 기대지 않아서 항상 같은 내용이다
    c, _ = make(tmp_path, today=TODAY + timedelta(days=1), name="c.db")
    assert dump(c) != dump(a)


def test_history_and_timestamps_are_backdated_not_stamped_with_the_creation_time(tmp_path):
    base = date(2026, 6, 1)  # 실제 지금보다 과거라서, 만든 시각이 섞여 들어가면 바로 드러난다
    target, _ = make(tmp_path, today=base)
    data = dump(target)
    limit = base.isoformat() + "T23:59:59"
    assert data["status_history"] and all(r[-1] <= limit for r in data["status_history"])
    assert all(r[-2] <= limit and r[-1] <= limit for r in data["applications"])  # 마지막 두 열이 created_at, updated_at(관심 건 포함)


def test_demo_database_is_marked_and_a_normal_one_is_not(tmp_path):
    target, _ = make(tmp_path)
    assert demo._is_demo_db(target)
    normal = tmp_path / "normal.db"
    db.connect(normal).close()
    assert not demo._is_demo_db(normal)
    assert not demo._is_demo_db(tmp_path / "missing.db")


# --- 실제 DB 보호 ------------------------------------------------------------


def test_refuses_the_real_tracker_database_even_if_it_does_not_exist(real_home, monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="실제 트래커 DB"):
        demo.create(str(real_home / ".job-tracker" / "tracker.db"), force=True)
    assert not (real_home / ".job-tracker" / "tracker.db").exists()
    custom = tmp_path / "elsewhere" / "mine.db"
    monkeypatch.setenv("JOB_TRACKER_DB", str(custom))  # JOB_TRACKER_DB가 가리키는 파일도 실제 DB다
    with pytest.raises(ValueError, match="실제 트래커 DB"):
        demo.create(str(custom), force=True)
    assert not custom.exists()
    with pytest.raises(ValueError, match="실제 트래커 DB"):  # 환경변수가 다른 곳을 가리켜도 홈의 기본 DB는 계속 보호한다
        demo.create(str(real_home / ".job-tracker" / "tracker.db"), force=True)
    assert not (real_home / ".job-tracker" / "tracker.db").exists()


def test_refuses_real_database_given_through_a_different_spelling(real_home):
    sneaky = real_home / ".job-tracker" / ".." / ".job-tracker" / "tracker.db"
    with pytest.raises(ValueError, match="실제 트래커 DB"):
        demo.create(str(sneaky), force=True)


def test_does_not_overwrite_existing_files_without_force(tmp_path):
    target, _ = make(tmp_path)
    before = target.read_bytes()
    with pytest.raises(ValueError, match="--force"):
        demo.create(str(target))
    assert target.read_bytes() == before


def test_force_overwrites_only_demo_databases(tmp_path):
    target, _ = make(tmp_path)
    conn = db.connect(target)
    db.add_application(conn, "내가 추가한 건", "x")
    conn.close()
    demo.create(str(target), force=True, today=TODAY)
    conn = db.connect(target)
    try:
        assert "내가 추가한 건" not in {a["company"] for a in db.list_applications(conn)}  # 데모 DB는 새로 만든다
    finally:
        conn.close()

    real_looking = tmp_path / "mine.db"
    conn = db.connect(real_looking)
    db.add_application(conn, "실제 지원 건", "x")
    conn.close()
    before = real_looking.read_bytes()
    with pytest.raises(ValueError, match="데모가 만든 DB가 아니라서"):
        demo.create(str(real_looking), force=True)
    assert real_looking.read_bytes() == before  # --force여도 데모가 아니면 그대로

    junk = tmp_path / "notes.db"
    junk.write_bytes(b"not a database" * 20)
    with pytest.raises(ValueError, match="데모가 만든 DB가 아니라서"):
        demo.create(str(junk), force=True)
    assert junk.read_bytes() == b"not a database" * 20


def test_failed_build_keeps_the_existing_file_and_leaves_no_tmp(tmp_path, monkeypatch):
    target, _ = make(tmp_path)
    before = target.read_bytes()

    def boom(path, today=None):
        Path(path).write_bytes(b"half written")
        raise RuntimeError("중간에 실패")

    monkeypatch.setattr(demo, "build", boom)
    with pytest.raises(RuntimeError):
        demo.create(str(target), force=True)
    assert target.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["demo.db"]  # 임시 파일이 남지 않는다


def test_default_target_is_in_the_current_directory(tmp_path, monkeypatch, real_home):
    monkeypatch.chdir(tmp_path)
    # Windows 러너는 임시 폴더가 짧은 이름(8.3)으로도 보여서 resolve해서 비교한다
    assert demo.resolve_target(None, False).resolve() == (tmp_path / demo.DEFAULT_NAME).resolve()


# --- 명령줄 ------------------------------------------------------------------


def test_cli_prints_the_dashboard_and_connection_hint(tmp_path, capsys, real_home):
    target = tmp_path / "d.db"
    demo.main(["--db", str(target), "--today", "2026-06-01"])  # 실제 오늘이 아닌 날짜로 줘서 --today가 쓰이는지 본다
    out = capsys.readouterr().out
    assert "오늘(2026-06-01) 기준" in out
    for section in ("[현황]", "[단계별 통과율]", "[앞으로 14일 마감과 일정]", "[30일 넘게 소식 없는 건] 3건", "[Claude에 연결해서 물어보기]"):
        assert section in out, section
    assert "가상의 회사 36곳" in out and "실제 트래커 DB는 건드리지 않았습니다" in out
    assert "코어링크" in out and "지원 → 서류통과: 통과 15 · 탈락 12 · 대기 5 (통과율 56%)" in out
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("claude mcp add"))
    # --env는 값을 여러 개 받아서 서버 이름이 바로 뒤에 오면 값으로 읽힌다. 사이에 --transport stdio가 있어야 한다.
    assert line.index("--env") < line.index("--transport stdio") < line.index("job-tracker-demo") < line.index(" -- ")
    assert f'JOB_TRACKER_DB="{target.resolve().as_posix()}"' in line  # 복사해서 바로 쓸 수 있는 절대 경로
    assert "\\" not in line  # 셸마다 백슬래시를 다르게 읽어서 슬래시 경로로 안내한다
    assert "claude mcp remove job-tracker-demo" in out
    # 마지막 줄을 복사하다 remove를 실행해 버린 실수가 있었다: 줄이 claude mcp로 시작하는 건 연결(add) 한 줄뿐이어야 하고,
    # 정리(remove) 명령은 "지금은 실행하지 마세요"라는 설명 뒤에 나와야 한다.
    assert [ln for ln in out.splitlines() if ln.strip().startswith("claude mcp")] == [line]
    remove_line = next(ln for ln in out.splitlines() if "claude mcp remove" in ln)
    assert out.index(line) < out.index(remove_line) and "지금은 실행하지 마세요" in remove_line
    assert "한 줄을 통째로 복사" in out


def test_cli_errors_are_clean_exits(tmp_path, capsys, real_home):
    target = tmp_path / "d.db"
    demo.main(["--db", str(target)])
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        demo.main(["--db", str(target)])
    assert e.value.code == 2 and "--force" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        demo.main(["--db", str(tmp_path / "x.db"), "--today", "어제"])
    assert e.value.code == 2 and not (tmp_path / "x.db").exists()
    with pytest.raises(SystemExit) as e:
        demo.main(["--db", str(tmp_path / "y.db"), "--today", "2999-01-01"])  # DB가 미래의 지원일을 거부한다
    assert e.value.code == 2 and [p.name for p in tmp_path.iterdir() if p.name.startswith("y")] == []
    with pytest.raises(SystemExit) as e:
        demo.main(["--db", str(real_home / ".job-tracker" / "tracker.db"), "--force"])
    assert e.value.code == 2 and not (real_home / ".job-tracker" / "tracker.db").exists()


# --- 실제 서버 도구로 읽힌다 -------------------------------------------------


def test_demo_database_works_through_the_server_tools(tmp_path, monkeypatch, real_home):
    target, _ = demo.create(str(tmp_path / "d.db"))  # 오늘 기준
    monkeypatch.setenv("JOB_TRACKER_DB", str(target))
    from test_server import _in_new_thread

    stale = _in_new_thread(server.stale_applications)
    assert [x["company"] for x in stale["stale"]] == ["코어링크", "트리온랩스", "퀀텀웍스"]
    up = _in_new_thread(server.upcoming_deadlines, 14)
    assert (len(up["deadlines"]), len(up["events"])) == (3, 3)
    months = _in_new_thread(server.get_stats, None, "month")["months"]
    assert sum(m["applied"] for m in months) == 32 and len(months) >= 5
    assert len(_in_new_thread(server.list_applications, "탈락")) == 21
