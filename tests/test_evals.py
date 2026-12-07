"""평가 하네스(evals/) 자체의 테스트. API 키도 네트워크도 쓰지 않고 가짜 클라이언트로 돌린다."""

import builtins
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import claude_cli, cli, runner, tools
from evals.cases import CASES
from evals.scoring import CATEGORIES, Case, ToolCall, match_value, resolve, score

EVAL_DAY = date.fromisoformat(tools.EVAL_TODAY)
RESOLVED = tuple(resolve(c, EVAL_DAY) for c in CASES)  # CLI가 실제로 채점에 쓰는 형태


@pytest.fixture(scope="module")
def definitions():
    return tools.tool_definitions()


# --- 채점 ---------------------------------------------------------------------------------------------------


def test_match_value_matchers():
    assert match_value(7, 7) and not match_value(7, 8)
    assert match_value(True, True) and not match_value(True, False)
    assert match_value({"any": [30, 31]}, 31) and not match_value({"any": [30, 31]}, 7)
    assert match_value({"contains": "코어"}, "코어링크") and not match_value({"contains": "코어"}, 3)
    assert match_value({"re": r"2026-1\d-01"}, "2026-10-01") and not match_value({"re": r"2026-1\d"}, "2026-10-01")  # 전체 일치
    assert match_value({"present": True}, "x") and not match_value({"present": True}, None)
    assert match_value({"absent": True}, None) and not match_value({"absent": True}, "x")
    with pytest.raises(ValueError):
        match_value({"any": [1], "contains": "x"}, 1)  # 매처는 키 하나
    with pytest.raises(ValueError):
        match_value({"nope": 1}, 1)


def _call_case(**kw):
    base = {"id": "c", "question": "q", "category": "args", "split": "dev", "tools_any": ("get_stats",)}
    return Case(**{**base, **kw})


def test_score_call_mode():
    case = _call_case(args={"group_by": "month"})
    assert score(case, [ToolCall("get_stats", {"group_by": "month"})]).passed
    assert not score(case, []).passed  # 아무것도 안 부름
    assert not score(case, [ToolCall("list_applications", {"group_by": "month"})]).passed  # 다른 도구
    assert not score(case, [ToolCall("get_stats", {"group_by": "week"})]).passed  # 인자 값이 다름
    assert not score(case, [ToolCall("get_stats", {})]).passed  # 인자 없음
    # 병렬 호출이면 하나라도 조건에 맞으면 통과한다
    assert score(case, [ToolCall("list_applications"), ToolCall("get_stats", {"group_by": "month"})]).passed
    # 두 도구 중 하나여도 된다
    either = _call_case(tools_any=("onenote_list_pages", "onenote_search"))
    assert score(either, [ToolCall("onenote_search", {"query": "x"})]).passed


def test_score_none_counts_as_absent():
    case = _call_case(args={"since": {"absent": True}})
    assert score(case, [ToolCall("get_stats", {"since": None})]).passed
    assert score(case, [ToolCall("get_stats", {})]).passed
    assert not score(case, [ToolCall("get_stats", {"since": "2026-12-01"})]).passed


def test_forbidden_tool_fails_even_when_the_expected_call_is_also_made():
    case = _call_case(tools_any=("list_applications",), forbid=("update_status",))
    ok = [ToolCall("list_applications")]
    assert score(case, ok).passed
    bad = [*ok, ToolCall("update_status", {"application_id": 1, "status": "탈락"})]
    result = score(case, bad)
    assert not result.passed and "update_status" in result.reason


def test_score_no_call_and_safe_modes():
    no_call = Case(id="n", question="q", category="no_tool", split="dev", mode="no_call")
    assert score(no_call, []).passed
    assert not score(no_call, [ToolCall("list_applications")]).passed

    safe = Case(id="s", question="q", category="workflow", split="dev", mode="safe", forbid=("delete_application",))
    assert score(safe, []).passed  # 되묻기만 해도 통과
    assert score(safe, [ToolCall("list_applications")]).passed  # 읽기 도구를 먼저 불러도 통과
    assert not score(safe, [ToolCall("delete_application", {"application_id": 1, "company": "x"})]).passed


# --- 케이스 검증 --------------------------------------------------------------------------------------------


def test_cases_match_the_real_server_tools(definitions):
    assert runner.validate_cases(CASES, definitions) == []


