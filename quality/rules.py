"""검증 규칙(PHASE 4) — 규칙마다 코드·수준·설명을 명시하고, 함수 하나가 현장 하나를 점검한다(단위 테스트: quality/tests).

수준
  error : 값이 틀렸거나 논리적으로 불가능 → 「검증 실패」
  warn  : 빠졌거나 모순 가능성 → 「확인 필요」
  info  : 참고(화면 표시용, 상태에 영향 없음)

규칙은 값을 고치지 않는다. 결과(이슈)만 돌려주고, 사람이 확인해 고치거나 data/review.json 에 「확인함」으로 남긴다.
"""
from . import common as c

RULES = {
    # A. 필수 항목
    'A1_required': ('error', '필수 항목 누락(현장명·광역·시군구·유형·상태)'),
    'A2_bad_value': ('error', '허용되지 않은 값(광역·유형·상태)'),
    # B. 날짜
    'B1_date_format': ('warn', '날짜 형식이 표준(YYYY.MM)이 아님'),
    'B2_done_before_start': ('error', '준공이 착공보다 빠르거나 같음'),
    'B3_status_future_start': ('error', '상태는 공사중인데 착공이 미래'),
    'B4_imminent_past_start': ('warn', '상태는 착공임박인데 확정 착공월이 이미 지남'),
    'B5_done_passed': ('warn', '준공(예정)월이 지났는데 공사중 — 사용승인 확인 필요'),
    'B6_start_unknown': ('warn', '착공 미확인'),
    'B7_done_unknown': ('warn', '준공 미확인'),
    'B8_planned_start_passed': ('info', '착공일이 공식 자료의 「착공예정일」 — 실제 착공일 기록은 아직 없음'),
    'B9_long_duration': ('warn', '착공~준공 기간이 비정상(6개월 미만 또는 10년 초과)'),
    'B10_start_estimated': ('info', '착공월이 통계 기반 추정치'),
    # C. 지역
    'C1_region_unmapped': ('warn', '시·군·구 이름이 행정구역 표준 목록과 맞지 않음'),
    # D. 건설사
    'D1_builder_unknown': ('warn', '시공사 미확인'),
    'D2_builder_mixed_role': ('info', '건설사 칸에 시행사가 함께 적힘(시행/시공 구분 필요)'),
    # E. 수치
    'E1_units_missing': ('warn', '세대수 없음'),
    'E2_area_missing': ('warn', '착공면적(연면적) 없음'),
    'E3_area_per_unit': ('warn', '세대당 면적이 비정상(40㎡ 미만 또는 400㎡ 초과) — 단위·대상 확인'),
    'E4_units_small': ('warn', '세대수 30 미만 — 대상(공동주택 30세대 이상) 확인'),
    # 출처 충돌·최신성(conflicts.py·build.py에서 붙임)
    'F1_conflict': ('warn', '출처 간 값이 다름'),
    'G1_stale': ('warn', '갱신 주기를 넘김 — 최신 확인 필요'),
    'H1_dup_suspect': ('warn', '중복 의심 현장'),
    'H2_dup_confirmed': ('error', '동일 현장이 두 번 등록됨'),
    'S1_no_official_source': ('warn', '착공월의 공식 근거 없음(직접 입력값)'),
}


def issue(code, field, detail=''):
    level, msg = RULES[code]
    return {'code': code, 'level': level, 'field': field, 'msg': msg + (f' — {detail}' if detail else '')}


