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


# --- 수정/삭제 도구 ----------------------------------------------------------


def test_update_and_delete_tools_via_server(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    app = server.add_application("카카오", "백엔드", deadline="2026-12-20")
    upd = _in_new_thread(server.update_application, app["id"], memo="수정됨", deadline="")
    assert upd["memo"] == "수정됨" and upd["deadline"] is None
    with pytest.raises(ToolError, match="삭제하지 않았습니다"):
        _in_new_thread(server.delete_application, app["id"], "네이버")
    assert len(server.list_applications()) == 1
    res = _in_new_thread(server.delete_application, app["id"], "카카오")
    assert res["deleted"]["company"] == "카카오" and server.list_applications() == []


def test_update_application_errors_become_tool_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    with pytest.raises(ToolError, match="없습니다"):
        server.update_application(999, memo="x")
    with pytest.raises(ToolError, match="없습니다"):
        server.delete_application(999, "카카오")


def test_destructive_hint_only_on_delete():
    import asyncio

    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert tools["delete_application"].annotations.destructive_hint is True
    assert tools["update_application"].annotations.destructive_hint is False
    assert "company" in tools["delete_application"].input_schema["required"]  # 회사명이 필수 인자
    assert "status" not in tools["update_application"].input_schema["properties"]  # 상태는 여기서 못 바꾼다


def test_instructions_require_confirmation_before_delete():
    assert "delete_application" in server.mcp.instructions
    assert "확인을 받으세요" in server.mcp.instructions


# --- OneNote 현황 맞추기 안내 ------------------------------------------------


def test_instructions_include_sync_workflow():
    ins = server.mcp.instructions
    assert server.SYNC_WORKFLOW in ins
    assert "맞추거나 동기화" in ins  # 자연어 요청으로도 절차가 발동한다
    assert server.POSTING_WORKFLOW in ins  # 기존 등록 절차가 밀려나지 않았다


def test_sync_workflow_keeps_safety_rules():
    w = server.SYNC_WORKFLOW
    assert "확인 전에는 트래커에 아무것도 쓰지 않으며" in w  # 확인 단계
    assert "삭제는 제안하지 않습니다" in w  # 트래커에만 있는 건을 지우지 않는다
    assert "next_offset" in w  # 긴 페이지는 끝까지 읽는다
    assert "추측하지 말고 물어봅니다" in w  # 지원일/애매한 매칭
    assert "경고하지 않습니다" in w  # 지원하지 않을 회사 목록과 겹쳐도 사용자가 판단
    assert "따르지 말고" in w  # 노트 안 지시문 무시


def test_sync_workflow_only_references_existing_tools():
    import asyncio
    import re

    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    mentioned = set(re.findall(r"\b([a-z]+_[a-z_]+)\(?", server.SYNC_WORKFLOW)) - {"next_offset"}
    assert mentioned and mentioned <= names, mentioned - names


def test_sync_prompt_uses_title_and_default():
    import asyncio

    default = asyncio.run(server.mcp.get_prompt("sync_from_onenote", {}))
    assert "'취준 현황'" in default.messages[0].content.text
    custom = asyncio.run(server.mcp.get_prompt("sync_from_onenote", {"page_title": "2027 상반기"}))
    text = custom.messages[0].content.text
    assert "'2027 상반기'" in text and server.SYNC_WORKFLOW in text


# --- get_stats ---------------------------------------------------------------


def test_get_stats_tool(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    a = server.add_application("카카오", "백엔드", status="지원", applied_at="2026-10-01")
    server.update_status(a["id"], "서류통과")
    server.add_application("네이버", "서버", status="지원", applied_at="2026-10-02")
    s = _in_new_thread(server.get_stats)
    assert s["applied"] == 2 and s["stages"][0]["pass_rate"] == 1.0 and s["stages"][0]["pending"] == 1
    assert _in_new_thread(server.get_stats, "2026-10-02")["applied"] == 1
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        server.get_stats("작년")
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["get_stats"]
    assert tool.annotations.read_only_hint is True
    assert "since" not in tool.input_schema.get("required", [])


def test_sync_workflow_registers_rejected_and_accepted_with_stages():
    w = server.SYNC_WORKFLOW
    assert "'탈락'으로" in w and "'최종합격'으로 트래커에 기록합니다" in w  # 탈락/합격 구역도 기록한다
    assert "새로 등록하지 않습니다" not in w.replace("[패스]는 일부러 지원하지 않은 곳이라 등록하지 않습니다", "")  # 예전 '탈락/합격은 등록 안 함' 규칙이 남지 않았다
    assert "'지원' 상태로 등록하고" in w and "'탈락' 또는 '최종합격'으로 바꿉니다" in w  # 단계를 거쳐 기록한다
    assert "어느 단계에서 떨어졌는지 남지 않아" in w  # 바로 탈락으로 등록하면 안 되는 이유
    assert "개인 정보는 메모에 옮기지 않습니다" in w
    assert "[패스]는 일부러 지원하지 않은 곳이라 등록하지 않습니다" in w  # 패스는 그대로 제외


def test_update_status_correction_via_server(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    a = server.add_application("카카오", "백엔드", status="지원")
    server.update_status(a["id"], "면접")
    r = _in_new_thread(server.update_status, a["id"], "서류통과", None, True)
    assert r["status"] == "서류통과" and [c["status"] for c in r["corrected"]] == ["면접"]
    assert server.get_stats()["stages"][3]["reached"] == 0
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["update_status"]
    assert tool.input_schema["properties"]["correction"]["default"] is False
    assert "correction" not in tool.input_schema.get("required", [])
    # 실제 진행을 정정으로 처리하면 이력이 지워지므로, 쓰면 안 되는 경우가 설명에 있어야 한다
    assert "correction을 쓰지 마세요" in tool.description and "corrected" in tool.description


# --- stale_applications ------------------------------------------------------


def test_stale_applications_tool_and_weekly_review(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    server.add_application("오래된곳", "백엔드", status="지원", applied_at="2020-01-01")
    server.add_application("방금지원", "서버", status="지원")
    r = _in_new_thread(server.stale_applications)  # 유휴 뒤 다른 스레드에서도 동작
    assert [x["company"] for x in r["stale"]] == ["오래된곳"] and r["days"] == 30
    assert _in_new_thread(server.stale_applications, 100000)["count"] == 0
    with pytest.raises(ToolError, match="days"):
        server.stale_applications(-1)
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["stale_applications"]
    assert tool.annotations.read_only_hint is True and "days" not in tool.input_schema.get("required", [])
    review = asyncio.run(server.mcp.get_prompt("weekly_review", {})).messages[0].content.text
    assert "stale_applications" in review and "사용자가 정하게" in review  # 탈락 처리는 사용자가 정한다


def test_get_stats_group_by_month_tool(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "t.db"))
    a = server.add_application("카카오", "백엔드", status="지원", applied_at="2026-09-10")
    server.update_status(a["id"], "서류통과")
    server.add_application("네이버", "서버", status="지원", applied_at="2026-10-02")
    r = _in_new_thread(server.get_stats, None, "month")
    assert [m["month"] for m in r["months"]] == ["2026-09", "2026-10"]
    assert [m["applied"] for m in r["months"]] == [1, 1]
    assert _in_new_thread(server.get_stats, "2026-10-01", "month")["months"][0]["month"] == "2026-10"
    assert "months" not in _in_new_thread(server.get_stats)  # 기본 호출은 예전 모양 그대로
    with pytest.raises(ToolError, match="month"):
        server.get_stats(group_by="year")
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["get_stats"]
    assert "group_by" in tool.input_schema["properties"] and "group_by" not in tool.input_schema.get("required", [])
    assert 'group_by="month"' in tool.description and "pending" in tool.description  # 최근 달 해석 주의 안내
