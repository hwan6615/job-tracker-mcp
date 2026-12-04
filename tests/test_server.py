"""도구 함수를 서로 다른 스레드에서 호출해도 동작하는지 확인한다.

실제 서버에서는 동기 도구가 anyio 워커 스레드에서 실행되고, 이 스레드는 약 10초
놀면 사라진다. 전역 SQLite 연결을 재사용하면 호출 간격이 길 때 ProgrammingError로
죽던 버그의 회귀 테스트다.
"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from job_tracker import server


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))


def _in_new_thread(fn, *args, **kwargs):
    with ThreadPoolExecutor(max_workers=1) as ex:  # 호출마다 새 스레드
        return ex.submit(fn, *args, **kwargs).result()


def test_tools_work_across_threads():
    app = _in_new_thread(server.add_application, "카카오", "백엔드", deadline="2026-12-20")
    assert _in_new_thread(server.list_applications) == [app]
    updated = _in_new_thread(server.update_status, app["id"], "지원")
    assert updated["status"] == "지원"
    assert '"지원": 1' in _in_new_thread(server.tracker_summary)


def test_user_errors_become_tool_errors_with_message():
    with pytest.raises(ToolError, match="지원 건이 없습니다"):
        server.update_status(999, "지원")


def _schemas():
    import asyncio

    return {t.name: t.input_schema for t in asyncio.run(server.mcp.list_tools())}


def _enum(prop: dict) -> list:
    """Literal은 enum 또는 (Optional이면) anyOf 안의 enum으로 나온다."""
    if "enum" in prop:
        return prop["enum"]
    for branch in prop.get("anyOf", []):
        if "enum" in branch:
            return branch["enum"]
    return []


def test_schema_exposes_allowed_values():
    schemas = _schemas()
    statuses = server.db.STATUSES
    for tool in ("add_application", "update_status", "list_applications"):
        assert _enum(schemas[tool]["properties"]["status"]) == statuses, tool
    assert _enum(schemas["add_event"]["properties"]["kind"]) == server.db.EVENT_KINDS


def test_invalid_enum_rejected_before_reaching_db():
    import asyncio

    with pytest.raises(ToolError, match="status"):
        asyncio.run(server.mcp.call_tool("add_application", {"company": "A", "position": "B", "status": "합격?"}))
    with pytest.raises(ToolError, match="kind"):
        asyncio.run(server.mcp.call_tool("add_event", {"application_id": 1, "kind": "파티", "scheduled_at": "2026-12-08"}))


# --- 공고 URL 등록 안내 ------------------------------------------------------


def test_instructions_include_posting_workflow_with_confirmation():
    ins = server.mcp.instructions
    assert "fetch_job_posting" in ins
    assert "확인" in ins and "확인 없이 등록하지 않습니다" in ins
    assert "list_applications" in ins  # 중복 확인 단계


def test_register_prompt_includes_url_and_same_workflow():
    import asyncio

    url = "https://example.com/job/1"
    result = asyncio.run(server.mcp.get_prompt("register_from_url", {"url": url}))
    text = result.messages[0].content.text
    assert url in text
    assert server.POSTING_WORKFLOW in text  # 안내문과 같은 절차를 쓴다
    assert "확인 없이 등록하지 않습니다" in text
