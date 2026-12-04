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
