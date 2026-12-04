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
| Tool | `fetch_job_posting` | 공고 URL의 제목, 구조화 데이터, 본문을 추출 (저장은 하지 않음) |
| Resource | `tracker://summary` | 상태별 건수 요약 |
| Prompt | `weekly_review` | 주간 회고 템플릿 |
| Prompt | `register_from_url` | 공고 URL로 지원 건을 등록하는 흐름 |

상태 흐름: `관심 → 지원 → 서류통과 → 코테 → 면접 → 최종합격 / 탈락`

## 공고 URL로 등록

슬래시 명령 없이 말로 해도 됩니다. URL만 붙여넣거나 여러 개를 한 번에 줘도 됩니다.

```
이 공고 등록해줘: https://...공고 주소
```

`/mcp__job-tracker__register_from_url <URL>`로 같은 절차를 명시적으로 시킬 수도 있습니다.

`fetch_job_posting`이 페이지에서 제목, 메타 정보, 구조화 데이터(JSON-LD `JobPosting`), 본문 텍스트를 뽑아 주고, 모델이 회사명, 직무, 마감일을 정합니다. 서버는 가져오기와 추출만 하고 판단은 모델이 합니다.

등록 절차: 가져오기 → 추출 → **중복 확인** → **사용자에게 회사, 직무, 마감일, URL을 보여주고 확인 받기** → `add_application`. 확인 전에는 DB에 아무것도 저장하지 않습니다. 이 절차는 서버 안내문(`instructions`)에 들어 있어서 모델이 따르도록 유도하지만, 코드로 강제하는 것은 아닙니다.

한계:
- 페이지를 JavaScript로 그리는 사이트는 본문이 거의 비어 있을 수 있습니다. 그럴 때는 모델이 사용자에게 직접 물어봅니다.
- 로그인이 필요하거나 봇을 막는 사이트는 가져오지 못합니다.
- 구조화 데이터가 없으면 `suggested`가 비고, 모델이 본문에서 찾아야 하므로 틀릴 수 있습니다. 등록 결과는 꼭 확인하세요.

보안:
- http/https만 허용하고, 호스트가 내부망(localhost, 사설 IP, 클라우드 메타데이터 주소 등)으로 풀리면 거부합니다. 리다이렉트도 단계마다 다시 검증합니다. (SSRF 방어)
- 응답 크기(1MB), 시간(10초), 리다이렉트 횟수(3회)를 제한합니다.
- 가져온 페이지 내용은 신뢰할 수 없는 데이터로 표시해서 돌려주고, 안의 지시문은 따르지 않도록 안내합니다. (프롬프트 인젝션 완화)
- DNS rebinding까지는 막지 않습니다. 로컬 전용 도구라는 전제이고, 원격 서버로 배포할 때는 접속 IP를 고정해야 합니다.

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
  posting.py  공고 URL 가져오기와 파싱 (표준 라이브러리 + certifi)
tests/test_db.py, test_server.py, test_posting.py
```

설계 메모:
- 로직(`db.py`)과 프로토콜(`server.py`)을 분리해서 테스트는 인메모리 SQLite로 빠르게 돌립니다.
- 입력 오류(`TrackerError`)는 `ToolError`로 변환해서 모델이 메시지를 읽고 스스로 고칠 수 있게 합니다.
- 상태 변경은 `status_history`에 모두 남깁니다.

## 로드맵

- [x] 공고 URL로 자동 등록 (JS 렌더링 사이트 대응은 미정)
- [ ] 구글 캘린더 / Notion 연동
- [ ] 단계별 통과율 통계
- [ ] 원격 서버(Streamable HTTP), 인증, Docker
