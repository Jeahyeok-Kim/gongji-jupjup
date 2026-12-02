import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'pipeline'))
import analyze_syllabi as ans  # noqa: E402


class AnalyzeSyllabiTest(unittest.TestCase):
    def test_scope_filter_mine_keeps_liberal_and_cs(self):
        cs = {'name': '자료구조', 'dept': '컴퓨터공학과', 'kind': '전필'}
        lib = {'name': '글쓰기1', 'dept': '교양학부', 'kind': '기초'}
        nurse = {'name': '기본간호학', 'dept': '간호학과', 'kind': '전필'}
        self.assertTrue(ans.is_target_course(cs, 'mine', '컴퓨터'))
        self.assertTrue(ans.is_target_course(lib, 'mine', '컴퓨터'))
        self.assertFalse(ans.is_target_course(nurse, 'mine', '컴퓨터'))
        self.assertTrue(ans.is_target_course(nurse, 'all', '컴퓨터'))

    def test_classify_course_separates_liberal_major_etc(self):
        self.assertEqual(ans.classify_course({'dept': '교양학부', 'kind': '심화'}), '교양')
        self.assertEqual(ans.classify_course({'dept': '컴퓨터공학과', 'kind': '전필'}), '전공')
        self.assertEqual(ans.classify_course({'dept': '창업융합', 'kind': '일선'}), '기타')

    def test_detect_grade_scale_distinguishes_pnp_and_abcd(self):
        self.assertEqual(ans.detect_grade_scale({'name': '건학정신과대학생활', 'rules': '본 교과목은 P/ NP 로만 처리됩니다.'}), 'P/NP')
        self.assertEqual(ans.detect_grade_scale({'name': '성신의대학생활지도', 'rules': ''}), 'P/NP')
        self.assertEqual(ans.detect_grade_scale({'name': '자료구조', 'kind': '전필', 'rules': '중간 35 기말 35'}), 'ABCD')

    def test_honey_score_distinguishes_easy_vs_heavy(self):
        easy_syl = {
            'name': '대학생활세미나',
            'kind': '소양',
            'mode': 'elearn',
            'method': '이러닝',
            'rates': {'examMid': 0, 'examFinal': 0, 'attend': 30, 'task': 0, 'prac': 0, 'discuss': 0},
        }
        easy_ai = {'hasTeamProject': False, 'hasPresentation': False, 'isAbsoluteOrPF': True, 'aiAdj': 5}
        score_e, tier_e = ans.compute_honey_score(easy_syl, easy_ai)
        self.assertGreaterEqual(score_e, 80)
        self.assertEqual(tier_e, 'S급 꿀과목')

        heavy_syl = {
            'name': '캡스톤디자인',
            'kind': '전필',
            'mode': '',
            'method': '대면',
            'rates': {'examMid': 35, 'examFinal': 40, 'attend': 10, 'task': 45, 'prac': 0, 'discuss': 0},
        }
        heavy_ai = {'hasTeamProject': True, 'hasPresentation': True, 'isAbsoluteOrPF': False, 'aiAdj': -5}
        score_h, tier_h = ans.compute_honey_score(heavy_syl, heavy_ai)
        self.assertLess(score_h, 48)
        self.assertEqual(tier_h, 'C급 빡셈')

    def test_enrich_from_timetable_and_report_html(self):
        by_hb, by_h = ans.load_timetable_index()
        sample = {'sbjtId': 'A093', 'haksuId': 'BZZA62440', 'name': '성신의대학생활지도', 'prof': '최원주', 'rates': {}}
        enriched = ans.enrich_syllabus(sample, by_hb, by_h)
        h_res = ans.heuristic_analyze(enriched)
        self.assertIn('examBurden', h_res)
        with tempfile.TemporaryDirectory() as td:
            out_html = Path(td) / 'report.html'
            payload = {
                'schema': 1, 'generatedAt': '2026-12-02T22:20:00', 'model': 'rules-only', 'count': 1,
                'courses': [{**enriched, **h_res, 'examTotal': 0, 'honeyScore': 88, 'honeyTier': 'S급 꿀과목'}],
            }
            ans.generate_html_report(payload, out_html)
            txt = out_html.read_text(encoding='utf-8')
            self.assertIn('성신의대학생활지도', txt)
            self.assertIn('S급 꿀과목', txt)
            self.assertIn('deptSelect', txt)
            self.assertIn('catTabs', txt)
            self.assertIn('gradeSelect', txt)
            self.assertIn('groupSame', txt)


if __name__ == '__main__':
    unittest.main()
