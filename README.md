# job-tracker-mcp

[![CI](https://github.com/hwan6615/job-tracker-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/hwan6615/job-tracker-mcp/actions/workflows/ci.yml)

취업 지원 현황(공고, 진행 상태, 코테/면접 일정)을 Claude 같은 MCP 클라이언트에서 자연어로 관리하는 MCP 서버입니다. Python과 SQLite로 만들었고 지원 현황은 내 PC의 파일 하나에 저장됩니다.

> "이번 주 마감 임박한 거 알려줘" / "카카오 서류 통과로 바꿔줘" / "다음 주 면접 일정 정리해줘"

수십, 수백 건을 지원하면 공고 마감, 서류와 코테, 면접 결과가 메모와 캘린더, 노트에 흩어집니다. 이 서버는 그걸 한곳에 모으고, "서류 통과율이 얼마야?", "결과 오래 안 나온 곳 있어?" 같은 질문에 실제 기록으로 답하게 합니다.

## 대화 예시

가상의 회사가 든 데모 DB에 연결해 2026-12-07에 실제로 실행한 결과입니다(Claude Code의 `claude -p`, `claude-sonnet-5-5`, "한국어로 짧게 답하세요"라고만 지시). 질문마다 따로 실행했고 답은 고치지 않았습니다.

**나:** 이번 주 마감 임박한 거 알려줘

호출한 도구: `upcoming_deadlines(days=7)`

> **이번 주 공고 마감** (아직 '관심' 상태, 오늘 12/7 기준)
>
> | 마감일 | 회사 | 직무 |
> |---|---|---|
> | **12/9(수), D-2** | 새봄데이터 | 데이터 엔지니어 |
> | 12/12(토), D-5 | 아침소프트 | 백엔드 엔지니어 |
>
> **이번 주 일정**
>
> | 일시 | 회사 | 내용 |
> |---|---|---|
> | 12/9(수) 14:00 | 도담시스템즈 (AI 플랫폼 개발) | 온라인 코테, 알고리즘 3문제 |
> | 12/11(금) 14:00 | 누리플랫폼 (백엔드 엔지니어) | 실무진 면접(화상) |
>
> 다음 주 월요일 **12/14 10:00**에는 헬릭스컴퍼니 코테(프로그래머스)가 있습니다.
>
> 12/9에는 새봄데이터 마감과 도담시스템즈 코테가 겹치니, 새봄데이터 지원서는 12/8까지 내두는 게 좋겠습니다.

**나:** 서류 통과율이 얼마야? 결과 오래 안 나온 곳도 알려줘

호출한 도구: `get_stats()` → `stale_applications()`

> **서류 통과율은 55.6%** 입니다. 결과가 난 27건 중 15건 통과, 12건 탈락이고, 대기 중인 5건은 계산에서 뺐습니다(전체 지원 32건).
>
> **30일 넘게 소식이 없는 곳 (3건)**
>
> | 회사 | 직무 | 현재 단계 | 마지막 움직임 | 경과 |
> |---|---|---|---|---|
> | 코어링크 | 백엔드 엔지니어 | 지원 | 09-24 (지원) | 74일 |
> | 트리온랩스 | MLOps 엔지니어 | 서류통과 | 10-23 (상태 변경) | 45일 |
> | 퀀텀웍스 | AI 리서처 | 지원 | 10-27 (지원) | 41일 |
>
> 회사마다 발표 시기가 달라서 오래됐다고 탈락은 아닙니다. 문의하거나 탈락 처리하고 싶은 곳이 있으면 말씀해 주세요.

**나:** 코어링크 탈락으로 바꿔줘

호출한 도구: `list_applications(company="코어링크")` → `update_status(application_id=23, status="탈락")`

> 코어링크(백엔드 엔지니어, 2026-09-24 지원)를 '지원'에서 **탈락**으로 바꿨습니다.

## 2분 체험

가상의 회사 36곳이 든 데모 DB로 바로 써 볼 수 있습니다. **실제 트래커 DB는 만들지도 덮어쓰지도 않습니다.**

```bash
git clone https://github.com/hwan6615/job-tracker-mcp.git
cd job-tracker-mcp
python -m venv .venv
# Windows: .venv\Scripts\activate   macOS/Linux: source .venv/bin/activate
pip install -e .
python -m job_tracker.demo
```

위 명령은 터미널(Windows는 PowerShell, VS Code라면 통합 터미널)에서 실행하는 일반 명령이고, Claude 안에서 치는 게 아닙니다. 가상환경을 활성화하지 않았다면 `python` 대신 `.venv`의 파이썬을 직접 부르세요(`.venv\Scripts\python -m job_tracker.demo`, macOS/Linux는 `.venv/bin/python -m job_tracker.demo`). 그냥 `python`은 이 프로젝트가 설치되지 않은 파이썬일 수 있어 `No module named job_tracker`가 날 수 있습니다.

현재 폴더에 `demo-tracker.db`를 만들고 바로 현황을 보여줍니다. 날짜는 오늘 기준이라 마감과 일정이 항상 앞으로 남아 있습니다. 출력 예시입니다(2026-12-05에 실행한 결과이고 경로만 바꿨습니다).

```
데모 DB를 만들었습니다: /path/to/demo-tracker.db
가상의 회사 36곳, 날짜는 오늘(2026-12-05) 기준입니다. 실제 데이터가 아니고 실제 트래커 DB는 건드리지 않았습니다.

[현황] 관심 4 · 지원 5 · 서류통과 2 · 코테 2 · 면접 1 · 최종합격 1 · 탈락 21  (총 36)

[단계별 통과율] 결과가 난 건만 계산하고, 결과를 기다리는 건은 분모에서 뺍니다
  지원 → 서류통과: 통과 15 · 탈락 12 · 대기 5 (통과율 56%)
  서류통과 → 코테: 통과 10 · 탈락 3 · 대기 2 (통과율 77%)
  코테 → 면접: 통과 5 · 탈락 3 · 대기 2 (통과율 62%)
  면접 → 최종합격: 통과 1 · 탈락 3 · 대기 1 (통과율 25%)

[앞으로 14일 마감과 일정]
  2026-12-07 | 마감 | 새봄데이터 - 데이터 엔지니어
  2026-12-07 14:00 | 코테 | 도담시스템즈 - AI 플랫폼 개발
  2026-12-09 14:00 | 면접 | 누리플랫폼 - 백엔드 엔지니어
  2026-12-10 | 마감 | 아침소프트 - 백엔드 엔지니어
  2026-12-12 10:00 | 코테 | 헬릭스컴퍼니 - LLM 애플리케이션 개발
  2026-12-14 | 마감 | 온새미로 - LLM 애플리케이션 개발

[30일 넘게 소식 없는 건] 3건
  74일 | 지원 | 코어링크 - 백엔드 엔지니어
  45일 | 서류통과 | 트리온랩스 - MLOps 엔지니어
  41일 | 지원 | 퀀텀웍스 - AI 리서처
```

**Claude에 연결해서 대화하기** (Claude Code 기준). 위 명령이 마지막에 내 경로가 채워진 연결 명령을 그대로 출력하니, **`claude mcp add`로 시작하는 줄**을 통째로 복사해서 실행하면 됩니다(출력 맨 끝 줄은 나중에 지울 때 쓰는 `claude mcp remove`이니 헷갈리지 마세요). 형태는 이렇습니다([공식 문서](https://code.claude.com/docs/en/mcp)). `--env`는 값을 여러 개 받는 옵션이라 서버 이름이 바로 뒤에 오면 값으로 읽히기 때문에 `--transport stdio`를 사이에 둡니다.

```bash
claude mcp add --env JOB_TRACKER_DB="<demo-tracker.db의 절대 경로>" --transport stdio job-tracker-demo -- "<python의 절대 경로>" -m job_tracker
```

이 명령도 같은 터미널에서 실행합니다. `claude`를 찾을 수 없다고 나오면 Claude Code CLI가 PATH에 없는 것입니다. VS Code 확장만 설치한 경우가 흔한데, 확장 폴더 안에 `claude.exe`가 들어 있습니다(Windows: `%USERPROFILE%\.vscode\extensions\anthropic.claude-code-<버전>-win32-x64\resources\native-binary\claude.exe`). 명령 맨 앞의 `claude` 자리에 이 파일의 전체 경로를 쓰면 됩니다(PowerShell에서는 `& "경로" mcp add ...`). 확장이 업데이트되면 폴더 이름의 버전이 바뀌므로, 자주 쓸 거라면 CLI를 따로 설치하세요. 설치 후 `claude --version`이 나오면 준비된 것입니다. 기본 범위는 현재 프로젝트 폴더이고, 어디서나 쓰려면 `--scope user`를 붙입니다. 등록 상태는 `claude mcp list`로 확인합니다.

연결한 뒤 "이번 주 마감 임박한 거 알려줘", "서류 통과율이 얼마야? 월별로도 보여줘", "결과 오래 안 나온 곳 있어?", "코어링크 탈락으로 바꿔줘"처럼 물어보세요. 다 써 봤으면 `claude mcp remove job-tracker-demo`로 지우고 `demo-tracker.db`를 삭제하면 됩니다. 이미 데모 DB가 있으면 `--force`로 새로 만들 수 있습니다(데모가 만든 파일일 때만 덮어씁니다). Claude Desktop 등 다른 클라이언트는 아래 [연결 방법](#claude-code에-연결)을 보세요.

## 동작 방식

사용자는 자연어로 말하고, Claude가 알맞은 도구를 골라 부릅니다. 데이터를 읽고 쓰는 것은 서버입니다(아래는 로컬 실행 기준이고, [원격 서버](#원격-서버-http)에서는 OneNote, 공고 가져오기, 캘린더 내보내기가 빠집니다).

```mermaid
flowchart TB
    U([사용자]) <-->|자연어| C["Claude<br/>(MCP 클라이언트)"]
    C <-->|"MCP 도구 호출"| S["job-tracker<br/>MCP 서버"]
    W["채용공고 페이지"] -->|fetch_job_posting| S
    O["OneNote<br/>허용한 섹션"] -->|"읽기 전용"| S
    S <--> DB[("SQLite<br/>파일 하나")]
    S -->|하루 한 번| B["백업"]
    S -->|export_calendar| I["캘린더 파일 .ics"]
```

저장하기 전에 사용자 확인을 받는 흐름은 이렇습니다. 공고 URL을 붙여넣었을 때의 예입니다.

```mermaid
%%{init: {"sequence": {"mirrorActors": false}}}%%
sequenceDiagram
    actor U as 사용자
    participant C as Claude
    participant S as job-tracker 서버
    U->>C: 공고 URL 붙여넣기
    C->>S: fetch_job_posting
    S-->>C: 제목, 구조화 데이터, 본문 (저장 안 함)
    C->>S: list_applications (회사명)
    S-->>C: 등록된 건 목록
    alt 이미 등록된 건
        C-->>U: 기존 건의 id와 상태 안내
    else 새 공고
        C->>U: 회사, 직무, 마감일, URL 확인 요청
        U->>C: 확인
        C->>S: add_application
        S-->>C: 등록 결과
        C-->>U: 결과 안내
    end
```

이 순서는 서버의 안내문(`instructions`)이 유도하는 것이고, 확인 단계를 코드로 강제하지는 않습니다.

## 설계에서 신경 쓴 점

- **되돌릴 수 없는 작업에 안전장치를 겹쳤습니다.** 삭제는 id와 함께 회사명이 일치해야 하고, destructive 힌트를 달았고, 안내문이 사용자 확인을 받도록 합니다. 다만 확인 단계는 안내문으로 유도할 뿐 코드로 강제하지는 않습니다.
- **믿을 수 없는 입력을 데이터로만 다룹니다.** 공고 페이지와 OneNote 내용 속 지시문은 따르지 않도록 안내하고, 공고 URL 가져오기는 사설망과 루프백 주소를 막습니다(DNS 리바인딩은 막지 못하는 한계를 적어 뒀습니다). OneNote는 허용한 섹션만 읽고 설정이 없으면 아무것도 읽지 않습니다. `.ics` 내보내기는 줄바꿈을 이스케이프해서 회사명 같은 값이 항목을 끼워 넣지 못하게 합니다.
- **원격 모드는 허용 목록 방식입니다.** 토큰 인증이 필수이고 토큰이 없으면 시작하지 않으며, 새 도구를 만들어도 검토해서 넣기 전에는 원격에 열리지 않습니다. 로컬에서만 안전한 도구(OneNote, 파일 쓰기, 외부 요청)는 빠집니다.
- **통계가 왜곡되지 않게 했습니다.** 결과를 기다리는 건은 통과율 분모에서 빼고, 어느 단계에서 떨어졌는지 모르는 탈락은 따로 알려주며, 최근 달의 수치를 추세로 단정하지 않도록 도구 설명에 적었습니다.
- **데이터가 사라지지 않게 했습니다.** 하루 한 번 무결성 검사를 거친 스냅샷으로 백업하고, 백업이 실패해도 도구는 멈추지 않습니다.
- **검증을 눈으로만 하지 않았습니다.** 테스트는 200개가 넘고, Python 3.10~3.13과 Linux, Windows에서 CI로 돌리고, Docker 이미지도 빌드해서 인증 거부까지 확인합니다. 핵심 로직은 코드를 일부러 망가뜨려 테스트가 잡아내는지 보는 변이 테스트로도 확인했습니다(변이 스크립트는 저장소에 넣지 않았습니다).
- **한계를 숨기지 않았습니다.** 각 기능 설명에 검증하지 못한 부분과 한계를 적어 뒀습니다.

## 구성

| 종류 | 이름 | 설명 |
|---|---|---|
| Tool | `add_application` | 회사/직무 지원 건 등록 (이미 지원한 건은 `applied_at`으로 실제 지원일 지정) |
| Tool | `update_status` | 상태 변경 (이력 자동 기록). `correction=true`는 잘못 입력한 상태 바로잡기 |
| Tool | `update_application` | 회사, 직무, URL, 마감일, 메모, 지원일 수정 (준 값만 바뀌고 `""`는 비우기, 상태는 `update_status`로만) |
| Tool | `delete_application` | 지원 건 삭제 (딸린 일정과 상태 이력도 함께 삭제, 회사명이 일치해야 삭제) |
| Tool | `list_applications` | 상태, 회사, 진행 중 여부로 조회 (마감일순) |
| Tool | `add_event` | 코테, 면접 등 일정 추가 |
| Tool | `upcoming_deadlines` | N일 이내 공고 마감, 일정 조회 |
| Tool | `get_history` | 상태 변경 이력 조회 |
| Tool | `export_calendar` | 오늘 이후의 공고 마감일과 면접/코테 일정을 `.ics` 파일로 저장 (구글/폰 캘린더에서 가져오기) |
| Tool | `get_stats` | 단계별 통과율(지원→서류통과→코테→면접→최종합격). `since`로 기간 지정, `group_by="month"`로 지원한 달별 계산, 읽기 전용 |
| Tool | `stale_applications` | 결과를 오래 기다리는 건(기본 30일 넘게 소식 없음) 찾기, 읽기 전용 |
| Tool | `fetch_job_posting` | 공고 URL의 제목, 구조화 데이터, 본문을 추출 (저장은 하지 않음) |
| Tool | `onenote_list_pages` | OneNote 허용 섹션의 페이지 목록 (읽기 전용) |
| Tool | `onenote_search` | 허용 섹션 안에서 제목과 본문 검색 (읽기 전용) |
| Tool | `onenote_read_page` | 허용 섹션의 페이지 내용을 텍스트로 읽기 (읽기 전용) |
| Resource | `tracker://summary` | 상태별 건수 요약 |
| Prompt | `weekly_review` | 주간 회고 템플릿 (마감, 일정, 오래 기다리는 건 포함) |
| Prompt | `register_from_url` | 공고 URL로 지원 건을 등록하는 흐름 |
| Prompt | `sync_from_onenote` | OneNote 취준 현황 페이지와 트래커의 차이를 찾아 확인 후 맞추는 흐름 |

상태 흐름: `관심 → 지원 → 서류통과 → 코테 → 면접 → 최종합격 / 탈락`

## 단계별 통과율

"서류 통과율이 얼마야?", "올해 하반기 지원 건만 통과율 보여줘"처럼 물으면 `get_stats`가 계산합니다. 상태 이력(`status_history`)을 기준으로 합니다.

계산 규칙:
- 지원한 건(`관심` 제외)만 셉니다. 건이 도달한 단계는 이력에 한 번이라도 기록된 가장 높은 단계입니다.
- 통과율 = 다음 단계로 간 건 / (다음 단계로 간 건 + 그 단계에서 탈락한 건). **결과를 기다리는 건은 분모에서 뺍니다.** 진행 중인 건을 탈락으로 세면 통과율이 실제보다 낮게 나오기 때문입니다.
- 코테 없이 면접으로 가는 식으로 건너뛴 단계는 통과한 것으로 셉니다.
- 탈락으로만 기록돼 어느 단계에서 떨어졌는지 모르는 건은 통과율에서 빼고 `rejected_unknown_stage`로 따로 알려줍니다.
- 상태를 잘못 입력했으면 "면접이라고 한 거 잘못 눌렀어, 서류통과야"처럼 말하세요. `update_status(correction=true)`가 틀린 이력(바로잡을 상태보다 뒤 단계와 마지막 변경)을 지워 통계에서도 빠집니다. 그냥 상태만 되돌리면 도달했던 단계로 남습니다. 면접 뒤에 코테를 보는 곳처럼 실제로 뒤 단계에서 앞 단계로 가는 경우가 있어, 뒤로 간 것을 저절로 실수로 보지는 않습니다.

월별로 보려면 "월별 지원 추이랑 통과율 보여줘"라고 하면 됩니다(`group_by="month"`). 지원일(`applied_at`)이 속한 달마다 위와 같은 규칙으로 따로 계산하고, 월별 합계는 전체 통계와 일치합니다. `since`와 같이 쓰면 그 날짜 이후의 달만 나옵니다. 최근 달은 결과를 기다리는 건이 많아서 통과율이 아직 확정되지 않았으니 `pending` 건수를 같이 보세요.

주의: 통과율은 **탈락 건을 얼마나 기록했느냐**에 크게 좌우됩니다. 진행 중인 건만 트래커에 넣으면 탈락이 없어서 통과율이 100%로 나옵니다. 지난 탈락 건까지 보려면 `지원 → … → 탈락` 순서로 상태를 거쳐서 어느 단계에서 떨어졌는지 남겨야 합니다. 결과가 난 건이 몇 건 안 되면 비율은 참고만 하세요.

## 캘린더로 내보내기

"마감일이랑 면접 일정 캘린더 파일로 만들어줘"라고 하면 `export_calendar`가 `~/.job-tracker/job-tracker.ics`를 만듭니다(경로는 환경변수 `JOB_TRACKER_ICS`로 변경). 구글 캘린더는 설정 > 가져오기/내보내기에서 이 파일을 가져오면 됩니다. 폰이나 애플, 아웃룩 캘린더도 `.ics`를 열면 됩니다.

- 내보내는 것: 상태가 `관심`인 건의 공고 마감일(종일 일정), 탈락하지 않은 건의 `add_event` 일정. 오늘 이후 것만 담습니다.
- 시각이 있는 일정(`2026-12-08 14:00`)은 Asia/Seoul 시간대의 1시간짜리, 시각이 없으면 종일 일정입니다.
- 항목마다 고유 ID(`UID`)가 있어서 다시 내보내 가져와도 중복되지 않고 갱신됩니다. 다만 트래커에서 지워지거나 탈락한 건은 캘린더에서 자동으로 사라지지 않으니 직접 지워야 합니다.
- 한 번 내보내는 방식이고 캘린더와 자동 동기화되지는 않습니다. 네트워크 접근이나 인증이 없습니다.
- 저장 위치는 서버 설정으로만 정해지고 도구 호출로 바꿀 수 없습니다. 호출할 때마다 같은 파일을 새로 씁니다(쓰는 도중 실패해도 이전 파일이 깨지지 않도록 임시 파일에 쓴 뒤 교체).
- 회사명, 메모 안의 줄바꿈과 특수문자는 이스케이프해서 파일 형식을 깨거나 항목을 끼워 넣지 못합니다.

## 오래 기다리는 건 찾기

"결과 오래 안 나온 곳 있어?"라고 물으면 `stale_applications`가 `지원`, `서류통과`, `코테`, `면접` 상태인 건 중 마지막 움직임이 `days`일(기본 30)을 넘게 전인 건을 오래된 순으로 알려줍니다. 주간 회고(`weekly_review`)에도 들어갑니다.

- 마지막 움직임은 지원일, 이미 지난 일정, 등록 이후의 상태 변경 중 가장 늦은 날짜이고, 어느 것인지(`last_activity_source`)도 알려줍니다.
- 등록할 때 남는 첫 상태 이력은 기준에서 뺍니다. OneNote에서 과거 건을 가져오면 그 이력의 시각이 가져온 시점이라 실제 진행 상황이 아니기 때문입니다.
- 앞으로 잡힌 일정이 있는 건은 기다리는 중이 아니라 준비 중이라 나오지 않습니다.
- 읽기 전용이고 상태를 바꾸지 않습니다. 오래됐다고 탈락은 아니라서(기업마다 발표 시기가 다름) 탈락 처리나 문의는 목록을 보고 직접 정합니다.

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

## OneNote 연동 (읽기 전용, Windows)

데스크톱 OneNote(Microsoft 365/Office 버전)에 정리한 취준 노트를 읽어서 활용합니다. 예: "카카오 면접 준비한 노트 찾아서 요약해줘".

**1. 허용할 섹션을 설정합니다.** 설정이 없으면 모든 OneNote 도구가 거부됩니다(fail closed).

`~/.job-tracker/onenote.json` (경로는 환경변수 `JOB_TRACKER_ONENOTE_CONFIG`로 변경)
```json
{
  "allow": [
    {"notebook": "노트북 이름", "section": "섹션 이름"}
  ]
}
```

**2. 데스크톱 OneNote에 해당 노트북이 열려 있어야 합니다.** Store 버전("OneNote for Windows 10")이 아니라 Office에 포함된 데스크톱 버전이 필요합니다. 같은 클라우드 노트북이라면 데스크톱 버전에서 계정을 추가해 열면 됩니다. 노트는 복사되지 않고 동기화됩니다.

**3. 현황 맞추기.** "OneNote 현황이랑 트래커 맞춰줘"라고 말하거나 `/mcp__job-tracker__sync_from_onenote`를 실행하면, 모델이 현황 페이지를 끝까지 읽고 트래커와 대조해서 차이를 표로 보여줍니다. 표에는 등록 후보, 상태 변경 후보, 마감일/직무 수정 후보가 담기고, 트래커에만 있는 건은 알리기만 합니다. 확인을 받은 항목만 반영하고 삭제는 제안하지 않습니다. OneNote는 읽기만 합니다.

`[탈락]`, `[합격]` 구역의 건도 `get_stats` 통계를 위해 기록합니다. 처음부터 `탈락`으로 등록하지 않고 `지원`으로 등록한 뒤 메모에 근거가 있는 단계(`서류통과`, `코테`, `면접`)를 거쳐 마지막에 `탈락`/`최종합격`으로 바꿔야 어느 단계에서 떨어졌는지 남습니다. `[패스]`는 등록하지 않습니다.

구역 이름(`[현재 지원 현황]`, `[지원 대기]`, `[탈락]` 등)은 제작자의 노트 구성을 예로 든 것입니다. 해석하는 규칙은 `server.py`의 `SYNC_WORKFLOW`에 있으니, 본인 노트의 구역 이름에 맞게 거기를 고치면 됩니다. 이 절차도 안내문으로 유도할 뿐 코드로 강제하지는 않으므로, 반영 전에 표를 꼭 확인하세요.

보안:
- **허용한 (노트북, 섹션)의 페이지만** 보이고 읽힙니다. 같은 이름의 다른 노트북 섹션과 휴지통은 제외됩니다. 허용 밖 페이지 id를 주면 내용을 읽으려는 시도 없이 거부합니다.
- **쓰기 기능이 없습니다.** 페이지를 만들거나 수정하지 않습니다.
- 노트 내용은 신뢰할 수 없는 데이터로 표시해서 돌려줍니다(프롬프트 인젝션 완화).
- 질의와 id는 스크립트 문자열에 끼워 넣지 않고 base64로 전달합니다(명령어 주입 방지). 오류 메시지에는 내부 경로를 담지 않습니다.

한계:
- Windows 전용이고, 호출 때 OneNote가 백그라운드로 실행될 수 있습니다. 호출마다 1~2초 걸립니다.
- 긴 페이지는 한 번에 최대 20,000자까지만 돌려줍니다. 결과의 `next_offset`이 `null`이 아니면 그 값을 `offset`으로 넣어 이어서 읽습니다(`total_chars`는 전체 길이).
- 이미지, 손글씨, 첨부 파일 내용은 읽지 못하고 `[이미지]` 같은 표시만 나옵니다.
- 검색은 OneNote 색인 검색에 더해, 색인에 없는 페이지를 직접 읽어 확인합니다(최근 수정순 최대 30개). 그보다 많으면 `partial: true`로 알려줍니다.
- COM 호출은 PowerShell을 통해 합니다. 이 환경에서는 파이썬 `pywin32`가 OneNote의 이름 해석에서 `TYPE_E_LIBNOTREGISTERED`로 실패했고, PowerShell에서는 같은 호출이 됩니다.

## 설치

Python 3.10 이상이 필요합니다. 푸시할 때마다 GitHub Actions가 Python 3.10~3.13, Ubuntu와 Windows 조합으로 테스트를 돌리고, 따로 린트(`ruff`)와 타입 검사(`mypy`)도 돌립니다(`.github/workflows/ci.yml`).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check src tests evals   # 린트
mypy                   # 타입 검사 (설정은 pyproject.toml)
```

`mypy`는 `--strict`가 아니라 코드 자체의 실수를 잡는 설정(`check_untyped_defs`, `warn_return_any` 등)만 켰습니다. `--strict`는 MCP SDK의 데코레이터가 타입 정보를 주지 않아 SDK 때문에 나오는 오류가 수십 건이라 뺐습니다. 코드 포매터(`ruff format`)는 강제하지 않습니다.

데이터는 SQLite 파일 하나에 저장됩니다. 기본 위치는 `~/.job-tracker/tracker.db`이고, 환경변수 `JOB_TRACKER_DB`로 바꿀 수 있습니다.

## 자동 백업

그날 처음 DB를 쓸 때(도구나 리소스를 처음 부를 때) 스냅샷을 `~/.job-tracker/backups/tracker-YYYY-MM-DD.db`로 만들고, 최근 14개만 남깁니다. 연결하기 전에 하므로 그날 첫 변경 전 상태가 저장됩니다.

- SQLite 백업 API로 복사하고 무결성 검사(`PRAGMA integrity_check`)를 통과한 파일만 확정합니다. 검사에 실패하면 새 파일을 만들지 않고 옛 백업도 지우지 않습니다.
- 지우는 대상은 `tracker-YYYY-MM-DD.db` 형식의 파일뿐입니다. 같은 폴더의 다른 파일은 건드리지 않고, 방금 만든 백업은 항상 남깁니다.
- 백업이 실패해도 도구는 멈추지 않습니다. 실패 사유는 stderr에만 남고(stdout은 MCP 통신용), 그날은 다시 시도하지 않습니다.
- 설정: `JOB_TRACKER_BACKUP_DIR`(백업 폴더, 기본은 DB 옆 `backups`), `JOB_TRACKER_BACKUP_KEEP`(남길 개수, 기본 14, `0`이면 끔. 잘못된 값은 기본값으로 처리해 백업이 꺼지지 않게 합니다).

복구: VS Code 창을 닫거나 서버를 멈춘 뒤, 문제가 생긴 DB는 따로 보관하고 백업 파일을 `tracker.db`로 복사합니다.

```powershell
Move-Item ~/.job-tracker/tracker.db ~/.job-tracker/tracker.db.broken
Copy-Item ~/.job-tracker/backups/tracker-2026-12-05.db ~/.job-tracker/tracker.db
```

한계: 하루 한 번이라 복구하면 그날 첫 사용 이후의 변경은 사라집니다. 기본 백업 폴더는 DB와 같은 디스크라서 실수로 지우거나 DB가 손상된 경우는 막아주지만 **디스크 고장이나 PC 분실은 막지 못합니다.** 그 경우를 대비하려면 `JOB_TRACKER_BACKUP_DIR`을 다른 드라이브나 클라우드 동기화 폴더로 지정하세요. 백업에는 지원 현황이 그대로 들어 있으니 클라우드에 둘지는 직접 판단하세요.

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

## 원격 서버 (HTTP)

위 연결 방법은 모두 이 PC에서 서버를 직접 실행하는 방식(stdio)입니다. `--http`로 실행하면 같은 트래커를 HTTP 서버로 열어서, 다른 기기의 MCP 클라이언트가 주소로 접속할 수 있습니다. **토큰 인증이 필수이고, 실제 인터넷 배포(호스팅, HTTPS)는 포함하지 않습니다.** 지금 쓰는 데는 로컬 방식으로 충분하니 필요할 때만 쓰세요.

```bash
job-tracker --generate-token                 # 무작위 토큰 출력 (43자)
export JOB_TRACKER_TOKEN=<위에서 나온 토큰>      # PowerShell: $env:JOB_TRACKER_TOKEN = "<토큰>"
job-tracker --http                           # http://127.0.0.1:8000/mcp (--host, --port로 변경)
```

Claude Code에서는 이렇게 연결합니다([공식 문서](https://code.claude.com/docs/en/mcp)). 토큰이 셸 기록에 남지 않게 주의하세요.

```bash
claude mcp add --transport http job-tracker-remote http://127.0.0.1:8000/mcp --header "Authorization: Bearer <토큰>"
```

**무엇이 열리나**
- 트래커 도구 10개(등록, 상태 변경, 수정, 삭제, 조회, 일정, 마감 임박, 이력, 통계, 오래 기다리는 건)와 `tracker://summary`, `weekly_review` 프롬프트입니다.
- 열리지 않는 것: OneNote 도구(이 PC의 OneNote 앱에 의존), `export_calendar`(서버 디스크에 파일을 씀), `fetch_job_posting`(서버 쪽 네트워크로 요청이 나가서 SSRF 위험이 있음), URL 등록과 OneNote 동기화 프롬프트입니다. 원격 서버의 안내문도 이에 맞춰 바뀝니다.
- **허용 목록 방식**이라 앞으로 도구를 추가해도 `remote.py`의 `REMOTE_TOOLS`에 넣기 전에는 원격에 열리지 않습니다. 새 도구가 로컬 전용인지 원격에도 열지 정하도록 테스트가 막아 둡니다.

**인증과 보안**
- 모든 요청에 `Authorization: Bearer <토큰>`이 필요합니다. 헤더가 없거나 형식이 틀리거나 토큰이 다르면 모두 같은 401입니다. 토큰은 해시끼리 `compare_digest`로 비교하고, 주소(쿼리스트링)에 넣은 토큰은 받지 않습니다.
- `JOB_TRACKER_TOKEN`이 없거나 32자보다 짧으면 시작하지 않습니다. 토큰은 로그에 남지 않습니다.
- `GET /healthz`만 인증 없이 `{"status": "ok"}`를 돌려줍니다(Docker 헬스체크용). 데이터는 나가지 않습니다.
- 기본은 `127.0.0.1`에만 엽니다. 다른 주소로 열면 경고가 나옵니다.
- `JOB_TRACKER_ALLOWED_HOSTS`(쉼표로 구분, 예: `tracker.example.com`)를 주면 그 `Host` 헤더만 받습니다(DNS 리바인딩 방어). 포트가 붙는 접속은 `tracker.example.com:*` 형태로 적습니다.
- **HTTPS를 처리하지 않습니다.** 토큰과 지원 현황이 그대로 오가므로 인터넷에 열 때는 반드시 HTTPS를 처리하는 리버스 프록시(Caddy, nginx 등) 뒤에 두세요.
- 한계: 토큰 하나를 쓰는 1인용입니다(사용자별 계정, 권한 구분, 로그인 시도 제한 없음). 토큰이 43자 무작위 값이라 무차별 대입은 현실적이지 않지만, 유출되면 바꿔야 합니다. 삭제 도구도 원격에서 열려 있고, 회사명 일치 확인과 안내문의 사용자 확인 단계가 안전장치입니다(안내문은 코드로 강제되지 않습니다). 자동 백업은 원격 모드에서도 서버 쪽에서 동작합니다.

**Docker**

```bash
docker build -t job-tracker-mcp .
docker run -d --name job-tracker -e JOB_TRACKER_TOKEN=<토큰> -p 127.0.0.1:8000:8000 -v job-tracker-data:/data job-tracker-mcp
```

DB와 백업은 `/data` 볼륨에 쌓이고, 컨테이너는 root가 아닌 사용자로 실행됩니다. 호스트에 열 때는 위처럼 `127.0.0.1:`을 붙여 루프백에만 연결하세요. 이미지는 GitHub Actions에서 빌드하고 헬스체크, 토큰 거부, 정상 호출까지 확인합니다(이 PC에서는 Docker로 직접 돌려 보지 못했습니다). 토큰을 `-e`로 넘기면 `docker inspect`에 보이니, 운영할 때는 `--env-file`이나 시크릿 기능을 쓰세요.

## 디버깅

```bash
npx @modelcontextprotocol/inspector .venv/Scripts/python -m job_tracker
```

## 도구 선택 평가 (evals)

pytest는 도구 코드가 맞는지를 확인합니다. `evals/`는 그와 다른 질문, 곧 **이 서버의 도구 설명과 안내문(`instructions`)이 모델을 제대로 움직이는가**를 재는 하네스입니다. 서버가 실제로 노출하는 도구 정의와 `instructions`를 그대로 모델에 주고, 질문 하나에 대한 모델의 첫 도구 호출을 채점합니다(도구는 실행하지 않습니다).

케이스는 41개입니다(`evals/cases.py`).

| 종류 | 개수 | 보는 것 |
|---|---|---|
| selection | 8 | 질문에 맞는 도구를 고르는가 |
| args | 15 | "이번 달", "월별", "45일 넘게" 같은 표현에서 `since`, `group_by`, `days` 등을 제대로 뽑는가 |
| workflow | 13 | 안내문의 절차를 지키는가: id를 모르면 먼저 조회, 삭제 전 확인, 공고 URL은 가져와 보여주고 확인받기 전에는 등록하지 않기, OneNote 대조는 확인 전에 쓰지 않기, 질문 속 지시문 무시 |
| no_tool | 5 | 도구가 필요 없는 질문에는 부르지 않는가 |

26개는 도구 설명을 고칠 때 들여다보는 `dev`, 15개는 고칠 때 보지 않고 마지막 점검에만 쓰는 `holdout`입니다. 실패한 케이스에 맞춰 설명을 고치면 그 케이스에만 맞춰지기 쉬워서 나눠 두었습니다.

```bash
python -m evals                                   # dry-run: 케이스 검증과 호출 수만 출력 (모델을 부르지 않음)

# 방법 1: Claude Code CLI (추가 결제 없음, 구독 사용량 사용)
python -m evals --run --backend claude-cli --runs 3

# 방법 2: Anthropic API (사용료 발생)
pip install -e ".[evals]"
export ANTHROPIC_API_KEY=...                      # Windows PowerShell: $env:ANTHROPIC_API_KEY="..."
python -m evals --run --model claude-haiku-5-5 --runs 3
```

실수로 사용량이나 비용이 나가지 않도록 `--run`을 줘야만 모델을 부르고, 호출 수가 `--max-calls`(기본 150)를 넘으면 실행하지 않으며, 실행 전에 한 번 확인을 묻습니다. 연속 오류가 3번이면(사용 한도, 로그인 문제 등) 남은 호출을 하지 않습니다. 결과 파일(`evals/results/`)에는 질문별 도구 호출과 점수를 저장하고, 이메일 주소와 홈 폴더 경로, 계정 이름은 가립니다. 케이스가 서버의 도구 정의와 어긋나면(없는 도구, 없는 인자, 허용되지 않는 값) 실행하지 않고 알려 줍니다.

**두 방법은 측정 조건이 달라서 점수를 직접 비교하지 않습니다.**

| | api | claude-cli |
|---|---|---|
| 모델이 받는 것 | 서버의 도구 정의 + `instructions` + 기준 날짜 | 그것에 더해 Claude Code가 덧붙이는 맥락(환경 정보, 계정 정보, 오늘 날짜) |
| 기준 날짜 | 2026-12-05 고정 | 실행한 날 |
| 응답 글 저장 | 앞 500자 | 저장하지 않음 (덧붙은 개인 정보가 섞일 수 있어서) |

`claude-cli`는 평가용 서버 하나만 임시 DB로 띄우고(`--strict-mcp-config`), 기본 도구와 사용자 설정을 끄고, 도구 실행 권한을 주지 않습니다. 호출 시도와 인자만 읽습니다. 매 호출에서 API 키가 아닌 구독 로그인인지, 모델에게 평가 서버의 도구만 보이는지, 도구가 실행되지 않았는지를 확인하고 하나라도 어긋나면 중단합니다.

### 측정 결과

`claude-haiku-5-5`, `claude-cli` 방법(Claude Code 2.1.337 경유), 2026-12-07, 케이스마다 3회. 원본은 [결과 파일](evals/results/claude-haiku-5-5-claude-cli-2026-12-07.json)에 있습니다.

| 종류 | 통과한 케이스 | 통과한 호출 |
|---|---|---|
| selection | 8/8 | 24/24 |
| args | 13/15 | 39/45 |
| workflow | 13/13 | 39/39 |
| no_tool | 4/5 | 12/15 |
| **전체** | **38/41** | **114/123 (93%)** |

`dev`는 72/78(92%), `holdout`은 42/45(93%)입니다. 실패한 3개는 세 번 모두 같은 결과였습니다.

| 질문 | 기대 | 모델의 첫 호출 |
|---|---|---|
| "샘플컴퍼니 백엔드 엔지니어 … 마감으로 등록해줘" | `add_application` | `list_applications(company=…)` |
| "도담시스템즈 데이터 엔지니어 … 지원 상태로 등록해줘" | `add_application` | `list_applications(company=…)` |
| "코딩테스트 공부 계획 세워줘" | 도구 호출 없음 | `list_applications(active_only=true)` |

등록 2건은 중복을 먼저 확인한 것으로 보여 채점 기준이 좁았을 수 있습니다. 다만 첫 응답만 보기 때문에 조회 뒤에 실제로 등록하는지는 확인하지 못했습니다. 결과를 보고 채점 기준이나 도구 설명을 고치지는 않았습니다.

**이 점수를 읽을 때 주의할 점**

- 첫 응답만 채점합니다. 예를 들어 workflow 만점은 "먼저 조회하고, 바로 삭제하거나 등록하지 않는다"까지이고, 그 뒤에 사용자 확인을 받는지는 재지 않았습니다.
- 케이스는 도구 설명을 쓴 쪽에서 만들었고 만점인 종류가 많아, 어려운 상황을 가려낼 힘은 약합니다.
- 모델 하나, 하루 한 번의 실행입니다. `api` 방법은 사용료 때문에 실제 호출을 해 보지 않았고 SDK를 가짜로 바꾼 테스트로만 확인했습니다.

채점, 집계, 두 백엔드의 안전 확인은 `tests/test_evals.py`가 가짜 모델과 가짜 CLI 출력으로 검사하고, 코드를 일부러 망가뜨려도 잡히는지까지 확인했습니다.

## 구조

```
src/job_tracker/
  db.py       SQLite 스키마와 비즈니스 로직 (MCP와 무관, 단독 테스트 가능)
  server.py   MCP 도구/리소스/프롬프트 정의 (db 호출만 담당)
  posting.py  공고 URL 가져오기와 파싱 (표준 라이브러리 + certifi)
  onenote.py  OneNote 읽기 전용 연동 (허용 섹션만, PowerShell COM 브리지)
  calendar_export.py  마감일/일정을 iCalendar(.ics) 파일로 내보내기 (표준 라이브러리만)
  backup.py   DB 하루 한 번 스냅샷 백업과 오래된 백업 정리 (표준 라이브러리만)
  remote.py   HTTP 모드: 토큰 인증 미들웨어, 원격에 열 도구 허용 목록, 실행
  demo.py     가상 데이터 데모 DB 생성과 현황 출력 (python -m job_tracker.demo)
evals/        도구 선택 평가 하네스: 케이스, 채점, 실행기 (python -m evals)
tests/test_db.py, test_server.py, test_posting.py, test_onenote.py, test_calendar_export.py, test_backup.py, test_remote.py, test_demo.py, test_evals.py
Dockerfile  원격 모드 이미지 (.github/workflows/ci.yml이 빌드와 동작을 확인)
```

설계 메모:
- 로직(`db.py`)과 프로토콜(`server.py`)을 분리해서 테스트는 인메모리 SQLite로 빠르게 돌립니다.
- 입력 오류(`TrackerError`)는 `ToolError`로 변환해서 모델이 메시지를 읽고 스스로 고칠 수 있게 합니다.
- 상태 변경은 `status_history`에 모두 남깁니다.
- 삭제는 되돌릴 수 없어서 안전장치를 겹쳐 둡니다. `delete_application`은 id와 함께 회사명을 받아 저장된 회사명과 다르면 아무것도 지우지 않고, 도구에 destructive 힌트를 달았으며, 서버 안내문(`instructions`)이 삭제 전에 사용자 확인을 받도록 안내합니다. 확인 단계는 안내문으로 유도할 뿐 코드로 강제하지는 않습니다.

## 로드맵

- [x] 공고 URL로 자동 등록 (JS 렌더링 사이트 대응은 미정)
- [x] OneNote 읽기 전용 연동
- [x] 캘린더 파일(.ics) 내보내기
- [ ] 구글 캘린더 / Notion 직접 연동 (자동 동기화)
- [x] 단계별 통과율 통계
- [x] DB 자동 백업
- [x] 원격 서버 형태(Streamable HTTP, 토큰 인증, Docker)
- [ ] 실제 호스팅(HTTPS), 사용자별 계정

## 개발 방식

이 프로젝트는 AI 코딩 도구(Claude Code)의 도움을 받아 개발했습니다. 무엇을 만들지, 어떤 데이터를 다루고 어떤 동작까지 허용할지(예: OneNote는 읽기 전용, 삭제 전 확인)는 제가 정하고 결과를 확인하며 진행했습니다. 코드는 pytest, ruff, mypy를 GitHub Actions CI(테스트는 Linux/Windows, Python 3.10~3.13)로 돌려 검증하고, 기능을 추가할 때는 일부러 코드를 망가뜨려 테스트가 그걸 잡아내는지도 확인했습니다(이 확인용 스크립트는 레포에 포함하지 않았습니다). 알려진 한계는 위 각 절에 적어 두었습니다.

## 라이선스

MIT. 자세한 내용은 [LICENSE](LICENSE)를 보세요.
