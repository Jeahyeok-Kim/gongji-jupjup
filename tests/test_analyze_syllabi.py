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

        no_team_syl = {
            'name': '생활과법', 'kind': '소양', 'rules': '팀플 없음, 발표 없음, 절대평가',
            'rates': {'examMid': 0, 'examFinal': 30, 'attend': 30, 'task': 30, 'prac': 0, 'discuss': 0},
        }
        h_nt = ans.heuristic_analyze(no_team_syl)
        self.assertFalse(h_nt['hasTeamProject'])
        self.assertFalse(h_nt['hasPresentation'])
        self.assertTrue(h_nt['isAbsoluteOrPF'])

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
            self.assertIn('excludeSports', txt)
            self.assertIn('isSportsCourse', txt)
            self.assertIn('excludeMed', txt)
            self.assertIn('isMedCourse', txt)
            self.assertIn('applyFreshBtn', txt)
            self.assertIn('kpiDeck', txt)
            self.assertIn('detailModal', txt)
            self.assertIn('compareModal', txt)
            self.assertIn('themeBtn', txt)
            self.assertIn('classifyReviewAngle', txt)
            self.assertIn('getExamMeta', txt)
            self.assertIn('examinfo', txt)
            self.assertIn('termSelect', txt)
            self.assertIn('buildOfferingIndex', txt)
            self.assertIn('roleBadgesHtml', txt)
            self.assertIn('졸업필수·졸작', txt)
            self.assertIn('1학년 필수', txt)
            self.assertNotIn('location.reload()', txt)

    def test_build_course_row_merges_everytime_reviews(self):
        syl = {'sbjtId': 'C001', 'name': '자료구조', 'prof': '홍길동', 'dept': '컴퓨터공학과', 'kind': '전필', 'credit': 3, 'rates': {'examMid': 30, 'examFinal': 30}}
        h = ans.heuristic_analyze(syl)
        base_score, _ = ans.compute_honey_score(syl, h)

        rev_np = {('자료구조', '홍길동'): {
            'rating': 4.7,
            'reviews': ['학점 잘주시고 꿀강입니다'],
            'details': {'과제': '없음', '조모임': '없음', '성적': '너그러움'},
        }}
        row = ans.build_course_row(syl, h, rev_np, {})
        self.assertEqual(row['etRating'], 4.7)
        self.assertIn('학점 잘주시고 꿀강입니다', row['etReviews'])
        self.assertGreater(row['honeyScore'], base_score + 5)
        self.assertIn('에타 조모임 없음', row['pros'])
        self.assertIn('에타 학점 너그러움', row['pros'])

        rev_heavy = {('자료구조', '홍길동'): {
            'rating': 2.2,
            'reviews': ['매주 과제 있고 은근 감점하며 빡셈'],
            'details': {'과제': '많음', '조모임': '많음', '성적': '깐깐함'},
        }}
        row_h = ans.build_course_row(syl, h, rev_heavy, {})
        self.assertLess(row_h['honeyScore'], base_score - 10)
        self.assertTrue(row_h['hasTeamProject'])
        self.assertIn('에타 조모임 많음', row_h['cons'])
        self.assertIn('⚠ 에타 비추/주의', row_h['cons'])

        # 별점 1.0 + 최악/비추 후기는 강의계획서상 시험 0%여도 S/A급 불가(47점 이하 C급)
        easy_syl = {'sbjtId': 'C003', 'name': '테스트교양', 'prof': '강교수', 'kind': '소양', 'credit': 2,
                    'rates': {'examMid': 0, 'examFinal': 0, 'attend': 50, 'task': 0}}
        eh = ans.heuristic_analyze(easy_syl)
        bad_rev = {('테스트교양', '강교수'): {'rating': 1.0, 'reviews': ['최악의 수업 등록금 아깝다'], 'details': {}}}
        row_bad = ans.build_course_row(easy_syl, eh, bad_rev, {})
        self.assertLessEqual(row_bad['honeyScore'], 47)
        self.assertEqual(row_bad['honeyTier'], 'C급 빡셈')

        # 에타 미평가(0점)는 별점 0으로 감점하거나 0점으로 표시하지 않음
        zero_rev = {('테스트교양', '강교수'): {'rating': 0, 'reviews': [], 'details': {}}}
        row_zero = ans.build_course_row(easy_syl, eh, zero_rev, {})
        self.assertIsNone(row_zero['etRating'])
        self.assertGreaterEqual(row_zero['honeyScore'], 80)

        # 1학점 4시간 시수·실습70%·소감문 등은 에타 5점이어도 100점 남발 방지 및 단점 노출
        self.assertEqual(ans.parse_weekly_hours('화0900-1300(인문사회관 414)'), 4.0)
        lab_syl = {
            'sbjtId': 'L001', 'name': 'Nano-LAB기초1', 'prof': '김교수', 'kind': '전선', 'credit': 1,
            'time': '화0900-1300(인문사회관 414)',
            'rates': {'examMid': 0, 'examFinal': 0, 'attend': 20, 'task': 0, 'prac': 70, 'discuss': 10},
        }
        lh = ans.heuristic_analyze(lab_syl)
        lab_rev = {('nano-lab기초1', '김교수'): {'rating': 5.0, 'reviews': ['체험학습과 소감문 쓰는게 있어요'], 'details': {}}}
        row_lab = ans.build_course_row(lab_syl, lh, lab_rev, {})
        self.assertLessEqual(row_lab['honeyScore'], 96)
        self.assertTrue(any('시수 김' in c for c in row_lab['cons']))
        self.assertTrue(any('실습' in c for c in row_lab['cons']))
        self.assertTrue(any('소감문' in c for c in row_lab['cons']))
        self.assertIn('exam', row_lab['angles5'])
        self.assertLess(row_lab['angles5']['work'], 65)

        # rateSource='missing' 이면 시험 0으로 잡혀도 명시되지 않은 것으로 처리하고, participate(수업참여도) 합산
        miss_syl = {'sbjtId': 'M001', 'name': '미표기과목', 'prof': '이교수', 'kind': '전선', 'credit': 3,
                    'rates': {'examMid': None, 'examFinal': None, 'attend': None, 'task': None, 'rateSource': 'missing'}}
        rs_miss = ans.rate_summary(miss_syl)
        self.assertFalse(rs_miss['hasExplicitExam'])
        self.assertEqual(rs_miss['knownSum'], 0)

        eval_syl = {'sbjtId': 'E001', 'name': '평가명시과목', 'prof': '박교수', 'kind': '전선', 'credit': 3,
                    'rates': {'examMid': 0, 'examFinal': 60, 'attend': 10, 'task': 20, 'participate': 10, 'rateSource': 'eval', 'evalSchemaV': 2}}
        rs_eval = ans.rate_summary(eval_syl)
        self.assertTrue(rs_eval['hasExplicitExam'])
        self.assertEqual(rs_eval['knownSum'], 100)
        self.assertEqual(rs_eval['examSum'], 60)

        # v1.8.2 결함 데이터(중간0/기말0 + 출석15% 등 합계 90 미만, evalSchemaV 없음)는 미표기로 강제
        buggy_old_syl = {'sbjtId': 'B001', 'name': '지역재생리빙랩', 'prof': '', 'kind': '소양', 'credit': 2,
                         'rates': {'examMid': 0, 'examFinal': 0, 'attend': 15, 'task': 0, 'evalItems': [], 'rateSource': 'eval'}}
        rs_bug = ans.rate_summary(buggy_old_syl)
        self.assertFalse(rs_bug['hasExplicitExam'])
        row_bug = ans.build_course_row(buggy_old_syl, ans.heuristic_analyze(buggy_old_syl), {}, {})
        self.assertFalse(row_bug['hasExplicitExam'])
        self.assertTrue(any('미공개' in c for c in row_bug['cons']))

        # v1.8.3(evalSchemaV=2)에서도 합계 90 미만이거나 시험 공개여부 false면 시험없음 단정 금지
        partial_v2 = {'sbjtId': 'P002', 'name': '미입력과목', 'prof': '김교수', 'kind': '전선', 'credit': 3,
                      'rates': {'examMid': 0, 'examFinal': 0, 'attend': 15, 'openFlags': {'중간고사': False}, 'rateSource': 'eval', 'evalSchemaV': 2}}
        self.assertFalse(ans.rate_summary(partial_v2)['hasExplicitExam'])

        true_noexam_v2 = {'sbjtId': 'N002', 'name': '진짜무시험', 'prof': '최교수', 'kind': '소양', 'credit': 2,
                          'rates': {'examMid': 0, 'examFinal': 0, 'attend': 20, 'task': 40, 'prac': 40, 'openFlags': {'중간고사': True, '기말고사': True}, 'rateSource': 'eval', 'evalSchemaV': 2}}
        self.assertTrue(ans.rate_summary(true_noexam_v2)['hasExplicitExam'])
        self.assertIn('4h', row_lab['fitAvoid'])

        # 부정문('안빡쎄고', '발표 없음')은 오탐 감점하지 않고, 실제 자력 현장실습 조건은 단점으로 노출
        neg_rev = {('테스트교양', '강교수'): {'rating': 5.0, 'reviews': ['제일 안빡쎄고 발표 없어요'], 'details': {}}}
        row_neg = ans.build_course_row(easy_syl, eh, neg_rev, {})
        self.assertNotIn('에타 과제·부담 후기', row_neg['cons'])
        self.assertFalse(row_neg['hasPresentation'])

        intern_rev = {('테스트교양', '강교수'): {'id': '98765', 'rating': 5.0, 'reviews': ['인턴 자기가 직접 구해서 하는거고 PPT 발표해야 합니다'], 'details': {}, 'examMeta': {'total': 3, 'mid': 1, 'final': 2, 'latestTerm': '25년 2학기', 'maxLikes': 5}}}
        row_int = ans.build_course_row(easy_syl, eh, intern_rev, {})
        self.assertLessEqual(row_int['honeyScore'], 96)
        self.assertTrue(any('자력' in c for c in row_int['cons']))
        self.assertIn('계획서 시험0%·실제 시험정보 존재', row_int['cons'])
        self.assertTrue(any(e['tag'] == '계획서 불일치' for e in row_int['sectionEvidence']))
        self.assertTrue(row_int['hasPresentation'])
        self.assertEqual(row_int['etId'], '98765')
        self.assertEqual(row_int['examMeta']['total'], 3)
        self.assertEqual(row_int['examMeta']['final'], 2)

        # 주차별 계획·교재·선수학습 요약 검증
        wk_syl = {
            **easy_syl,
            'book': '알기쉬운 AI 입문',
            'pre': '파이썬 기초 권장',
            'weeks': [
                {'week': 1, 'theme': 'OT', 'content': '소개'},
                {'week': 2, 'theme': '실습1', 'content': '코딩 연습', 'method': '실습'},
                {'week': 3, 'theme': '퀴즈', 'content': '쪽지시험 및 발표'},
                {'week': 4, 'theme': '퀴즈2', 'content': '소시험 2차'},
            ],
        }
        row_wk = ans.build_course_row(wk_syl, eh, {}, {})
        self.assertEqual(row_wk['weekStats']['total'], 4)
        self.assertEqual(row_wk['weekStats']['quiz'], 2)
        self.assertTrue(any('퀴즈 2회' in c for c in row_wk['cons']))
        self.assertTrue(any(e['tag'] == '주차 퀴즈' for e in row_wk['sectionEvidence']))
        self.assertEqual(row_wk['book'], '알기쉬운 AI 입문')
        self.assertEqual(row_wk['pre'], '파이썬 기초 권장')

        # 동일 본문에 접두사('[21년 2학기 수강자]' vs '[2 · ⭐2]')만 다른 중복 수강평은 1건으로 합쳐지고 길게 잘리지 않아야 함
        dup_rev = {('테스트교양', '강교수'): {
            'rating': 3.5,
            'reviews': [
                '[2 · ⭐2] 혼자서 진도나가시는 스타일임. 그때그때 따라가거나 복습 안하면 나중에 되게 힘들 수도 있음. 자기 성향 잘 생각해보고 고르길 바랍니다.',
                '[21년 2학기 수강자] 혼자서 진도나가시는 스타일임. 그때그때 따라가거나 복습 안하면 나중에 되게 힘들 수도 있음. 자기 성향 잘 생각해보고 고르길 바랍니다.',
            ],
            'details': {},
        }}
        row_dup = ans.build_course_row(easy_syl, eh, dup_rev, {})
        self.assertEqual(len(row_dup['etReviews']), 1)
        self.assertTrue(row_dup['etReviews'][0].startswith('[21년 2학기 수강자]'))

        # '듣지 마세요', '성격도 문제' 같은 강한 비추 후기는 긍정 평가가 아니라 주의/비추로 분류되어야 함
        warn_rev = {('테스트교양', '강교수'): {
            'rating': 3.2,
            'reviews': ['[24년 2학기 수강자] 그냥 백우진 교수님 강의는 듣지 마세요 datacamp로 과제 내주는데 수업때도 과제때 동영상 가져와서 똑같은거 하고 있고 성격도 문제가 많으십니다'],
            'details': {},
        }}
        row_warn = ans.build_course_row(easy_syl, eh, warn_rev, {})
        self.assertIn('⚠ 에타 비추/주의', row_warn['cons'])
        self.assertLessEqual(row_warn['honeyScore'], 62)

        # 졸업작품/종합설계 과목은 시험 0%여도 S급 꿀과목이 되지 않고 팀플/졸작 경고
        cap_syl = {'sbjtId': 'CAP1', 'name': '프로젝트종합설계', 'prof': '한상철', 'dept': '컴퓨터공학과', 'kind': '전선', 'credit': 3,
                   'pre': '별도의 선수내용은 없습니다.',
                   'rates': {'examMid': 0, 'examFinal': 0, 'attend': 20, 'participate': 30, 'prac': 50, 'rateSource': 'eval', 'evalSchemaV': 2}}
        row_cap = ans.build_course_row(cap_syl, ans.heuristic_analyze(cap_syl), {}, {})
        self.assertLessEqual(row_cap['honeyScore'], 58)
        self.assertTrue(row_cap['hasTeamProject'])
        self.assertIn('졸작·캡스톤(장기 프로젝트)', row_cap['cons'])
        self.assertNotIn('선수학습·기초지식 요구', row_cap['cons'])

        # 1학년 필수 1학점 P/NP 지도과목(성신의대학생활지도 등)은 S급(80+)으로 과대평가하지 않음
        guide_syl = {'sbjtId': 'GD1', 'name': '성신의대학생활지도', 'prof': '강현규', 'dept': '컴퓨터공학과', 'kind': '소양', 'credit': 1,
                     'rates': {'examMid': 0, 'examFinal': 0, 'attend': 50, 'etc': 50, 'rateSource': 'eval', 'evalSchemaV': 2}}
        row_guide = ans.build_course_row(guide_syl, ans.heuristic_analyze(guide_syl), {}, {})
        self.assertLessEqual(row_guide['honeyScore'], 64)
        self.assertIn('1학년·필수 P/NP(학점 미산입)', row_guide['cons'])

    def test_build_prompt_and_cache_include_everytime_reviews(self):
        syl = {'sbjtId': 'C002', 'name': '알고리즘', 'prof': '이몽룡', 'dept': '컴퓨터공학과', 'kind': '전선', 'credit': 3, 'rates': {'examMid': 30, 'examFinal': 30}}
        rev = {'rating': 4.5, 'details': {'과제': '적음', '팀플': '없음'}, 'reviews': ['시험이 깔끔하고 꿀강입니다']}
        p_no = ans.build_prompt(syl)
        p_rev = ans.build_prompt(syl, rev)
        self.assertNotIn('[에브리타임 강의평]', p_no)
        self.assertIn('[에브리타임 강의평] 별점 4.5/5.0', p_rev)
        self.assertIn('시험이 깔끔하고 꿀강입니다', p_rev)

        class FakeAI:
            model = 'qwen3:8b'
            def __init__(self):
                self.prompts = []
            def chat_json(self, system, prompt, schema, **kwargs):
                self.prompts.append(prompt)
                return {
                    'hasTeamProject': False, 'hasPresentation': False, 'isAbsoluteOrPF': False,
                    'examBurden': '보통', 'workload': '적음', 'aiAdj': 3,
                    'pros': ['팀플 없음'], 'cons': [], 'oneLine': '에타 평이 좋은 편입니다.'
                }

        with tempfile.TemporaryDirectory() as td:
            orig_cache = ans.SYL_CACHE_DIR
            try:
                ans.SYL_CACHE_DIR = Path(td)
                fake = FakeAI()
                ans.ai_analyze(syl, fake, use_cache=True, rev=None)
                ans.ai_analyze(syl, fake, use_cache=True, rev=rev)
                # 리뷰 유무에 따라 캐시 키가 분리되어 각각 AI가 호출되어야 함
                self.assertEqual(len(fake.prompts), 2)
                self.assertIn('시험이 깔끔하고 꿀강입니다', fake.prompts[1])
                ans.ai_analyze(syl, fake, use_cache=True, rev=rev)
                self.assertEqual(len(fake.prompts), 2)
                # 동일 sbjtId라도 다른 과목/학기면 allow_stale=True에서 교차 오염되지 않아야 함
                other_course = {'sbjtId': 'C002', 'year': '2026', 'term': 'B01012', 'name': '완전다른과목', 'prof': '김교수', 'dept': '경영학과', 'kind': '전선', 'credit': 3, 'rates': {'examMid': 30, 'examFinal': 30}}
                self.assertIsNone(ans.load_cached_ai(other_course, 'qwen3:8b', allow_stale=True))
                same_course_diff_prompt = {**syl, 'rates': {'examMid': 20, 'examFinal': 40}}
                hit_same = ans.load_cached_ai({**same_course_diff_prompt, 'year': '', 'term': ''}, 'qwen3:8b', allow_stale=True)
                self.assertIsNotNone(hit_same)
                self.assertEqual(hit_same['oneLine'], '에타 평이 좋은 편입니다.')
            finally:
                ans.SYL_CACHE_DIR = orig_cache

    def test_load_all_syllabuses_merges_multiple_semesters(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'kku-syllabi-2025.json').write_text(json.dumps({
                'kind': 'kku-syllabi',
                'syllabuses': [
                    {'sbjtId': 'A1', 'year': '2025', 'term': 'B01011', 'name': '과거교양', 'credit': 2},
                    {'sbjtId': 'UNAV', 'year': '2025', 'term': 'B01011', 'unavailable': True},
                ]
            }, ensure_ascii=False), encoding='utf-8')
            (d / 'kku-syllabi-2026.json').write_text(json.dumps({
                'kind': 'kku-syllabi',
                'syllabuses': [
                    {'sbjtId': 'B1', 'year': '2026', 'term': 'B01012', 'name': '현재교양', 'credit': 2},
                ]
            }, ensure_ascii=False), encoding='utf-8')
            merged, label = ans.load_all_syllabuses((d,))
            self.assertEqual({x['sbjtId'] for x in merged}, {'A1', 'B1'})
            self.assertIn('2025·2026', label)


if __name__ == '__main__':
    unittest.main()
