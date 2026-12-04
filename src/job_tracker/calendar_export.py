"""마감일과 일정을 iCalendar(.ics) 파일로 내보낸다. 표준 라이브러리만 쓰고 네트워크 접근은 없다.

구글 캘린더, 애플 캘린더, 아웃룩에서 파일을 가져오면 된다. 같은 항목은 UID가 같아서
다시 가져와도 중복으로 쌓이지 않고 갱신된다.
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TZID = "Asia/Seoul"  # 시각이 있는 일정은 이 시간대로 만든다. 한국은 서머타임이 없다.
EVENT_DURATION = timedelta(hours=1)  # 일정에는 종료 시각이 없어서 1시간으로 잡는다.

_VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TZID}",
    "BEGIN:STANDARD",
    "DTSTART:19700101T000000",
    "TZOFFSETFROM:+0900",
    "TZOFFSETTO:+0900",
    "TZNAME:KST",
    "END:STANDARD",
    "END:VTIMEZONE",
]
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def default_export_path() -> Path:
    env = os.environ.get("JOB_TRACKER_ICS")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".job-tracker" / "job-tracker.ics"


def _escape(text: str) -> str:
    """TEXT 값 이스케이프. 줄바꿈을 \\n으로 바꿔서 DB 내용이 새 속성 줄을 끼워 넣지 못하게 한다."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return (
        text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """한 줄이 75옥텟을 넘지 않게 접는다(이어지는 줄은 공백으로 시작). 글자 중간은 자르지 않는다."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(cur)
            cur, size = " " + ch, 1 + n
        else:
            cur, size = cur + ch, size + n
    out.append(cur)
    return "\r\n".join(out)


def _description(row: sqlite3.Row) -> str:
    parts = [f"{row['company']} / {row['position']}"]
    if row["url"]:
        parts.append(row["url"])
    if row["memo"]:
        parts.append(row["memo"])
    return "\n".join(parts)


def _vevent(uid: str, summary: str, description: str, start: str, stamp: str) -> list[str]:
    """start는 YYYY-MM-DD(종일) 또는 YYYY-MM-DD HH:MM(시각 지정)."""
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
    if len(start) <= 10:
        day = date.fromisoformat(start)
        lines += [
            f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}",  # 종일 일정의 끝은 다음 날(미포함)
        ]
    else:
        begin = datetime.fromisoformat(start)
        lines += [
            f"DTSTART;TZID={TZID}:{begin:%Y%m%dT%H%M%S}",
            f"DTEND;TZID={TZID}:{begin + EVENT_DURATION:%Y%m%dT%H%M%S}",
        ]
    lines += [f"SUMMARY:{_escape(summary)}", f"DESCRIPTION:{_escape(description)}", "END:VEVENT"]
    return lines


def build_ics(deadlines: list[sqlite3.Row], events: list[sqlite3.Row], now: datetime) -> str:
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//job-tracker-mcp//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        *_VTIMEZONE,
    ]
    for r in deadlines:
        lines += _vevent(
            f"job-tracker-deadline-{r['id']}@job-tracker",
            f"[마감] {r['company']} - {r['position']}",
            _description(r),
            r["deadline"],
            stamp,
        )
    for r in events:
        lines += _vevent(
            f"job-tracker-event-{r['id']}@job-tracker",
            f"[{r['kind']}] {r['company']} - {r['position']}",
            _description(r) + (f"\n{r['event_memo']}" if r["event_memo"] else ""),
            r["scheduled_at"],
            stamp,
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def export(
    conn: sqlite3.Connection,
    path: str | Path | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> dict:
    """오늘 이후의 공고 마감(관심 상태)과 일정(탈락한 건 제외)을 .ics로 저장한다."""
    start = (today or date.today()).isoformat()
    deadlines = conn.execute(
        "SELECT id, company, position, url, memo, deadline FROM applications"
        " WHERE status = '관심' AND deadline >= ? ORDER BY deadline, id",
        (start,),
    ).fetchall()
    events = conn.execute(
        "SELECT e.id, e.kind, e.scheduled_at, e.memo AS event_memo, a.company, a.position, a.url, a.memo"
        " FROM events e JOIN applications a ON a.id = e.application_id"
        " WHERE a.status != '탈락' AND substr(e.scheduled_at, 1, 10) >= ?"
        " ORDER BY e.scheduled_at, e.id",
        (start,),
    ).fetchall()
    content = build_ics(deadlines, events, now or datetime.now().astimezone())

    target = Path(path) if path is not None else default_export_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(content.encode("utf-8"))  # CRLF를 그대로 두려고 바이트로 쓴다
    tmp.replace(target)  # 쓰다 실패해도 이전 파일이 깨지지 않는다

    items = [(r["deadline"], f"[마감] {r['company']} - {r['position']}") for r in deadlines]
    items += [(r["scheduled_at"], f"[{r['kind']}] {r['company']} - {r['position']}") for r in events]
    return {
        "path": str(target),
        "deadlines": len(deadlines),
        "events": len(events),
        "items": [{"date": d, "title": t} for d, t in sorted(items)],
    }
