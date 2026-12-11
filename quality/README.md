# 데이터 품질 관리 (2026-12-01~)

착공현황(construction/index.html) 현장 데이터를 **고치지 않고 점검만** 하는 검증 체계입니다.
원본 값은 사람이 근거를 확인한 뒤 고치고, 이 체계는 문제를 찾아 표시하고 변경 이력을 남깁니다.

## 구성
| 파일 | 하는 일 |
|---|---|
| `quality/common.py` | RAW·RAW_SOC·START_SRC 읽기, 날짜·건설사·이름 표준화(원본은 그대로) |
| `quality/rules.py` | 검증 규칙 A~E(필수·날짜·지역·건설사·수치) — 코드·수준·설명 표 `RULES` |
| `quality/dedup.py` | 중복 판별: 점수화 → 동일 현장 확정 / 중복 의심 / 서로 다른 현장 (자동 병합 없음) |
| `quality/conflicts.py` | 출처 간 충돌: 항목별 출처 우선순위(`PRIORITY`), 다르면 「확인 필요」(자동 선택 없음) |
| `quality/build.py` | 표준 데이터 모델·최신성·변경 이력·수집 실패 집계 → `data/` |
| `quality/tests/` | 단위 테스트(가상 데이터) |
| `tests/e2e/` | 브라우저 테스트(Playwright, 가상 데이터) |
| `construction/quality.html` | 데이터 품질 관리 화면(내부 전용) |

## 결과 파일(data/)
- `sites.json` — 표준 데이터 모델. 현장 ID `(지사 약칭)-APT-0001`·`(지사 약칭)-SOC-0001`(약칭은 branch.json id_prefix)(No 기준, 지운 No는 결번으로 다시 쓰지 않음), 항목별 출처, 검증 상태, 이슈
- `quality.js` — 화면용 요약(착공현황의 검증 표시, 품질 관리 화면)
- `snapshot.json` / `history.jsonl` — 직전 값과 항목별 변경 이력(이전 값·바뀐 값·변경 출처·사유). 이력은 덧붙이기만 함
- `evidence/hub.json` — 착공 월 자동 갱신이 현장과 짝지은 건축HUB 원본 줄(원자료 보존)
- `review.json` — **관리자 확인 기록(사람이 고침)**: `dup`(중복 판정), `ack`(「확인함」 처리)

## 검증 상태
- **검증 실패**: 오류(error) 규칙에 걸림 — 논리적으로 불가능한 값, 동일 현장 중복 등록
- **확인 필요**: 경고(warn) — 누락, 모순 가능성, 출처 충돌, 공식 근거 없음, 갱신 주기 초과
- **검증 완료**: 자동 규칙을 모두 통과(사람이 모든 항목을 현장 확인했다는 뜻은 아님)

## 실행
- 자동: `.github/workflows/quality.yml` — 데이터·확인 기록이 바뀔 때, 매일 11:10. 단위 테스트가 실패하면 결과를 바꾸지 않음
- 수동: `python -m quality.build` (`--check` 요약만, `--no-github` 수집 실패 조회 생략)
- 단위 테스트: `python -m unittest discover -s quality/tests -t .`
- 브라우저 테스트: `npx playwright test -c tests/e2e` (`@playwright/test` 필요, 설치된 Edge 사용)

## 관리자 확인 방법
품질 관리 화면에서 현장을 눌러 원인을 보고,
1. 값이 틀렸으면 construction/index.html 의 그 줄을 근거와 함께 고침 → 다음 점검 때 이력에 자동 기록
2. 값이 맞으면 「확인 처리」 → 복사된 한 줄을 `data/review.json` 의 `ack`에 붙여 저장
3. 중복 의심 쌍은 「다른 현장」/「같은 현장」 → `dup`에 저장(같은 현장이면 한 줄 삭제도 함께)