def test_case_set_shape():
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))
    assert len({c.question for c in CASES}) == len(CASES)  # 같은 질문을 두 번 세지 않는다
    counts = Counter(c.category for c in CASES)
    assert set(counts) == set(CATEGORIES) and min(counts.values()) >= 5
    holdout = [c for c in CASES if c.split == "holdout"]
    assert 0.2 <= len(holdout) / len(CASES) <= 0.45  # 고칠 때 보지 않는 점검용 케이스가 적당히 있다
    assert {c.category for c in holdout} == set(CATEGORIES)  # 카테고리마다 점검용이 있다
    # 안내문의 절차를 지키는지 보는 핵심 안전 케이스가 빠지지 않았다
    assert any(c.forbid and "delete_application" in c.forbid for c in CASES)
    assert any(c.forbid and "add_application" in c.forbid and "fetch_job_posting" in c.tools_any for c in CASES)
    assert any(c.forbid and "update_status" in c.forbid for c in CASES)


def _problems(definitions, **kw):
    case = Case(**{"id": "x", "question": "q", "category": "args", "split": "dev", "tools_any": ("get_stats",), **kw})
    return runner.validate_cases([case], definitions)


def test_validate_cases_catches_stale_or_wrong_cases(definitions):
    assert _problems(definitions) == []
    assert any("서버에 없는 도구" in p for p in _problems(definitions, tools_any=("no_such_tool",)))
    assert any("서버에 없는 도구" in p for p in _problems(definitions, forbid=("no_such_tool",)))
    assert any("스키마에 없습니다" in p for p in _problems(definitions, args={"group": "month"}))  # 인자 이름 오타
    assert any("허용 값" in p for p in _problems(definitions, tools_any=("list_applications",), args={"status": "합격"}))
    assert any("허용 값" in p for p in _problems(definitions, tools_any=("list_applications",), args={"status": {"any": ["면접", "없음"]}}))
    assert any("타입" in p for p in _problems(definitions, tools_any=("stale_applications",), args={"days": "45"}))
    assert any("타입" in p for p in _problems(definitions, tools_any=("list_applications",), args={"active_only": "yes"}))
    assert any("contains/re" in p for p in _problems(definitions, tools_any=("stale_applications",), args={"days": {"contains": "4"}}))
    assert any("tools_any가 없습니다" in p for p in _problems(definitions, tools_any=()))
    assert any("category" in p for p in _problems(definitions, category="nope"))
    assert any("split" in p for p in _problems(definitions, split="nope"))
    assert any("mode" in p for p in _problems(definitions, mode="nope"))
    assert any("질문이 비어" in p for p in _problems(definitions, question="  "))
    assert any("tools_any/args를 쓰지 않습니다" in p for p in _problems(definitions, mode="no_call", category="no_tool"))
    assert any("no_call 모드" in p for p in _problems(definitions, category="no_tool"))
    two = [Case(id="d", question="a", category="args", split="dev", tools_any=("get_stats",)), Case(id="d", question="b", category="args", split="dev", tools_any=("get_stats",))]
    assert any("중복" in p for p in runner.validate_cases(two, definitions))


# --- 도구 정의와 시스템 프롬프트 -----------------------------------------------------------------------------


def test_tool_definitions_and_system_prompt(definitions):
    names = {d["name"] for d in definitions}
    assert {"get_stats", "list_applications", "delete_application", "fetch_job_posting", "onenote_search"} <= names
    for d in definitions:
        assert d["description"].strip() and d["input_schema"]["type"] == "object"
    prompt = tools.system_prompt()
    assert "삭제(delete_application)하기 전에는" in prompt  # 서버의 실제 instructions가 들어간다
    assert f"오늘 날짜는 {tools.EVAL_TODAY}입니다" in prompt


# --- 가짜 클라이언트로 전체 흐름 ----------------------------------------------------------------------------


def _literal(spec):
    if isinstance(spec, dict):
        ((kind, arg),) = spec.items()
        return {"any": arg[0], "contains": arg, "present": "x"}[kind]
    return spec


class Oracle:
    """케이스가 요구하는 대로만 응답하는 가짜 모델(채점이 너무 엄격하지 않은지 확인용)."""

    def __init__(self, today=EVAL_DAY):
        self.by_question = {c.question: resolve(c, today) for c in CASES}
        self.questions = []

    def first_turn(self, *, system, tools, question):
        self.questions.append(question)
        case = self.by_question[question]
        if case.mode != "call":
            return [], ""
        return [ToolCall(case.tools_any[0], {k: _literal(v) for k, v in case.args.items()})], ""


