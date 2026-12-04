import sqlite3
from datetime import date, timedelta

import pytest

from job_tracker import backup, db, server

D1 = date(2026, 12, 5)


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    backup._checked.clear()
    for name in ("JOB_TRACKER_BACKUP_DIR", "JOB_TRACKER_BACKUP_KEEP"):
        monkeypatch.delenv(name, raising=False)
    yield
    backup._checked.clear()


def make_db(path):
    conn = db.connect(path)
    a = db.add_application(conn, "카카오", "백엔드", deadline="2026-12-20", memo="메모")
    db.update_status(conn, a["id"], "지원")
    db.add_event(conn, a["id"], "면접", "2026-12-15 14:00", "본사")
    conn.close()


def dump(path):
    conn = sqlite3.connect(str(path))
    try:
        return {
            t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
            for t in ("applications", "status_history", "events")
        }
    finally:
        conn.close()


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_creates_snapshot_with_all_data(tmp_path):
    src, folder = tmp_path / "t.db", tmp_path / "backups"
    make_db(src)
    result = backup.run(src, folder, keep=14, today=D1)
    assert result["status"] == "created" and result["path"] == str(folder / "tracker-2026-12-05.db")
    assert dump(folder / "tracker-2026-12-05.db") == dump(src)  # 일정, 상태 이력까지 그대로
    assert names(folder) == ["tracker-2026-12-05.db"]  # 임시 파일이 남지 않는다


def test_backup_does_not_modify_source(tmp_path):
    src = tmp_path / "t.db"
    make_db(src)
    before = dump(src)
    backup.run(src, tmp_path / "b", keep=14, today=D1)
    assert dump(src) == before


def test_one_snapshot_per_day_and_next_day_creates_another(tmp_path):
    src, folder = tmp_path / "t.db", tmp_path / "b"
    make_db(src)
    backup.run(src, folder, keep=14, today=D1)
    conn = db.connect(src)
    db.add_application(conn, "네이버", "서버")
    conn.close()
    again = backup.run(src, folder, keep=14, today=D1)
    assert again["status"] == "exists" and again["pruned"] == []
    assert len(dump(folder / "tracker-2026-12-05.db")["applications"]) == 1  # 그날 첫 스냅샷이 유지된다
    nxt = backup.run(src, folder, keep=14, today=D1 + timedelta(days=1))
    assert nxt["status"] == "created"
    assert len(dump(folder / "tracker-2026-12-06.db")["applications"]) == 2


def test_prunes_to_newest_n_and_only_touches_backup_files(tmp_path):
    src, folder = tmp_path / "t.db", tmp_path / "b"
    make_db(src)
    folder.mkdir()
    for i in range(1, 6):
        (folder / f"tracker-2026-11-0{i}.db").write_bytes(b"old")
    keepers = ["notes.txt", "tracker.db.bak", "tracker-2026-11-01.db.bak", "tracker-2026-1-1.db", "tracker-2026-11-01.db.old"]
    for n in keepers:
        (folder / n).write_text("user file")
    result = backup.run(src, folder, keep=3, today=D1)
    assert result["pruned"] == ["tracker-2026-11-03.db", "tracker-2026-11-02.db", "tracker-2026-11-01.db"]  # 새 백업 포함 3개만 남긴다
    left = names(folder)
    assert {n for n in left if backup._NAME.match(n)} == {"tracker-2026-11-04.db", "tracker-2026-11-05.db", "tracker-2026-12-05.db"}
    assert set(keepers) <= set(left)  # 형식이 다른 파일은 건드리지 않는다


def test_new_backup_is_never_pruned_even_with_future_dated_files(tmp_path):
    src, folder = tmp_path / "t.db", tmp_path / "b"
    make_db(src)
    folder.mkdir()
    (folder / "tracker-2099-01-01.db").write_bytes(b"future")
    backup.run(src, folder, keep=1, today=D1)
    assert names(folder) == ["tracker-2026-12-05.db"]  # 시계가 틀어져도 방금 만든 백업은 남는다


def test_failed_backup_keeps_old_backups_and_leaves_no_files(tmp_path):
    src, folder = tmp_path / "t.db", tmp_path / "b"
    folder.mkdir()
    old = folder / "tracker-2026-11-01.db"
    old.write_bytes(b"old")
    src.write_bytes(b"this is not a sqlite database" * 50)
    with pytest.raises(sqlite3.DatabaseError):
        backup.run(src, folder, keep=1, today=D1)
    assert names(folder) == ["tracker-2026-11-01.db"] and old.read_bytes() == b"old"  # 실패하면 정리도 하지 않는다


