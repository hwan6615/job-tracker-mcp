"""가상의 데이터로 트래커를 바로 체험해 볼 수 있는 데모 DB를 만든다. 표준 라이브러리만 쓴다.

    python -m job_tracker.demo

회사, 직무, 메모는 모두 지어낸 것이고 날짜는 오늘을 기준으로 잡아서 마감과 일정이 항상 앞으로 남아 있다.
실제 트래커 DB는 건드리지 않는다. 기본 위치(~/.job-tracker/tracker.db)나 JOB_TRACKER_DB가 가리키는
파일은 만들지도 덮어쓰지도 않고, 이미 있는 파일은 데모 DB일 때만 --force로 덮어쓴다.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from . import db

DEMO_MARKER = 7011  # PRAGMA user_version에 찍어서 데모 DB인지 알아본다. 데모가 아닌 파일은 덮어쓰지 않는다.
DEFAULT_NAME = "demo-tracker.db"

# (회사, 직무, 지원한 지 며칠 전, 거친 상태들). 지원 전 상태 '관심'은 DEADLINES에서 따로 만든다.
APPLICATIONS = [
    ("가온소프트", "백엔드 엔지니어", 165, "지원>탈락"),
    ("나래테크", "데이터 엔지니어", 160, "지원>서류통과>코테>탈락"),
    ("다온시스템", "ML 엔지니어", 150, "지원>탈락"),
    ("라온클라우드", "MLOps 엔지니어", 148, "지원>서류통과>탈락"),
    ("마루데이터", "데이터 엔지니어", 140, "지원>서류통과>코테>면접>최종합격"),
    ("바다AI랩", "AI 리서처", 135, "지원>탈락"),
    ("사랑네트웍스", "백엔드 엔지니어", 130, "지원>탈락"),
    ("아름로보틱스", "로보틱스 SW 엔지니어", 120, "지원>서류통과>코테>면접>탈락"),
    ("자람모빌리티", "데이터 사이언티스트", 118, "지원>탈락"),
    ("차오름바이오", "바이오 데이터 분석", 110, "지원>서류통과>코테>탈락"),
    ("카리스핀테크", "백엔드 엔지니어", 105, "지원>탈락"),
    ("타온게임즈", "게임 서버 개발", 100, "지원>서류통과>탈락"),
    ("파랑헬스", "ML 엔지니어", 95, "지원>탈락"),
    ("하늘소프트", "프론트엔드 개발자", 90, "지원>탈락"),
    ("오로라시스템즈", "AI 플랫폼 개발", 85, "지원>서류통과>코테>면접>탈락"),
    ("블루핀랩스", "LLM 애플리케이션 개발", 80, "지원>탈락"),
    ("넥스트웨이브", "데이터 엔지니어", 75, "지원>서류통과>코테>탈락"),
    ("모아AI", "ML 엔지니어", 70, "지원>탈락"),
    ("스텔라로보틱스", "비전 엔지니어", 65, "지원>서류통과>탈락"),
    ("에코비전", "컴퓨터 비전 엔지니어", 60, "지원>탈락"),
    ("유니온데이터", "데이터 분석가", 55, "지원>탈락"),
    ("제니스AI", "LLM 엔지니어", 50, "지원>서류통과>코테>면접>탈락"),
    # 결과를 오래 기다리는 건(stale_applications에 걸린다)
    ("코어링크", "백엔드 엔지니어", 74, "지원"),
    ("트리온랩스", "MLOps 엔지니어", 52, "지원>서류통과"),
    ("퀀텀웍스", "AI 리서처", 41, "지원"),
    # 최근에 지원해서 아직 기다릴 만한 건
    ("프리즘소프트", "ML 엔지니어", 28, "지원"),
    ("플랜비AI", "데이터 엔지니어", 21, "지원>서류통과"),
    ("헬릭스컴퍼니", "LLM 애플리케이션 개발", 14, "지원>서류통과>코테"),
    ("누리플랫폼", "백엔드 엔지니어", 9, "지원>서류통과>코테>면접"),
    ("도담시스템즈", "AI 플랫폼 개발", 6, "지원>서류통과>코테"),
    ("미르테크", "데이터 엔지니어", 3, "지원"),
    ("보람AI", "ML 엔지니어", 2, "지원"),
]

# (회사, 직무, 마감까지 며칠 후 또는 None(상시 채용)). 아직 지원하지 않은 '관심' 건이다.
INTERESTS = [
    ("새봄데이터", "데이터 엔지니어", 2),
    ("아침소프트", "백엔드 엔지니어", 5),
    ("온새미로", "LLM 애플리케이션 개발", 9),
    ("다솜랩스", "AI 리서처", None),
]

# (회사, 종류, 며칠 후, 시각, 메모). 앞으로 잡힌 코테와 면접이다.
EVENTS = [
    ("도담시스템즈", "코테", 2, "14:00", "온라인 코딩테스트, 알고리즘 3문제"),
    ("누리플랫폼", "면접", 4, "14:00", "실무진 면접(화상)"),
    ("헬릭스컴퍼니", "코테", 7, "10:00", "프로그래머스 환경"),
]


def _at(day: date, hour: int = 9) -> str:
    return datetime(day.year, day.month, day.day, hour).isoformat(timespec="seconds")


def build(path: str | Path, today: date | None = None) -> dict:
    """path에 데모 DB를 새로 만든다. 같은 today면 항상 같은 내용이다."""
    today = today or date.today()
    conn = db.connect(path)
    conn.execute("PRAGMA synchronous = OFF")  # 버려도 되는 데모 파일이라 건마다 디스크 동기화를 하지 않는다(훨씬 빠르다)
    ids: dict[str, int] = {}
    try:
        for company, position, days_ago, stages in APPLICATIONS:
            applied = today - timedelta(days=days_ago)
            path_ = stages.split(">")
            app = db.add_application(conn, company, position, status="지원", applied_at=applied.isoformat())
            for status in path_[1:]:
                db.update_status(conn, app["id"], status)
            ids[company] = app["id"]
            # 상태 이력과 등록 시각을 지원일 기준으로 되돌린다(주 단위로 한 단계씩 진행한 것으로).
            rows = conn.execute("SELECT id FROM status_history WHERE application_id = ? ORDER BY id", (app["id"],)).fetchall()
            with conn:
                for i, row in enumerate(rows):
                    when = min(applied + timedelta(days=7 * i), today)
                    conn.execute("UPDATE status_history SET changed_at = ? WHERE id = ?", (_at(when), row["id"]))
                conn.execute(
                    "UPDATE applications SET created_at = ?, updated_at = ? WHERE id = ?",
                    (_at(applied), _at(min(applied + timedelta(days=7 * (len(rows) - 1)), today)), app["id"]),
                )
        for n, (company, position, days_left) in enumerate(INTERESTS):
            deadline = (today + timedelta(days=days_left)).isoformat() if days_left is not None else None
            app = db.add_application(
                conn, company, position, deadline=deadline, url=f"https://example.com/jobs/{len(ids) + 1}",
                memo="상시 채용" if deadline is None else None,
            )
            ids[company] = app["id"]
            saved = _at(today - timedelta(days=3 + n))  # 관심 목록에 담은 시각도 현재 시각이 아니라 날짜 기준으로 둔다
            with conn:
                conn.execute("UPDATE applications SET created_at = ?, updated_at = ? WHERE id = ?", (saved, saved, app["id"]))
                conn.execute("UPDATE status_history SET changed_at = ? WHERE application_id = ?", (saved, app["id"]))
        for company, kind, days_after, clock, memo in EVENTS:
            db.add_event(conn, ids[company], kind, f"{(today + timedelta(days=days_after)).isoformat()} {clock}", memo)
        conn.execute(f"PRAGMA user_version = {DEMO_MARKER}")
        conn.commit()
        return {"applications": len(ids), "events": len(EVENTS)}
    finally:
        conn.close()


def _is_demo_db(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            return bool(conn.execute("PRAGMA user_version").fetchone()[0] == DEMO_MARKER)
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _protected_paths() -> set[Path]:
    """데모가 절대 만들거나 덮어쓰면 안 되는 실제 트래커 DB 위치."""
    return {db.default_db_path().resolve(), (Path.home() / ".job-tracker" / "tracker.db").resolve()}


def resolve_target(path: str | None, force: bool) -> Path:
    target = Path(path).expanduser() if path else Path.cwd() / DEFAULT_NAME
    if target.resolve() in _protected_paths():
        raise ValueError(f"{target}은(는) 실제 트래커 DB 위치라서 데모로 만들 수 없습니다. 다른 경로를 --db로 지정하세요.")
    if target.exists():
        if not force:
            raise ValueError(f"{target}이(가) 이미 있습니다. 덮어쓰려면 --force를 붙이세요(데모 DB일 때만 덮어씁니다).")
        if not _is_demo_db(target):
            raise ValueError(f"{target}은(는) 이 데모가 만든 DB가 아니라서 덮어쓰지 않습니다.")
    return target


def create(path: str | None = None, force: bool = False, today: date | None = None) -> tuple[Path, dict]:
    target = resolve_target(path, force)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)
    try:
        info = build(tmp, today)
        os.replace(tmp, target)  # 다 만든 뒤에만 이름을 얻어서, 중간에 실패해도 기존 파일이 그대로다
    finally:
        tmp.unlink(missing_ok=True)
    return target, info


def _pct(rate: float | None) -> str:
    return "-" if rate is None else f"{rate * 100:.0f}%"


def report(conn: sqlite3.Connection, target: Path, today: date) -> str:
    s = db.summary(conn)
    lines = [
        f"데모 DB를 만들었습니다: {target.resolve()}",
        f"가상의 회사 {s['total']}곳, 날짜는 오늘({today.isoformat()}) 기준입니다. "
        "실제 데이터가 아니고 실제 트래커 DB는 건드리지 않았습니다.",
        "",
        "[현황] " + " · ".join(f"{k} {v}" for k, v in s["by_status"].items() if v) + f"  (총 {s['total']})",
        "",
        "[단계별 통과율] 결과가 난 건만 계산하고, 결과를 기다리는 건은 분모에서 뺍니다",
    ]
    for st in db.stage_stats(conn)["stages"]:
        lines.append(
            f"  {st['from']} → {st['to']}: 통과 {st['advanced']} · 탈락 {st['eliminated']} · "
            f"대기 {st['pending']} (통과율 {_pct(st['pass_rate'])})"
        )
    up = db.upcoming(conn, 14, today)
    items = [(d["deadline"], "마감", d["company"], d["position"]) for d in up["deadlines"]]
    items += [(e["scheduled_at"], e["kind"], e["company"], e["position"]) for e in up["events"]]
    lines += ["", "[앞으로 14일 마감과 일정]"]
    lines += [f"  {when} | {kind} | {company} - {position}" for when, kind, company, position in sorted(items)] or ["  없음"]
    stale = db.stale_applications(conn, 30, today)
    lines += ["", f"[30일 넘게 소식 없는 건] {stale['count']}건"]
    lines += [f"  {x['days_idle']}일 | {x['status']} | {x['company']} - {x['position']}" for x in stale["stale"]] or ["  없음"]
    return "\n".join(lines)


def connect_hint(target: Path) -> str:
    db_path = target.resolve().as_posix()
    python = Path(sys.executable).as_posix()
    return "\n".join(
        [
            "[Claude에 연결해서 물어보기] 'claude mcp add'로 시작하는 아래 한 줄을 통째로 복사해 터미널에 붙여넣으면",
            "  이 데모 DB가 Claude Code에 연결됩니다. (경로는 이미 채워져 있습니다)",
            "  (--env 다음에 서버 이름이 바로 오면 이름이 값으로 읽혀서, --transport stdio를 사이에 둡니다)",
            f'  claude mcp add --env JOB_TRACKER_DB="{db_path}" --transport stdio job-tracker-demo -- "{python}" -m job_tracker',
            "",
            "  이렇게 물어보세요:",
            '  - "이번 주 마감 임박한 거 알려줘"',
            '  - "서류 통과율이 얼마야? 월별로도 보여줘"',
            '  - "결과 오래 안 나온 곳 있어?"',
            '  - "코어링크 탈락으로 바꿔줘"',
            "",
            "  다 써 본 뒤에 연결을 지울 때만 쓰는 명령입니다(지금은 실행하지 마세요): claude mcp remove job-tracker-demo",
        ]
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="job-tracker-demo",
        description="가상의 데이터로 트래커를 체험하는 데모 DB를 만들고 현황을 보여줍니다.",
    )
    parser.add_argument("--db", help=f"데모 DB 경로(기본: 현재 폴더의 {DEFAULT_NAME})")
    parser.add_argument("--force", action="store_true", help="이미 있는 데모 DB를 덮어씁니다(데모가 아닌 파일은 거부)")
    parser.add_argument("--today", help="기준 날짜 YYYY-MM-DD(기본 오늘)")
    args = parser.parse_args(argv)
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
        target, _ = create(args.db, args.force, today)
    except ValueError as e:
        parser.error(str(e))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # 한글을 못 쓰는 콘솔에서도 죽지 않게
    conn = db.connect(target)
    try:
        print(report(conn, target, today))
    finally:
        conn.close()
    print()
    print(connect_hint(target))


if __name__ == "__main__":
    main()
