import asyncio
import contextlib
import importlib.util
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from job_tracker import db, remote, server

TOKEN = "k3J" + "x" * 40  # 43자


# --- 도우미 ------------------------------------------------------------------


class Inner:
    """BearerAuth 안쪽 앱. 불렸는지만 기록한다."""

    def __init__(self):
        self.calls = []

    async def __call__(self, scope, receive, send):
        self.calls.append(scope["type"])
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"5")]})
            await send({"type": "http.response.body", "body": b"inner"})


def call_asgi(app, method="POST", path="/mcp", headers=None, query=b"", scope_type="http"):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    raw = [(k.lower().encode(), v if isinstance(v, bytes) else v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": scope_type, "method": method, "path": path, "query_string": query, "headers": raw}
    asyncio.run(app(scope, receive, send))
    return sent


def http_result(sent):
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], dict(start["headers"]), body


def fresh_server_module():
    """server.py를 새로 불러와 전역 mcp를 건드리지 않고 원격 구성을 시험한다."""
    spec = importlib.util.spec_from_file_location("job_tracker._server_copy", server.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def names(server_obj, kind):
    items = asyncio.run(getattr(server_obj, f"list_{kind}")())
    return {str(i.uri) if kind == "resources" else i.name for i in items}


# --- 토큰 설정 ---------------------------------------------------------------


def test_read_token_requires_a_long_enough_token():
    with pytest.raises(remote.RemoteConfigError, match="JOB_TRACKER_TOKEN.*generate-token"):
        remote.read_token({})
    with pytest.raises(remote.RemoteConfigError, match="필요"):
        remote.read_token({"JOB_TRACKER_TOKEN": "   "})  # 공백만 있으면 없는 것과 같다
    with pytest.raises(remote.RemoteConfigError, match="너무 짧습니다"):
        remote.read_token({"JOB_TRACKER_TOKEN": "x" * 31})
    assert remote.read_token({"JOB_TRACKER_TOKEN": "x" * 32}) == "x" * 32
    assert remote.read_token({"JOB_TRACKER_TOKEN": f"  {TOKEN}\n"}) == TOKEN  # 환경 파일의 줄바꿈은 지운다


def test_generated_tokens_are_unique_and_accepted():
    a, b = remote.generate_token(), remote.generate_token()
    assert a != b and len(a) >= remote.MIN_TOKEN_LENGTH
    assert remote.read_token({"JOB_TRACKER_TOKEN": a}) == a


def test_allowed_hosts_parsing():
    assert remote.read_allowed_hosts({}) == []
    assert remote.read_allowed_hosts({"JOB_TRACKER_ALLOWED_HOSTS": " a.example , ,b.example:* "}) == ["a.example", "b.example:*"]


# --- 토큰 검사 ---------------------------------------------------------------


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Bearer wrong",
        f"Basic {TOKEN}",
        f"Bearer{TOKEN}",  # 공백 없음
        TOKEN,  # 방식 없이 토큰만
        f"Bearer {TOKEN}x",
        f"Bearer {TOKEN[:-1]}",
        f"Token {TOKEN}",
    ],
)
def test_requests_without_valid_bearer_token_get_401(authorization):
    inner = Inner()
    headers = {} if authorization is None else {"authorization": authorization}
    status, hdrs, body = http_result(call_asgi(remote.BearerAuth(inner, TOKEN), headers=headers))
    assert status == 401 and hdrs[b"www-authenticate"] == b"Bearer"
    assert body == b'{"error": "unauthorized"}'  # 헤더가 없을 때와 틀렸을 때를 구분해서 알려주지 않는다
    assert TOKEN.encode() not in body
    assert inner.calls == []  # 안쪽 앱은 불리지 않는다


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_valid_token_passes_through(scheme):
    inner = Inner()
    status, _, body = http_result(call_asgi(remote.BearerAuth(inner, TOKEN), headers={"authorization": f"{scheme} {TOKEN}"}))
    assert (status, body) == (200, b"inner") and inner.calls == ["http"]


def test_token_with_surrounding_spaces_in_header_is_accepted():
    inner = Inner()
    assert http_result(call_asgi(remote.BearerAuth(inner, TOKEN), headers={"authorization": f"Bearer   {TOKEN}  "}))[0] == 200


