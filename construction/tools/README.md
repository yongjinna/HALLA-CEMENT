# construction/tools — 갱신·점검 도구

모든 도구는 저장소 맨 위 `branch.json`의 `regions`(권역 시도)를 읽어 동작합니다. Python 3.9 이상, 통계 도구는 `pip install openpyxl xlrd` 필요.

## 착공·인허가 통계 — `auto_update.py` (GitHub Actions `trend.yml`, 매일 09:30 KST)
- 세움터 「인허가정보집계」(로그인 불필요) 목록에서 최신 월별 시군구 파일과 연도별 확정치를 확인하고, 국토부 통계누리에도 그 달이 나왔으면 `construction/trend.html`의 데이터(`DATA`·`SUB`·`NAT`·`NAT_SUB` 등)를 다시 만듭니다.
- 시도 통계(`DATA`)는 통계누리, 시·군·구(`SUB`)는 세움터(확정치가 나온 해는 확정치 zip, 그 뒤는 월별 잠정치). 시·군·구 합이 시도 통계와 0.5% 안에서 맞지 않으면 아무것도 바꾸지 않고 실패로 끝납니다.
- 전국 조회용 `NAT`·`NAT_SUB`(권역 밖 시도)도 같은 파일로 함께 만듭니다.
- 조회기간·조회일·잠정치 구간·누적 예시 월 문구도 자동으로 바꿉니다.
- 수동 실행: `python construction/tools/auto_update.py --force` (새 달이 없어도 다시 만듦), `--check`(접속 확인만)
- 시·군·구 이름 규칙(`import_seumter.nat_place`): 일반구는 시로 합침, 경북 군위군 → 대구, 2026.7 인천 개편 구는 권역으로, 구·군이 빈 행은 「시·도 직접」, 광주·전남은 「전남광주」. 행정구역이 바뀌면 이 함수와 `NAT_SIDO`를 고칩니다.
- `update_trend.py`(건축HUB 원자료 자체 집계)와 `import_seumter.py`(세움터 파일 직접 반영)는 자동 갱신이 막혔을 때 쓰는 수동 도구입니다.

## 착공현황 누락 점검 — `applyhome_check.py` (GitHub Actions `applyhome.yml`, 매주 월 08:30 KST)
- 한국부동산원 청약홈 「APT 분양정보」 공개 목록에서 권역 시도의 입주자모집공고를 조회 가능한 첫 달부터 모두 받아 `construction/index.html`의 아파트 목록(RAW)과 단지명·주소·시공사로 대조합니다.
- 공급 100세대 이상·입주 전인데 목록에 없는 단지가 있으면 GitHub 이슈 「[주간 점검] 청약홈 분양공고 중 착공현황에 없는 단지」를 열거나 갱신하고, 없어지면 닫습니다. 공급 30~99세대 공고는 '확인 필요'로 따로 보여 줍니다.
- `--seed`: 누락 후보를 목록에 바로 추가(첫 구축용). 착공 시점은 '미확인', 세대수는 일반공급분 기준.
- 이름이 달라 자동 대조가 안 되는 단지는 `applyhome_alias.json`에 적습니다.
- 종료 코드: 0 = 누락 없음, 10 = 누락 후보 있음, 1 = 조회 실패

## 착공 월 — `start_dates.py` (GitHub Actions `startdates.yml`, 매일 10:40 KST)
- 1순위 건축HUB 「주택인허가 기본개요」(실제착공일, 없으면 착공(예정)일) → 「건축인허가 기본개요」 신축(실제착공일). 2순위 세움터 시·군·구 착공 면적 「(추정)」. 3순위 사람이 넣은 값 유지.
- 현장 ↔ 건축HUB 사업장 짝은 `start_keys.json`(처음엔 주소·세대수로 자동, 틀린 짝은 `"hub": false`). 근거는 `construction/index.html`의 `START_SRC`, 건축HUB 원본 줄은 `data/evidence/hub.json`.
- `--auto`: 새 달 자료가 있을 때만 실행(`--force`로 강제). 원자료 zip은 임시 폴더에만 받고 저장소에 넣지 않음.

## 데이터 품질 — `python -m quality.build` (GitHub Actions `quality.yml`)
- 자세한 내용은 `quality/README.md`. 단위 테스트: `python -m unittest discover -s quality/tests -t .`

## 날씨 — `.github/scripts/update_weather.py` (GitHub Actions `weather.yml`, 매시간)
- Secret `DATA_GO_KR_KEY` 필요. 영업소별 대표 도시·격자는 `branch.json`의 `weather`(`[영업소, 도시, nx, ny, ASOS 지점]`) — 바꾸려면 `weather/data/regions.json`에서 그 도시 줄의 격자·지점을 찾아 고침.

## 뉴스 — `.github/scripts/update_news.py` (GitHub Actions `news.yml`, 매일 07:05 KST)
- 검색어와 권역 판별 지역어는 `branch.json`의 `news`(`region_queries`, `other_queries`, `region_regex`). 무관 기사가 섞이면 스크립트의 `JUNK`·`CEMENT_CTX`·`BLOCK_SOURCES`에 단어를 추가합니다.
