"""영업소 권역 날씨(weather-data.js) 및 전국 날씨 화면(weather/data/) 갱신.

- 기상청 공공데이터포털 API(DATA_GO_KR_KEY)와 행정안전부_날씨정보 DSSP-IF-00183(SAFETYDATA_WEATHER_KEY)을 지원한다.
- DSSP-IF-00183은 일일 호출량 한도를 보호하기 위해 한 번에 많은 행(numOfRows=500)을 조회해 시·군·구별로 매핑한다.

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
    """해당 발표 자료가 아직 없음"""


def fetch(key, nx, ny, base_date, base_time, api=API, rows=1500, tries=4):
    return call(api, {
        'serviceKey': key, 'pageNo': 1, 'numOfRows': rows, 'dataType': 'JSON',
        'base_date': base_date, 'base_time': base_time, 'nx': nx, 'ny': ny
    }, tries)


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


def num(v):
    try:
        return None if v in (None, '', '-') else round(float(v), 1)
    except (TypeError, ValueError):
        return None


def fetch_dssp_rows(rows_per_page=500, tries=3):
    """DSSP-IF-00183 호출 → 시군구명 및 법정동시군구코드 기준 딕셔너리 반환."""
    key = dssp_key()
    if not key:
        return {}
    params = {'serviceKey': key, 'pageNo': 1, 'numOfRows': rows_per_page}
    url = f'{DSSP_WEATHER_API}?{urllib.parse.urlencode(params)}'
    last = None
    payload = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'halla-weather-bot/1.0'})
            raw = urllib.request.urlopen(req, timeout=25).read().decode('utf-8')
            payload = json.loads(raw)
            break
        except (urllib.error.URLError, OSError, ValueError) as e:
            if isinstance(e, urllib.error.HTTPError):
                last = f'HTTP {e.code}'
            elif isinstance(e, urllib.error.URLError):
                last = f'{type(e.reason).__name__}: {e.reason}'
            else:
                last = f'{type(e).__name__}: {e}'
            if k + 1 < tries:
                time.sleep(3 * (k + 1))
    if payload is None:
        print(f'::warning::DSSP-IF-00183 호출 실패: {last}')
        return {}

    raw_rows = []
    if isinstance(payload, dict):
        for container_key in ('body', 'data', 'list', 'items', 'result'):
            v = payload.get(container_key)
            if isinstance(v, list):
                raw_rows = v
                break
            if isinstance(v, dict):
                for sub_key in ('item', 'items', 'list', 'data'):
                    if isinstance(v.get(sub_key), list):
                        raw_rows = v[sub_key]
                        break
                if raw_rows:
                    break

    by_place = {}
    for r in raw_rows:
        if not isinstance(r, dict):
            continue
        cd = str(r.get('STDG_SGG_CD') or '').strip()
        nm = str(r.get('SGG_NM') or '').strip()
        sky_code = str(r.get('SKY_STTS') or '').strip()
        wx_label, icon = {'1': ('맑음', '☀️'), '3': ('구름많음', '⛅'), '4': ('흐림', '☁️')}.get(sky_code, ('흐림', '☁️'))
        rain_1h = num(r.get('N1HR_RN'))
        pop_val = num(r.get('POR'))
        humi_val = num(r.get('HMTY_'))
        temp_val = num(r.get('NOW_AIRTP'))
        if rain_1h and rain_1h > 0:
            wx_label, icon = '비', '🌧️'
        rec = {
            'code': cd,
            'name': nm,
            'temp': temp_val,
            'temp_3h': num(r.get('N3HS_AIRTP')),
            'rain_1h': rain_1h,
            'pop': None if pop_val is None else int(pop_val),
            'humi': None if humi_val is None else int(humi_val),
            'sky': sky_code,
            'wx': wx_label,
            'icon': icon,
        }
        if cd:
            by_place[cd] = rec
        if nm:
            by_place[nm] = rec
            short_nm = nm.split()[-1]
            by_place.setdefault(short_nm, rec)

    print(f'DSSP-IF-00183 수신: 원본 {len(raw_rows)}건, 매핑 키 {len(by_place)}개')
    return by_place


def match_dssp(dssp_map, city, code=''):
    """도시명·행정구역코드로 DSSP-IF-00183 항목 찾기."""
    if not dssp_map:
        return None
    if code and code in dssp_map:
        return dssp_map[code]
    for cand in (city, city.split()[-1] if city else '', (city or '').replace('시', '').replace('군', '')):
        if cand and cand in dssp_map:
            return dssp_map[cand]
    for k, v in dssp_map.items():
        if city and (city in k or k in city):
            return v
    return None


def prev_base(base_date, base_time):
    """바로 앞 발표 시각"""
    i = BASE_TIMES.index(base_time)
    if i:
        return base_date, BASE_TIMES[i - 1]
    d = datetime.strptime(base_date, '%Y%m%d') - timedelta(days=1)
    return d.strftime('%Y%m%d'), BASE_TIMES[-1]


def previous_regions(today):
    """지난번 weather-data.js의 권역 자료"""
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
        days.append({
            'date': dt.isoformat(), 'label': ['오늘', '내일', '모레', '글피'][i],
            'dow': DAYS[dt.weekday()], 'tmin': None if tmin is None else round(tmin),
            'tmax': None if tmax is None else round(tmax), 'pop': max(pops) if pops else None,
            'wx': pty, 'icon': icon
        })
    return days


def build_dssp_only_regions(dssp_map, today):
    """DATA_GO_KR_KEY가 없을 때 DSSP-IF-00183 값으로 최소 weather-data.js 생성"""
    out = []
    for name, city, nx, ny in REGIONS:
        rec = match_dssp(dssp_map, city)
        temp_i = None if not rec or rec['temp'] is None else round(rec['temp'])
        days = [{
            'date': today.isoformat(), 'label': '오늘', 'dow': DAYS[today.weekday()],
            'tmin': temp_i, 'tmax': temp_i,
            'pop': rec['pop'] if rec else None,
            'wx': rec['wx'] if rec else '정보없음',
            'icon': rec['icon'] if rec else '☁️',
        }]
        out.append({'office': name, 'city': city, 'days': days})
    return out


def main():
    now = datetime.now(KST)
    today = now.date()
    dssp_map = fetch_dssp_rows()
    key = service_key()
    if not key:
        if dssp_map:
            out = build_dssp_only_regions(dssp_map, today)
            data = {
                'updated': now.strftime('%Y-%m-%d %H:%M'),
                'base': now.strftime('%m/%d %H:%M'),
                'source': '행정안전부 날씨정보(DSSP-IF-00183)',
                'regions': out,
            }
            OUT.write_text(
                '// 영업소 권역 날씨 — .github/scripts/update_weather.py가 자동 갱신 (DSSP-IF-00183)\n'
                'const WEATHER = ' + json.dumps(data, ensure_ascii=False, indent=1) + ';\n',
                encoding='utf-8', newline='\n'
            )
            print(f'DSSP-IF-00183 기준 weather-data.js 갱신({len(out)}개 권역)')
        else:
            print('DATA_GO_KR_KEY와 DSSP-IF-00183 키가 모두 없어 갱신하지 않음')
        return

    base_date, base_time = latest_base(now)
    first = (today.strftime('%Y%m%d'), '0200') if now.strftime('%H%M') >=