def test_token_in_query_string_is_not_accepted():
    inner = Inner()
    sent = call_asgi(remote.BearerAuth(inner, TOKEN), query=f"token={TOKEN}".encode())
    assert http_result(sent)[0] == 401 and inner.calls == []
    sent = call_asgi(remote.BearerAuth(inner, TOKEN), path=f"/mcp/{TOKEN}")
    assert http_result(sent)[0] == 401 and inner.calls == []


def test_non_ascii_token_works():
    token = "한글토큰" * 10
    inner = Inner()
    app = remote.BearerAuth(inner, token)
    ok = call_asgi(app, headers={"authorization": b"Bearer " + token.encode("utf-8")})
    assert http_result(ok)[0] == 200
    assert http_result(call_asgi(app, headers={"authorization": b"Bearer " + token.encode("utf-8")[:-1]}))[0] == 401


def test_only_get_healthz_is_unauthenticated():
    inner = Inner()
    app = remote.BearerAuth(inner, TOKEN)
    status, _, body = http_result(call_asgi(app, method="GET", path="/healthz"))
    assert (status, body) == (200, b'{"status": "ok"}') and inner.calls == []  # 데이터 없이 상태만
    for method, path in (("POST", "/healthz"), ("GET", "/healthz/x"), ("GET", "/mcp"), ("GET", "/healthzz"), ("GET", "/")):
        assert http_result(call_asgi(app, method=method, path=path))[0] == 401, (method, path)
    assert inner.calls == []


def test_lifespan_passes_through_and_websocket_is_closed():
    inner = Inner()
    app = remote.BearerAuth(inner, TOKEN)
    call_asgi(app, scope_type="lifespan")
    assert inner.calls == ["lifespan"]  # 세션 관리자 시작/종료를 막으면 서버가 뜨지 않는다
    sent = call_asgi(app, scope_type="websocket")
    assert sent == [{"type": "websocket.close", "code": 1008}] and inner.calls == ["lifespan"]


def test_token_comparison_uses_compare_digest(monkeypatch):
    seen = []
    real = remote.hmac.compare_digest
    monkeypatch.setattr(remote.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))
    call_asgi(remote.BearerAuth(Inner(), TOKEN), headers={"authorization": f"Bearer {TOKEN}"})
    assert len(seen) == 1 and len(seen[0][0]) == len(seen[0][1]) == 32  # 길이가 같은 SHA-256 해시끼리 비교한다


# --- 원격용 도구 구성 --------------------------------------------------------


def test_remote_profile_exposes_only_allowed_tools_and_prompts():
    mod = fresh_server_module()
    remote.apply_profile(mod.mcp, mod.REMOTE_INSTRUCTIONS)
    assert names(mod.mcp, "tools") == set(remote.REMOTE_TOOLS)
    assert names(mod.mcp, "prompts") == set(remote.REMOTE_PROMPTS)
    assert names(mod.mcp, "resources") == {"tracker://summary"}
    text = mod.mcp.instructions
    assert text == mod.REMOTE_INSTRUCTIONS and text.startswith(mod.CORE_INSTRUCTIONS)
    assert "원격 모드" in text
    for local_only in ("onenote_read_page", "onenote_list_pages", "fetch_job_posting", "export_calendar", "tracker://"):
        assert local_only not in text, local_only  # 쓸 수 없는 도구를 안내문이 알려주지 않는다
    assert "삭제" in text and "확인" in text  # 삭제 전 확인 안내는 원격에도 있다


def test_remote_profile_does_not_touch_the_local_server():
    before_tools = names(server.mcp, "tools")
    mod = fresh_server_module()
    remote.apply_profile(mod.mcp, mod.REMOTE_INSTRUCTIONS)
    assert names(server.mcp, "tools") == before_tools  # 로컬(stdio) 서버는 그대로
    assert {"onenote_read_page", "export_calendar", "fetch_job_posting"} <= before_tools
    assert "onenote_read_page" in server.mcp.instructions and server.POSTING_WORKFLOW in server.mcp.instructions