def test_copy_that_fails_integrity_check_is_not_accepted(tmp_path, monkeypatch):
    src, folder = tmp_path / "t.db", tmp_path / "b"
    make_db(src)
    real_connect = sqlite3.connect

    class Lying(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("PRAGMA integrity_check"):
                return super().execute("SELECT '*** in database main ***'")  # 검사가 실패한 것처럼 보이게 한다
            return super().execute(sql, *args)

    def connect(target, *args, **kwargs):
        if kwargs.get("uri"):  # 원본 쪽은 그대로 두고 복사본 쪽 연결만 바꾼다
            return real_connect(target, *args, **kwargs)
        return real_connect(target, *args, factory=Lying, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", connect)
        with pytest.raises(sqlite3.DatabaseError, match="검증"):
            backup.run(src, folder, keep=14, today=D1)
    assert names(folder) == []  # 검증에 실패한 파일은 이름을 얻지 못하고 임시 파일도 남지 않는다


def test_no_database_disabled_and_memory_do_nothing(tmp_path):
    folder = tmp_path / "b"
    assert backup.run(tmp_path / "none.db", folder, keep=14, today=D1) == {"status": "no_database"}
    assert not folder.exists()  # 백업할 게 없으면 폴더도 만들지 않는다
    assert backup.run(":memory:", folder, keep=14, today=D1) == {"status": "no_database"}
    make_db(tmp_path / "t.db")
    assert backup.run(tmp_path / "t.db", folder, keep=0, today=D1) == {"status": "disabled"}
    assert not folder.exists()


def test_path_with_spaces_and_korean(tmp_path):
    src = tmp_path / "내 폴더 (취준)" / "tracker.db"
    make_db(src)
    result = backup.run(src, tmp_path / "백업 폴더", keep=14, today=D1)
    assert result["status"] == "created" and dump(result["path"]) == dump(src)


def test_config_from_environment(monkeypatch, tmp_path):
    assert backup.keep_count() == 14
    for raw, expected in (("3", 3), (" 5 ", 5), ("0", 0), ("-2", 14), ("abc", 14), ("", 14), ("2.5", 14)):
        monkeypatch.setenv("JOB_TRACKER_BACKUP_KEEP", raw)
        assert backup.keep_count() == expected, raw  # 값이 이상해도 백업이 꺼지지 않는다
    assert backup.backup_dir(tmp_path / "x" / "t.db") == tmp_path / "x" / "backups"  # 기본은 DB 옆
    monkeypatch.setenv("JOB_TRACKER_BACKUP_DIR", str(tmp_path / "elsewhere"))
    assert backup.backup_dir(tmp_path / "x" / "t.db") == tmp_path / "elsewhere"


def test_ensure_today_runs_once_per_day_and_never_raises(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    make_db(tmp_path / "t.db")
    first = backup.ensure_today(today=D1)
    assert first["status"] == "created"
    assert backup.ensure_today(today=D1) is None  # 같은 날 두 번째부터는 아무것도 안 한다
    assert backup.ensure_today(today=D1 + timedelta(days=1))["status"] == "created"  # 날짜가 바뀌면 다시
    assert capsys.readouterr().out == ""


def test_ensure_today_swallows_failures_and_reports_on_stderr(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    (tmp_path / "t.db").write_bytes(b"garbage" * 100)
    result = backup.ensure_today(today=D1)
    assert result["status"] == "failed"
    out = capsys.readouterr()
    assert out.out == "" and "자동 백업에 실패" in out.err  # stdout은 MCP 통신용이라 건드리지 않는다
    assert backup.ensure_today(today=D1) is None  # 실패해도 그날은 다시 시도하지 않는다


def test_server_backs_up_on_first_use_and_survives_backup_failure(monkeypatch, tmp_path):
    path = tmp_path / "t.db"
    make_db(path)
    monkeypatch.setenv("JOB_TRACKER_DB", str(path))
    rows = server.list_applications()  # 그날 첫 사용
    assert len(rows) == 1
    made = [n for n in names(tmp_path / "backups")]
    assert made == [f"tracker-{date.today().isoformat()}.db"]
    # 백업이 터져도 도구는 정상 동작한다
    backup._checked.clear()

    def boom(*a, **kw):
        raise OSError("디스크가 가득 찼습니다")

    monkeypatch.setattr(backup, "run", boom)
    assert len(server.list_applications()) == 1
