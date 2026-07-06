# skill-evolution

`self-improving-skills` 플러그인의 **컴패니언**. Hermes Agent self-evolution의 정체성인 **측정 기반 진화(GEPA)** 축을 이식합니다.

## 왜 필요한가

`self-improving-skills`는 학습 스킬을 *획득·유지*하지만(use/view/patch 카운트), 스킬이 **실제로 잘 작동했는지(성공/실패)** 는 기록하지 않습니다. 그래서 스킬을 측정 기반으로 *다듬는* 단계가 없습니다. 이 플러그인이 그 두 가지를 채웁니다:

1. **outcome 텔레메트리** — `Stop` 훅(`capture_outcome.py`)이 이번 세션에서 사용된 학습 스킬의 **성공/실패**를 판정해 `~/.claude/self-improve/skill_outcomes.json` 에 누적합니다. 이것이 GEPA가 최적화하는 reward 신호입니다.
   - 순수 recorder: Stop 결정에 관여하지 않아(stdout 없음) sibling 플러그인의 nudge와 충돌하지 않습니다. 어떤 오류에도 fail-safe.
   - 판정(coarse but honest): 학습 스킬 사용 **이후** `is_error` tool_result나 사용자 정정 발언(KO/EN)이 있으면 failure, 없으면 success.

2. **반영 최적화** — `/optimize-skill [name]` 이 Hermes GEPA 루프를 이식:
   실패 트레이스 수집(왜 실패했나) → 후보 변형 2~3개 생성 → LLM-judge로 채점 → 파레토 선별 → **diff로 제안(사람 승인 후 적용)**. 적용 Edit은 sibling 플러그인의 백업·검증·롤백 훅을 자동 통과합니다.

3. **`/evolution-status`** — 사용량 대비 실패율로 최적화 후보 랭킹.

## 커맨드

- `/evolution-status` — outcome 통계 + 최적화 후보 랭킹
- `/optimize-skill [name]` — 스킬 진화(이름 생략 시 1순위 후보 자동 선택)

## 구성

```
skill-evolution/
├── hooks/
│   ├── hooks.json            # Stop -> capture-outcome.sh
│   └── capture-outcome.sh    # fail-safe 래퍼 (stdout 없음)
├── scripts/
│   ├── outcome_store.py      # 성공/실패 sidecar (atomic + flock)
│   ├── capture_outcome.py    # Stop 훅: 트레이스 파싱 + outcome 귀속
│   └── evolution_report.py   # 최적화 후보 랭킹
├── commands/
│   ├── optimize-skill.md     # GEPA식 반영 최적화 루프
│   └── evolution-status.md   # 상태 리포트
└── tests/                    # pytest (15 케이스)
```

## 한계 (정직하게)

- outcome 귀속은 인과 증명이 아니라 "그 구간이 잘 끝났나"의 **coarse 신호**입니다. 노이즈를 줄이려 실패 시그널은 스킬 사용 *이후* 로만 봅니다.
- 기본 최적화 엔진은 외부 의존성 없는 "Claude-as-optimizer" 반영 루프입니다. 정량적 DSPy+GEPA 최적화가 필요하면 `intertwine/dspy-agent-skills`를 opt-in으로 연결하세요(API 키·평가셋 필요).
- 훅은 **새 세션 시작 시**부터 활성화됩니다.
