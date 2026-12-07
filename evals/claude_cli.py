"""Claude Code CLI(`claude -p`)를 모델 백엔드로 쓴다. API 키 없이 구독 로그인으로 측정한다.

API 백엔드와 조건이 다르다. Claude Code가 환경 정보 같은 자체 맥락(계정 이메일, 작업 경로, 오늘 날짜 포함)을
덧붙이므로 결과는 "Claude Code 경유"로 따로 표시해야 하고 API 결과와 직접 비교하지 않는다. 그 맥락이 공개 레포로
새지 않게 모델의 응답 글은 저장하지 않는다.

도구 정의와 instructions는 이 클라이언트가 띄우는 실제 MCP 서버에서 Claude Code가 직접 읽어 간다. 서버는 임시 DB를
쓰고, 도구 호출은 권한이 없어 거부되므로 실행되지 않는다(호출 시도와 인자만 읽는다).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .runner import EvalSetupError
from .scoring import ToolCall

SERVER_NAME = "job-tracker"
TOOL_PREFIX = f"mcp__{SERVER_NAME}__"
# 날짜를 넣지 않는다. Claude Code가 실제 오늘 날짜를 따로 알려 주기 때문에 여기 넣으면 두 날짜가 충돌한다.
SYSTEM_PROMPT = "당신은 사용자를 돕는 AI 어시스턴트입니다."
TIMEOUT_SECONDS = 180

# 자식 프로세스에 넘기지 않는 환경변수. ANTHROPIC_*가 있으면 구독이 아니라 API로 과금될 수 있고,
# CLAUDE*는 이 평가를 다른 Claude Code 세션 안에서 돌릴 때 그 세션 설정이 섞이게 한다.
_DROP_PREFIXES = ("ANTHROPIC", "CLAUDE")
_KEEP = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CONFIG_DIR")


def child_env(env: Mapping[str, str]) -> dict[str, str]:
    out = {k: v for k, v in env.items() if k.upper() in _KEEP or not k.upper().startswith(_DROP_PREFIXES)}
    out["ENABLE_TOOL_SEARCH"] = "false"  # MCP 도구를 나중에 검색해 불러오지 말고 처음부터 모델에 보여 준다
    return out


def build_command(claude: str, *, model: str, question: str, mcp_config: Path) -> list[str]:
    return [
        claude,
        "-p", question,
        "--model", model,
        "--system-prompt", SYSTEM_PROMPT,
        "--tools", "",  # Claude Code 기본 도구(파일, 셸 등)를 모두 끈다
        "--mcp-config", str(mcp_config),
        "--strict-mcp-config",  # 사용자가 등록해 둔 다른 MCP 서버(실제 job-tracker 포함)는 붙이지 않는다
        "--setting-sources", "",  # 사용자/프로젝트 설정(허용 규칙, 훅)을 읽지 않는다
        "--disable-slash-commands",
        "--no-session-persistence",
        "--output-format", "stream-json",
        "--verbose",
        "--max-turns", "1",  # 첫 응답만 필요하다
    ]  # fmt: skip


@dataclass(frozen=True)
class Turn:
    calls: list[ToolCall]
    cost_usd: float  # CLI가 알려 주는 API 환산액. 구독에서 실제 차감되는 양과는 다를 수 있다.


def parse_stream(lines: Iterable[str], expected_tools: set[str]) -> Turn:
    """stream-json 출력에서 첫 응답의 도구 호출을 뽑는다. 측정 조건이 깨졌으면 EvalSetupError."""
    calls: list[ToolCall] = []
    saw_init = False
    first_response_over = False
    result: Mapping[str, Any] | None = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            saw_init = True
            _check_init(event, expected_tools)
        elif kind == "assistant" and not first_response_over:
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    name = str(block.get("name", "")).removeprefix(TOOL_PREFIX)
                    calls.append(ToolCall(name, dict(block.get("input") or {})))
        elif kind == "user":
            first_response_over = True  # 도구 결과(권한 거부)가 돌아온 뒤의 응답은 채점하지 않는다
        elif kind == "result":
            result = event
    if not saw_init or result is None:
        raise RuntimeError("claude -p 출력이 끝까지 오지 않았습니다")
    # error_max_turns는 첫 응답에서 도구를 부른 뒤 --max-turns 1로 멈춘 정상 종료다.
    if result.get("subtype") != "error_max_turns" and (result.get("is_error") or result.get("subtype") != "success"):
        raise RuntimeError(f"claude -p 오류({result.get('subtype')}): {str(result.get('result'))[:200]}")
    return Turn(calls, float(result.get("total_cost_usd") or 0.0))


def _check_init(event: Mapping[str, Any], expected_tools: set[str]) -> None:
    if event.get("apiKeySource") not in (None, "none"):
        raise EvalSetupError(f"구독 로그인이 아니라 API 키({event.get('apiKeySource')})를 쓰고 있어 중단합니다.")
    seen = {str(t) for t in event.get("tools", [])}
    wanted = {TOOL_PREFIX + t for t in expected_tools}
    if seen != wanted:
        extra, missing = sorted(seen - wanted), sorted(wanted - seen)
        raise EvalSetupError(f"모델에게 보이는 도구가 평가 서버의 도구와 다릅니다. 더 있음: {extra}, 없음: {missing}")


class ClaudeCliClient:
    def __init__(
        self,
        model: str,
        claude: str | None = None,
        run: Callable[..., Any] = subprocess.run,
    ) -> None:
        found = claude or shutil.which("claude")
        if not found:
            raise EvalSetupError("claude 명령을 찾을 수 없습니다. Claude Code CLI를 설치하고 PATH를 확인하세요(claude --version).")
        self.claude = found
        self.model = model
        self.cost_usd = 0.0
        self._run = run
        self._tmp = tempfile.TemporaryDirectory(prefix="jt-eval-cli-", ignore_cleanup_errors=True)
        self.work = Path(self._tmp.name)  # 빈 폴더에서 실행해서 저장소의 CLAUDE.md나 메모리가 섞이지 않게 한다
        self.db_path = self.work / "unused.db"
        self.mcp_config = self.work / "mcp.json"
        server_env = {
            "JOB_TRACKER_DB": str(self.db_path),
            "JOB_TRACKER_BACKUP_DIR": str(self.work / "backups"),
            "JOB_TRACKER_ONENOTE_CONFIG": str(self.work / "no-onenote.json"),
        }
        server = {"command": sys.executable, "args": ["-m", "job_tracker"], "env": server_env}
        self.mcp_config.write_text(json.dumps({"mcpServers": {SERVER_NAME: server}}), encoding="utf-8")

    def first_turn(self, *, system: str, tools: list[dict[str, Any]], question: str) -> tuple[list[ToolCall], str]:
        """system은 쓰지 않는다(instructions는 Claude Code가 서버에서 읽는다). tools는 보이는 도구를 대조하는 데만 쓴다."""
        proc = self._run(
            build_command(self.claude, model=self.model, question=question, mcp_config=self.mcp_config),
            cwd=self.work,
            env=child_env(os.environ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,  # 도구를 부르고 멈추면 종료 코드가 1이라 출력으로 판단한다
        )
        if self.db_path.exists():
            raise EvalSetupError("평가 중에 도구가 실행됐습니다(임시 DB가 생김). 권한 설정을 확인하기 전에는 계속하지 않습니다.")
        turn = parse_stream(proc.stdout.splitlines(), {t["name"] for t in tools})
        self.cost_usd += turn.cost_usd
        return turn.calls, ""  # 응답 글에는 Claude Code가 넣은 개인 정보가 섞일 수 있어 버린다
