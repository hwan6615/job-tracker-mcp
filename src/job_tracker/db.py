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
    row: sqlite3.Row | None = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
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
    assert cur.lastrowid is not None  # INSERT가 성공했으니 항상 값이 있다(타입 검사용)
    return dict(_get(conn, cur.lastrowid))


def update_status(
    conn: sqlite3.Connection, application_id: int, status: str, note: str | None = None, correction: bool = False
) -> dict:
    """상태를 바꾸고 이력을 남긴다. correction=True는 잘못 입력한 상태를 바로잡는다(_correct_status).

    단계가 뒤로 갔다고 저절로 실수로 보지는 않는다. 면접 뒤에 코테를 보는 곳처럼 실제로 그럴 수 있다.
    """
    _check_status(status)
    row = _get(conn, application_id)
    if correction:
        return _correct_status(conn, row, status, note)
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


def _correct_status(conn: sqlite3.Connection, row: sqlite3.Row, status: str, note: str | None) -> dict:
    """잘못 입력한 이력을 지워서, 처음부터 바르게 입력한 것처럼 만든다.

    통과율은 이력의 가장 높은 단계로 계산하므로 틀린 이력이 남으면 상태를 되돌려도 통계가 틀린다.
    틀린 것으로 보는 이력: 바로잡을 상태보다 높은 단계 전부, 그리고 마지막 이력(바로잡을 상태와 다를 때).
    '탈락'은 단계 순서가 없어서 마지막 이력만 본다.
    """
    application_id = row["id"]
    history = conn.execute(
        "SELECT id, status, changed_at FROM status_history WHERE application_id = ? ORDER BY id", (application_id,)
    ).fetchall()
    rank = 0 if status == "관심" else _FUNNEL_RANK.get(status)
    latest = history[-1]
    wrong = [
        h
        for h in history
        if (rank is not None and _FUNNEL_RANK.get(h["status"], 0) > rank) or (h["id"] == latest["id"] and h["status"] != status)
    ]
    if not wrong:
        raise TrackerError(f"바로잡을 기록이 없습니다. 이미 '{status}' 상태이고 그보다 뒤 단계의 이력도 없습니다.")
    with conn:
        for h in wrong:
            # 첫 이력은 '등록' 기록이다(stale_applications가 활동에서 뺀다). 지우지 않고 상태만 고친다.
            if h["id"] == history[0]["id"]:
                conn.execute("UPDATE status_history SET status = ? WHERE id = ?", (status, h["id"]))
            else:
                conn.execute("DELETE FROM status_history WHERE id = ?", (h["id"],))
        last = conn.execute(
            "SELECT status FROM status_history WHERE application_id = ? ORDER BY id DESC LIMIT 1", (application_id,)
        ).fetchone()[0]
        if last != status:
            # 시각은 잘못 입력했던 때를 그대로 쓴다. 지금 시각을 쓰면 오타를 고친 것이 새 소식처럼 보인다.
            conn.execute(
                "INSERT INTO status_history (application_id, status, note, changed_at) VALUES (?,?,?,?)",
                (application_id, status, note or "정정", latest["changed_at"]),
            )
        applied_at = None if status == "관심" else row["applied_at"] or date.today().isoformat()
        conn.execute(
            "UPDATE applications SET status = ?, applied_at = ?, updated_at = ? WHERE id = ?",
            (status, applied_at, _now(), application_id),
        )
    removed = [{"status": h["status"], "changed_at": h["changed_at"]} for h in wrong]
    return {**dict(_get(conn, application_id)), "corrected": removed}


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
    counts = dict.fromkeys(STATUSES, 0)
    for r in conn.execute("SELECT status, COUNT(*) AS n FROM applications GROUP BY status"):
        counts[r["status"]] = r["n"]
    return {"total": sum(counts.values()), "by_status": counts}


WAITING_STATUSES = ("지원", "서류통과", "코테", "면접")  # 지원했고 결과를 기다리는 단계


def stale_applications(conn: sqlite3.Connection, days: int = 30, today: date | None = None) -> dict:
    """결과를 기다리는 건 중 마지막 움직임이 N일 넘게 전인 건을 오래된 순으로 반환한다.

    마지막 움직임은 지원일, 이미 지난 일정, 등록 이후의 상태 변경 중 가장 늦은 날짜다.
    등록할 때 남는 첫 상태 이력은 뺀다. OneNote에서 과거 건을 가져오면 그 이력의 시각이
    가져온 시점이라 실제 진행 상황이 아니기 때문이다. 앞으로 잡힌 일정도 후보에 들어가므로
    그런 건은 대기일이 0 이하가 되어 저절로 빠진다(준비 중이지 기다리는 중이 아니다).
    """
    if days < 0:
        raise TrackerError("days는 0 이상이어야 합니다.")
    now = today or date.today()
    marks = ",".join("?" * len(WAITING_STATUSES))
    stale = []
    for r in conn.execute(
        f"SELECT id, company, position, status, applied_at, created_at FROM applications"
        f" WHERE status IN ({marks})",
        WAITING_STATUSES,
    ):
        candidates = [(r["applied_at"] or r["created_at"][:10], "지원일")]
        for (when,) in conn.execute(
            "SELECT substr(scheduled_at, 1, 10) FROM events WHERE application_id = ?", (r["id"],)
        ):
            candidates.append((when, "일정"))
        for (when,) in conn.execute(
            "SELECT substr(changed_at, 1, 10) FROM status_history WHERE application_id = ?"
            " AND id != (SELECT MIN(id) FROM status_history WHERE application_id = ?)",
            (r["id"], r["id"]),
        ):
            candidates.append((when, "상태 변경"))
        last, source = max(candidates)
        idle = (now - date.fromisoformat(last)).days
        if idle > days:
            stale.append(
                {
                    "id": r["id"],
                    "company": r["company"],
                    "position": r["position"],
                    "status": r["status"],
                    "applied_at": r["applied_at"],
                    "last_activity": last,
                    "last_activity_source": source,
                    "days_idle": idle,
                }
            )
    stale.sort(key=lambda x: (-x["days_idle"], x["id"]))
    return {"today": now.isoformat(), "days": days, "count": len(stale), "stale": stale}


