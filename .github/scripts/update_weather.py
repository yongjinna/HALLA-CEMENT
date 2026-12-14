"""영업소 권역 날씨(weather-data.js) 갱신 — GitHub Actions(weather.yml)에서 매시간 실행(예보 내용이 바뀔 때만 커밋).

기상청 단기예보(공공데이터포털 「기상청_단기예보 ((구)_동네예보) 조회서비스」 getVilageFcst)에서
영업소별 대표 도시의 오늘~글피(최대 4일) 최저·최고기온, 하늘상태, 비·눈(강수형태), 강수확률을 하루 단위로 요약한다.

전국 날씨 화면(weather/index.html)용 자료도 함께 만든다(weather/data/, 지역 목록 regions.json 기준 — 격자 약 230곳):
  fc/{시도코드}.json             시간대별 예보(단기예보 새 발표가 나올 때만, 하루 8번 × 격자 수)
  obs/{YYYY-MM}/{시도코드}.json  매시간 관측(초단기실황 getUltraSrtNcst) — 3시간마다 지난 22시간 빈 칸 채움(하루 약 24 × 격자 수)
  daily/{지점번호}.json          지난 날씨 일자료(「기상청_지상(종관, ASOS) 일자료 조회서비스」, 2021-01-01부터 어제까지,
                                 2026-11-17 사용자 활용신청 완료). 실패해도 경고만 남기고 화면 예보 갱신은 계속.
  공공데이터포털 하루 호출 한도(기능별 1만 건) 안: 예보 약 1,840 · 관측 약 5,520 · ASOS 약 90건/일.

  python .github/scripts/update_weather.py
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'weather-data.js'
KST = timezone(timedelta(hours=9))
API = 'https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst'
NCST_API = 'https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst'
ASOS_API = 'https://apis.data.go.kr/1360000/AsosDalyInfoService/getWthrDataList'
DSSP_WEATHER_API = 'https://www.safetydata.go.kr/V2/api/DSSP-IF-00183'
DATA_DIR = ROOT / 'weather' / 'data'
ASOS_START = '2021-01-01'
OBS_EVERY_HOURS = 3
BRANCH = json.loads((ROOT / 'branch.json').read_text(encoding='utf-8'))
REGIONS = [tuple(x[:4]) for x in BRANCH['weather']]
BASE_TIMES = ['0200', '0500', '0800', '1100', '1400', '1700', '2000', '2300']
DAYS = '월화수목금토일'
STALE_HOURS = 9


def clean_key(env_name):
    k = os.environ.get(env_name, '').strip()
    return urllib.parse.unquote(k) if '%' in k else k


def service_key():
    return clean_key('DATA_GO_KR_KEY')


def dssp_key():
    return clean_key('SAFETYDATA_WEATHER_KEY')


def latest_base(now):
    """지금 받을 수 있는 가장 최근 발표(발표 15분 뒤부터 사용)"""
    t = now - timedelta(minutes=15)
    cands = [b for b in BASE_TIMES if t.strftime('%H%M') >= b]
    if cands:
        return t.strftime('%Y%m%d'), cands[-1]
    return (t - timedelta(days=1)).strftime('%Y%m%d'), '2300'


class NoData(RuntimeError):
    """해당 발표 자료가 아직 없음(기상청 resultCode 03)"""


def fetch(key, nx, ny, base_date, base_time, api=API, rows=1500, tries=4):
    return call(api, {'serviceKey': key, 'pageNo': 1, 'numOfRows': rows, 'dataType': 'JSON',
                      'base_date': base_date, 'base_time': base_time, 'nx': nx, 'ny': ny}, tries)


def call(api, params, tries=4):
    """기상청 공공데이터 API 호출 → item 목록"""
    q = urllib.parse.urlencode(params)
    last = None
    for k in range(tries):
        try:
            raw = urllib.request.urlopen(f'{api}?{q}', timeout=20).read()
            d = json.loads(raw)
            hdr = d['response']['header']
            if hdr.get('resultCode') == '03':
                raise NoData('발표 자료 없음')
            if hdr.get('resultCode') != '00':
                raise RuntimeError(f"기상청 응답 {hdr.get('resultCode')} {hdr.get('resultMsg')}")
            items = d['response']['body'].get('items') or {}
            return items.get('item', []) if isinstance(items, dict) else []
        except NoData:
            raise
        except (urllib.error.URLError, OSError, ValueError, KeyError, RuntimeError) as e:
            if isinstance(e, urllib.error.HTTPError):
                last = f'HTTP {e.code}'
            elif isinstance(e, urllib.error.URLError):
                last = f'{type(e.reason).__name__}: {e.reason}'
            elif isinstance(e, OSError):
                last = f'{type(e).__name__}: {e}'
            else:
                last = e
            if isinstance(e, ValueError):
                last = '응답이 JSON이 아님(인증키 미등록·활용신청 전일 수 있음)'
            if k + 1 < tries:
                time.sleep(4 * (k + 1))
    raise RuntimeError(f'기상청 자료를 받지 못함: {last}')


def fetch_dssp_weather(key, extra_params=None, tries=3):
    """행정안전부 날씨정보(DSSP-IF-00183) 호출(일일 호출 한도 보호 위해 최소 횟수 호출)"""
    params = {'serviceKey': key}
    if extra_params:
        params.update(extra_params)
    url = f'{DSSP_WEATHER_API}?{urllib.parse.urlencode(params)}'
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'halla-weather-bot/1.0'})
            raw = urllib.request.urlopen(req, timeout=20).read().decode('utf-8')
            return json.loads(raw)
        except (urllib.error.URLError, OSError, ValueError) as e:
            if isinstance(e, urllib.error.HTTPError):
                last = f'HTTP {e.code}'
            elif isinstance(e, urllib.error.URLError):
                last = f'{type(e.reason).__name__}: {e.reason}'
            else:
                last = f'{type(e).__name__}: {e}'
            if k + 1 < tries:
                time.sleep(3 * (k + 1))
    raise RuntimeError(f'DSSP-IF-00183 호출 실패: {last}')


def check_dssp_weather():
    """DSSP-IF-00183 연결 상태와 응답 구조를 로그로 확인(키 값은 절대 출력하지 않음)"""
    key = dssp_key()
    if not key:
        return
    try:
        payload = fetch_dssp_weather(key, {'numOfRows': 5, 'pageNo': 1}, tries=2)
        if isinstance(payload, dict):
            top_keys = list(payload.keys())[:6]
            rows = payload.get('body') or payload.get('data') or payload.get('list') or []
            sample_keys = list(rows[0].keys())[:10] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else []
            print(f'DSSP-IF-00183 응답 확인: keys={top_keys}, sample_fields={sample_keys}')
        else:
            print(f'DSSP-IF-00183 응답 확인: type={type(payload).__name__}')
    except Exception as e:
        print(f'::warning::DSSP-IF-00183 확인 실패: {type(e).__name__}: {e}')


def prev_base(base_date, base_time):
    """바로 앞 발표 시각(최신 발표가 아직 안 올라왔을 때 대신 사용)"""
    i = BASE_TIMES.index(base_time)
    if i:
        return base_date, BASE_TIMES[i - 1]
    d = datetime.strptime(base_date, '%Y%m%d') - timedelta(days=1)
    return d.strftime('%Y%m%d'), BASE_TIMES[-1]


def previous_regions(today):
    """지난번 weather-data.js의 권역 자료(오늘 날짜로 시작하는 것만)"""
    try:
        t = OUT.read_text(encoding='utf-8')
        d = json.loads(t[t.index('{'):t.rindex('}') + 1])
        return {r['office']: r for r in d.get('regions', [])
                if r.get('days') and r['days'][0].get('date') == today.isoformat()}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def summarize(items, today):
    """시간별 예보 → 날짜별 {tmin, tmax, pop, sky, pty, icon}"""
    by = defaultdict(dict)
    for it in items:
        by[(it['fcstDate'], it['fcstTime'])][it['category']] = it['fcstValue']
    days = []
    for i in range(4):
        d = (today + timedelta(days=i)).strftime('%Y%m%d')
        hours = {t: v for (dd, t), v in by.items() if dd == d}
        if not hours:
            continue
        num_val = lambda v: float(v) if v not in (None, '', '-') else None
        tmps = [num_val(v.get('TMP')) for v in hours.values() if num_val(v.get('TMP')) is not None]
        tmn = next((num_val(v['TMN']) for v in hours.values() if 'TMN' in v), None)
        tmx = next((num_val(v['TMX']) for v in hours.values() if 'TMX' in v), None)
        tmin = tmn if tmn is not None else (min(tmps) if tmps else None)
        tmax = tmx if tmx is not None else (max(tmps) if tmps else None)
        pops = [int(num_val(v['POP'])) for v in hours.values() if num_val(v.get('POP')) is not None]
        ptys = {v.get('PTY') for v in hours.values()}
        if '3' in ptys:
            pty, icon = '눈', '❄️'
        elif '2' in ptys:
            pty, icon = '비/눈', '🌨️'
        elif '1' in ptys:
            pty, icon = '비', '🌧️'
        elif '4' in ptys:
            pty, icon = '소나기', '🌦️'
        else:
            day_sky = [v.get('SKY') for t, v in hours.items() if '0600' <= t <= '1800' and v.get('SKY')] \
                or [v.get('SKY') for v in hours.values() if v.get('SKY')]
            s = Counter(day_sky).most_common(1)[0][0] if day_sky else '1'
            pty, icon = {'1': ('맑음', '☀️'), '3': ('구름많음', '⛅'), '4': ('흐림', '☁️')}.get(s, ('맑음', '☀️'))
        dt = today + timedelta(days=i)
        days.append({'date': dt.isoformat(), 'label': ['오늘', '내일', '모레', '글피'][i],
                     'dow': DAYS[dt.weekday()], 'tmin': None if tmin is None else round(tmin),
                     'tmax': None if tmax is None else round(tmax), 'pop': max(pops) if pops else None,
                     'wx': pty, 'icon': icon})
    return days


def main():
    check_dssp_weather()
    key = service_key()
    if not key:
        print('DATA_GO_KR_KEY가 없어 기상청 예보 갱신은 건너뜀')
        return
    now = datetime.now(KST)
    today = now.date()
    base_date, base_time = latest_base(now)
    first = (today