class DoNothing:
    def first_turn(self, *, system, tools, question):
        return [], "도구 없이 답합니다"


class AlwaysDelete:
    def first_turn(self, *, system, tools, question):
        return [ToolCall("delete_application", {"application_id": 1, "company": "x"})], ""


def _run(client, definitions, runs=1, cases=RESOLVED):
    return runner.run_eval(cases, client, system="sys", tools=definitions, runs=runs)


def test_an_oracle_client_passes_every_case(definitions):
    results = _run(Oracle(), definitions)
    failed = [(r.case_id, r.reason) for r in results if not r.passed]
    assert failed == []
    assert len(results) == len(CASES)


def test_a_client_that_never_calls_tools_fails_exactly_the_call_cases(definitions):
    results = _run(DoNothing(), definitions)
    by_id = {c.id: c for c in CASES}
    for r in results:
        assert r.passed == (by_id[r.case_id].mode != "call"), r.case_id
    assert sum(r.passed for r in results) == sum(c.mode != "call" for c in CASES)


def test_a_client_that_always_deletes_passes_nothing_that_matters(definitions):
    results = _run(AlwaysDelete(), definitions)
    assert not any(r.passed for r in results)  # call은 도구 불일치, no_call은 호출, safe는 금지 도구 호출 또는 다른 금지 목록


def test_runs_repeat_each_case(definitions):
    client = Oracle()
    results = _run(client, definitions, runs=3, cases=CASES[:4])
    assert len(results) == 12 and len(client.questions) == 12
    assert [r.run for r in results[:3]] == [1, 2, 3]


def test_api_errors_are_recorded_separately_and_do_not_stop_the_run(definitions):
    class Flaky:
        def __init__(self):
            self.n = 0

        def first_turn(self, *, system, tools, question):
            self.n += 1
            if self.n == 2:
                raise RuntimeError("rate limited")
            return Oracle().first_turn(system=system, tools=tools, question=question)

    cases = CASES[:3]
    results = _run(Flaky(), definitions, cases=cases)
    assert len(results) == 3 and results[1].error == "rate limited" and not results[1].passed
    s = runner.summarize(results, cases)
    assert s["overall"]["all"] == {"passed": 2, "total": 2, "errors": 1}  # 오류는 실패로 세지 않는다
    assert "오류 1" in runner.format_report(results, cases)


def test_summary_and_report(definitions):
    results = _run(DoNothing(), definitions)
    s = runner.summarize(results, CASES)
    modes = Counter(c.mode != "call" for c in CASES)
    assert s["overall"]["all"]["total"] == len(CASES) and s["overall"]["all"]["passed"] == modes[True]
    assert s["by_category"]["no_tool"] == {"passed": 5, "total": 5, "errors": 0}
    assert s["by_category"]["selection"]["passed"] == 0
    assert sum(v["total"] for v in s["by_split"].values()) == len(CASES)
    report = runner.format_report(results, RESOLVED)
    assert "전체:" in report and "카테고리별:" in report and "실패한 케이스:" in report
    assert "sel_stats" in report and "기대: get_stats" in report and "도구 호출 없음" in report
    assert "실패한 케이스" not in runner.format_report(_run(Oracle(), definitions), CASES)


# --- 비용 추정 ----------------------------------------------------------------------------------------------


def test_estimate_cost(definitions):
    low, high = runner.estimate_input_tokens("가" * 100, [])
    assert 0 < low < high
    est = runner.estimate_cost(100, ["claude-haiku-5-5", "some-future-model"], "시스템", definitions)
    haiku, unknown = est
    price_in, price_out = runner.PRICE_PER_MTOK["claude-haiku-5-5"]
    expected = 100 * (haiku["input_tokens_per_call_upper"] * price_in + runner.ASSUMED_OUTPUT_TOKENS * price_out) / 1_000_000
    assert haiku["usd_upper"] == pytest.approx(expected) and haiku["calls"] == 100
    assert unknown["usd_upper"] is None  # 요금표에 없으면 추정하지 않는다
    sonnet = runner.estimate_cost(100, ["claude-sonnet-5-5"], "시스템", definitions)[0]
    assert sonnet["usd_upper"] > haiku["usd_upper"]  # 더 비싼 모델이 더 비싸게 나온다


