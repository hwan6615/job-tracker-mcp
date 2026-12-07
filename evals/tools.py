"""서버가 실제로 노출하는 도구 정의와 시스템 프롬프트를 뽑는다."""

from __future__ import annotations

import asyncio
import os
import tempfile
from typing import Any

# 평가용 시스템 프롬프트에 넣는 고정 날짜. "이번 달", "다음 주" 같은 질문의 정답이 실행 날짜에 따라 바뀌지 않게 한다.
EVAL_TODAY = "2026-12-05"


def _load_server() -> Any:
    # 서버를 import하기만 해도 DB가 만들어지지는 않지만, 혹시 모를 접근을 막으려고 임시 경로로 돌려 둔다.
    os.environ.setdefault("JOB_TRACKER_DB", os.path.join(tempfile.mkdtemp(prefix="jt-eval-"), "unused.db"))
    os.environ.setdefault("JOB_TRACKER_BACKUP_DIR", os.path.join(tempfile.mkdtemp(prefix="jt-eval-"), "backups"))
    from job_tracker import server

    return server


def tool_definitions() -> list[dict[str, Any]]:
    """Anthropic API의 `tools` 형식(name, description, input_schema)으로 돌려준다."""
    server = _load_server()
    tools = asyncio.run(server.mcp.list_tools())
    return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]


def system_prompt(today: str = EVAL_TODAY) -> str:
    """서버 instructions에 평가 기준 날짜를 덧붙인다. 실제 클라이언트는 자기 시스템 프롬프트에 instructions를 넣는다."""
    server = _load_server()
    return f"{server.mcp.instructions or ''}\n\n오늘 날짜는 {today}입니다."
