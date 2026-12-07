"""`python -m evals`: 기본은 API를 부르지 않는 dry-run이고, `--run`을 줘야 실제로 모델을 호출한다."""

from __future__ import annotations

import argparse
import os
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from .cases import CASES
from .runner import (
    PRICE_PER_MTOK,
    AnthropicClient,
    EvalSetupError,
    ModelClient,
    estimate_cost,
    estimate_input_tokens,
    format_report,
    log,
    run_eval,
    validate_cases,
    write_results,
)
from .tools import EVAL_TODAY, system_prompt, tool_definitions

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_OUT = Path(__file__).resolve().parent / "results"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m evals",
        description="모델이 질문에 맞는 도구를 올바른 인자로 부르는지 잰다. 기본은 API를 부르지 않는 dry-run이다.",
    )
    p.add_argument("--run", action="store_true", help="실제로 모델을 호출한다(ANTHROPIC_API_KEY 필요, 비용 발생)")
    p.add_argument("--model", action="append", help=f"평가할 모델(여러 번 줄 수 있음, 기본 {DEFAULT_MODEL})")
    p.add_argument("--runs", type=int, default=3, help="케이스마다 반복 횟수(기본 3). 응답이 매번 조금씩 달라서 반복한다")
    p.add_argument("--split", choices=("dev", "holdout"), help="이 split의 케이스만")
    p.add_argument("--category", choices=("selection", "args", "workflow", "no_tool"), help="이 카테고리의 케이스만")
    p.add_argument("--max-calls", type=int, default=150, help="API 호출 수 상한(기본 150). 넘으면 실행하지 않는다")
    p.add_argument("--yes", action="store_true", help="실행 전 확인을 묻지 않는다")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="결과 JSON 저장 폴더")
    return p


def main(argv: Sequence[str] | None = None, client_factory: Callable[[str], ModelClient] | None = None) -> int:
    args = _parser().parse_args(argv)
    models = args.model or [DEFAULT_MODEL]
    if args.runs < 1:
        log("--runs는 1 이상이어야 합니다.")
        return 2

    definitions = tool_definitions()
    problems = validate_cases(CASES, definitions)
    if problems:
        log("케이스가 서버의 도구 정의와 맞지 않습니다:\n" + "\n".join(f"  - {p}" for p in problems))
        return 2

    cases = [c for c in CASES if (not args.split or c.split == args.split) and (not args.category or c.category == args.category)]
    if not cases:
        log("조건에 맞는 케이스가 없습니다.")
        return 2
    system = system_prompt()
    calls_per_model = len(cases) * args.runs
    total_calls = calls_per_model * len(models)
    low, high = estimate_input_tokens(system, definitions)

    print(f"케이스 {len(cases)}개 (기준 날짜 {EVAL_TODAY}) × {args.runs}회 × 모델 {len(models)}개 = API 호출 {total_calls}번")
    by_cat = Counter(c.category for c in cases)
    by_split = Counter(c.split for c in cases)
    cat_text = ", ".join(f"{k} {v}" for k, v in by_cat.items())
    split_text = ", ".join(f"{k} {v}" for k, v in by_split.items())
    print(f"  카테고리: {cat_text} / split: {split_text}")
    print(f"  호출 한 번의 입력은 약 {low:,}~{high:,} 토큰(도구 {len(definitions)}개 + instructions, 글자 수로 거칠게 추정)")
    for e in estimate_cost(calls_per_model, models, system, definitions):
        cost = f"최대 약 ${e['usd_upper']:.2f}(캐싱 할인 제외 상한)" if e["usd_upper"] is not None else "요금표에 없는 모델이라 추정 불가"
        print(f"  {e['model']}: 호출 {e['calls']}번, {cost}")
    print(f"  요금은 {', '.join(PRICE_PER_MTOK)} 기준으로 공식 요금 문서에서 옮긴 값이라 실행 전에 확인하세요.")

    if not args.run:
        print("\ndry-run입니다(API를 부르지 않았습니다). 실제로 측정하려면 --run을 붙이세요.")
        return 0

    if not os.environ.get("ANTHROPIC_API_KEY") and client_factory is None:
        log("ANTHROPIC_API_KEY 환경변수가 필요합니다. 키는 레포에 넣지 말고 환경변수로만 주세요.")
        return 2
    if total_calls > args.max_calls:
        log(f"호출 {total_calls}번이 상한 --max-calls {args.max_calls}를 넘습니다. 케이스나 반복 수를 줄이거나 상한을 올리세요.")
        return 2
    if not args.yes:
        try:
            answer = input(f"\n호출 {total_calls}번을 실행합니다. 비용이 발생합니다. 진행할까요? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() != "y":
            print("취소했습니다.")
            return 1

    factory = client_factory or (lambda m: AnthropicClient(m))
    for model in models:
        try:
            client = factory(model)
        except EvalSetupError as e:
            log(str(e))
            return 2
        print(f"\n=== {model} ===")
        results = run_eval(cases, client, system=system, tools=definitions, runs=args.runs, progress=log)
        print(format_report(results, cases))
        path = write_results(args.out, model=model, runs=args.runs, today=EVAL_TODAY, results=results, cases=cases)
        print(f"\n결과를 저장했습니다: {path}")
    return 0
