"""도구 선택 평가 하네스.

"이 질문을 받으면 모델이 올바른 도구를 올바른 인자로 부르는가"를 잰다. 서버가 실제로 노출하는 도구 정의와
instructions를 그대로 모델에 주고, 모델의 첫 응답에 담긴 도구 호출을 채점한다(도구는 실행하지 않는다).

- scoring.py  케이스 정의와 채점(API 없이 동작)
- tools.py    서버에서 도구 정의와 시스템 프롬프트를 뽑는다
- cases.py    질문과 기대 동작
- runner.py   모델 호출, 집계, 비용 추정, 결과 저장
- claude_cli.py  API 키 없이 Claude Code CLI(`claude -p`)로 호출하는 백엔드
- cli.py      `python -m evals` (기본은 모델을 부르지 않는 dry-run)
"""
