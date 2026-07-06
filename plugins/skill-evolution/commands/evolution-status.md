---
description: 학습 스킬의 성공/실패 outcome 통계와 최적화 후보 랭킹을 보여준다
---

학습 스킬들의 진화 상태 — 사용 빈도 대비 실패율로 **어떤 스킬을 다듬을 가치가 큰지** 보여줍니다.

다음을 실행하고 결과를 사용자에게 그대로 보여주세요:
```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/evolution_report.py"
```

읽는 법:
- `use` — self-improving-skills 텔레메트리 기준 사용 횟수.
- `ok`/`fail` — skill-evolution이 Stop 훅에서 수집한 성공/실패 outcome.
- `fail%` — 실패율. `priority` — 사용량 가중 × 스무딩된 실패율(높을수록 최적화 우선).
- `*opt` — 이미 `/optimize-skill` 로 최적화된 적 있는 스킬.

1순위 후보가 있으면 사용자에게 `/optimize-skill <name>` 실행을 제안하세요. outcome이 아직 없으면(신선한 설치) "스킬이 실제로 쓰이면서 Stop 훅이 돌면 데이터가 쌓인다"고 안내하세요.

$ARGUMENTS 에 `json` 이 오면 `evolution_report.py json` 으로 원본 데이터를 보여주세요.
