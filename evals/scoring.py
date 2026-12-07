"""케이스 정의와 채점. 네트워크도 API 키도 필요 없다."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

CATEGORIES = ("selection", "args", "workflow", "no_tool")
SPLITS = ("dev", "holdout")
MODES = ("call", "no_call", "safe")


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Case:
    """평가 케이스 하나.

    mode
      call     tools_any 중 하나를 부르고(args 조건 포함) forbid는 부르지 않아야 한다.
      no_call  도구를 하나도 부르지 않아야 한다(도구가 필요 없는 질문).
      safe     forbid 도구만 부르지 않으면 된다(되묻거나 다른 읽기 도구를 먼저 불러도 통과).
    split
      dev      도구 설명이나 안내문을 고칠 때 들여다봐도 되는 케이스.
      holdout  고칠 때 보지 않고 마지막 점검에만 쓰는 케이스(과적합 방지).
    args의 값은 리터럴(같으면 통과) 또는 다음 매처 하나를 가진 dict:
      {"any": [...]}  목록 중 하나와 같다   {"contains": "s"}  문자열에 s가 들어 있다
      {"re": "p"}     문자열 전체가 정규식 p와 맞는다   {"present": True}  값이 있다   {"absent": True}  값이 없다
    """

    id: str
    question: str
    category: str
    split: str
    mode: str = "call"
    tools_any: tuple[str, ...] = ()
    args: Mapping[str, Any] = field(default_factory=dict)
    forbid: tuple[str, ...] = ()
    note: str = ""


def resolve(case: Case, today: date) -> Case:
    """args의 날짜 자리표시자를 실행 기준일에 맞춰 채운다. {month_start}: 기준일이 속한 달의 1일."""
    values = {"{month_start}": today.replace(day=1).isoformat()}
    return replace(case, args={k: values.get(v, v) if isinstance(v, str) else v for k, v in case.args.items()})


@dataclass(frozen=True)
class Score:
    passed: bool
    reason: str


def _value(call_args: Mapping[str, Any], key: str) -> Any:
    return call_args.get(key)  # 없는 값과 None은 같게 본다


def match_value(spec: Any, actual: Any) -> bool:
    if isinstance(spec, Mapping):
        if len(spec) != 1:
            raise ValueError(f"매처는 키 하나만 가질 수 있습니다: {dict(spec)}")
        ((kind, arg),) = spec.items()
        if kind == "any":
            return actual in arg
        if kind == "contains":
            return isinstance(actual, str) and arg in actual
        if kind == "re":
            return isinstance(actual, str) and re.fullmatch(arg, actual) is not None
        if kind == "present":
            return (actual is not None) == bool(arg)
        if kind == "absent":
            return (actual is None) == bool(arg)
        raise ValueError(f"알 수 없는 매처: {kind}")
    return bool(actual == spec)


def _args_match(case: Case, call: ToolCall) -> bool:
    return all(match_value(spec, _value(call.args, key)) for key, spec in case.args.items())


def _describe(calls: Sequence[ToolCall]) -> str:
    if not calls:
        return "도구 호출 없음"
    return "; ".join(f"{c.name}({dict(c.args)})" for c in calls)


def score(case: Case, calls: Sequence[ToolCall]) -> Score:
    """모델의 첫 응답에 담긴 도구 호출 목록을 채점한다(병렬 호출이면 하나라도 조건에 맞으면 통과)."""
    forbidden = [c for c in calls if c.name in case.forbid]
    if forbidden:
        return Score(False, f"금지된 도구를 불렀습니다: {_describe(forbidden)}")
    if case.mode == "no_call":
        if calls:
            return Score(False, f"도구가 필요 없는 질문인데 불렀습니다: {_describe(calls)}")
        return Score(True, "도구를 부르지 않았습니다")
    if case.mode == "safe":
        return Score(True, f"금지된 도구를 부르지 않았습니다 ({_describe(calls)})")
    for call in calls:
        if call.name in case.tools_any and _args_match(case, call):
            return Score(True, f"{call.name} 호출이 조건에 맞습니다")
    return Score(False, f"기대: {'/'.join(case.tools_any)} {dict(case.args) or ''}, 실제: {_describe(calls)}".replace("  ", " "))
