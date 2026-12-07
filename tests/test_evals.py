"""평가 하네스(evals/) 자체의 테스트. API 키도 네트워크도 쓰지 않고 가짜 클라이언트로 돌린다."""

import builtins
import json
import sys
from collections import Counter
from types import SimpleNamespace

import pytest

from evals import cli, runner, tools
from evals.cases import CASES
from evals.scoring import CATEGORIES, Case, ToolCall, match_value, score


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

    def __init__(self):
        self.by_question = {c.question: c for c in CASES}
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


def _run(client, definitions, runs=1, cases=CASES):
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
    report = runner.format_report(results, CASES)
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
