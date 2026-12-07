"""케이스 검증, 모델 호출, 집계, 비용 추정, 결과 저장."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from .scoring import CATEGORIES, MODES, SPLITS, Case, ToolCall, score

# 100만 토큰당 (입력, 출력) USD. 2026-12-05에 공식 요금 문서를 검색해 옮긴 값이라 바뀌었을 수 있다. 실행 전에 확인할 것.
PRICE_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}
ASSUMED_OUTPUT_TOKENS = 250  # 첫 도구 호출 하나가 나오는 응답의 거친 가정
MAX_CONSECUTIVE_ERRORS = 3


class EvalSetupError(RuntimeError):
    """실행 전 준비가 안 됐을 때(패키지 없음 등)."""


class ModelClient(Protocol):
    def first_turn(self, *, system: str, tools: list[dict[str, Any]], question: str) -> tuple[list[ToolCall], str]:
        """질문 하나를 보내고 첫 응답의 (도구 호출 목록, 텍스트)를 돌려준다."""
        ...


class AnthropicClient:
    """Anthropic Messages API로 첫 응답만 받는다. 아직 실제 API로는 돌려 보지 못했다(비용 때문에 보류)."""

    def __init__(self, model: str, api_key: str | None = None, max_tokens: int = 1024) -> None:
        try:
            import anthropic
        except ImportError as e:
            raise EvalSetupError('anthropic 패키지가 필요합니다: pip install -e ".[evals]"') from e
        self.model = model
        self.max_tokens = max_tokens
        self._client: Any = anthropic.Anthropic(api_key=api_key)

    def first_turn(self, *, system: str, tools: list[dict[str, Any]], question: str) -> tuple[list[ToolCall], str]:
        resp = self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            # 도구 정의와 시스템 프롬프트는 모든 호출에서 같다. 캐시 지점을 두어 두 번째 호출부터 싸게 읽는다.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=tools,
            messages=[{"role": "user", "content": question}],
        )
        calls: list[ToolCall] = []
        text: list[str] = []
        for block in resp.content:
            if block.type == "tool_use":
                calls.append(ToolCall(block.name, dict(block.input)))
            elif block.type == "text":
                text.append(block.text)
        return calls, "".join(text)


# --- 케이스 검증: 서버를 고치면 케이스가 조용히 낡는 일을 막는다 -----------------------------------------------


def _prop_types(prop: Mapping[str, Any]) -> set[str]:
    types = {prop["type"]} if "type" in prop else set()
    for sub in prop.get("anyOf", []):
        types |= _prop_types(sub)
    return types


def _prop_enum(prop: Mapping[str, Any]) -> list[Any] | None:
    if "enum" in prop:
        return list(prop["enum"])
    for sub in prop.get("anyOf", []):
        if (found := _prop_enum(sub)) is not None:
            return found
    return None


def _literal_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, str):
        return "string"
    return type(value).__name__


def validate_cases(cases: Sequence[Case], definitions: Sequence[Mapping[str, Any]]) -> list[str]:
    """케이스가 실제 도구 정의와 맞는지 확인하고 문제 목록을 돌려준다(없으면 빈 목록)."""
    tools = {d["name"]: d for d in definitions}
    problems: list[str] = []
    seen: set[str] = set()
    for case in cases:
        where = f"[{case.id}]"
        if case.id in seen:
            problems.append(f"{where} id가 중복입니다")
        seen.add(case.id)
        if not case.question.strip():
            problems.append(f"{where} 질문이 비어 있습니다")
        if case.category not in CATEGORIES:
            problems.append(f"{where} 알 수 없는 category: {case.category}")
        if case.split not in SPLITS:
            problems.append(f"{where} 알 수 없는 split: {case.split}")
        if case.mode not in MODES:
            problems.append(f"{where} 알 수 없는 mode: {case.mode}")
        for name in (*case.tools_any, *case.forbid):
            if name not in tools:
                problems.append(f"{where} 서버에 없는 도구: {name}")
        if case.mode == "call" and not case.tools_any:
            problems.append(f"{where} call 케이스인데 tools_any가 없습니다")
        if case.mode != "call" and (case.tools_any or case.args):
            problems.append(f"{where} {case.mode} 케이스는 tools_any/args를 쓰지 않습니다")
        if case.mode == "call" and case.category == "no_tool":
            problems.append(f"{where} no_tool 카테고리는 no_call 모드여야 합니다")
        for key, spec in case.args.items():
            props = [tools[t]["input_schema"].get("properties", {}) for t in case.tools_any if t in tools]
            if not props:
                continue
            if not all(key in p for p in props):
                problems.append(f"{where} 인자 {key!r}가 tools_any 도구의 스키마에 없습니다")
                continue
            prop = props[0][key]
            if isinstance(spec, Mapping):
                kind = next(iter(spec), None)
                if kind in ("contains", "re") and "string" not in _prop_types(prop):
                    problems.append(f"{where} 인자 {key!r}는 문자열이 아니라 contains/re를 쓸 수 없습니다")
                if kind != "any":
                    continue  # contains/re/present/absent는 값 목록이 없어 enum/타입 검사를 건너뛴다
                literals = list(spec["any"])
            else:
                literals = [spec]
            enum = _prop_enum(prop)
            types = _prop_types(prop)
            for lit in literals:
                if enum is not None and lit not in enum:
                    problems.append(f"{where} 인자 {key!r}={lit!r}는 허용 값({enum})에 없습니다")
                elif types and _literal_type(lit) not in types and not (_literal_type(lit) == "integer" and "number" in types):
                    problems.append(f"{where} 인자 {key!r}={lit!r}의 타입이 스키마({sorted(types)})와 다릅니다")
    return problems


# --- 실행과 집계 --------------------------------------------------------------------------------------------


@dataclass
class RunResult:
    case_id: str
    run: int
    passed: bool
    reason: str
    calls: list[ToolCall] = field(default_factory=list)
    text: str = ""
    error: str | None = None  # API 오류 등. 실패(passed=False)가 아니라 별도로 센다.


def run_eval(
    cases: Sequence[Case],
    client: ModelClient,
    *,
    system: str,
    tools: list[dict[str, Any]],
    runs: int = 1,
    progress: Callable[[str], None] | None = None,
) -> list[RunResult]:
    """케이스를 순서대로 돌린다. 연속 오류가 MAX_CONSECUTIVE_ERRORS번이면 남은 호출을 하지 않고 거기까지만 돌려준다."""
    results: list[RunResult] = []
    errors_in_a_row = 0
    for case in cases:
        for n in range(1, runs + 1):
            try:
                calls, text = client.first_turn(system=system, tools=tools, question=case.question)
            except EvalSetupError:
                raise  # 측정 조건 자체가 깨졌다. 계속 부르지 않는다.
            except Exception as e:  # 한 번의 호출 오류로 전체 실행을 잃지 않게 기록하고 계속한다
                results.append(RunResult(case.id, n, False, f"호출 오류: {e}", error=str(e)))
                errors_in_a_row += 1
            else:
                s = score(case, calls)
                results.append(RunResult(case.id, n, s.passed, s.reason, calls, text[:500]))
                errors_in_a_row = 0
            if progress:
                progress(f"{case.id} #{n}: {'통과' if results[-1].passed else '실패' if not results[-1].error else '오류'}")
            if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                return results  # 사용 한도나 인증 문제일 가능성이 크다
    return results


def summarize(results: Sequence[RunResult], cases: Sequence[Case]) -> dict[str, Any]:
    by_id = {c.id: c for c in cases}
    groups: dict[str, dict[str, dict[str, int]]] = {
        "overall": defaultdict(_zero),
        "by_category": defaultdict(_zero),
        "by_split": defaultdict(_zero),
    }
    for r in results:
        case = by_id[r.case_id]
        for bucket, key in (("overall", "all"), ("by_category", case.category), ("by_split", case.split)):
            g = groups[bucket][key]
            if r.error:
                g["errors"] += 1
            else:
                g["total"] += 1
                g["passed"] += int(r.passed)
    return {name: {k: dict(v) for k, v in sorted(g.items())} for name, g in groups.items()}


def _zero() -> dict[str, int]:
    return {"passed": 0, "total": 0, "errors": 0}


def _rate(g: Mapping[str, int]) -> str:
    if not g["total"]:
        return "측정 없음"
    return f"{g['passed']}/{g['total']} ({g['passed'] / g['total']:.0%})" + (f", 오류 {g['errors']}" if g["errors"] else "")


def format_report(results: Sequence[RunResult], cases: Sequence[Case]) -> str:
    s = summarize(results, cases)
    lines = [f"전체: {_rate(s['overall']['all'])}", "", "카테고리별:"]
    lines += [f"  {k:<10} {_rate(v)}" for k, v in s["by_category"].items()]
    lines += ["", "split별:"] + [f"  {k:<10} {_rate(v)}" for k, v in s["by_split"].items()]
    failing: dict[str, list[RunResult]] = defaultdict(list)
    for r in results:
        if not r.passed:
            failing[r.case_id].append(r)
    if failing:
        runs_per_case: dict[str, int] = defaultdict(int)
        for r in results:
            runs_per_case[r.case_id] += 1
        lines += ["", "실패한 케이스:"]
        by_id = {c.id: c for c in cases}
        for cid, rs in failing.items():
            lines.append(f"  - {cid} ({len(rs)}/{runs_per_case[cid]}회 실패) 「{by_id[cid].question}」")
            lines.append(f"      {rs[0].reason}")
    return "\n".join(lines)


# --- 비용 추정 ----------------------------------------------------------------------------------------------


def estimate_input_tokens(system: str, tools: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """호출 한 번의 입력 토큰을 글자 수로 거칠게 추정한 (하한, 상한). 정확한 값은 API로 재야 한다."""
    text = system + json.dumps(list(tools), ensure_ascii=False)
    hangul = sum(1 for c in text if "가" <= c <= "힣")
    other = len(text) - hangul
    return int(hangul + other / 4), int(hangul * 2 + other / 3)


def estimate_cost(calls_per_model: int, models: Sequence[str], system: str, tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """모델별 호출 수와 비용 상한(USD). 캐싱 할인은 빼고 계산한 상한이다. 요금표에 없는 모델은 usd_upper가 None."""
    _, high = estimate_input_tokens(system, tools)
    out = []
    for model in models:
        price = PRICE_PER_MTOK.get(model)
        usd = None if price is None else calls_per_model * (high * price[0] + ASSUMED_OUTPUT_TOKENS * price[1]) / 1_000_000
        out.append({"model": model, "calls": calls_per_model, "input_tokens_per_call_upper": high, "usd_upper": usd})
    return out


# --- 결과 저장 ----------------------------------------------------------------------------------------------


def _git_sha() -> str | None:
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return (r.stdout.strip() or None) if r.returncode == 0 else None


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def redact(value: Any) -> Any:
    """공개 레포에 올릴 수 있는 결과에서 이메일 주소, 홈 폴더 경로, 계정 이름을 가린다(문자열, 목록, dict를 따라간다)."""
    if isinstance(value, str):
        home = Path.home()
        out = _EMAIL.sub("<email>", value)
        for form in (str(home), home.as_posix()):
            out = re.sub(re.escape(form), "<home>", out, flags=re.IGNORECASE)
        if len(home.name) >= 3:
            out = re.sub(re.escape(home.name), "<user>", out, flags=re.IGNORECASE)
        return out
    if isinstance(value, Mapping):
        return {redact(k): redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def write_results(
    out_dir: Path,
    *,
    model: str,
    runs: int,
    today: str,
    results: Sequence[RunResult],
    cases: Sequence[Case],
    backend: str = "api",
) -> Path:
    """결과를 JSON으로 저장한다. 질문, 도구 호출, 점수만 담고 개인 정보로 보이는 문자열은 가린다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = "" if backend == "api" else f"-{backend}"
    path = out_dir / f"{model}{tag}-{date.today().isoformat()}.json"
    payload = {
        "backend": backend,
        "model": model,
        "runs": runs,
        "eval_today": today,
        "git_sha": _git_sha(),
        "summary": summarize(results, cases),
        "results": [
            {
                "case_id": r.case_id,
                "run": r.run,
                "passed": r.passed,
                "reason": r.reason,
                "error": r.error,
                "calls": [{"name": c.name, "args": dict(c.args)} for c in r.calls],
                "text": r.text,
            }
            for r in results
        ],
    }
    path.write_text(json.dumps(redact(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def log(msg: str) -> None:
    print(msg, file=sys.stderr)
