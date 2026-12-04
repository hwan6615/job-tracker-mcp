"""트래커 DB를 하루에 한 번 스냅샷으로 백업한다. 표준 라이브러리만 쓰고 네트워크 접근은 없다.

SQLite 백업 API로 복사해서 쓰는 도중에 복사해도 파일이 깨지지 않고, 복사본은 무결성 검사를 통과해야
확정한다. 오래된 백업은 최근 N개만 남기고 지우되, 이름이 tracker-YYYY-MM-DD.db인 파일만 건드린다.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import threading
from datetime import date
from pathlib import Path

from . import db

DEFAULT_KEEP = 14
_NAME = re.compile(r"^tracker-\d{4}-\d{2}-\d{2}\.db$")
_lock = threading.Lock()
_checked: set[tuple[str, str, str]] = set()  # (DB 경로, 백업 폴더, 날짜): 프로세스당 하루 한 번만 시도한다


def backup_dir(db_path: str | Path | None = None) -> Path:
    env = os.environ.get("JOB_TRACKER_BACKUP_DIR")
    if env:
        return Path(env).expanduser()
    return (Path(db_path) if db_path is not None else db.default_db_path()).parent / "backups"


def keep_count() -> int:
    """남길 백업 개수. 0이면 백업을 끈다. 값이 이상하면 기본값을 써서 백업이 꺼지지 않게 한다."""
    raw = os.environ.get("JOB_TRACKER_BACKUP_KEEP", "").strip()
    try:
        n = int(raw) if raw else DEFAULT_KEEP
    except ValueError:
        return DEFAULT_KEEP
    return n if n >= 0 else DEFAULT_KEEP


def _snapshot(src: Path, dest: Path) -> None:
    # 읽기 전용으로 열어서 원본은 바꾸지 않는다. as_uri()가 공백, 한글 경로를 퍼센트 인코딩해 준다.
    source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        target = sqlite3.connect(str(dest))
        try:
            source.backup(target)
            verdict = target.execute("PRAGMA integrity_check").fetchone()[0]
            if verdict != "ok":
                raise sqlite3.DatabaseError(f"백업 파일 검증에 실패했습니다: {verdict}")
        finally:
            target.close()
    finally:
        source.close()


def _prune(folder: Path, keep: int, newest: Path) -> list[str]:
    """방금 만든 백업(newest)은 항상 남기고, 그 외에는 최근 순으로 keep-1개만 남긴다."""
    others = sorted(
        (p for p in folder.iterdir() if p.is_file() and _NAME.match(p.name) and p != newest),
        key=lambda p: p.name,
        reverse=True,
    )
    removed = []
    for p in others[max(keep - 1, 0) :]:
        p.unlink(missing_ok=True)
        removed.append(p.name)
    return removed


def run(
    db_path: str | Path | None = None,
    dest_dir: str | Path | None = None,
    keep: int | None = None,
    today: date | None = None,
) -> dict:
    """오늘 백업이 없으면 만들고 오래된 백업을 정리한다. 실패하면 예외를 낸다(옛 백업은 그대로 둔다)."""
    src = Path(db_path) if db_path is not None else db.default_db_path()
    folder = Path(dest_dir) if dest_dir is not None else backup_dir(src)
    keep = keep_count() if keep is None else keep
    if keep == 0:
        return {"status": "disabled"}
    if str(src) == ":memory:" or not src.is_file():
        return {"status": "no_database"}  # 아직 만들어지지 않은 DB는 백업할 것이 없다
    target = folder / f"tracker-{(today or date.today()).isoformat()}.db"
    if target.exists():
        return {"status": "exists", "path": str(target), "pruned": []}
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        _snapshot(src, tmp)
        tmp.replace(target)  # 검증을 통과한 파일만 이름을 얻는다
    finally:
        tmp.unlink(missing_ok=True)
    return {"status": "created", "path": str(target), "pruned": _prune(folder, keep, target)}


def ensure_today(today: date | None = None) -> dict | None:
    """그날 처음 부르면 백업하고, 이후에는 아무것도 하지 않는다. 절대 예외를 내지 않는다.

    백업이 실패해도 트래커 도구가 멈추면 안 되고, stdout은 MCP 통신에 쓰이므로 실패는 stderr에만 남긴다.
    실패해도 그날은 다시 시도하지 않는다(도구를 부를 때마다 느려지거나 로그가 쌓이는 것을 막는다).
    """
    src = db.default_db_path()
    key = (str(src), str(backup_dir(src)), (today or date.today()).isoformat())
    with _lock:
        if key in _checked:
            return None
        _checked.add(key)
        try:
            return run(src, today=today)
        except Exception as e:  # noqa: BLE001 - 백업 실패가 도구 호출을 막지 않게 모두 삼킨다
            print(f"[job-tracker] 자동 백업에 실패했습니다: {e}", file=sys.stderr)
            return {"status": "failed", "error": str(e)}
