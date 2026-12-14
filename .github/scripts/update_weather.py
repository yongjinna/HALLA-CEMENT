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
    first = (today.strftime('%Y%m%d'), '0200') if now.strftime('%H%M') >= '0215' else None
    prev = previous_regions(today)
    out, failed, streak = [], [], 0
    for name, city, nx, ny in REGIONS:
        try:
            try:
                items = fetch(key, nx, ny, base_date, base_time)
            except NoData:
                base_date, base_time = prev_base(base_date, base_time)
                items = fetch(key, nx, ny, base_date, base_time)
            if first and first != (base_date, base_time):
                try:
                    early = fetch(key, nx, ny, *first)
                    seen = {(i['fcstDate'], i['fcstTime'], i['category']) for i in items}
                    items = items + [i for i in early if (i['fcstDate'], i['fcstTime'], i['category']) not in seen]
                except RuntimeError as e:
                    print(f'{name}: 새벽 자료 생략 ({e})')
            days = summarize(items, today)
            if not days:
                raise RuntimeError('예보 자료가 비어 있음')
            rec = match_dssp(dssp_map, city)
            if rec and days and rec['temp'] is not None:
                t_val = round(rec['temp'])
                if days[0]['tmax'] is None or t_val > days[0]['tmax']:
                    days[0]['tmax'] = t_val
                if days[0]['tmin'] is None or t_val < days[0]['tmin']:
                    days[0]['tmin'] = t_val
                if rec['pop'] is not None and (days[0]['pop'] is None or rec['pop'] > days[0]['pop']):
                    days[0]['pop'] = rec['pop']
            out.append({'office': name, 'city': city, 'days': days})
            streak = 0
        except RuntimeError as e:
            print(f'::warning::{name}: {e}')
            rec = match_dssp(dssp_map, city)
            if rec and rec['temp'] is not None:
                t_val = round(rec['temp'])
                out.append({
                    'office': name, 'city': city,
                    'days': [{
                        'date': today.isoformat(), 'label': '오늘', 'dow': DAYS[today.weekday()],
                        'tmin': t_val, 'tmax': t_val, 'pop': rec['pop'], 'wx': rec['wx'], 'icon': rec['icon']
                    }]
                })
                failed.append(name)
                continue
            if name not in prev:
                raise SystemExit(f'{name}: 예보를 받지 못했고 오늘 자 직전 자료도 없어 갱신하지 않음')
            out.append(prev[name])
            failed.append(name)
            streak += 1
            if streak >= 2 and len(failed) == len(out):
                raise SystemExit('기상청 응답이 계속 끊겨 이번 회차는 갱신하지 않음(다음 회차에 재시도)')
        time.sleep(0.5)
    if len(failed) == len(REGIONS):
        raise SystemExit('모든 권역 실패 — 갱신하지 않음')
    source_label = '기상청 단기예보 + 행안부 날씨정보(DSSP-IF-00183)' if dssp_map else '기상청 단기예보'
    data = {
        'updated': now.strftime('%Y-%m-%d %H:%M'),
        'base': f'{base_date[4:6]}/{base_date[6:]} {base_time[:2]}:{base_time[2:]}',
        'source': source_label, 'regions': out
    }
    OUT.write_text(
        '// 영업소 권역 날씨 — .github/scripts/update_weather.py가 매시간 자동 갱신\n'
        'const WEATHER = ' + json.dumps(data, ensure_ascii=False, indent=1) + ';\n',
        encoding='utf-8', newline='\n'
    )
    print(f'날씨 갱신: {data["base"]} 발표, {len(out)}개 권역 × {len(out[0]["days"])}일'
          + (f' (대체/유지: {", ".join(failed)})' if failed else ''))


HOURLY_FIELDS = ['시각', '기온', '하늘', '강수형태', '강수확률', '강수량', '습도', '풍속', '적설']
DAY_FIELDS = ['날짜', '최저기온', '최고기온', '강수확률', '날씨', '아이콘']
OBS_FIELDS = ['기온', '1시간강수량', '습도', '풍속', '강수형태', '풍향']
DAILY_FIELDS = ['평균기온', '최저기온', '최고기온', '강수량', '평균습도', '평균풍속', '최심적설']
WORKERS = 6


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def dump(v):
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'))


