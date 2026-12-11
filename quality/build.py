"""데이터 품질 결과 만들기 — 표준 데이터 모델·검증·중복·충돌·최신성·변경 이력(PHASE 2~7).

  python -m quality.build              # data/ 아래 결과 파일을 새로 씀
  python -m quality.build --check      # 쓰지 않고 요약만 출력(종료 코드 0)
  python -m quality.build --no-github  # 수집 작업 실패 조회(GitHub API) 건너뜀 — 그 항목은 「조회 안 함」으로 표시

만드는 것(원본 construction/index.html 은 고치지 않음)
  data/sites.json     표준 데이터 모델(현장마다 project_id, 항목별 출처, 검증 상태, 이슈)
  data/quality.js     화면용 요약(const QUALITY) — 착공현황·품질 관리 화면이 읽음
  data/snapshot.json  직전 값(다음 실행 때 바뀐 항목을 찾기 위함)
  data/history.jsonl  항목별 변경 이력(이전 값·바뀐 값·변경 출처·사유) — 덧붙이기만 함
관리자 확인 기록은 data/review.json(사람이 고침): 중복 판정, 「확인함」 처리.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from . import common as c, conflicts, dedup, rules

KST = timezone(timedelta(hours=9))
# 정보 유형별 갱신 주기(일) — 이 기간 동안 그 현장 줄이 한 번도 바뀌지 않았으면 「갱신 필요」
REFRESH_DAYS = {'착공임박': 45, '착공예정': 90, '인허가진행': 90, '시공사미정': 90, '중기예정': 180, '공사중': 180}
WORKFLOWS = ['startdates.yml', 'trend.yml', 'applyhome.yml', 'news.yml', 'weather.yml']
REPO = os.environ.get('GITHUB_REPOSITORY') or c.BRANCH.get('repo', '')   # GitHub Actions에선 자동, PC에선 branch.json repo
ID_PREFIX = c.BRANCH.get('id_prefix', 'BR')


def pid(kind, no):
    return f'{ID_PREFIX}-{"APT" if kind == "A" else "SOC"}-{no:04d}'      # No는 다시 쓰지 않음(삭제된 No는 결번)


def sgg_checker():
    sys.path.insert(0, str(c.ROOT / 'construction' / 'tools'))
    import start_dates as sd                                      # 같은 행정구역 표(weather/data/regions.json)
    cmap = sd.code_map()

    def ok(sido, sgg):
        if sd.sgg_code(cmap, sido, sgg) is not None:
            return True
        p = sgg.split(' ', 1)                                     # 「포항 북구」 → 「포항시 북구」(도 아래 일반구)
        return len(p) == 2 and not p[0].endswith('시') and sd.sgg_code(cmap, sido, f'{p[0]}시 {p[1]}') is not None
    return ok


def blame_dates():
    """construction/index.html 줄 번호 → 마지막 수정 시각(git blame). git 기록이 없으면 빈 dict"""
    try:
        out = subprocess.run(['git', 'blame', '--line-porcelain', '--', 'construction/index.html'], cwd=c.ROOT,
                             capture_output=True, text=True, encoding='utf-8', timeout=120, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    dates, cur, line = {}, None, None
    for ln in out.split('\n'):
        m = re.match(r'^[0-9a-f]{40} \d+ (\d+)', ln)
        if m:
            line = int(m.group(1))
        elif ln.startswith('author-time '):
            cur = int(ln.split()[1])
        elif ln.startswith('\t') and line:
            dates[line] = datetime.fromtimestamp(cur, KST).strftime('%Y-%m-%d')
    return dates


def row_lines(html):
    """(종류, No) → 파일 줄 번호(1부터)"""
    out, kind = {}, None
    for i, ln in enumerate(html.split('\n'), 1):
        if ln.startswith('const RAW = ['):
            kind = 'A'
        elif ln.startswith('const RAW_SOC = ['):
            kind = 'S'
        elif ln.startswith('];'):
            kind = None
        elif kind:
            m = re.match(r'\s*\[(\d+),"', ln)
            if m:
                out[(kind, int(m.group(1)))] = i
    return out


def collect_failures(days=7):
    """최근 days일 GitHub Actions 수집 작업 실패 — 공개 API(토큰 있으면 사용). 조회 자체가 실패하면 None"""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d')
    if not REPO:
        return None
    hdr = {'Accept': 'application/vnd.github+json', 'User-Agent': 'halla-branch-quality'}
    if os.environ.get('GITHUB_TOKEN'):
        hdr['Authorization'] = f'Bearer {os.environ["GITHUB_TOKEN"]}'
    out = []
    try:
        for wf in WORKFLOWS:
            url = f'https://api.github.com/repos/{REPO}/actions/workflows/{wf}/runs?per_page=100&created=%3E%3D{since}'
            runs = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=30).read())['workflow_runs']
            ok_at = [r['created_at'] for r in runs if r['conclusion'] == 'success']      # ISO 시각(같은 형식끼리 비교)
            for r in runs:
                if r['conclusion'] in ('failure', 'timed_out'):
                    out.append({'workflow': wf, 'at': r['created_at'][:16].replace('T', ' ') + 'Z', 'url': r['html_url'],
                                'retried_ok': any(t > r['created_at'] for t in ok_at)})   # 그 뒤 성공한 실행이 있으면 복구됨
    except Exception as e:                                  # noqa: BLE001 — 품질 결과 만들기를 막지 않음
        print(f'::warning::수집 작업 실패 조회 못 함: {type(e).__name__}: {e}')
        return None
    return out


def build(today=None, github=True, html=None):
    today = today or datetime.now(KST).date()
    tym = today.strftime('%Y-%m')
    apt, soc, src, html = c.load(html)
    keys = c.load_json(c.KEYS, {})
    review = c.load_json(c.REVIEW, {'dup': {}, 'ack': {}})
    hub_ev = c.load_json(c.DATA / 'evidence' / 'hub.json', {}).get('r', {})
    sgg_ok = sgg_checker()
    lines, blame = row_lines(html), blame_dates()
    sites, qsites = [], {}
    dups = dedup.find(apt, keys, review.get('dup'))
    dup_of = {}
    for d in dups:
        for x, y in ((d['a'], d['b']), (d['b'], d['a'])):
            dup_of.setdefault(x, []).append((y, d))
    conflict_sites = 0
    for kind, rows in (('A', apt), ('S', soc)):
        for r in rows:
            no = r['no']
            s = src['r'].get(str(no)) if kind == 'A' else None
            if kind == 'A':
                iss = rules.check_apt(r, tym, s, sgg_ok)
                ev = conflicts.evidence_for(no, s, keys.get(str(no)), hub_ev.get(str(no)))
                cf = conflicts.check(r, ev)
                for x in cf:
                    vals = f'{conflicts.FIELD_LABEL[x["field"]]}: ' + ' / '.join(
                        f'{conflicts.SOURCE_LABEL[k]} {v:,}' if isinstance(v, int) else f'{conflicts.SOURCE_LABEL[k]} {v}'
                        for k, v in x['values'].items())
                    iss.append(rules.issue('F1_conflict', x['field'], vals))
                conflict_sites += bool(cf)
                for other, d in dup_of.get(no, []):
                    code = 'H2_dup_confirmed' if d['class'] == '동일 현장 확정' else 'H1_dup_suspect'
                    iss.append(rules.issue(code, 'name', f'No.{other} (점수 {d["score"]}: {", ".join(d["why"])})'))
            else:
                iss, ev, cf = rules.check_soc(r, tym), {}, []
            last = blame.get(lines.get((kind, no)))
            limit = REFRESH_DAYS.get(r.get('status'))
            if last and limit and (today - datetime.strptime(last, '%Y-%m-%d').date()).days > limit:
                iss.append(rules.issue('G1_stale', 'status', f'마지막 수정 {last}, 「{r.get("status")}」 갱신 주기 {limit}일'))
            for i in iss:
                memo = review.get('ack', {}).get(f'{kind}{no}:{i["code"]}')
                if memo:
                    i['ack'] = memo                           # 관리자가 확인함 → 상태 계산에서 뺌(기록은 남김)
            st = rules.verdict(iss)
            builders, developers = c.split_builders(r.get('builder'))
            city = r.get('city') or ''
            parts = city.split(' ', 1)
            sd, dd = c.parse_date(r.get('start')), c.parse_date(r.get('done'))
            site = {
                'project_id': pid(kind, no), 'no': no, 'project_name': r['name'],
                'project_type': r.get('type') if kind == 'A' else r.get('category'),
                'province': r.get('province'), 'city': parts[0] if parts else city,
                'district': parts[1] if len(parts) > 1 else None,
                'address': None, 'latitude': None, 'longitude': None,          # 아직 수집하지 않는 항목(추정으로 채우지 않음)
                'developer': developers or None, 'contractor': builders or None, 'approval_number': None,
                'construction_start_date': {'text': r.get('start'), 'ym': sd and sd['ym'], 'precision': sd and sd['precision']},
                'expected_completion_date': {'text': r.get('done'), 'ym': dd and dd['ym'], 'precision': dd and dd['precision']},
                'project_scale': ({'units': r.get('units'), 'area_m2': r.get('area')} if kind == 'A'
                                  else {'value': r.get('scale'), 'unit': r.get('unit'), 'text': r.get('scale_text')}),
                'project_status': r.get('status'),
                'source_information': ({f: conflicts.best_source(f, ev) for f in conflicts.PRIORITY} | {
                    'start_detail': (s or ['수동', '직접 입력'])[1], 'other_fields': 'manual'} if kind == 'A' else {'all': 'manual'}),
                'first_collected_at': None,                                    # 이력 기록(2026-12-01) 이전은 알 수 없음
                'last_collected_at': src.get('기준', {}).get('갱신') if kind == 'A' and s and s[0] != '수동' else None,
                'last_changed_at': last,
                'verified_at': None,
                'verification_status': st,
                'issues': iss,
            }
            sites.append(site)
            qsites[f'{kind}{no}'] = {'id': site['project_id'], 'st': st, 'last': last,
                                     'iss': [[i['code'], i['level'], i['field'], i['msg'], i.get('ack', '')] for i in iss]}
    asof = max([x for x in [src.get('기준', {}).get('갱신')] + [s['last_changed_at'] for s in sites] if x], default=None)
    fails = collect_failures() if github else None
    cnt = lambda v: sum(1 for s in sites if s['verification_status'] == v)
    summary = {
        'total': len(sites), 'apt': len(apt), 'soc': len(soc),
        'verified': cnt('검증 완료'), 'need': cnt('확인 필요'), 'failed': cnt('검증 실패'),
        'dup': len({x for d in dups for x in (d['a'], d['b'])}), 'conflict': conflict_sites,
        'collect_fail': None if fails is None else sum(1 for f in fails if not f['retried_ok']),
        'collect_fail_all': None if fails is None else len(fails),
        'stale': sum(1 for s in sites if any(i['code'] == 'G1_stale' and not i.get('ack') for i in s['issues'])),
    }
    quality = {'generated': datetime.now(KST).strftime('%Y-%m-%d %H:%M'), 'asof': asof, 'summary': summary,
               'rules': {k: list(v) for k, v in rules.RULES.items()}, 'sites': qsites, 'dups': dups,
               'names': [[('A' if s['project_id'].startswith('YN-APT') else 'S') + str(s['no']), s['project_name'], s['province'],
                          (s['city'] or '') + (' ' + s['district'] if s['district'] else '')] for s in sites],
               'collect': fails, 'refresh_days': REFRESH_DAYS, 'start_src': src.get('기준', {})}
    return sites, quality


def snapshot_of(sites):
    keep = ('project_name', 'province', 'city', 'district', 'developer', 'contractor', 'construction_start_date',
            'expected_completion_date', 'project_scale', 'project_status')
    return {s['project_id']: {k: s[k] for k in keep} for s in sites}


def history(old, new, at):
    """직전 snapshot ↔ 이번 값 → 변경 이력 줄(덧붙일 것)"""
    sha = os.environ.get('GITHUB_SHA', '')
    try:
        msg = subprocess.run(['git', 'log', '-1', '--format=%h %an: %s', '--', 'construction/index.html'], cwd=c.ROOT,
                             capture_output=True, text=True, encoding='utf-8', timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        msg = ''
    out = []
    if not old:
        return [{'at': at, 'type': 'baseline', 'count': len(new), 'note': '변경 이력 기록 시작(이 시점 값을 기준으로 저장)'}]
    for p, v in new.items():
        if p not in old:
            out.append({'at': at, 'type': 'added', 'project_id': p, 'after': v, 'source': msg, 'sha': sha})
            continue
        for k, after in v.items():
            if old[p].get(k) != after:
                out.append({'at': at, 'type': 'changed', 'project_id': p, 'field': k, 'before': old[p].get(k),
                            'after': after, 'source': msg, 'reason': msg.split(': ', 1)[-1] if msg else '', 'sha': sha})
    for p in old:
        if p not in new:
            out.append({'at': at, 'type': 'removed', 'project_id': p, 'before': old[p], 'source': msg, 'sha': sha})
    return out


def same_as_before(quality):
    """점검 시각만 다르고 결과가 같으면 True — 매일 의미 없는 커밋을 만들지 않기 위함"""
    old = (c.DATA / 'quality.js').read_text(encoding='utf-8') if (c.DATA / 'quality.js').exists() else ''
    m = old.find('const QUALITY = ')
    if m < 0:
        return False
    try:
        prev = json.loads(old[m + len('const QUALITY = '):].rstrip().rstrip(';'))
    except ValueError:
        return False
    strip = lambda q: {k: v for k, v in q.items() if k != 'generated'}
    return strip(prev) == strip(json.loads(json.dumps(quality, ensure_ascii=False)))


def write(sites, quality):
    c.DATA.mkdir(exist_ok=True)
    if same_as_before(quality):
        return 0
    (c.DATA / 'sites.json').write_text(json.dumps({'generated': quality['generated'], 'sites': sites}, ensure_ascii=False, indent=1) + '\n',
                                       encoding='utf-8', newline='\n')
    (c.DATA / 'quality.js').write_text(
        '/* 데이터 품질 결과 — quality/build.py 가 자동으로 만듦(직접 고치지 말 것). 관리자 확인은 data/review.json */\n'
        'const QUALITY = ' + json.dumps(quality, ensure_ascii=False, separators=(',', ':')) + ';\n', encoding='utf-8', newline='\n')
    snap_p = c.DATA / 'snapshot.json'
    old = c.load_json(snap_p, {})
    new = snapshot_of(sites)
    lines = history(old, new, quality['generated'])
    if lines:
        with open(c.DATA / 'history.jsonl', 'a', encoding='utf-8', newline='\n') as f:
            for ln in lines:
                f.write(json.dumps(ln, ensure_ascii=False) + '\n')
    snap_p.write_text(json.dumps(new, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
    if not c.REVIEW.exists():
        c.REVIEW.write_text(json.dumps({'_설명': '관리자 확인 기록 — dup: {"작은No-큰No": "different"|"same"}, '
                                        'ack: {"A123:규칙코드": "YYYY-MM-DD 확인 내용"} (A=아파트, S=SOC)',
                                        'dup': {}, 'ack': {}}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return len(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--no-github', action='store_true')
    a = ap.parse_args()
    sites, q = build(github=not a.no_github)
    s = q['summary']
    print(f'현장 {s["total"]}곳(아파트 {s["apt"]}·SOC {s["soc"]}) — 검증 완료 {s["verified"]} · 확인 필요 {s["need"]} · 검증 실패 {s["failed"]}'
          f' · 중복 의심 {s["dup"]} · 출처 충돌 {s["conflict"]} · 수집 실패 {s["collect_fail"]} · 갱신 필요 {s["stale"]} (기준일 {q["asof"]})')
    if not a.check:
        n = write(sites, q)
        print(f'data/ 갱신 — 변경 이력 {n}줄 추가')


if __name__ == '__main__':
    main()
