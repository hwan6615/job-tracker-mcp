"""취준 트래커 MCP 서버 (stdio)."""

from __future__ import annotations

import functools
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import db
from .db import EventKind, Status

mcp = MCPServer(
    "job-tracker",
    instructions=(
        "취업 지원 현황 트래커입니다. 공고 등록, 상태 변경, 일정 관리, 마감 임박 조회를 "
        "도구로 제공합니다. 날짜는 항상 YYYY-MM-DD 형식입니다. 상태를 바꾸기 전에 "
        "list_applications로 id를 먼저 확인하세요."
    ),
)

@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    """호출마다 연결을 열고 닫는다.

    동기 도구는 anyio 워커 스레드에서 실행되고, 이 스레드는 약 10초 놀면 사라진다.
    SQLite 연결은 만든 스레드에서만 쓸 수 있어서 전역 연결을 재사용하면 호출 간격이
    길 때 ProgrammingError로 죽는다.
    """
    c = db.connect()
    try:
        yield c
    finally:
        c.close()


def user_errors(fn):
    """db.TrackerError(예상된 입력 오류)를 ToolError로 바꿔 메시지가 모델에 전달되게 한다.

    그 외 예외는 그대로 두면 SDK가 크래시로 처리하고 내용을 숨긴다.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except db.TrackerError as e:
            raise ToolError(str(e)) from e

    return wrapper


@mcp.tool()
@user_errors
def add_application(
    company: str,
    position: str,
    url: str | None = None,
    deadline: str | None = None,
    status: Status = "관심",
    memo: str | None = None,
) -> dict:
    """새 지원 건(회사/직무)을 등록합니다.

    Args:
        company: 회사명
        position: 지원 직무
        url: 채용공고 URL
        deadline: 공고 마감일 (YYYY-MM-DD)
        status: 초기 상태. 관심, 지원, 서류통과, 코테, 면접, 최종합격, 탈락 중 하나 (기본 관심)
        memo: 자유 메모
    """
    with database() as c:
        return db.add_application(c, company, position, url, deadline, status, memo)


@mcp.tool()
@user_errors
def update_status(application_id: int, status: Status, note: str | None = None) -> dict:
    """지원 건의 진행 상태를 변경하고 이력을 남깁니다.

    Args:
        application_id: list_applications로 확인한 지원 건 id
        status: 관심, 지원, 서류통과, 코테, 면접, 최종합격, 탈락 중 하나
        note: 변경 사유나 메모 (예: "1차 면접 통과")
    """
    with database() as c:
        return db.update_status(c, application_id, status, note)


@mcp.tool()
@user_errors
def list_applications(
    status: Status | None = None, company: str | None = None, active_only: bool = False
) -> list[dict]:
    """지원 건을 마감일 빠른 순으로 조회합니다. id를 찾을 때도 사용하세요.

    Args:
        status: 특정 상태만 조회
        company: 회사명 부분 일치 검색
        active_only: true면 최종합격/탈락을 제외한 진행 중인 건만 조회
    """
    with database() as c:
        return db.list_applications(c, status, company, active_only)


@mcp.tool()
@user_errors
def add_event(
    application_id: int, kind: EventKind, scheduled_at: str, memo: str | None = None
) -> dict:
    """코테/면접 같은 일정을 지원 건에 추가합니다.

    Args:
        application_id: 지원 건 id
        kind: 코테, 면접, 서류마감, 기타 중 하나
        scheduled_at: YYYY-MM-DD 또는 YYYY-MM-DD HH:MM
        memo: 장소, 준비물, 준비 메모 등
    """
    with database() as c:
        return db.add_event(c, application_id, kind, scheduled_at, memo)


@mcp.tool()
@user_errors
def upcoming_deadlines(days: int = 7) -> dict:
    """오늘부터 N일 이내의 공고 마감(아직 '관심' 상태인 건)과 코테/면접 일정을 조회합니다.

    Args:
        days: 조회 기간(일). 기본 7
    """
    with database() as c:
        return db.upcoming(c, days)


@mcp.tool()
@user_errors
def get_history(application_id: int) -> list[dict]:
    """지원 건의 상태 변경 이력을 시간순으로 조회합니다."""
    with database() as c:
        return db.history(c, application_id)


@mcp.resource("tracker://summary")
def tracker_summary() -> str:
    """전체 지원 현황을 상태별 건수로 요약합니다."""
    with database() as c:
        return json.dumps(db.summary(c), ensure_ascii=False, indent=2)


@mcp.prompt()
def weekly_review() -> str:
    """이번 주 회고와 다음 주 계획을 세우는 프롬프트."""
    return (
        "취준 트래커로 주간 회고를 해주세요.\n"
        "1. tracker://summary와 list_applications(active_only=true)로 현재 현황을 파악하고\n"
        "2. upcoming_deadlines(days=7)로 이번 주 마감과 일정을 확인한 뒤\n"
        "3. 우선순위가 높은 순서로 다음 주 할 일을 5개 이내로 제안해주세요.\n"
        "오래 상태가 바뀌지 않은 건이 있으면 따로 짚어주세요."
    )


def main() -> None:
    mcp.run()  # 기본 transport: stdio


if __name__ == "__main__":
    main()