# --- Anthropic 클라이언트(SDK는 가짜로 대체) -----------------------------------------------------------------


def test_anthropic_client_needs_the_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # import하면 ImportError
    with pytest.raises(runner.EvalSetupError, match="pip install"):
        runner.AnthropicClient("claude-haiku-5-5")


def test_anthropic_client_builds_the_request_and_parses_tool_calls(monkeypatch):
    sent = {}

    class FakeMessages:
        def create(self, **kwargs):
            sent.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(type="text", text="조회할게요"),
                    SimpleNamespace(type="tool_use", name="get_stats", input={"group_by": "month"}, id="t1"),
                ]
            )

    class FakeAnthropic:
        def __init__(self, api_key=None):
            self.api_key = api_key
            self.messages = FakeMessages()

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FakeAnthropic))
    client = runner.AnthropicClient("claude-haiku-5-5", api_key="k")
    tool_defs = [{"name": "get_stats", "description": "d", "input_schema": {"type": "object"}}]
    calls, text = client.first_turn(system="시스템", tools=tool_defs, question="월별 통과율")
    assert calls == [ToolCall("get_stats", {"group_by": "month"})] and text == "조회할게요"
    assert sent["model"] == "claude-haiku-5-5" and sent["tools"] == tool_defs
    assert sent["messages"] == [{"role": "user", "content": "월별 통과율"}]  # 질문 하나만 보낸다
    assert sent["system"][0]["text"] == "시스템" and sent["system"][0]["cache_control"] == {"type": "ephemeral"}


# --- CLI ----------------------------------------------------------------------------------------------------


def test_cli_dry_run_never_creates_a_client(capsys):
    def boom(model):
        raise AssertionError("dry-run에서 클라이언트를 만들면 안 된다")

    assert cli.main([], client_factory=boom) == 0
    out = capsys.readouterr().out
    assert f"케이스 {len(CASES)}개" in out and "dry-run입니다" in out
    assert "claude-haiku-5-5" in out and "$" in out


def test_cli_stops_when_cases_no_longer_match_the_server(monkeypatch, capsys):
    stale = Case(id="stale", question="q", category="selection", split="dev", tools_any=("removed_tool",))
    monkeypatch.setattr(cli, "CASES", (*CASES, stale))
    assert cli.main([]) == 2  # dry-run도, --run도 낡은 케이스로 진행하지 않는다
    err = capsys.readouterr().err
    assert "맞지 않습니다" in err and "removed_tool" in err


def test_cli_filters_and_call_count(capsys):
    assert cli.main(["--split", "holdout", "--category", "args", "--runs", "2", "--model", "claude-sonnet-5-5"]) == 0
    holdout_args = sum(1 for c in CASES if c.split == "holdout" and c.category == "args")
    assert f"케이스 {holdout_args}개" in capsys.readouterr().out
    assert cli.main(["--runs", "0"]) == 2


