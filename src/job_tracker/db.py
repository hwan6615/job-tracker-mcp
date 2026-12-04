"""SQLite 저장소 계층. MCP와 무관한 순수 로직이라 단독으로 테스트할 수 있다."""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, get_args

# 허용 값의 단일 출처. MCP 도구 스키마(enum)와 DB 검증이 모두 이 타입을 따른다.
Status = Literal["관심", "지원", "서류통과", "코테", "면접", "최종합격", "탈락"]
EventKind = Literal["코테", "면접", "서류마감", "기타"]
STATUSES: list[str] = list(get_args(Status))
EVENT_KINDS: list[str] = list(get_args(EventKind))

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company     TEXT NOT NULL,
    position    TEXT NOT NULL,
    url         TEXT,
    deadline    TEXT,              -- YYYY-MM-DD, 공고 마감일
    status      TEXT NOT NULL DEFAULT '관심',
    applied_at  TEXT,              -- YYYY-MM-DD
    memo        TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (company, position)
);

CREATE TABLE IF NOT EXISTS status_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    status         TEXT NOT NULL,
    note           TEXT,
    changed_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,
    scheduled_at   TEXT NOT NULL,  -- YYYY-MM-DD 또는 YYYY-MM-DD HH:MM
    memo           TEXT
);

CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_app_deadline ON applications(deadline);
CREATE INDEX IF NOT EXISTS idx_event_sched ON events(scheduled_at);
"""


class TrackerError(ValueError):
    """사용자에게 그대로 보여줘도 되는 입력/상태 오류."""


def default_db_path() -> Path:
    env = os.environ.get("JOB_TRACKER_DB")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".job-tracker" / "tracker.db"


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    p = Path(path) if path is not None else default_db_path()
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _parse_date(value: str | None, field: str) -> str | None:
    """YYYY-MM-DD 형식인지 검증하고 정규화한다. 빈 값은 None."""
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise TrackerError(f"{field}은(는) YYYY-MM-DD 형식이어야 합니다: {value!r}") from None


def _parse_datetime(value: str, field: str) -> str:
    """YYYY-MM-DD 또는 YYYY-MM-DD HH:MM 형식을 허용한다."""
    try:
        if len(value) <= 10:
            return date.fromisoformat(value).isoformat()
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        raise TrackerError(
            f"{field}은(는) YYYY-MM-DD 또는 YYYY-MM-DD HH:MM 형식이어야 합니다: {value!r}"
        ) from None


def _check_status(status: str) -> str:
    if status not in STATUSES:
        raise TrackerError(f"status는 {STATUSES} 중 하나여야 합니다: {status!r}")
    return status


def _get(conn: sqlite3.Connection, application_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
    if row is None:
        raise TrackerError(f"id={application_id} 지원 건이 없습니다.")
    return row


def add_application(
    conn: sqlite3.Connection,
    company: str,
    position: str,
    url: str | None = None,
    deadline: str | None = None,
    status: str = "관심",
    memo: str | None = None,
    applied_at: str | None = None,
) -> dict:
    company, position = company.strip(), position.strip()
    if not company or not position:
        raise TrackerError("company와 position은 비워둘 수 없습니다.")
    _check_status(status)
    deadline = _parse_date(deadline, "deadline")
    applied_at = _parse_date(applied_at, "applied_at")
    if applied_at is not None:
        if status == "관심":
            raise TrackerError("'관심' 상태에는 지원일(applied_at)을 지정할 수 없습니다.")
        if date.fromisoformat(applied_at) > date.today():
            raise TrackerError("지원일(applied_at)은 오늘 이후일 수 없습니다.")
    elif status != "관심":
        applied_at = date.today().isoformat()
    now = _now()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO applications (company, position, url, deadline, status,"
                " applied_at, memo, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (company, position, url, deadline, status, applied_at, memo, now, now),
            )
            conn.execute(
                "INSERT INTO status_history (application_id, status, note, changed_at)"
                " VALUES (?,?,?,?)",
                (cur.lastrowid, status, "등록", now),
            )
    except sqlite3.IntegrityError:
        raise TrackerError(f"이미 등록된 지원 건입니다: {company} / {position}") from None
    return dict(_get(conn, cur.lastrowid))


def update_status(
    conn: sqlite3.Connection, application_id: int, status: str, note: str | None = None
) -> dict:
    _check_status(status)
    row = _get(conn, application_id)
    if row["status"] == status:
        raise TrackerError(f"이미 '{status}' 상태입니다.")
    now = _now()
    with conn:
        # 처음으로 '관심'을 벗어나는 시점을 지원일로 기록한다.
        if row["applied_at"] is None and status != "관심":
            conn.execute(
                "UPDATE applications SET applied_at = ? WHERE id = ?",
                (date.today().isoformat(), application_id),
            )
        conn.execute(
            "UPDATE applications SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, application_id),
        )
        conn.execute(
            "INSERT INTO status_history (application_id, status, note, changed_at)"
            " VALUES (?,?,?,?)",
            (application_id, status, note, now),
        )
    return dict(_get(conn, application_id))


def update_application(
    conn: sqlite3.Connection,
    application_id: int,
    company: str | None = None,
    position: str | None = None,
    url: str | None = None,
    deadline: str | None = None,
    memo: str | None = None,
    applied_at: str | None = None,
) -> dict:
    """지원 건의 정보를 부분 수정한다. 상태는 update_status로만 바꾼다(이력을 남기기 위해).

    None은 '바꾸지 않음', 빈 문자열은 '값을 비움'이다.
    """
    row = _get(conn, application_id)
    changes: dict[str, str | None] = {}  # 컬럼 이름은 아래에서 코드가 정한 것만 쓴다
    for name, value in (("company", company), ("position", position)):
        if value is not None:
            value = value.strip()
            if not value:
                raise TrackerError(f"{name}은(는) 비울 수 없습니다.")
            changes[name] = value
    if url is not None:
        changes["url"] = url.strip() or None
    if memo is not None:
        changes["memo"] = memo if memo.strip() else None
    if deadline is not None:
        changes["deadline"] = _parse_date(deadline.strip(), "deadline")
    if applied_at is not None:
        parsed = _parse_date(applied_at.strip(), "applied_at")
        # 지원일은 '관심'이 아닌 상태에서만 있다는 규칙을 지킨다.
        if parsed is None and row["status"] != "관심":
            raise TrackerError("'관심'이 아닌 상태에서는 지원일(applied_at)을 비울 수 없습니다.")
        if parsed is not None:
            if row["status"] == "관심":
                raise TrackerError(
                    "'관심' 상태에는 지원일(applied_at)을 지정할 수 없습니다. 먼저 update_status로 상태를 바꾸세요."
                )
            if date.fromisoformat(parsed) > date.today():
                raise TrackerError("지원일(applied_at)은 오늘 이후일 수 없습니다.")
        changes["applied_at"] = parsed
    if not changes:
        raise TrackerError("변경할 값이 없습니다.")
    changes["updated_at"] = _now()
    sets = ", ".join(f"{col} = ?" for col in changes)
    try:
        with conn:
            conn.execute(
                f"UPDATE applications SET {sets} WHERE id = ?", (*changes.values(), application_id)
            )
    except sqlite3.IntegrityError:
        raise TrackerError("같은 회사/직무로 이미 등록된 지원 건이 있습니다.") from None
    return dict(_get(conn, application_id))


def delete_application(conn: sqlite3.Connection, application_id: int, company: str) -> dict:
    """지원 건을 삭제한다. 되돌릴 수 없고 그 건의 일정과 상태 이력도 함께 지워진다.

    id를 잘못 짚어 엉뚱한 건을 지우는 사고를 막으려고 저장된 회사명과 정확히 일치해야 한다.
    """
    row = _get(conn, application_id)
    if company.strip() != row["company"]:
        raise TrackerError(
            f"id={application_id}의 회사는 '{row['company']}'입니다. 입력한 회사명('{company.strip()}')과 "
            "달라서 삭제하지 않았습니다. list_applications로 id를 다시 확인하세요."
        )
    events = conn.execute(
        "SELECT COUNT(*) FROM events WHERE application_id = ?", (application_id,)
    ).fetchone()[0]
    history = conn.execute(
        "SELECT COUNT(*) FROM status_history WHERE application_id = ?", (application_id,)
    ).fetchone()[0]
    with conn:
        conn.execute("DELETE FROM applications WHERE id = ?", (application_id,))  # 일정, 이력은 CASCADE
    return {"deleted": dict(row), "deleted_events": events, "deleted_status_history": history}


def list_applications(
    conn: sqlite3.Connection,
    status: str | None = None,
    company: str | None = None,
    active_only: bool = False,
) -> list[dict]:
    sql, params = "SELECT * FROM applications WHERE 1=1", []
    if status is not None:
        sql += " AND status = ?"
        params.append(_check_status(status))
    if company:
        sql += " AND company LIKE ?"
        params.append(f"%{company}%")
    if active_only:
        sql += " AND status NOT IN ('최종합격', '탈락')"
    # 마감일 빠른 순, 마감일 없는 건은 뒤로
    sql += " ORDER BY deadline IS NULL, deadline, id"
    return [dict(r) for r in conn.execute(sql, params)]


def add_event(
    conn: sqlite3.Connection,
    application_id: int,
    kind: str,
    scheduled_at: str,
    memo: str | None = None,
) -> dict:
    if kind not in EVENT_KINDS:
        raise TrackerError(f"kind는 {EVENT_KINDS} 중 하나여야 합니다: {kind!r}")
    _get(conn, application_id)
    when = _parse_datetime(scheduled_at, "scheduled_at")
    with conn:
        cur = conn.execute(
            "INSERT INTO events (application_id, kind, scheduled_at, memo) VALUES (?,?,?,?)",
            (application_id, kind, when, memo),
        )
    return dict(conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone())


def upcoming(conn: sqlite3.Connection, days: int = 7, today: date | None = None) -> dict:
    """오늘부터 N일 이내의 공고 마감일과 일정을 날짜순으로 반환한다."""
    if days < 0:
        raise TrackerError("days는 0 이상이어야 합니다.")
    start = (today or date.today()).isoformat()
    end = ((today or date.today()) + timedelta(days=days)).isoformat()
    deadlines = conn.execute(
        "SELECT id, company, position, deadline, status FROM applications"
        " WHERE deadline BETWEEN ? AND ? AND status = '관심' ORDER BY deadline",
        (start, end),
    ).fetchall()
    # scheduled_at이 'YYYY-MM-DD HH:MM'일 수 있어 end 당일 시간대도 포함되게 비교한다.
    events = conn.execute(
        "SELECT e.id, e.application_id, a.company, a.position, e.kind, e.scheduled_at, e.memo"
        " FROM events e JOIN applications a ON a.id = e.application_id"
        " WHERE substr(e.scheduled_at, 1, 10) BETWEEN ? AND ? ORDER BY e.scheduled_at",
        (start, end),
    ).fetchall()
    return {
        "range": {"from": start, "to": end},
        "deadlines": [dict(r) for r in deadlines],
        "events": [dict(r) for r in events],
    }


def summary(conn: sqlite3.Connection) -> dict:
    counts = {s: 0 for s in STATUSES}
    for r in conn.execute("SELECT status, COUNT(*) AS n FROM applications GROUP BY status"):
        counts[r["status"]] = r["n"]
    return {"total": sum(counts.values()), "by_status": counts}


def history(conn: sqlite3.Connection, application_id: int) -> list[dict]:
    _get(conn, application_id)
    rows = conn.execute(
        "SELECT status, note, changed_at FROM status_history"
        " WHERE application_id = ? ORDER BY id",
        (application_id,),
    )
    return [dict(r) for r in rows]