def test_tools_outside_the_allow_list_are_removed_by_default():
    mod = fresh_server_module()

    @mod.mcp.tool()
    def brand_new_tool() -> str:
        return "검토 전에는 원격에 열리면 안 된다"

    remote.apply_profile(mod.mcp, mod.REMOTE_INSTRUCTIONS)
    assert "brand_new_tool" not in names(mod.mcp, "tools")


def test_every_local_only_tool_is_a_conscious_decision():
    """도구를 새로 만들면 이 테스트가 깨져서 원격에 열지 말지 정하게 한다."""
    local = names(server.mcp, "tools")
    assert set(remote.REMOTE_TOOLS) <= local  # 이름을 바꾸면 여기서 먼저 걸린다
    assert local - set(remote.REMOTE_TOOLS) == {
        "fetch_job_posting",  # 서버 쪽 네트워크로 요청이 나간다(SSRF)
        "onenote_list_pages",
        "onenote_read_page",
        "onenote_search",  # 이 PC의 OneNote 앱에 의존한다
        "export_calendar",  # 서버 디스크에 파일을 쓴다
    }
    assert names(server.mcp, "prompts") - set(remote.REMOTE_PROMPTS) == {"register_from_url", "sync_from_onenote"}


def test_missing_allowed_tool_prevents_startup():
    mod = fresh_server_module()
    mod.mcp.remove_tool("get_stats")  # 이름을 바꾸고 허용 목록을 안 고친 상황
    with pytest.raises(remote.RemoteConfigError, match="get_stats"):
        remote.apply_profile(mod.mcp, mod.REMOTE_INSTRUCTIONS)


def test_destructive_tool_keeps_its_company_check_remotely():
    mod = fresh_server_module()
    remote.apply_profile(mod.mcp, mod.REMOTE_INSTRUCTIONS)
    tool = {t.name: t for t in asyncio.run(mod.mcp.list_tools())}["delete_application"]
    assert "company" in tool.input_schema["required"]  # 회사명 일치 확인은 원격에서도 필요하다


# --- main 옵션 ---------------------------------------------------------------


def test_default_main_still_runs_stdio(monkeypatch):
    ran = []
    monkeypatch.setattr(server.mcp, "run", lambda *a, **kw: ran.append((a, kw)))
    server.main([])
    assert ran == [((), {})]  # 예전처럼 인자 없이 stdio


def test_generate_token_prints_and_exits(monkeypatch, capsys):
    monkeypatch.setattr(server.mcp, "run", lambda *a, **kw: pytest.fail("서버를 시작하면 안 된다"))
    server.main(["--generate-token"])
    out = capsys.readouterr().out.strip()
    assert len(out) >= remote.MIN_TOKEN_LENGTH and remote.read_token({"JOB_TRACKER_TOKEN": out}) == out


def test_host_and_port_require_http(monkeypatch, capsys):
    monkeypatch.setattr(server.mcp, "run", lambda *a, **kw: pytest.fail("서버를 시작하면 안 된다"))
    for args in (["--host", "0.0.0.0"], ["--port", "9000"]):
        with pytest.raises(SystemExit) as e:
            server.main(args)
        assert e.value.code == 2
    assert "--http" in capsys.readouterr().err


def test_http_without_token_refuses_to_start(monkeypatch, capsys):
    monkeypatch.delenv("JOB_TRACKER_TOKEN", raising=False)
    monkeypatch.setattr(remote, "run", lambda *a, **kw: pytest.fail("토큰 없이 시작하면 안 된다"))
    monkeypatch.setattr(remote, "apply_profile", lambda *a, **kw: pytest.fail("토큰 없이 도구를 바꾸면 안 된다"))
    with pytest.raises(SystemExit) as e:
        server.main(["--http"])
    assert e.value.code == 2 and "JOB_TRACKER_TOKEN" in capsys.readouterr().err


