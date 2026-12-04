# job-tracker-mcp

취업 지원 현황(공고, 진행 상태, 코테/면접 일정)을 Claude 같은 MCP 클라이언트에서 자연어로 관리하는 MCP 서버입니다.

> "이번 주 마감 임박한 거 알려줘" / "카카오 서류 통과로 바꿔줘" / "다음 주 면접 일정 정리해줘"

## 구성

| 종류 | 이름 | 설명 |
|---|---|---|
| Tool | `add_application` | 회사/직무 지원 건 등록 |
| Tool | `update_status` | 상태 변경 (이력 자동 기록) |
| Tool | `list_applications` | 상태, 회사, 진행 중 여부로 조회 (마감일순) |
| Tool | `add_event` | 코테, 면접 등 일정 추가 |
| Tool | `upcoming_deadlines` | N일 이내 공고 마감, 일정 조회 |
| Tool | `get_history` | 상태 변경 이력 조회 |
| Resource | `tracker://summary` | 상태별 건수 요약 |
| Prompt | `weekly_review` | 주간 회고 템플릿 |

상태 흐름: `관심 → 지원 → 서류통과 → 코테 → 면접 → 최종합격 / 탈락`

## 설치

Python 3.10 이상이 필요합니다.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

데이터는 SQLite 파일 하나에 저장됩니다. 기본 위치는 `~/.job-tracker/tracker.db`이고, 환경변수 `JOB_TRACKER_DB`로 바꿀 수 있습니다.

## Claude Code에 연결

```bash
claude mcp add job-tracker -- <프로젝트 경로>/.venv/Scripts/python -m job_tracker
```

macOS/Linux에서는 `.venv/bin/python`을 사용하세요. 연결 후 `/mcp`에서 `job-tracker`가 보이면 됩니다.

## Claude Desktop에 연결

`claude_desktop_config.json`의 `mcpServers`에 추가합니다.

```json
{
  "mcpServers": {
    "job-tracker": {
      "command": "<프로젝트 경로>/.venv/Scripts/python.exe",
      "args": ["-m", "job_tracker"]
    }
  }
}
```

## 디버깅

```bash
npx @modelcontextprotocol/inspector .venv/Scripts/python -m job_tracker
```

## 구조

```
src/job_tracker/
  db.py       SQLite 스키마와 비즈니스 로직 (MCP와 무관, 단독 테스트 가능)
  server.py   MCP 도구/리소스/프롬프트 정의 (db 호출만 담당)
tests/test_db.py
```

설계 메모:
- 로직(`db.py`)과 프로토콜(`server.py`)을 분리해서 테스트는 인메모리 SQLite로 빠르게 돌립니다.
- 입력 오류(`TrackerError`)는 `ToolError`로 변환해서 모델이 메시지를 읽고 스스로 고칠 수 있게 합니다.
- 상태 변경은 `status_history`에 모두 남깁니다.

## 로드맵

- [ ] 공고 URL로 자동 등록
- [ ] 구글 캘린더 / Notion 연동
- [ ] 단계별 통과율 통계
- [ ] 원격 서버(Streamable HTTP), 인증, Docker
