"""검증 규칙·중복 판별·충돌 점검 단위 테스트 — 실제 데이터가 아닌 테스트용 가상 현장만 사용.

  python -m unittest discover -s quality/tests -t .
"""
import unittest

from quality import common as c, conflicts, dedup, rules
from quality.build import history

T = '2026-12'
c.SIDO.setdefault('부산', '부산광역시')   # 테스트용 가상 현장은 부산 기준


def apt(**kw):
    base = dict(no=1, name='테스트 아파트 1단지', province='부산', city='해운대구', builder='가나건설', start='2025.03',
                done='2028.06', units=500, area=60000, type='아파트', status='공사중', sale='분양완료', note='', is_new=False)
    base.update(kw)
    return base


def codes(iss):
    return {i['code'] for i in iss}


class DateParse(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(c.parse_date('2026.04')['ym'], '2026-04')
        self.assertEqual(c.parse_date('2026.06.30')['precision'], 'day')
        self.assertEqual(c.parse_date('2026.11(예정)')['tag'], '예정')
        self.assertEqual(c.parse_date('2028 하반기')['precision'], 'half')
        self.assertEqual(c.parse_date('2029~2030')['precision'], 'range')
        self.assertIsNone(c.parse_date('미확인'))
        self.assertEqual(c.parse_date('2026.13')['precision'], 'invalid')
        self.assertEqual(c.parse_date('내년 봄')['precision'], 'invalid')


class Rules(unittest.TestCase):
    def test_clean_site_passes(self):
        iss = rules.check_apt(apt(), T, ['HUB', '건축HUB 주택인허가 실제착공일 2025-03-02 · 연면적 60,000㎡'])
        self.assertEqual(rules.verdict(iss), '검증 완료', iss)

    def test_required_and_bad_value(self):
        self.assertIn('A1_required', codes(rules.check_apt(apt(name=''), T)))
        self.assertIn('A2_bad_value', codes(rules.check_apt(apt(province='서울'), T)))
        self.assertIn('A2_bad_value', codes(rules.check_apt(apt(status='완료'), T)))

    def test_date_logic(self):
        self.assertIn('B2_done_before_start', codes(rules.check_apt(apt(start='2027.01', done='2026.05'), T)))
        self.assertIn('B3_status_future_start', codes(rules.check_apt(apt(start='2027.05', done='2030.01'), T)))
        self.assertIn('B4_imminent_past_start', codes(rules.check_apt(apt(status='착공임박', start='2026.06'), T)))
        self.assertNotIn('B4_imminent_past_start', codes(rules.check_apt(apt(status='착공임박', start='2026.06(예정)'), T)))
        self.assertIn('B5_done_passed', codes(rules.check_apt(apt(start='2023.01', done='2026.10'), T)))
        self.assertIn('B1_date_format', codes(rules.check_apt(apt(done='2028 하반기'), T)))
        self.assertIn('B9_long_duration', codes(rules.check_apt(apt(start='2026.01', done='2026.04'), T)))

    def test_planned_vs_actual_source(self):
        planned = ['HUB', '건축HUB 주택인허가 착공(예정)일 2025-03-01 · 연면적 60,000㎡']
        self.assertIn('B8_planned_start_passed', codes(rules.check_apt(apt(), T, planned)))
        self.assertIn('S1_no_official_source', codes(rules.check_apt(apt(), T, ['수동', '직접 입력'])))

    def test_region(self):
        self.assertIn('C1_region_unmapped', codes(rules.check_apt(apt(city='없는구'), T, None, lambda s, g: g != '없는구')))

    def test_builder(self):
        self.assertIn('D1_builder_unknown', codes(rules.check_apt(apt(builder='미확인'), T)))
        self.assertIn('D1_builder_unknown', codes(rules.check_apt(apt(builder='시행 다라개발, 시공 미확인'), T)))
        self.assertIn('D2_builder_mixed_role', codes(rules.check_apt(apt(builder='시행 다라개발, 시공 가나건설'), T)))
        self.assertEqual(c.split_builders('현대엔지니어링+포스코이앤씨')[0], ['현대엔지니어링', '포스코이앤씨'])
        self.assertEqual(c.split_builders('HDC현산 컨소시엄')[0], ['HDC현대산업개발'])

    def test_numbers(self):
        self.assertIn('E1_units_missing', codes(rules.check_apt(apt(units=None), T)))
        self.assertIn('E2_area_missing', codes(rules.check_apt(apt(area=None), T)))
        self.assertIn('E3_area_per_unit', codes(rules.check_apt(apt(area=10000), T)))       # 20㎡/세대
        self.assertIn('E4_units_small', codes(rules.check_apt(apt(units=12, area=1500), T)))

    def test_ack_removes_from_verdict(self):
        iss = rules.check_apt(apt(builder='미확인'), T, ['HUB', '건축HUB 주택인허가 실제착공일 2025-03-02'])
        self.assertEqual(rules.verdict(iss), '확인 필요')
        for i in iss:
            i['ack'] = '2026-12-01 확인'
        self.assertEqual(rules.verdict(iss), '검증 완료')


class Dedup(unittest.TestCase):
    def test_same_site_confirmed(self):
        a = apt(no=10, name='테스트 펜테리움 6BL')
        b = apt(no=11, name='테스트 펜테리움 리버 (공동6BL)')
        sc, why, conf = dedup.score_pair(a, b)
        self.assertTrue(conf, why)

    def test_same_hub_record_confirmed(self):
        k = {'hub': '주택인허가', 'addr': '가동 1번지', 'biz': '테스트', 'hh': 500}
        sc, why, conf = dedup.score_pair(apt(no=1, name='알파'), apt(no=2, name='베타', units=None, area=None), k, dict(k))
        self.assertTrue(conf)

    def test_numbered_blocks_are_only_suspect(self):
        found = dedup.find([apt(no=1, name='테스트 1단지'), apt(no=2, name='테스트 2단지')], {})
        self.assertEqual(found[0]['class'], '중복 의심')

    def test_different_region_never_dup(self):
        self.assertEqual(dedup.score_pair(apt(no=1), apt(no=2, city='수영구'))[0], 0)

    def test_review_marks_different(self):
        rows = [apt(no=1, name='테스트 1단지'), apt(no=2, name='테스트 2단지')]
        self.assertEqual(dedup.find(rows, {}, {'1-2': 'different'}), [])

    def test_unrelated_not_listed(self):
        self.assertEqual(dedup.find([apt(no=1, name='알파 타워'), apt(no=2, name='베타 힐스', units=300, area=40000, start='2024.01')], {}), [])


class Conflicts(unittest.TestCase):
    def test_units_conflict(self):
        ev = conflicts.evidence_for(1, None, {'hub': '주택인허가', 'hh': 800})
        self.assertEqual(conflicts.check(apt(units=500), ev)[0]['field'], 'units')
        self.assertEqual(conflicts.check(apt(units=790), ev), [])      # 5% 안

    def test_start_conflict_and_priority(self):
        ev = conflicts.evidence_for(1, ['HUB', '건축HUB 주택인허가 실제착공일 2025-05-02 · 연면적 60,000㎡'], None)
        self.assertEqual(conflicts.check(apt(start='2025.03'), ev)[0]['values']['hub_actual'], '2025-05')
        self.assertEqual(conflicts.best_source('start', ev), 'hub_actual')
        self.assertEqual(conflicts.best_source('units', ev), 'manual')

    def test_blocked_pair_ignored(self):
        ev = conflicts.evidence_for(1, None, {'hub': False, 'hh': 800})
        self.assertEqual(conflicts.check(apt(units=500), ev), [])


class History(unittest.TestCase):
    def test_changes_recorded(self):
        old = {'YN-APT-0001': {'project_status': '착공임박'}, 'YN-APT-0002': {'project_status': '공사중'}}
        new = {'YN-APT-0001': {'project_status': '공사중'}, 'YN-APT-0003': {'project_status': '공사중'}}
        h = history(old, new, '2026-12-01 10:00')
        kinds = sorted((x['type'], x['project_id']) for x in h)
        self.assertEqual(kinds, [('added', 'YN-APT-0003'), ('changed', 'YN-APT-0001'), ('removed', 'YN-APT-0002')])
        ch = next(x for x in h if x['type'] == 'changed')
        self.assertEqual((ch['before'], ch['after']), ('착공임박', '공사중'))

    def test_first_run_is_baseline(self):
        self.assertEqual(history({}, {'a': {}}, 'now')[0]['type'], 'baseline')


if __name__ == '__main__':
    unittest.main()
