"""품질 점검 공통 — construction/index.html 의 RAW·RAW_SOC·START_SRC 읽기, 날짜·이름 표준화.

원본(RAW)은 읽기만 하고 고치지 않는다. 표준 데이터 모델은 build.py가 data/sites.json 으로 따로 만든다.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / 'construction' / 'index.html'
KEYS = ROOT / 'construction' / 'tools' / 'start_keys.json'
REGIONS = ROOT / 'weather' / 'data' / 'regions.json'
DATA = ROOT / 'data'
REVIEW = DATA / 'review.json'

BRANCH = json.loads((ROOT / 'branch.json').read_text(encoding='utf-8'))
_ALL_SIDO = {'서울': '서울특별시', '부산': '부산광역시', '대구': '대구광역시', '인천': '인천광역시', '대전': '대전광역시',
        '울산': '울산광역시', '세종': '세종특별자치시', '경기': '경기도', '강원': '강원특별자치도', '충북': '충청북도',
        '충남': '충청남도', '전북': '전북특별자치도', '전남광주': '전남광주통합특별시', '경북': '경상북도',
        '경남': '경상남도', '제주': '제주특별자치도'}
SIDO = {k: v for k, v in _ALL_SIDO.items() if k in BRANCH['regions']}   # 이 지사 권역 시도만 정상으로 봄
APT_TYPES = {'아파트', '주상복합'}
APT_STATUS = {'공사중', '착공임박', '착공예정', '인허가진행', '시공사미정', '중기예정'}
# RAW 칸 순서: No, 단지명, 광역, 시군구, 건설사, 착공, 준공, 세대수, 착공면적, 유형, 상태, 분양여부, 비고, isNew
APT_FIELDS = ['no', 'name', 'province', 'city', 'builder', 'start', 'done', 'units', 'area', 'type', 'status', 'sale', 'note', 'is_new']
# RAW_SOC 칸 순서
SOC_FIELDS = ['no', 'name', 'category', 'province', 'city', 'owner', 'builder', 'start', 'done', 'scale', 'unit', 'scale_text',
              'budget', 'status', 'note', 'is_new']


def _array(html, name):
    s = html.index(f'const {name} = [')
    block = html[s:html.index('\n];', s)]
    out = []
    for line in block.split('\n'):
        if re.match(r'\s*\[\d+,"', line):
            out.append(json.loads(line.strip().rstrip(',')))
    return out


def load(html=None):
    """→ (apt 행 목록[dict], soc 행 목록[dict], START_SRC dict, html 원문)"""
    html = html if html is not None else PAGE.read_text(encoding='utf-8')
    apt = [dict(zip(APT_FIELDS, r)) for r in _array(html, 'RAW')]
    soc = [dict(zip(SOC_FIELDS, r)) for r in _array(html, 'RAW_SOC')]
    m = re.search(r'const START_SRC = (\{.*?\});', html)
    src = json.loads(m.group(1)) if m else {'기준': {}, 'r': {}}
    return apt, soc, src, html


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


# ── 날짜 ─────────────────────────────────────────────
DATE = re.compile(r'^(?P<y>(?:19|20)\d{2})(?:\.(?P<m>\d{1,2}))?(?:\.(?P<d>\d{1,2}))?'
                  r'(?:\s*(?P<half>상반기|하반기))?(?:\s*~\s*(?:(?:19|20)\d{2})(?:\.\d{1,2})?)?'
                  r'\s*(?:\((?P<tag>예정|추정|기착공|목표|[^)]*)\))?$')


def parse_date(text):
    """「2026.04」·「2026.06.30」·「2028 하반기」·「2026.11(예정)」 → dict(ym='2026-04', precision, tag) / '미확인'·형식 오류는 None"""
    t = (text or '').strip()
    if not t or '미확인' in t:
        return None
    m = DATE.match(t)
    if not m:
        return {'ym': None, 'precision': 'invalid', 'tag': None, 'text': t}
    y, mo, d, half = m.group('y'), m.group('m'), m.group('d'), m.group('half')
    if mo and not 1 <= int(mo) <= 12:
        return {'ym': None, 'precision': 'invalid', 'tag': None, 'text': t}
    if mo:
        ym, prec = f'{y}-{int(mo):02d}', 'day' if d else 'month'
    elif half:
        ym, prec = f'{y}-{"06" if half == "상반기" else "12"}', 'half'
    else:
        ym, prec = f'{y}-12', 'year'           # 연도만 → 그해 말로 보고 비교(늦은 쪽으로 관대하게)
    if '~' in t:
        prec = 'range'
    return {'ym': ym, 'precision': prec, 'tag': m.group('tag'), 'text': t}


def ym_add(ym, months):
    y, m = int(ym[:4]), int(ym[5:7]) + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f'{y:04d}-{m:02d}'


def months_between(a, b):
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


# ── 건설사 ───────────────────────────────────────────
BUILDER_ALIAS = {                           # 같은 회사의 다른 표기 → 표준 이름(검증 엔진이 비교할 때만 사용, 원본은 그대로)
    'HDC현산': 'HDC현대산업개발', '현산': 'HDC현대산업개발', 'HDC 현대산업개발': 'HDC현대산업개발',
    '한화 건설부문': '한화건설부문', '한화건설': '한화건설부문', '㈜한화 건설부문': '한화건설부문',
    '포스코건설': '포스코이앤씨', '포스코E&C': '포스코이앤씨', 'POSCO이앤씨': '포스코이앤씨',
    'DL E&C': 'DL이앤씨', '대림산업': 'DL이앤씨', 'GS건설㈜': 'GS건설', '현대ENG': '현대엔지니어링',
    'SK에코플랜트': 'SK에코플랜트', 'HL D&I한라': 'HL디앤아이한라', '중흥건설': '중흥토건',
}
UNKNOWN = re.compile(r'미확인|미선정|미정|선정 전')


def split_builders(text):
    """「현대엔지니어링+포스코이앤씨」·「DL이앤씨 컨소시엄」·「시행 OO, 시공 미확인」 → 시공사 목록, 시행사 목록"""
    t = (text or '').strip()
    developers, builders = [], []
    for part in re.split(r'[,/]|·(?![가-힣]{0,2}\))', t):
        p = part.strip()
        if not p:
            continue
        role = None
        mm = re.match(r'^(시행|시공)\s*(.*)$', p)
        if mm:
            role, p = mm.group(1), mm.group(2).strip()
        for q in re.split(r'\+|&(?![A-Z])', p):
            q = re.sub(r'\(.*?\)|\s*(컨소시엄|외\s*\d*개?사?|외)$|^\(?주\)?|㈜', '', q).strip()
            if not q:
                continue
            (developers if role == '시행' else builders).append(BUILDER_ALIAS.get(q, q))
    return builders, developers


# ── 이름 ─────────────────────────────────────────────
BLOCK = re.compile(r'(\d+)\s*(?:단지|BL|블록|블럭|구역|차|지구)|([A-Z]-?\d+)\s*(?:BL|블록)?|공동\s*(\d+)\s*BL', re.I)


def name_key(name):
    s = re.sub(r'\(.*?\)', ' ', name or '')
    s = re.sub(r'아파트|공동주택|신축공사|주상복합|\s+', '', s)
    return s


def block_ids(name):
    """단지·블록 번호(1단지, 2BL, A-3블록, 공동6BL) 모음 — 번호가 다르면 다른 현장일 가능성이 높음"""
    out = set()
    for m in BLOCK.finditer(name or ''):
        v = next(g for g in m.groups() if g)
        out.add(v.upper().replace('-', ''))
    return out
