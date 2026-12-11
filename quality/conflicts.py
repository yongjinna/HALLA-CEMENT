"""출처 간 정보 충돌(PHASE 6) — 항목별 출처 우선순위를 두되, 값이 다르면 자동으로 고르지 않고 「확인 필요」로 남긴다.

출처 종류
  hub_actual   건축HUB 실제착공일(공식, 실제 착공 증명)
  hub_planned  건축HUB 착공예정일·준공예정일·연면적·세대수(공식 신고값, 예정)
  seumter_est  세움터 시군구 착공 면적으로 추정한 달(통계 기반 추정)
  manual       직접 입력(청약홈·보도·포털 조사, AI 보조 포함)
"""
import re
from . import common as c

PRIORITY = {                     # 항목 → 높은 순서. 같은 항목에서 위 출처가 있으면 그 값이 「근거」, 아래 출처와 다르면 충돌
    'start': ['hub_actual', 'hub_planned', 'seumter_est', 'manual'],
    'done': ['hub_planned', 'manual'],
    'units': ['hub_planned', 'manual'],       # 사업승인 세대수 — 청약홈 공고는 일반분양분만이라 총세대수 근거로 쓰지 않음
    'area': ['hub_planned', 'manual'],
}
FIELD_LABEL = {'start': '착공', 'done': '준공', 'units': '세대수', 'area': '면적(㎡)'}
SOURCE_LABEL = {'hub_actual': '건축HUB 실제착공', 'hub_planned': '건축HUB', 'seumter_est': '세움터 추정', 'manual': '현재 입력값'}
UNITS_TOL = 0.05                # 세대수 5% 넘게 다르면 충돌
AREA_TOL = 0.02


def evidence_for(no, src, key, hub_rec=None):
    """현장 1곳의 출처별 값 → {항목: {출처: 값}}"""
    ev = {f: {} for f in PRIORITY}
    kind, text = (src or ['수동', ''])[:2]
    m = re.search(r'(\d{4})-(\d{2})-\d{2}', text or '')
    if kind == 'HUB' and m:
        ev['start']['hub_actual' if '실제착공일' in text else 'hub_planned'] = f'{m.group(1)}-{m.group(2)}'
        a = re.search(r'연면적 ([\d,]+)㎡', text)
        if a:
            ev['area']['hub_planned'] = int(a.group(1).replace(',', ''))
    elif kind == '세움터' and m is None:
        mm = re.search(r'세움터 (\d{4})\.(\d{2})', text or '')
        if mm:
            ev['start']['seumter_est'] = f'{mm.group(1)}-{mm.group(2)}'
    if key and key.get('hub') is not False and key.get('hh'):
        ev['units']['hub_planned'] = int(key['hh'])
    if hub_rec:                                   # data/evidence/hub.json(착공 월 자동 갱신이 남긴 원자료 일부)
        if hub_rec.get('done_planned'):
            ev['done']['hub_planned'] = hub_rec['done_planned']
        if hub_rec.get('units'):
            ev['units']['hub_planned'] = hub_rec['units']
    return ev


def check(r, ev):
    """RAW 값(manual) ↔ 더 높은 출처 값 비교 → 충돌 목록"""
    out = []
    s = c.parse_date(r['start'])
    if s and s['ym']:
        for k in ('hub_actual', 'hub_planned', 'seumter_est'):
            v = ev['start'].get(k)
            if v and s['precision'] in ('month', 'day') and v != s['ym']:
                out.append({'field': 'start', 'values': {k: v, 'manual': s['ym']}})
                break
    d = c.parse_date(r['done'])
    v = ev['done'].get('hub_planned')
    if v and d and d['ym'] and d['precision'] in ('month', 'day') and abs(c.months_between(v, d['ym'])) > 3:
        out.append({'field': 'done', 'values': {'hub_planned': v, 'manual': d['ym']}})
    v = ev['units'].get('hub_planned')
    if v and r['units'] and abs(v - r['units']) / max(v, r['units']) > UNITS_TOL:
        out.append({'field': 'units', 'values': {'hub_planned': v, 'manual': r['units']}})
    v = ev['area'].get('hub_planned')
    if v and r['area'] and abs(v - r['area']) / max(v, r['area']) > AREA_TOL:
        out.append({'field': 'area', 'values': {'hub_planned': v, 'manual': r['area']}})
    return out


def best_source(field, ev):
    """그 항목에서 가장 높은 출처 이름(근거 표시용) — 없으면 manual"""
    for k in PRIORITY[field]:
        if k in ev.get(field, {}):
            return k
    return 'manual'
