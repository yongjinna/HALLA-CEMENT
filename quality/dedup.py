"""중복 현장 판별(PHASE 5) — 점수만 매기고 자동으로 합치지 않는다.

분류
  동일 현장 확정 : 같은 공식 사업장(건축HUB 짝의 사업명·주소·세대수가 같음)이거나, 같은 시군구에서
                  세대수·면적·착공월·건설사가 모두 같고 단지·블록 번호가 충돌하지 않음
  중복 의심     : 점수 50 이상(관리자 확인 대상)
  서로 다른 현장 : 그 밖 — 결과에 넣지 않음. 관리자가 data/review.json 의 dup 에 "different" 로 적은 쌍도 여기로
"""
import difflib
from . import common as c


def _hub_id(key):
    if not key or key.get('hub') is False:
        return None
    return (key.get('hub'), key.get('addr'), key.get('biz'), key.get('hh'))


def score_pair(a, b, ka=None, kb=None):
    """→ (점수 0~100, 근거 목록, 확정 여부)"""
    why, s = [], 0
    if a['province'] != b['province'] or a['city'] != b['city']:
        return 0, [], False
    sim = difflib.SequenceMatcher(None, c.name_key(a['name']), c.name_key(b['name'])).ratio()
    if sim >= 0.6:
        s += round(40 * sim)
        why.append(f'이름 유사도 {sim:.2f}')
    ba, bb = c.block_ids(a['name']), c.block_ids(b['name'])
    block_clash = bool(ba and bb and not (ba & bb))
    if block_clash:
        s -= 30
        why.append(f'단지·블록 번호 다름({",".join(sorted(ba))} / {",".join(sorted(bb))})')
    same_units = a['units'] is not None and a['units'] == b['units']
    same_area = a['area'] is not None and a['area'] == b['area']
    if same_units:
        s += 20; why.append(f'세대수 같음({a["units"]:,})')
    if same_area:
        s += 25; why.append(f'면적 같음({a["area"]:,}㎡)')
    same_start = c.parse_date(a['start']) and c.parse_date(b['start']) and \
        c.parse_date(a['start'])['ym'] == c.parse_date(b['start'])['ym']
    if same_start:
        s += 5; why.append('착공월 같음')
    bA, bB = set(c.split_builders(a['builder'])[0]), set(c.split_builders(b['builder'])[0])
    if bA & bB and not any(c.UNKNOWN.search(x) for x in bA & bB):
        s += 10; why.append('건설사 같음')
    ha, hb = _hub_id(ka), _hub_id(kb)
    same_hub = bool(ha and hb and ha[0] == hb[0] and ha[3] == hb[3] and (ha[1] == hb[1] or (ha[2] and ha[2] == hb[2])))
    if same_hub:
        s += 40; why.append('건축HUB 같은 사업장과 짝지어짐')
    confirmed = same_hub or (same_units and same_area and same_start and bool(bA & bB) and not block_clash)
    return max(0, min(100, s)), why, confirmed


def find(apt, keys, review_dup=None):
    """→ [{'a','b','score','why','class'}] — 확정·의심만"""
    review_dup = review_dup or {}
    out = []
    for i in range(len(apt)):
        for j in range(i + 1, len(apt)):
            a, b = apt[i], apt[j]
            sc, why, conf = score_pair(a, b, keys.get(str(a['no'])), keys.get(str(b['no'])))
            pid = f'{min(a["no"], b["no"])}-{max(a["no"], b["no"])}'
            decided = review_dup.get(pid)
            if decided == 'different':
                continue
            cls = '동일 현장 확정' if conf else '중복 의심' if sc >= 50 else None
            if decided == 'same':
                cls = '동일 현장 확정'
            if cls:
                out.append({'pair': pid, 'a': a['no'], 'b': b['no'], 'score': sc, 'why': why, 'class': cls})
    return out