def test_http_main_wires_token_host_port_and_profile(monkeypatch):
    calls = []
    monkeypatch.setenv("JOB_TRACKER_TOKEN", TOKEN)
    monkeypatch.delenv("JOB_TRACKER_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(remote, "apply_profile", lambda srv, text: calls.append(("profile", srv is server.mcp, text)))
    monkeypatch.setattr(remote, "run", lambda *a, **kw: calls.append(("run", a[1:])))
    server.main(["--http"])
    assert calls == [("profile", True, server.REMOTE_INSTRUCTIONS), ("run", ("127.0.0.1", 8000, TOKEN, []))]  # 기본은 루프백
    calls.clear()
    monkeypatch.setenv("JOB_TRACKER_ALLOWED_HOSTS", "tracker.example.com")
    server.main(["--http", "--host", "0.0.0.0", "--port", "9100"])
    assert calls[1] == ("run", ("0.0.0.0", 9100, TOKEN, ["tracker.example.com"]))


# --- 실제 HTTP 서버 -----------------------------------------------------------


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def running_server(tmp_path, **extra_env):
    port = _free_port()
    log = tmp_path / "server.log"
    env = {**os.environ, "JOB_TRACKER_DB": str(tmp_path / "t.db"), "JOB_TRACKER_TOKEN": TOKEN, **extra_env}
    with log.open("wb") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "job_tracker", "--http", "--port", str(port)], env=env, stdout=out, stderr=out
        )
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.time() + 40
            while True:
                try:
                    urllib.request.urlopen(base + "/healthz", timeout=1).read()
                    break
                except OSError:
                    if proc.poll() is not None or time.time() > deadline:
                        pytest.fail("서버가 시작하지 않았습니다:\n" + log.read_text(encoding="utf-8", errors="replace"))
                    time.sleep(0.3)
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()


def post(url, token=None, host=None):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if host:
        headers["Host"] = host
    body = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}'
    # 서버가 요청 본문을 읽기 전에 401을 보내고 연결을 닫으면, 드물게 클라이언트가 응답을 읽기 전에 연결이 리셋된다
    # (특히 Windows). 그건 이 테스트가 보려는 것(상태 코드)과 무관해서 연결 리셋에 한해 몇 번 재시도한다.
    # 서버가 항상 연결을 끊는다면 마지막 시도에서도 실패하므로 진짜 결함은 그대로 잡힌다.
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(request, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except ConnectionError:
            if attempt == 2:
                raise


def test_real_http_server_requires_token_and_serves_tracker_tools(tmp_path):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    with running_server(tmp_path) as base:
        assert post(base + "/mcp") == 401  # 토큰 없음
        assert post(base + "/mcp", token="wrong" * 10) == 401
        assert post(base + "/mcp", token=TOKEN) == 200

        async def session():
            client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"})
            async with streamable_http_client(base + "/mcp", http_client=client) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    init = await s.initialize()
                    tools = {t.name for t in (await s.list_tools()).tools}
                    added = await s.call_tool("add_application", {"company": "원격회사", "position": "백엔드", "deadline": "2999-01-01"})
                    listed = await s.call_tool("list_applications", {})
                    return init.instructions, tools, added.is_error, listed.is_error

        instructions, tools, add_error, list_error = asyncio.run(session())
    assert tools == set(remote.REMOTE_TOOLS)
    assert instructions == server.REMOTE_INSTRUCTIONS
    assert not add_error and not list_error
    conn = db.connect(tmp_path / "t.db")
    try:
        assert [r["company"] for r in db.list_applications(conn)] == ["원격회사"]  # 원격으로 넣은 건이 DB에 저장됐다
    finally:
        conn.close()
    log = (tmp_path / "server.log").read_text(encoding="utf-8", errors="replace")
    assert TOKEN not in log  # 토큰은 로그에 남지 않는다


def test_real_http_server_allowed_hosts_blocks_other_host_headers(tmp_path):
    with running_server(tmp_path, JOB_TRACKER_ALLOWED_HOSTS="tracker.example.com") as base:
        assert post(base + "/mcp", token=TOKEN, host="tracker.example.com") == 200
        assert post(base + "/mcp", token=TOKEN, host="evil.example.net") in (400, 403, 421)  # 토큰이 맞아도 다른 Host는 막는다
        assert post(base + "/mcp", token=None, host="tracker.example.com") == 401  # Host가 맞아도 토큰은 필요하다