def write_json(path, meta, key, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    parts = []
    for k in sorted(body):
        v = body[k]
        if isinstance(v, dict):
            inner = ',\n'.join(f'   {dump(kk)}: {dump(v[kk])}' for kk in sorted(v))
            parts.append(f'  {dump(k)}: {{\n{inner}\n  }}')
        else:
            parts.append(f'  {dump(k)}: {dump(v)}')
    head = ''.join(f' {dump(k)}: {dump(v)},\n' for k, v in meta.items())
    path.write_text('{\n' + head + f' {dump(key)}: {{\n' + ',\n'.join(parts) + '\n }\n}\n', encoding='utf-8', newline='\n')


def nation():
    d = load_json(DATA_DIR / 'regions.json')
    grids, by_sido, grid_to_names = {}, defaultdict(set), defaultdict(list)
    for row in d.get('regions', []):
        code, sido, si, gu, nx, ny = row[:6]
        g = f'{nx},{ny}'
        grids[g] = (nx, ny)
        by_sido[code[:2]].add(g)
        for cand in (gu, si, sido, f'{si} {gu}'.strip()):
            if cand and cand not in grid_to_names[g]:
                grid_to_names[g].append(cand)
    stns = {r[8] for r in d.get('regions', [])}
    return grids, by_sido, {s: d.get('stations', {}).get(str(s), str(s)) for s in stns}, grid_to_names


def parallel(fn, jobs):
    from concurrent.futures import ThreadPoolExecutor
    def run(j):
        try:
            return j, fn(j)
        except Exception as e:
            return j, e
    with ThreadPoolExecutor(WORKERS) as ex:
        return list(ex.map(run, jobs))


def hourly_rows(items, now):
    by = defaultdict(dict)
    for it in items:
        by[it['fcstDate'] + it['fcstTime'][:2]][it['category']] = it['fcstValue']
    start = now.strftime('%Y%m%d%H')
    text = lambda v, none: '' if v in (None, '', none) else v
    rows = []
    for k in sorted(by):
        v = by[k]
        if k < start or 'TMP' not in v:
            continue
        rows.append([
            k, num(v.get('TMP')), int(v.get('SKY') or 0), int(v.get('PTY') or 0),
            int(num(v.get('POP')) or 0), text(v.get('PCP'), '강수없음'),
            int(num(v.get('REH')) or 0), num(v.get('WSD')), text(v.get('SNO'), '적설없음')
        ])
    return rows


def update_forecast(key, now):
    grids, by_sido, _, _ = nation()
    if not grids:
        print('지역 목록(regions.json)이 없어 전국 예보를 건너뜀')
        return
    base = latest_base(now)
    files = {sd: load_json(DATA_DIR / 'fc' / f'{sd}.json').get('grids', {}) for sd in by_sido}
    old = {g: v for f in files.values() for g, v in f.items()}
    tag = lambda b: f'{b[0]}{b[1]}'
    todo = [g for g in grids if old.get(g, {}).get('b') != tag(base)]
    if not todo:
        print(f'전국 예보: {base[0]} {base[1]} 발표 이미 받음')
        return
    today = now.date()

    def job(g):
        nx, ny = grids[g]
        b = base
        try:
            items = fetch(key, nx, ny, *b, tries=3)
        except NoData:
            b = prev_base(*b)
            if old.get(g, {}).get('b') == tag(b):
                return None
            items = fetch(key, nx, ny, *b, tries=3)
        days = [[d['date'], d['tmin'], d['tmax'], d['pop'], d['wx'], d['icon']] for d in summarize(items, today)]
        return {'b': tag(b), 'h': hourly_rows(items, now), 'd': days}

    res, fails = {}, 0
    for g, r in parallel(job, todo):
        if isinstance(r, Exception):
            fails += 1
        elif r:
            res[g] = r
    cut = now.strftime('%Y%m%d%H')
    for sd, gs in by_sido.items():
        body = {}
        for g in gs:
            v = res.get(g) or old.get(g)
            if not v:
                continue
            body[g] = {'b': v['b'], 'd': [x for x in v['d'] if x[0] >= today.isoformat()], 'h': [x for x in v['h'] if x[0] >= cut]}
        if body:
            write_json(DATA_DIR / 'fc' / f'{sd}.json',
                       {'source': '기상청 단기예보', 'fields': HOURLY_FIELDS, 'day_fields': DAY_FIELDS}, 'grids',
                       {g: v for g, v in body.items()})
    msg = f'전국 예보: {len(res)}/{len(todo)}개 격자 갱신({base[0]} {base[1]} 발표)'
    print(msg + (f' — {fails}곳 실패(직전 예보 유지, 다음 회차 재시도)' if fails else ''))
    if fails > len(todo) // 3:
        print(f'::warning::전국 예보 {fails}/{len(todo)}곳을 받지 못함')


def migrate_old(by_sido):
    office_grid = {name: f'{nx},{ny}' for name, _, nx, ny in REGIONS}
    stn_of = {x[0]: x[4] for x in BRANCH['weather']}
    for p in sorted(DATA_DIR.glob('obs-????-??.json')):
        ym = p.stem[4:]
        old = load_json(p).get('regions', {})
        for sd, gs in by_sido.items():
            path = DATA_DIR / 'obs' / ym / f'{sd}.json'
            cur = load_json(path).get('grids', {})
            moved = False
            for office, rows in old.items():
                g = office_grid.get(office)
                if g in gs:
                    cur.setdefault(g, {}).update({k: v for k, v in rows.items() if k not in cur.get(g, {})})
                    moved = True
            if moved:
                write_json(path, {'source': '기상청 초단기실황(매시 정시, 격자)', 'fields': OBS_FIELDS}, 'grids', cur)
        p.unlink()
        print(f'옛 관측 파일 옮김: {p.name}')
    old_daily = sorted(DATA_DIR.glob('daily-????.json'))
    if old_daily:
        days = defaultdict(dict)
        for p in old_daily:
            for office, rows in load_json(p).get('regions', {}).items():
                if office in stn_of:
                    days[stn_of[office]].update(rows)
        for stn, rows in days.items():
            path = DATA_DIR / 'daily' / f'{stn}.json'
            cur = load_json(path)
            merged = {**rows, **cur.get('days', {})}
            write_json(path, {'stn': stn, 'source': '기상청 종관기상관측(ASOS) 일자료', 'fields': DAILY_FIELDS}, 'days', merged)
        for p in old_daily:
            p.unlink()
        print(f'옛 일자료 파일 옮김: {len(old_daily)}개')
    old_fc = DATA_DIR / 'forecast.json'
    if old_fc.exists():
        old_fc.unlink()


def update_obs(key, now):
    grids, by_sido, _, grid_to_names = nation()
    if not grids:
        return
    migrate_old(by_sido)
    dssp_map = fetch_dssp_rows()
    latest = (now - timedelta(minutes=45)).replace(minute=0, second=0, microsecond=0)
    latest_key = latest.strftime('%Y%m%d%H')
    ym_now = latest.strftime('%Y-%m')
    obs_added = 0
    if dssp_map:
        for sd, gs in by_sido.items():
            path = DATA_DIR / 'obs' / ym_now / f'{sd}.json'
            cur_grids = load_json(path).get('grids', {})
            changed = False
            for g in gs:
                matched = None
                for cand_name in grid_to_names.get(g, []):
                    matched = match_dssp(dssp_map, cand_name)
                    if matched:
                        break
                if matched and matched['temp'] is not None:
                    pty_int = 1 if (matched['rain_1h'] and matched['rain_1h'] > 0) else 0
                    row = [matched['temp'], matched['rain_1h'], matched['humi'], None, pty_int, None]
                    cur_grids.setdefault(g, {})[latest_key] = row
                    changed = True
                    obs_added += 1
            if changed:
                write_json(path, {'source': '행안부 날씨정보(DSSP-IF-00183) / 기상청 초단기실황', 'fields': OBS_FIELDS}, 'grids', cur_grids)
        if obs_added:
            print(f'DSSP-IF-00183 기준 {latest_key} 관측 {obs_added}개 격자 반영')

    if not key:
        return
    window = [latest - timedelta(hours=h) for h in range(21, -1, -1)]
    months = sorted({h.strftime('%Y-%m') for h in window})
    files = {(ym, sd): load_json(DATA_DIR / 'obs' / ym / f'{sd}.json').get('grids', {}) for ym in months for sd in by_sido}
    have = defaultdict(set)
    for (ym, sd), gs in files.items():
        for g, rows in gs.items():
            have[g].update(rows)
    recent = {(latest - timedelta(hours=h)).strftime('%Y%m%d%H') for h in range(OBS_EVERY_HOURS)}
    if all(have[g] & recent for g in grids):
        print(f'관측: 최근 {OBS_EVERY_HOURS}시간 안 자료가 이미 있어 이번엔 건너뜀')
        return
    keys = [h.strftime('%Y%m%d%H') for h in window]
    todo = []
    for g in grids:
        known = have[g] & set(keys)
        want = keys if known else keys[-OBS_EVERY_HOURS:]
        todo += [(g, k) for k in want if k not in have[g]]

    def job(t):
        g, k = t
        nx, ny = grids[g]
        try:
            items = fetch(key, nx, ny, k[:8], k[8:] + '00', api=NCST_API, rows=20, tries=2)
        except NoData:
            return None
        v = {i['category']: i.get('obsrValue') for i in items}
        if 'T1H' not in v:
            return None
        pty = num(v.get('PTY'))
        return [num(v.get('T1H')), num(v.get('RN1')), num(v.get('REH')), num(v.get('WSD')), 0 if pty is None else int(pty), num(v.get('VEC'))]

    got, fails = {}, 0
    for t, r in parallel(job, todo):
        if isinstance(r, Exception):
            fails += 1
        elif r:
            got[t] = r
    if got:
        for (g, k), row in got.items():
            ym = f'{k[:4]}-{k[4:6]}'
            for sd, gs in by_sido.items():
                if g in gs:
                    files[(ym, sd)].setdefault(g, {})[k] = row
        for (ym, sd), gs in files.items():
            if gs and any(k[:6] == ym.replace('-', '') for (g, k) in got if g in by_sido[sd]):
                write_json(DATA_DIR / 'obs' / ym / f'{sd}.json', {'source': '기상청 초단기실황(매시 정시, 격자)', 'fields': OBS_FIELDS}, 'grids', gs)
    print(f'관측: {len(got)}/{len(todo)}건 추가' + (f' ({fails}건 실패 — 다음 회차 재시도)' if fails else ''))
    if fails > max(30, len(todo) // 3):
        print(f'::warning::관측 {fails}/{len(todo)}건을 받지 못함')


def update_daily(key, now):
    if not key:
        return
    _, _, stns, _ = nation()
    if not stns:
        return
    yday = (now - timedelta(days=1 if now.hour >= 12 else 2)).date()
    start0 = datetime.strptime(ASOS_START, '%Y-%m-%d').date()
    todo = []
    for stn in sorted(stns):
        cur = load_json(DATA_DIR / 'daily' / f'{stn}.json').get('days', {})
        last = max(cur, default=None)
        start = (datetime.strptime(last, '%Y-%m-%d').date() + timedelta(days=1)) if last else start0
        if start <= yday:
            todo.append((stn, start))
    if not todo:
        print('지난 날씨(ASOS): 모두 최신')
        return
    try:
        call(ASOS_API, {
            'serviceKey': key, 'pageNo': 1, 'numOfRows': 1, 'dataType': 'JSON',
            'dataCd': 'ASOS', 'dateCd': 'DAY',
            'startDt': yday.strftime('%Y%m%d'), 'endDt': yday.strftime('%Y%m%d'),
            'stnIds': todo[0][0]
        }, tries=2)
    except NoData:
        pass
    except RuntimeError as e:
        if any(s in str(e) for s in ('JSON', 'HTTP 403', 'HTTP 401')):
            print(f'::warning::지난 날씨(ASOS 일자료): {e} — 「기상청_지상(종관, ASOS) 일자료 조회서비스」 활용신청 확인 필요')
            return

    def job(t):
        stn, start = t
        rows, page, name = {}, 1, None
        while True:
            try:
                items = call(ASOS_API, {
                    'serviceKey': key, 'pageNo': page, 'numOfRows': 999, 'dataType': 'JSON',
                    'dataCd': 'ASOS', 'dateCd': 'DAY',
                    'startDt': start.strftime('%Y%m%d'), 'endDt': yday.strftime('%Y%m%d'),
                    'stnIds': stn
                }, tries=3)
            except NoData:
                break
            for it in items:
                d = it.get('tm', '')[:10]
                if len(d) == 10:
                    rows[d] = [num(it.get(k)) for k in ('avgTa', 'minTa', 'maxTa', 'sumRn', 'avgRhm', 'avgWs', 'ddMes')]
                    name = name or it.get('stnNm')
            if len(items) < 999:
                break
            page += 1
        return rows, name

    added, fails = 0, []
    for (stn, _), r in parallel(job, todo):
        if isinstance(r, Exception):
            fails.append(stn)
            continue
        rows, api_name = r
        if not rows:
            continue
        path = DATA_DIR / 'daily' / f'{stn}.json'
        cur = load_json(path).get('days', {})
        cur.update(rows)
        write_json(path, {'stn': stn, 'name': stns[stn], 'source': '기상청 종관기상관측(ASOS) 일자료', 'fields': DAILY_FIELDS}, 'days', cur)
        added += len(rows)
        if api_name and api_name.replace('시', '').replace('군', '') != stns[stn].replace('시', '').replace('군', ''):
            print(f'::warning::ASOS {stn}: 지점 이름이 다름(목록 {stns[stn]}, 기상청 {api_name}) — build_regions.py 확인')
    print(f'지난 날씨(ASOS): {len(todo)}개 지점 중 {added}일 추가' + (f', 실패 {fails}' if fails else ''))


def data_age_hours(now):
    try:
        t = OUT.read_text(encoding='utf-8')
        d = json.loads(t[t.index('{'):t.rindex('}') + 1])
        year = int(d['updated'][:4])
        base = datetime.strptime(f"{year} {d['base']}", '%Y %m/%d %H:%M').replace(tzinfo=KST)
        if base > now + timedelta(days=1):
            base = base.replace(year=year - 1)
        return (now - base).total_seconds() / 3600
    except (OSError, ValueError, KeyError, TypeError):
        return None


def soft_fail(msg):
    age = data_age_hours(datetime.now(KST))
    if age is not None and age <= STALE_HOURS:
        print(f'::warning::{msg} — 화면은 {age:.0f}시간 전 발표 예보 유지(다음 회차에 재시도)')
        return
    sys.exit(f'{msg} — 화면 날씨가 ' + ('오래' if age is None else f'{age:.0f}시간째') + ' 갱신되지 않음')


if __name__ == '__main__':
    err = None
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            err = str(e.code)
    if service_key() or dssp_key():
        for job in (update_forecast, update_obs, update_daily):
            try:
                job(service_key(), datetime.now(KST))
            except Exception as e:
                print(f'::warning::{job.__doc__}: {type(e).__name__}: {e}')
    if err:
        soft_fail(err)
```[cite: 1, 6]

---

### 3. 적용 후 바로 확인할 것
1. `.github/scripts/update_weather.py`와 `.github/workflows/weather.yml`을 `main` 브랜치에 커밋·푸시합니다[cite: 4, 6].
2. GitHub **Actions** 탭에서 워크플로우를 실행한 뒤 로그에 `DSSP-IF-00183 수신: 원본 ...건`이 찍히는지 확인합니다[cite: 1, 4].
3. 만약 로그에 `DSSP-IF-00183 수신: 원본 0건`으로 나오면 응답 최상위 배열 키 이름(`body`, `data`, `list`, `items` 외 다른 키)이 다를 수 있으니, 그 로그 한 줄만 보여 주시면 바로 맞춰 드리겠습니다[cite: 1].