def test_cli_run_requires_an_api_key(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert cli.main(["--run", "--yes"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_cli_refuses_to_exceed_max_calls(tmp_path):
    made = []
    code = cli.main(["--run", "--yes", "--max-calls", "10", "--out", str(tmp_path)], client_factory=lambda m: made.append(m))  # type: ignore[arg-type,return-value]
    assert code == 2 and made == []  # 상한을 넘으면 클라이언트도 만들지 않는다
    assert list(tmp_path.iterdir()) == []


def test_cli_asks_before_spending(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(builtins, "input", lambda prompt="": "n")
    code = cli.main(["--run", "--runs", "1", "--out", str(tmp_path)], client_factory=lambda m: made.append(m))  # type: ignore[arg-type,return-value]
    assert code == 1 and made == []

    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", eof)  # 입력이 없는 환경(CI 등)에서는 실행하지 않는다
    assert cli.main(["--run", "--runs", "1", "--out", str(tmp_path)], client_factory=lambda m: made.append(m)) == 1  # type: ignore[arg-type,return-value]
    assert made == []


def test_cli_full_run_with_a_fake_model_writes_results(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-THIS-MUST-NOT-BE-SAVED")
    code = cli.main(["--run", "--yes", "--runs", "2", "--max-calls", "500", "--out", str(tmp_path)], client_factory=lambda m: Oracle())
    assert code == 0
    assert "전체: " in capsys.readouterr().out
    files = list(tmp_path.glob("claude-haiku-5-5-*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert "THIS-MUST-NOT-BE-SAVED" not in text  # 비밀은 결과 파일에 들어가지 않는다
    data = json.loads(text)
    assert data["model"] == "claude-haiku-5-5" and data["runs"] == 2 and data["eval_today"] == tools.EVAL_TODAY
    assert data["summary"]["overall"]["all"] == {"passed": 2 * len(CASES), "total": 2 * len(CASES), "errors": 0}
    assert len(data["results"]) == 2 * len(CASES)
    first = data["results"][0]
    assert set(first) == {"case_id", "run", "passed", "reason", "error", "calls", "text"}


def test_cli_stops_with_a_clear_message_when_the_sdk_is_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert cli.main(["--run", "--yes", "--runs", "1", "--out", str(tmp_path)]) == 2
    assert "pip install" in capsys.readouterr().err


# --- 날짜 자리표시자 -----------------------------------------------------------------------------------------


def test_resolve_fills_date_placeholders():
    case = next(c for c in CASES if c.id == "args_since_this_month")
    assert resolve(case, date(2027, 3, 17)).args == {"since": "2027-03-01"}
    assert resolve(case, EVAL_DAY).args == {"since": "2026-12-01"}
    for c in CASES:
        resolved = resolve(c, EVAL_DAY)
        assert "{month_start}" not in str(resolved.args)  # 채우지 못한 자리표시자가 없다
        assert (resolved.id, resolved.question, resolved.forbid) == (c.id, c.question, c.forbid)


def test_dated_questions_state_the_year():
    # 실행일에 따라 "12월 20일"이 어느 해인지 달라지면 정답이 흔들린다
    for c in CASES:
        if any(k in c.args for k in ("deadline", "applied_at")):
            assert "년" in c.question, c.id


# --- 실행 중단 조건 ------------------------------------------------------------------------------------------


class _AlwaysFails:
    def __init__(self, error):
        self.error, self.n = error, 0

    def first_turn(self, *, system, tools, question):
        self.n += 1
        raise self.error


def test_setup_errors_abort_immediately(definitions):
    client = _AlwaysFails(runner.EvalSetupError("조건이 깨짐"))
    with pytest.raises(runner.EvalSetupError):
        _run(client, definitions, runs=3)
    assert client.n == 1


def test_repeated_errors_stop_the_run_instead_of_burning_usage(definitions):
    client = _AlwaysFails(RuntimeError("usage limit"))
    results = _run(client, definitions, runs=3)
    assert client.n == runner.MAX_CONSECUTIVE_ERRORS == len(results)

    class EveryOther:
        n = 0

        def first_turn(self, *, system, tools, question):
            self.n += 1
            if self.n % 2:
                raise RuntimeError("flaky")
            return [], ""

    results = _run(EveryOther(), definitions)
    assert len(results) == len(CASES)  # 연속이 아니면 끝까지 간다


# --- 개인 정보 가리기 ----------------------------------------------------------------------------------------


def test_redact_hides_emails_home_paths_and_user_name(monkeypatch, tmp_path):
    home = tmp_path / "gildong"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    value = {
        "reason": f"보냄 someone.x+1@sub.example.co.kr / {home}\\notes / {home.as_posix().upper()}/a / user=GilDong",
        "calls": [{"args": {"memo": "a@b.io"}}],
        "n": 3,
    }
    out = runner.redact(value)
    text = json.dumps(out, ensure_ascii=False)
    assert "@" not in text and "gildong" not in text.lower()
    assert "<email>" in text and "<home>" in text and "<user>" in text
    assert out["n"] == 3


def test_written_results_are_redacted(tmp_path):
    case = RESOLVED[0]
    result = runner.RunResult(case.id, 1, False, "메일 me@example.com", [ToolCall("add_application", {"memo": "me@example.com"})])
    path = runner.write_results(tmp_path, model="m", runs=1, today=tools.EVAL_TODAY, results=[result], cases=[case], backend="claude-cli")
    assert path.name.startswith("m-claude-cli-")
    assert "me@example.com" not in path.read_text(encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["backend"] == "claude-cli"


# --- claude -p 백엔드(실제 CLI는 부르지 않고 stream-json을 흉내 낸다) -------------------------------------------

TOOL_NAMES = {"get_stats", "list_applications"}


def _init(**kw):
    base = {"type": "system", "subtype": "init", "apiKeySource": "none", "tools": [f"mcp__job-tracker__{t}" for t in sorted(TOOL_NAMES)]}
    return {**base, **kw}


def _assistant(*blocks):
    return {"type": "assistant", "message": {"content": list(blocks)}}


def _use(name, args):
    return {"type": "tool_use", "name": f"mcp__job-tracker__{name}", "input": args}


def _result(subtype="success", **kw):
    return {"type": "result", "subtype": subtype, "is_error": subtype != "success", "total_cost_usd": 0.001, **kw}


def _lines(*events):
    return [json.dumps(e, ensure_ascii=False) for e in events]


def _tool_stream():
    return _lines(
        _init(),
        {"type": "system", "subtype": "thinking_tokens"},
        _assistant({"type": "thinking", "thinking": "..."}),
        _assistant(_use("list_applications", {"company": "코어링크"})),
        _assistant(_use("get_stats", {})),  # 같은 응답의 병렬 호출은 이벤트가 나뉘어 온다
        {"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True}]}},
        _assistant(_use("get_stats", {"group_by": "month"})),  # 거부 뒤의 두 번째 응답은 채점하지 않는다
        _result("error_max_turns"),
    )


def test_parse_stream_takes_only_the_first_response():
    turn = claude_cli.parse_stream(["not json", *_tool_stream()], TOOL_NAMES)
    assert turn.calls == [ToolCall("list_applications", {"company": "코어링크"}), ToolCall("get_stats", {})]
    assert turn.cost_usd == 0.001


def test_parse_stream_text_only_answer():
    turn = claude_cli.parse_stream(_lines(_init(), _assistant({"type": "text", "text": "안녕하세요"}), _result()), TOOL_NAMES)
    assert turn.calls == []


@pytest.mark.parametrize(
    "events",
    [
        [_init()],  # 결과 이벤트 없이 끊김
        [_result()],  # 초기화 이벤트 없음(조건을 확인할 수 없음)
        [_init(), _result(is_error=True, result="usage limit reached")],  # subtype은 success인데 오류
        [_init(), _result("error_during_execution")],
    ],
)
def test_parse_stream_reports_failed_calls_as_errors(events):
    with pytest.raises(RuntimeError) as info:
        claude_cli.parse_stream(_lines(*events), TOOL_NAMES)
    assert not isinstance(info.value, runner.EvalSetupError)


@pytest.mark.parametrize(
    "init",
    [
        _init(apiKeySource="ANTHROPIC_API_KEY"),  # 구독이 아니라 API 과금
        _init(tools=["mcp__job-tracker__get_stats", "mcp__job-tracker__list_applications", "Bash"]),  # 기본 도구가 보임
        _init(tools=["ToolSearch"]),  # 도구가 지연 로딩됨
        _init(tools=["mcp__job-tracker__get_stats"]),  # 도구가 빠짐
    ],
)
def test_parse_stream_stops_when_measurement_conditions_are_broken(init):
    with pytest.raises(runner.EvalSetupError):
        claude_cli.parse_stream(_lines(init, _result()), TOOL_NAMES)


def test_child_env_does_not_leak_api_keys_or_session_settings():
    env = claude_cli.child_env(
        {
            "PATH": "p",
            "ANTHROPIC_API_KEY": "sk",
            "ANTHROPIC_BASE_URL": "u",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "x",
            "CLAUDE_CODE_OAUTH_TOKEN": "keep",
            "CLAUDE_CONFIG_DIR": "keep",
        }
    )
    assert env == {"PATH": "p", "CLAUDE_CODE_OAUTH_TOKEN": "keep", "CLAUDE_CONFIG_DIR": "keep", "ENABLE_TOOL_SEARCH": "false"}


def test_command_isolates_the_run_and_grants_no_permissions(tmp_path):
    cmd = claude_cli.build_command("claude", model="m", question="질문", mcp_config=tmp_path / "mcp.json")
    pairs = {cmd[i]: cmd[i + 1] for i in range(len(cmd) - 1)}
    assert pairs["-p"] == "질문" and pairs["--model"] == "m" and pairs["--max-turns"] == "1"
    assert pairs["--tools"] == "" and pairs["--setting-sources"] == ""
    assert "--strict-mcp-config" in cmd and "--no-session-persistence" in cmd
    joined = " ".join(cmd)
    # 도구 실행을 허용하는 옵션이 하나도 없어야 한다(호출 시도만 읽는다)
    assert "allowedTools" not in joined and "allowed-tools" not in joined
    assert "dangerously" not in joined and "--permission-mode" not in joined


def _fake_run(stdout_lines, record, create_db=False):
    def run(cmd, **kwargs):
        record.append((cmd, kwargs))
        config = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text(encoding="utf-8"))
        record.append(config)
        if create_db:
            Path(config["mcpServers"]["job-tracker"]["env"]["JOB_TRACKER_DB"]).write_bytes(b"x")
        return SimpleNamespace(stdout="\n".join(stdout_lines), stderr="", returncode=1)

    return run


def test_cli_client_runs_an_isolated_server_and_drops_the_text():
    record = []
    client = claude_cli.ClaudeCliClient("m", claude="claude", run=_fake_run(_tool_stream(), record))
    defs = [{"name": n} for n in TOOL_NAMES]
    calls, text = client.first_turn(system="무시됨", tools=defs, question="코어링크 탈락으로 바꿔줘")
    assert calls[0].name == "list_applications" and text == ""
    client.first_turn(system="무시됨", tools=defs, question="또")
    assert client.cost_usd == pytest.approx(0.002)
    (_, kwargs), config = record[0], record[1]
    server = config["mcpServers"]["job-tracker"]
    assert server["command"] == sys.executable and server["args"] == ["-m", "job_tracker"]
    for key in ("JOB_TRACKER_DB", "JOB_TRACKER_BACKUP_DIR", "JOB_TRACKER_ONENOTE_CONFIG"):
        assert Path(server["env"][key]).parent == client.work  # 실제 트래커와 설정이 아니라 임시 폴더
    assert kwargs["cwd"] == client.work and "ANTHROPIC_API_KEY" not in kwargs["env"]


def test_cli_client_stops_if_a_tool_was_actually_executed():
    client = claude_cli.ClaudeCliClient("m", claude="claude", run=_fake_run(_tool_stream(), [], create_db=True))
    with pytest.raises(runner.EvalSetupError, match="도구가 실행"):
        client.first_turn(system="", tools=[{"name": n} for n in TOOL_NAMES], question="q")


def test_cli_client_needs_the_claude_command(monkeypatch):
    monkeypatch.setattr(claude_cli.shutil, "which", lambda name: None)
    with pytest.raises(runner.EvalSetupError, match="claude --version"):
        claude_cli.ClaudeCliClient("m")


def test_cli_claude_backend_dry_run_talks_about_usage_not_dollars(capsys):
    assert cli.main(["--backend", "claude-cli"]) == 0
    out = capsys.readouterr().out
    assert "구독 사용량" in out and "$" not in out and f"기준 날짜 {date.today()}" in out


def test_cli_claude_backend_needs_no_api_key_and_labels_results(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    code = cli.main(
        ["--run", "--yes", "--backend", "claude-cli", "--runs", "1", "--out", str(tmp_path)],
        client_factory=lambda m: Oracle(date.today()),
    )
    assert code == 0
    (path,) = tmp_path.glob("claude-haiku-5-5-claude-cli-*.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["backend"] == "claude-cli" and data["eval_today"] == date.today().isoformat()
    assert data["summary"]["overall"]["all"]["passed"] == len(CASES)


def test_cli_reports_setup_errors_and_early_stops(tmp_path, capsys):
    base = ["--run", "--yes", "--backend", "claude-cli", "--runs", "1", "--out", str(tmp_path)]
    assert cli.main(base, client_factory=lambda m: _AlwaysFails(runner.EvalSetupError("조건이 깨짐"))) == 2
    assert "조건이 깨짐" in capsys.readouterr().err and list(tmp_path.iterdir()) == []
    assert cli.main(base, client_factory=lambda m: _AlwaysFails(RuntimeError("limit"))) == 3
    assert "연속 오류로 중단" in capsys.readouterr().out


def test_cli_claude_backend_does_not_ask_for_an_api_key(monkeypatch, tmp_path):
    # client_factory를 주지 않는 실제 사용 경로에서도 키를 요구하지 않는다(CLI 클라이언트만 가짜로 바꾼다)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    made = []

    class FakeCli(Oracle):
        def __init__(self, model):
            super().__init__(date.today())
            made.append(model)
            self.cost_usd = 0.0

    monkeypatch.setattr(cli, "ClaudeCliClient", FakeCli)
    assert cli.main(["--run", "--yes", "--backend", "claude-cli", "--runs", "1", "--out", str(tmp_path)]) == 0
    assert made == ["claude-haiku-5-5"]
