"""MCP 서버를 HTTP(Streamable HTTP)로 여는 부분: 토큰 인증, 원격용 도구 구성, 실행.

원격에는 트래커 기능만 연다. OneNote(이 PC의 앱에 의존), 캘린더 파일 내보내기(서버 디스크에 파일을 씀),
공고 URL 가져오기(서버 쪽 네트워크로 요청이 나감)는 허용 목록에 없어서 열리지 않는다. 목록 방식이라
앞으로 도구를 추가해도 여기에 이름을 넣어 검토하기 전에는 원격에 노출되지 않는다.

주의: 이 모듈은 암호화(HTTPS)를 하지 않는다. 인터넷에 열 때는 HTTPS를 처리하는 리버스 프록시 뒤에 둬야 한다.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import sys
from collections.abc import Iterable, Mapping

from mcp.server.transport_security import TransportSecuritySettings

MIN_TOKEN_LENGTH = 32  # secrets.token_urlsafe(32)는 43자다
HEALTH_PATH = "/healthz"  # 인증 없이 {"status": "ok"}만 돌려준다(Docker 헬스체크용). 데이터는 나가지 않는다.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

REMOTE_TOOLS = (
    "add_application",
    "update_status",
    "update_application",
    "delete_application",
    "list_applications",
    "add_event",
    "upcoming_deadlines",
    "get_history",
    "get_stats",
    "stale_applications",
)
REMOTE_PROMPTS = ("weekly_review",)


class RemoteConfigError(ValueError):
    """원격 모드 설정이 잘못됐다. 메시지를 그대로 사용자에게 보여준다."""


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def read_token(environ: Mapping[str, str] | None = None) -> str:
    token = (os.environ if environ is None else environ).get("JOB_TRACKER_TOKEN", "").strip()
    if not token:
        raise RemoteConfigError(
            "환경변수 JOB_TRACKER_TOKEN이 필요합니다. 토큰 없이는 원격 모드를 시작하지 않습니다. "
            "`job-tracker --generate-token`으로 만들 수 있습니다."
        )
    if len(token) < MIN_TOKEN_LENGTH:
        raise RemoteConfigError(
            f"JOB_TRACKER_TOKEN이 너무 짧습니다({len(token)}자). {MIN_TOKEN_LENGTH}자 이상이어야 합니다. "
            "`job-tracker --generate-token`으로 만들 수 있습니다."
        )
    return token


def read_allowed_hosts(environ: Mapping[str, str] | None = None) -> list[str]:
    raw = (os.environ if environ is None else environ).get("JOB_TRACKER_ALLOWED_HOSTS", "")
    return [h.strip() for h in raw.split(",") if h.strip()]


class BearerAuth:
    """모든 HTTP 요청에서 `Authorization: Bearer <토큰>`을 확인하는 ASGI 미들웨어.

    - 헤더가 없거나, 형식이 틀리거나, 토큰이 다르면 모두 같은 401로 응답한다(어느 쪽이 틀렸는지 알려주지 않는다).
    - 토큰은 SHA-256 해시끼리 hmac.compare_digest로 비교해서 길이와 내용을 시간으로 새지 않게 한다.
    - 쿼리스트링 토큰은 받지 않는다(주소는 로그에 남기 쉽다).
    - HEALTH_PATH의 GET만 인증 없이 통과한다.
    """

    def __init__(self, app, token: str) -> None:
        self.app = app
        self._digest = hashlib.sha256(token.encode("utf-8")).digest()

    async def __call__(self, scope, receive, send) -> None:
        kind = scope["type"]
        if kind == "lifespan":  # 세션 관리자의 시작/종료 처리를 막으면 안 된다
            await self.app(scope, receive, send)
            return
        if kind != "http":  # 이 서버는 웹소켓을 쓰지 않는다
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        if scope["method"] == "GET" and scope["path"] == HEALTH_PATH:
            await _respond(send, 200, {"status": "ok"})
            return
        if not self._authorized(scope):
            await _respond(send, 401, {"error": "unauthorized"}, [(b"www-authenticate", b"Bearer")])
            return
        await self.app(scope, receive, send)

    def _authorized(self, scope) -> bool:
        for name, value in scope.get("headers", []):
            if name == b"authorization":  # ASGI는 헤더 이름을 소문자로 준다. 여러 개면 첫 번째만 본다
                scheme, _, credential = value.partition(b" ")
                if scheme.lower() != b"bearer":
                    return False
                return hmac.compare_digest(hashlib.sha256(credential.strip()).digest(), self._digest)
        return False


async def _respond(send, status: int, body: dict, extra_headers: Iterable[tuple[bytes, bytes]] = ()) -> None:
    payload = json.dumps(body).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        (b"cache-control", b"no-store"),
        *extra_headers,
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


def apply_profile(server, instructions: str) -> None:
    """원격에 열 도구와 프롬프트만 남기고 안내문을 원격용으로 바꾼다. 허용 목록에 없는 것은 모두 뺀다."""
    tools = {t.name for t in asyncio.run(server.list_tools())}
    missing = [name for name in REMOTE_TOOLS if name not in tools]
    if missing:  # 도구 이름을 바꾸고 이 목록을 안 고치면 원격에서 조용히 기능이 빠지므로 시작하지 않는다
        raise RemoteConfigError(f"원격 허용 목록에 있는 도구가 서버에 없습니다: {missing}")
    for name in sorted(tools - set(REMOTE_TOOLS)):
        server.remove_tool(name)
    prompts = {p.name for p in asyncio.run(server.list_prompts())}
    for name in sorted(prompts - set(REMOTE_PROMPTS)):
        server.remove_prompt(name)
    # MCP SDK에 안내문을 바꾸는 공개 API가 없어서 내부 서버 객체의 속성을 직접 바꾼다.
    # SDK가 바뀌어 이게 안 되면 로컬용 안내문으로 열리지 않고 시작에 실패한다.
    lowlevel = getattr(server, "_lowlevel_server", None)
    if lowlevel is None or not hasattr(lowlevel, "instructions"):
        raise RemoteConfigError("MCP SDK 내부 구조가 달라서 원격용 안내문을 설정할 수 없습니다.")
    lowlevel.instructions = instructions


def build_app(server, token: str, host: str = "127.0.0.1", allowed_hosts: Iterable[str] = ()):
    """토큰 검사를 씌운 ASGI 앱을 만든다. allowed_hosts를 주면 그 Host 헤더만 받는다(DNS 리바인딩 방어)."""
    allowed = list(allowed_hosts)
    security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed, allowed_origins=[])
        if allowed
        else None  # 루프백이면 SDK가 localhost만 받게 자동으로 켠다
    )
    return BearerAuth(server.streamable_http_app(host=host, transport_security=security), token)


def run(server, host: str, port: int, token: str, allowed_hosts: Iterable[str] = ()) -> None:
    import uvicorn

    app = build_app(server, token, host, allowed_hosts)
    if host not in LOOPBACK_HOSTS:
        print(
            f"[job-tracker] {host}:{port}에 엽니다. 이 서버는 HTTPS를 처리하지 않으니 인터넷에 직접 열지 말고 "
            "HTTPS를 처리하는 리버스 프록시 뒤에 두세요.",
            file=sys.stderr,
        )
    uvicorn.run(app, host=host, port=port, log_level="info")