# 통과율 계산에 쓰는 전형 순서. 탈락은 어느 단계에서든 날 수 있어서 순서에 넣지 않는다.
FUNNEL: list[str] = ["지원", "서류통과", "코테", "면접", "최종합격"]
_FUNNEL_RANK = {s: i for i, s in enumerate(FUNNEL, start=1)}


def stage_stats(conn: sqlite3.Connection, since: str | None = None, group_by: str | None = None) -> dict:
    """단계별 통과율. 지원한 건(관심 제외)만 대상으로 한다.

    - 건이 도달한 단계 = 상태 이력에 한 번이라도 기록된 가장 높은 단계(탈락 제외).
      건너뛴 단계(예: 코테 없이 면접)는 통과한 것으로 센다.
    - 통과율 = 다음 단계로 간 건 / (다음 단계로 간 건 + 그 단계에서 탈락한 건).
      아직 결과를 기다리는 건(pending)은 분모에서 뺀다.
    - 탈락으로만 기록돼 어느 단계에서 떨어졌는지 알 수 없는 건은 통과율에서 빼고 따로 센다.
    - since(YYYY-MM-DD)를 주면 그 날짜 이후에 지원한 건만 본다.
    - group_by="month"이면 지원한 달(applied_at 기준)마다 같은 규칙으로 따로 계산한다.
    """
    since = _parse_date(since, "since")
    if group_by not in (None, "month"):
        raise TrackerError(f"group_by는 'month'만 지원합니다: {group_by!r}")
    sql = "SELECT id, status, applied_at FROM applications WHERE status != '관심'"
    params: tuple = ()
    if since is not None:
        sql += " AND applied_at >= ?"
        params = (since,)
    apps = conn.execute(sql, params).fetchall()

    best: dict[int, int] = {a["id"]: 0 for a in apps}
    for h in conn.execute("SELECT application_id, status FROM status_history"):
        rank = _FUNNEL_RANK.get(h["status"], 0)
        if h["application_id"] in best and rank > best[h["application_id"]]:
            best[h["application_id"]] = rank

    if group_by is None:
        return {"since": since, **_funnel_summary(apps, best)}
    by_month: dict[str | None, list] = {}
    for a in apps:
        by_month.setdefault((a["applied_at"] or "")[:7] or None, []).append(a)
    months = [
        {"month": m, **_funnel_summary(rows, best)}
        for m, rows in sorted(by_month.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))  # 날짜 없는 건은 맨 뒤
    ]
    return {"since": since, "group_by": "month", "months": months}


def _funnel_summary(apps: list[sqlite3.Row], best: dict[int, int]) -> dict:
    unknown = 0  # 탈락 기록뿐이라 단계를 알 수 없는 건
    counted: list[tuple[int, bool]] = []  # (도달한 최고 단계, 탈락 여부)
    for a in apps:
        rank, rejected = best[a["id"]], a["status"] == "탈락"
        if rank == 0:
            unknown += rejected
            continue
        counted.append((rank, rejected))

    stages = []
    for i, stage in enumerate(FUNNEL[:-1], start=1):
        reached = sum(1 for r, _ in counted if r >= i)
        advanced = sum(1 for r, _ in counted if r >= i + 1)
        eliminated = sum(1 for r, rej in counted if r == i and rej)
        decided = advanced + eliminated
        stages.append(
            {
                "from": stage,
                "to": FUNNEL[i],
                "reached": reached,
                "advanced": advanced,
                "eliminated": eliminated,
                "pending": reached - decided,
                "pass_rate": round(advanced / decided, 3) if decided else None,
            }
        )
    rejected_total = sum(1 for _, rej in counted if rej)
    passed_total = sum(1 for r, rej in counted if r == len(FUNNEL) and not rej)
    return {
        "applied": len(counted),
        "final_pass": passed_total,
        "rejected": rejected_total,
        "pending": len(counted) - passed_total - rejected_total,
        "rejected_unknown_stage": unknown,
        "stages": stages,
    }


def history(conn: sqlite3.Connection, application_id: int) -> list[dict]:
    _get(conn, application_id)
    rows = conn.execute(
        "SELECT status, note, changed_at FROM status_history"
        " WHERE application_id = ? ORDER BY id",
        (application_id,),
    )
    return [dict(r) for r in rows]