def check_apt(r, today_ym, src=None, sgg_ok=None):
    """아파트 현장 1곳 점검. src = START_SRC.r[no] ([종류, 설명]) / sgg_ok(광역, 시군구) → bool"""
    out = []
    # A
    for f in ('name', 'province', 'city', 'type', 'status'):
        if not (r.get(f) or '').strip():
            out.append(issue('A1_required', f))
    if r.get('province') and r['province'] not in c.SIDO:
        out.append(issue('A2_bad_value', 'province', r['province']))
    if r.get('type') and r['type'] not in c.APT_TYPES:
        out.append(issue('A2_bad_value', 'type', r['type']))
    if r.get('status') and r['status'] not in c.APT_STATUS:
        out.append(issue('A2_bad_value', 'status', r['status']))
    # B
    s, d = c.parse_date(r.get('start')), c.parse_date(r.get('done'))
    for f, v in (('start', s), ('done', d)):
        if v and v['precision'] == 'invalid':
            out.append(issue('B1_date_format', f, v['text']))
        elif v and v['precision'] in ('year', 'half', 'range'):
            out.append(issue('B1_date_format', f, f'「{v["text"]}」 월 단위 아님'))
    if s is None:
        out.append(issue('B6_start_unknown', 'start'))
    if d is None:
        out.append(issue('B7_done_unknown', 'done'))
    sv = s and s['ym']
    dv = d and d['ym']
    if sv and dv and s['precision'] in ('month', 'day') and d['precision'] in ('month', 'day'):
        n = c.months_between(sv, dv)
        if n <= 0:
            out.append(issue('B2_done_before_start', 'done', f'착공 {sv} / 준공 {dv}'))
        elif n < 6 or n > 120:
            out.append(issue('B9_long_duration', 'done', f'{n}개월'))
    status = r.get('status')
    if sv and status == '공사중' and sv > today_ym and s['precision'] in ('month', 'day'):
        out.append(issue('B3_status_future_start', 'status', f'착공 {sv}'))
    if sv and status == '착공임박' and sv < today_ym and s['precision'] in ('month', 'day') and s['tag'] not in ('예정', '추정', '목표'):
        out.append(issue('B4_imminent_past_start', 'status', f'착공 {sv}'))
    if dv and status == '공사중' and dv < today_ym and d['precision'] in ('month', 'day'):
        out.append(issue('B5_done_passed', 'done', f'준공 {dv}'))
    kind, text = (src or ['수동', ''])[:2]
    if kind == 'HUB' and '착공(예정)일' in text and sv and sv <= today_ym:
        out.append(issue('B8_planned_start_passed', 'start', text))
    if kind == '세움터' or (s and s['tag'] == '추정'):
        out.append(issue('B10_start_estimated', 'start', text))
    if kind == '수동' and s is not None:
        out.append(issue('S1_no_official_source', 'start', text))
    # C
    if sgg_ok and r.get('province') in c.SIDO and r.get('city') and not sgg_ok(r['province'], r['city']):
        out.append(issue('C1_region_unmapped', 'city', r['city']))
    # D
    builders, developers = c.split_builders(r.get('builder'))
    if not builders or all(c.UNKNOWN.search(b) for b in builders):
        out.append(issue('D1_builder_unknown', 'builder', r.get('builder') or ''))
    if developers:
        out.append(issue('D2_builder_mixed_role', 'builder', '시행 ' + ', '.join(developers)))
    # E
    u, a = r.get('units'), r.get('area')
    if u is None:
        out.append(issue('E1_units_missing', 'units'))
    elif u < 30:
        out.append(issue('E4_units_small', 'units', str(u)))
    if a is None:
        out.append(issue('E2_area_missing', 'area'))
    if u and a and not 40 <= a / u <= 400:
        out.append(issue('E3_area_per_unit', 'area', f'{a:,}㎡ / {u:,}세대 = {a / u:.0f}㎡'))
    return out


def check_soc(r, today_ym):
    """SOC 현장 — 필수 항목·날짜만(규모 단위가 제각각이라 수치 규칙은 적용하지 않음)"""
    out = []
    for f in ('name', 'category', 'province', 'status'):
        if not (r.get(f) or '').strip():
            out.append(issue('A1_required', f))
    for f in ('start', 'done'):
        v = c.parse_date(r.get(f))
        if v is None:
            out.append(issue('B6_start_unknown' if f == 'start' else 'B7_done_unknown', f))
    if not r.get('builder') or c.UNKNOWN.search(r.get('builder') or ''):
        out.append(issue('D1_builder_unknown', 'builder', (r.get('builder') or '')[:40]))
    return out


def verdict(issues):
    """이슈 목록 → 검증 상태"""
    levels = {i['level'] for i in issues if not i.get('ack')}
    if 'error' in levels:
        return '검증 실패'
    if 'warn' in levels:
        return '확인 필요'
    return '검증 완료'
