# -*- coding: utf-8 -*-
"""공지 줍줍 · KIS 강의계획서 로컬 AI(Ollama) 꿀과목/꿀전공·교양 분석기

사용법:
  python pipeline/analyze_syllabi.py
  python pipeline/analyze_syllabi.py --input "C:/Users/.../Downloads/강의계획서_2026년2학기_...json"
  python pipeline/analyze_syllabi.py --scope mine --model qwen3:8b
  python pipeline/analyze_syllabi.py --no-ai   (규칙/비율 기반 즉시 분석)

동작:
  1) Downloads / collected 에서 가장 최근에 받은 강의계획서 JSON을 자동 탐색합니다.
  2) data/timetable.js 와 대조해 학과·이수구분(전필/전선/기초/심화/소양)·시간표·이러닝 여부를 보강합니다.
  3) 로컬 Ollama(qwen3:8b)로 평가비율·수업규칙·강의개요·1~15주차 계획을 분석해
     꿀지수(0~100), 등급(S/A/B/C), 시험/과제/팀플/발표 부담, 추천 이유·주의점을 추출합니다. (과목별 캐시 지원)
  4) data/honey_courses.json, data/honey_courses.js, 그리고 브라우저에서 바로 여는
     honey_courses_report.html 대시보드를 생성합니다.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
ROOT = PIPELINE_DIR.parent
sys.path.insert(0, str(PIPELINE_DIR))

import gongji_pipeline as gp  # noqa: E402

SYL_CACHE_DIR = PIPELINE_DIR / 'cache' / 'syllabi'

HONEY_SCHEMA = {
    'type': 'object',
    'properties': {
        'hasTeamProject': {'type': 'boolean'},
        'hasPresentation': {'type': 'boolean'},
        'examBurden': {'type': 'string', 'enum': ['없음', '낮음', '보통', '높음']},
        'taskBurden': {'type': 'string', 'enum': ['없음', '낮음', '보통', '높음']},
        'difficulty': {'type': 'string', 'enum': ['쉬움', '보통', '어려움']},
        'isAbsoluteOrPF': {'type': 'boolean'},
        'aiAdj': {'type': 'integer', 'minimum': -10, 'maximum': 10},
        'pros': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 3},
        'cons': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 2},
        'oneLine': {'type': 'string'},
    },
    'required': [
        'hasTeamProject', 'hasPresentation', 'examBurden', 'taskBurden',
        'difficulty', 'isAbsoluteOrPF', 'aiAdj', 'pros', 'cons', 'oneLine',
    ],
}

HONEY_SYSTEM = (
    '너는 건국대학교 GLOCAL캠퍼스 학생의 수강신청을 돕는 강의계획서 및 에브리타임 강의평 분석 전문가다. '
    '입력으로 주어진 [평가비율], [평가방식], [강의개요/목표], [수업규칙], [주차별 계획]과 [에브리타임 강의평](있을 경우)만 바탕으로 사실대로 판정한다. '
    '없는 내용을 지어내지 마라. 좋은 평가만 편향해 골라 담지 말고, 낮은 별점(<3.5)이나 비판적 수강평(지각, 불친절, 편파, 매주 과제, 매일 발표, 퀴즈, 학점 깐깐, 비추)이 있으면 반드시 cons와 oneLine 경고에 솔직하게 반영하고 aiAdj를 크게 낮춰라(-5 ~ -10). '
    '팀플(조별과제/팀프로젝트/협동프로젝트/그룹과제)과 발표(구두발표/프레젠테이션/세미나발표)는 '
    '규칙·주차계획 또는 실제 수강평에 실제로 적혀 있을 때만 true로 판정한다. '
    '팀플이 없고 발표가 없고 시험이 없는 것은 학생에게 엄청난 장점(꿀요소)이지 절대 단점이 아니다. '
    'pros(장점 1~3개, 14자 이내 짧은 태그: 예 "시험 없음", "팀플 없음", "학점 잘 줌"), '
    'cons(실제 부담·단점·비판만 0~3개, 15자 이내: 예 "팀플 필수", "과제·퀴즈 부담", "학점 깐깐·비추". 부담이 없으면 반드시 빈 배열 []로 둘 것), '
    'oneLine(학생 입장에서 장점과 주의할 단점을 균형 있게 짚은 자연스러운 1문장 한국어 요약)을 작성한다. '
    'aiAdj는 강의계획서 텍스트와 에브리타임 실제 수강평의 장·단점을 모두 고려한 체감 보정치(-10=매우 빡셈/비추 ~ +10=매우 편함/강추)다.'
)


def load_timetable_index() -> tuple[dict[tuple[str, str], dict], dict[str, dict]]:
    """data/timetable.js 및 collector/kis-catalog-fallback.json 에서 (학수번호, 분반) 및 (학수번호) 색인 생성"""
    by_hb: dict[tuple[str, str], dict] = {}
    by_h: dict[str, dict] = {}

    fb_path = ROOT / 'collector' / 'kis-catalog-fallback.json'
    if fb_path.exists():
        try:
            fb = json.loads(fb_path.read_text(encoding='utf-8'))
            for c in fb.get('rows') or []:
                h = str(c.get('h') or '').strip()
                s = str(c.get('s') or '').strip().zfill(2)
                if h:
                    by_hb[(h, s)] = c
                    by_h.setdefault(h, c)
        except Exception:
            pass

    tt_path = ROOT / 'data' / 'timetable.js'
    if tt_path.exists():
        text = tt_path.read_text(encoding='utf-8')
        i = text.find('{')
        j = text.rfind('}')
        if i >= 0 and j >= 0:
            data = json.loads(text[i:j + 1])
            for c in data.get('courses') or []:
                h = str(c.get('h') or '').strip()
                s = str(c.get('s') or '').strip().zfill(2)
                if h:
                    by_hb[(h, s)] = c
                    by_h.setdefault(h, c)
    return by_hb, by_h


def _norm_course_name(name: str) -> str:
    return re.sub(r'\s+', '', str(name or '')).strip().lower()


def load_reviews_index() -> tuple[dict[tuple[str, str], dict], dict[str, list[dict]]]:
    """수집된 에브리타임/외부 강의평 JSON 을 읽어 (정규화과목명, 교수명) 색인을 생성"""
    by_np: dict[tuple[str, str], dict] = {}
    by_n: dict[str, list[dict]] = {}
    files: list[Path] = []
    col_dir = ROOT / 'collected'
    if col_dir.exists():
        # 누적 스냅샷이므로 최신 5개만 읽어 수천 개 중복 파일 I/O 병목 방지
        files.extend(sorted(col_dir.glob('kku-reviews*.json'), key=lambda p: p.stat().st_mtime)[-5:])
    dl_dir = Path.home() / 'Downloads'
    if dl_dir.exists():
        for pat in ('kku-reviews*.json', '에타강의평*.json'):
            files.extend(sorted(dl_dir.glob(pat), key=lambda p: p.stat().st_mtime)[-5:])
    files.sort(key=lambda p: p.stat().st_mtime)
    bad_names = {'내강의', '강의평가', '강의평', '최근강의평', '인기강의', '강의검색', '에브리타임', '교재', '교재정보', '시험', '시험정보', '책', '과목명', '개요', '별점'}
    bad_rev_re = re.compile(r'아직 등록된 강의평이 없습니다|등록된 강의평이 없|첫 번째 강의평|작성된 강의평이 없')
    crit_hint_re = re.compile(r'최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|과제|팀플|조별|발표|퀴즈|지각|지루|별로|후회|힘들|소감문|보고서|호불호')
    for p in files:
        try:
            obj = json.loads(p.read_text(encoding='utf-8'))
            items = obj.get('reviews') if isinstance(obj, dict) else None
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                nn = _norm_course_name(it.get('name', ''))
                np = re.sub(r'\s+', '', str(it.get('prof') or '')).strip()
                if not nn or nn in bad_names or nn.startswith('교재'):
                    continue
                cur = by_np.get((nn, np), {'name': it.get('name', ''), 'prof': it.get('prof', ''), 'rating': None, 'reviews': [], 'details': {}})
                rat = it.get('rating')
                if rat is not None and float(rat) > 0:
                    cur['rating'] = float(rat)
                cur['details'] = {**cur.get('details', {}), **(it.get('details') or {})}
                seen_r = set(cur['reviews'])
                for r in it.get('reviews') or []:
                    rt = str(r).strip() if isinstance(r, str) else ''
                    if rt and rt not in seen_r and not bad_rev_re.search(rt):
                        seen_r.add(rt)
                        cur['reviews'].append(rt)
                if len(cur['reviews']) > 12:
                    crits = [r for r in cur['reviews'] if crit_hint_re.search(r)]
                    others = [r for r in cur['reviews'] if not crit_hint_re.search(r)]
                    cur['reviews'] = (crits[:5] + others[:7])[:12]
                by_np[(nn, np)] = cur
        except Exception:
            continue
    for (nn, _), val in by_np.items():
        by_n.setdefault(nn, []).append(val)
    return by_np, by_n


def find_latest_syllabi_json() -> Path | None:
    candidates: list[Path] = []
    search_dirs = [Path.home() / 'Downloads', ROOT / 'collected']
    for d in search_dirs:
        if not d.exists():
            continue
        for pat in ('강의계획서*.json', 'kku-syllabi*.json', '다운로드*.json'):
            for p in d.glob(pat):
                candidates.append(p)
    # kind == 'kku-syllabi' 이고 count > 0 인 파일 중 (count, 수정시각) 최우선
    valid: list[tuple[int, float, Path]] = []
    for p in candidates:
        try:
            obj = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(obj, dict) and obj.get('kind') == 'kku-syllabi' and isinstance(obj.get('syllabuses'), list):
                cnt = len(obj['syllabuses'])
                if cnt > 0:
                    valid.append((cnt, p.stat().st_mtime, p))
        except Exception:
            continue
    if not valid:
        return None
    # 가장 최근(mtime) 이면서 1건 초과인 파일 우선 (단, 전부 1건이면 가장 최신)
    valid.sort(key=lambda x: (x[0] > 1, x[1], x[0]), reverse=True)
    return valid[0][2]


def load_all_syllabuses(dirs: tuple[Path, ...] | None = None) -> tuple[list[dict], str]:
    """collected/ 및 Downloads 내 모든 강의계획서 JSON 을 (연도, 학기, 과목번호) 기준으로 통합 병합"""
    candidates: list[tuple[float, Path]] = []
    for d in (dirs if dirs is not None else (Path.home() / 'Downloads', ROOT / 'collected')):
        if not d.exists():
            continue
        for pat in ('강의계획서*.json', 'kku-syllabi*.json', '다운로드*.json'):
            for p in d.glob(pat):
                try:
                    candidates.append((p.stat().st_mtime, p))
                except OSError:
                    continue
    candidates.sort(key=lambda x: x[0])  # 오래된 파일부터 덮어써 최신 항목 유지
    merged: dict[tuple[str, str, str], dict] = {}
    used_files = 0
    years_seen: set[str] = set()
    for _, p in candidates:
        try:
            obj = json.loads(p.read_text(encoding='utf-8'))
            if not (isinstance(obj, dict) and obj.get('kind') == 'kku-syllabi' and isinstance(obj.get('syllabuses'), list)):
                continue
            items = [x for x in obj['syllabuses'] if isinstance(x, dict) and not x.get('unavailable') and (x.get('sbjtId') or x.get('name'))]
            if not items:
                continue
            used_files += 1
            for it in items:
                yr = str(it.get('year') or '').strip()
                tm = str(it.get('term') or '').strip()
                sid = str(it.get('sbjtId') or '').strip() or f"{it.get('name','')}|{it.get('prof','')}|{it.get('bunban','')}"
                merged[(yr, tm, sid)] = it
                if yr:
                    years_seen.add(yr)
        except Exception:
            continue
    if not merged:
        return [], ''
    yr_label = '·'.join(sorted(years_seen))
    label = f"전체 통합({yr_label} · {used_files}개 파일)" if yr_label else f"전체 통합({used_files}개 파일)"
    return list(merged.values()), label


def classify_course(s: dict) -> str:
    """강좌를 '교양', '전공', '기타'(일선 등) 대분류로 구분"""
    kind = str(s.get('kind') or '').strip()
    dept = str(s.get('dept') or '').strip()
    if any(k in kind for k in ('기초', '심화', '소양', '교양', '교필', '교선', '창의', '융합')):
        return '교양'
    if any(k in dept for k in ('교양', '기초', '심화', '소양')):
        return '교양'
    if any(k in kind for k in ('전필', '전선', '전기', '전공', '전탐')):
        return '전공'
    return '기타'


def is_target_course(s: dict, scope: str, dept_kw: str) -> bool:
    if scope == 'all':
        return True
    dept = str(s.get('dept') or '').strip()
    if dept_kw and dept_kw in dept:
        return True
    return classify_course(s) == '교양'


PNP_TEXT_RE = re.compile(
    r'(?:\bP\s*/\s*N(?:P)?\b|\bP\s*/\s*F\b|Pass\s*/\s*Non-?Pass|Pass\s*/\s*Fail|'
    r'패스\s*/\s*논패스|논패스|학점이\s*부여되지\s*않|과목\s*PASS\s*조건|P\(Pass\)|N\(Non-?pass\)|'
    r'합격\s*/\s*불합격|취득\s*시\s*Pass)',
    re.I,
)
PNP_NAME_RE = re.compile(r'사회봉사|현장실습|인턴십|대학생활지도|전공설계|^LC[12]$|마음의성장과행복|대학생창업실습')


def detect_grade_scale(s: dict) -> str:
    """성적 평가 구분을 'P/NP' 또는 'ABCD' 로 판별"""
    extra = ' '.join(str(v) for v in (s.get('extraMeta') or {}).values())
    eval_txt = str(s.get('evalType') or '').strip()
    txt = ' '.join([eval_txt, extra, str(s.get('rules') or ''), str(s.get('desc') or ''), str(s.get('goal') or '')])
    if PNP_TEXT_RE.search(txt):
        return 'P/NP'
    if PNP_NAME_RE.search(str(s.get('name') or '').strip()):
        return 'P/NP'
    return 'ABCD'


def format_time_slots(t_val) -> str:
    if isinstance(t_val, str):
        return t_val
    if isinstance(t_val, list):
        days = ['일', '월', '화', '수', '목', '금', '토']
        parts = []
        for slot in t_val:
            if isinstance(slot, list) and len(slot) >= 3:
                d = days[slot[0]] if isinstance(slot[0], int) and 0 <= slot[0] < 7 else ''
                room = f' ({slot[3]})' if len(slot) >= 4 and slot[3] else ''
                parts.append(f'{d} {slot[1]}~{slot[2]}{room}')
        return ', '.join(parts)
    return ''


def enrich_syllabus(raw: dict, by_hb: dict, by_h: dict) -> dict:
    s = dict(raw)
    h = str(s.get('haksuId') or '').strip()
    bun = str(s.get('bunban') or '').strip().zfill(2) if s.get('bunban') else ''
    meta = by_hb.get((h, bun)) or by_h.get(h) or {}
    if meta:
        s.setdefault('dept', '')
        if not s['dept']:
            s['dept'] = meta.get('d', '')
        if not s.get('kind'):
            s['kind'] = meta.get('k', '')
        if not s.get('grade'):
            s['grade'] = meta.get('y', '')
        if not s.get('credit'):
            s['credit'] = meta.get('c', 0)
        if not s.get('bunban'):
            s['bunban'] = meta.get('s', '')
        if not s.get('prof'):
            s['prof'] = meta.get('p', '')
        if not s.get('time') and meta.get('t'):
            s['time'] = format_time_slots(meta.get('t'))
        if not s.get('mode') and meta.get('m'):
            s['mode'] = meta.get('m', '')
    return s


def parse_weekly_hours(time_str: str) -> float:
    """'화0900-1300(인문사회관)' 같은 시간표 문자열에서 주당 수업 시간(시간 단위)을 계산"""
    total = 0.0
    for sh, sm, eh, em in re.findall(r'(\d{2}):?(\d{2})\s*[-~]\s*(\d{2}):?(\d{2})', str(time_str or '')):
        mins = (int(eh) * 60 + int(em)) - (int(sh) * 60 + int(sm))
        if 15 <= mins <= 480:
            total += mins / 60.0
    return round(total, 1)


def rate_summary(s: dict) -> dict:
    """평가비율 합계 및 시험비중 명시 여부 계산"""
    rates = s.get('rates') or {}
    mid_raw = rates.get('examMid')
    fin_raw = rates.get('examFinal')
    mid = int(mid_raw or 0)
    fin = int(fin_raw or 0)
    attend = int(rates.get('attend') or 0)
    task = int(rates.get('task') or 0)
    prac = int(rates.get('prac') or 0)
    disc = int(rates.get('discuss') or 0)
    etc = int(rates.get('etc') or 0)
    known_sum = mid + fin + attend + task + prac + disc + etc
    has_explicit_exam = (mid_raw is not None or fin_raw is not None) or known_sum >= 95
    return {
        'mid': mid, 'fin': fin, 'examSum': mid + fin,
        'attend': attend, 'task': task, 'prac': prac, 'disc': disc, 'etc': etc,
        'knownSum': known_sum, 'hasExplicitExam': has_explicit_exam,
    }


def heuristic_analyze(s: dict) -> dict:
    """AI 꺼짐/폴백 또는 기본 정량 신호 추출"""
    rs = rate_summary(s)
    mid, fin, exam_sum = rs['mid'], rs['fin'], rs['examSum']
    task, attend, disc = rs['task'], rs['attend'], rs['disc']
    prac, has_explicit_exam = rs['prac'], rs['hasExplicitExam']

    weeks_text = ' '.join(
        f"{w.get('theme', '')} {w.get('goal', '')} {w.get('content', '')} {w.get('method', '')}"
        for w in (s.get('weeks') or []) if isinstance(w, dict)
    )
    full_text = ' '.join([
        str(s.get('name') or ''), str(s.get('desc') or ''), str(s.get('goal') or ''),
        str(s.get('rules') or ''), str(s.get('evalType') or ''), str(s.get('method') or ''),
        weeks_text,
    ])

    # 부정 표현("팀플 없음", "발표 미실시" 등)을 먼저 지워 오탐 방지
    clean_text = re.sub(
        r'(?:팀\s*플|팀\s*과제|팀\s*프로젝트|조별\s*(?:과제|활동|발표)?|그룹\s*과제|모둠|협동\s*프로젝트)\s*(?:은|는|이|가|:)?\s*(?:없음|없다|없습니다|없음\.|안\s*함|미실시|지양|불필요)',
        ' ',
        full_text,
    )
    clean_pres_text = re.sub(
        r'(?:발표|구두발표|프레젠테이션|피피티|PPT|세미나\s*발표)\s*(?:은|는|이|가|:)?\s*(?:없음|없다|없습니다|없음\.|안\s*함|미실시|불필요)',
        ' ',
        full_text,
    )
    has_team = bool(re.search(r'팀\s*플|팀\s*과제|팀\s*프로젝트|조별|그룹\s*과제|모둠|협동\s*프로젝트', clean_text))
    has_pres = bool(re.search(r'발표|프레젠테이션|피피티|PPT|세미나\s*발표', clean_pres_text))
    grade_scale = detect_grade_scale(s)
    is_abs = grade_scale == 'P/NP' or bool(re.search(r'절대\s*평가', full_text))

    if not has_explicit_exam:
        exam_burden = '보통'
    elif exam_sum == 0:
        exam_burden = '없음'
    elif exam_sum <= 40:
        exam_burden = '낮음'
    elif exam_sum <= 65:
        exam_burden = '보통'
    else:
        exam_burden = '높음'

    if task == 0 and prac == 0:
        task_burden = '없음'
    elif task <= 15:
        task_burden = '낮음'
    elif task <= 35:
        task_burden = '보통'
    else:
        task_burden = '높음'

    pros = []
    cons = []
    if has_explicit_exam and exam_sum == 0:
        pros.append('중간·기말 시험 없음')
    elif has_explicit_exam and mid == 0 and fin > 0:
        pros.append('중간고사 없음')
    if s.get('mode') == 'elearn' or '이러닝' in str(s.get('method') or ''):
        pros.append('이러닝(비대면)')
    if grade_scale == 'ABCD' and is_abs:
        pros.append('절대평가 가능성')
    if attend >= 20:
        pros.append(f'출석 비중 높음({attend}%)')

    if exam_sum >= 70:
        cons.append(f'시험 비중 높음({exam_sum}%)')
    if prac >= 60:
        cons.append(f'실습/참여 비중 높음({prac}%)')
    if disc >= 30:
        cons.append(f'참여/토론 비중({disc}%)')
    wk_hrs = parse_weekly_hours(s.get('time', ''))
    cred = float(s.get('credit') or 0)
    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        cons.append(f'학점 대비 시수 김({wk_hrs:g}시간/{int(cred) if cred.is_integer() else cred}학점)')

    summary_parts = []
    if not has_explicit_exam:
        summary_parts.append(f'일부 평가비율만 공개({rs["knownSum"]}%)되었으며')
    elif exam_sum == 0:
        summary_parts.append('시험 부담이 없고')
    else:
        summary_parts.append(f'시험 {exam_sum}%(중간 {mid}·기말 {fin})이며')
    if has_team:
        summary_parts.append('팀플이 포함되어 주의가 필요합니다.')
    elif not has_pres:
        summary_parts.append('팀플·발표 부담이 적어 무난한 과목입니다.')
    else:
        summary_parts.append('발표 요소가 있는 과목입니다.')

    return {
        'hasTeamProject': has_team,
        'hasPresentation': has_pres,
        'examBurden': exam_burden,
        'taskBurden': task_burden,
        'difficulty': '쉬움' if (has_explicit_exam and exam_sum == 0 and not has_team) else ('어려움' if exam_sum >= 70 and has_team else '보통'),
        'isAbsoluteOrPF': is_abs,
        'aiAdj': 0,
        'pros': pros[:3],
        'cons': cons[:2],
        'oneLine': ' '.join(summary_parts),
    }


def match_review(s: dict, reviews_by_np: dict | None = None, reviews_by_n: dict | None = None) -> dict | None:
    """과목+교수명 기준으로 수집된 에브리타임/강의평 레코드를 매칭"""
    if reviews_by_np is None and not reviews_by_n:
        return None
    nn = _norm_course_name(s.get('name', ''))
    np = re.sub(r'\s+', '', str(s.get('prof') or '')).strip()
    rev = reviews_by_np.get((nn, np)) if reviews_by_np is not None else None
    if rev is None and np and reviews_by_np is not None:
        # 공동교수 문자열('김철수, 이영희') 중 첫 교수명 부분 일치 지원
        rev = reviews_by_np.get((nn, np.split(',')[0]))
    if rev is None and not np and reviews_by_n:
        cands = reviews_by_n.get(nn) or []
        rev = cands[0] if cands else None
    return rev


def build_prompt(s: dict, rev: dict | None = None) -> str:
    rates = s.get('rates') or {}
    week_lines = []
    for w in (s.get('weeks') or [])[:16]:
        if not isinstance(w, dict):
            continue
        wtxt = f"{w.get('week', '')}주: {w.get('theme', '')} | {w.get('content', '')[:80]} | 방법:{w.get('method', '')}"
        week_lines.append(wtxt.strip())

    lines = [
        f"과목명: {s.get('name', '')} ({s.get('dept', '')} · {s.get('kind', '')} · {s.get('credit', '')}학점)",
        f"담당교수: {s.get('prof', '')}",
        f"강의방식: {s.get('method', '') or ('이러닝' if s.get('mode') == 'elearn' else '대면')} / 평가방식: {s.get('evalType', '미표기')}",
        (f"평가비율(%): 중간={rates.get('examMid', 0)}, 기말={rates.get('examFinal', 0)}, "
         f"출석={rates.get('attend', 0)}, 과제={rates.get('task', 0)}, "
         f"실습/발표={rates.get('prac', 0)}, 토론={rates.get('discuss', 0)}, 기타={rates.get('etc', 0)}"),
        f"수업규칙: {(s.get('rules') or '없음')[:400]}",
        f"선수학습: {(s.get('pre') or '없음')[:200]}",
        f"강의개요: {(s.get('desc') or '')[:500]}",
        f"강의목표: {(s.get('goal') or '')[:350]}",
        '주차별 계획:',
        *week_lines,
    ]
    if rev:
        et_parts = []
        if rev.get('rating') is not None:
            et_parts.append(f"별점 {rev['rating']}/5.0")
        details = rev.get('details') or {}
        detail_str = ', '.join(f"{k}:{v}" for k, v in details.items() if k != 'origin' and v)
        if detail_str:
            et_parts.append(detail_str[:160])
        if et_parts:
            lines.append(f"[에브리타임 강의평] {' · '.join(et_parts)}")
        for rv in (rev.get('reviews') or [])[:6]:
            lines.append(f"- 수강평: {str(rv)[:220]}")
    return '\n'.join(lines)


def ai_analyze(s: dict, ai: gp.Ollama | None, use_cache: bool = True, rev: dict | None = None) -> tuple[dict, bool]:
    """(분석딕셔너리, AI실행여부) 반환"""
    h_res = heuristic_analyze(s)
    if ai is None:
        return h_res, False

    SYL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    prompt = build_prompt(s, rev)
    key_hash = hashlib.sha256(f"{ai.model}|{prompt}".encode('utf-8')).hexdigest()[:16]
    cache_file = SYL_CACHE_DIR / f"{s.get('sbjtId', 'x')}_{key_hash}.json"
    if use_cache and cache_file.exists():
        try:
            return json.loads(cache_file.read_text(encoding='utf-8')), False
        except Exception:
            pass

    out = ai.chat_json(HONEY_SYSTEM, prompt, HONEY_SCHEMA, num_predict=512)
    # 원문 숫자 기준(examTotal == 0 등)은 휴리스틱으로 안전 보정 + cons에 '없음' 오기입 필터링
    rates = s.get('rates') or {}
    exam_sum = int(rates.get('examMid') or 0) + int(rates.get('examFinal') or 0)
    if exam_sum == 0:
        out['examBurden'] = '없음'
    out['cons'] = [c for c in (out.get('cons') or []) if isinstance(c, str) and c.strip() and not re.search(r'(없음|없어|적음)', c)]
    out['pros'] = [p for p in (out.get('pros') or []) if isinstance(p, str) and p.strip()]
    if '없' in str(out.get('oneLine') or '') and '단점' in str(out.get('oneLine') or ''):
        out['oneLine'] = h_res['oneLine']
    try:
        cache_file.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass
    return out, True


def compute_honey_score(s: dict, a: dict) -> tuple[int, str]:
    """객관 평가비율 + 강의방식·성적유형 + AI 정성 판정을 합산해 0~100 꿀과목 점수 & 등급 산출"""
    rs = rate_summary(s)
    mid, fin, exam_sum = rs['mid'], rs['fin'], rs['examSum']
    attend, task, prac, disc = rs['attend'], rs['task'], rs['prac'], rs['disc']
    has_explicit_exam = rs['hasExplicitExam']
    is_pf = bool(a.get('isAbsoluteOrPF')) or detect_grade_scale(s) == 'P/NP'

    score = 48
    # 시험 비중 (명시된 경우에만 무시험 보너스 반영; 미표기 과목의 과대평가 방지)
    if has_explicit_exam:
        if exam_sum == 0:
            score += 20
        elif exam_sum <= 30:
            score += 11
        elif exam_sum <= 50:
            score += 4
        elif exam_sum >= 70:
            score -= 14

        if mid == 0 and fin > 0:
            score += 5
    else:
        score -= 4

    # 출석·참여·과제·실습·토론 비중 모두 반영
    if attend >= 20:
        score += 5
    if has_explicit_exam and task == 0:
        score += 4
    elif task >= 40:
        score -= 9
    elif task >= 25:
        score -= 5
    if prac >= 60:
        score -= 6
    elif prac >= 45 and not (has_explicit_exam and exam_sum == 0):
        score -= 4
    if disc >= 30:
        score -= 3
    if prac + disc >= 65:
        score -= 3

    # 학점 대비 주당 시수 부담 (예: 1학점에 4시간 수업)
    wk_hrs = parse_weekly_hours(s.get('time', ''))
    cred = float(s.get('credit') or 0)
    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        score -= 5

    # 팀플·발표 패널티/보너스
    if a.get('hasTeamProject'):
        score -= 18
    else:
        score += 7

    if a.get('hasPresentation'):
        score -= 8
    else:
        score += 3

    # 이러닝·실시간온라인·절대평가/PF 보너스
    method_str = str(s.get('method') or '')
    if s.get('mode') == 'elearn' or '이러닝' in method_str:
        score += 8
    elif s.get('mode') == 'live' or re.search(r'실시간\s*온라인', method_str):
        score += 4
    if is_pf:
        score += 9

    # AI 보정 (-10 ~ +10)
    adj = int(a.get('aiAdj') or 0)
    score += max(-10, min(10, adj))
    if not has_explicit_exam and not is_pf:
        score = min(score, 78)
    score = max(0, min(100, score))

    if score >= 80:
        tier = 'S급 꿀과목'
    elif score >= 65:
        tier = 'A급 추천'
    elif score >= 48:
        tier = 'B급 무난'
    else:
        tier = 'C급 빡셈'
    return score, tier


def generate_html_report(result: dict, out_path: Path) -> None:
    payload_json = json.dumps(result, ensure_ascii=False).replace('</', '<\\/')
    doc = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>공지 줍줍 · 로컬 AI 꿀전공·꿀교양 분석 리포트</title>
<style>
  :root {{
    --bg:#05080f;
    --bg-elev:#0d131f;
    --glass:linear-gradient(155deg, rgba(255,255,255,0.09) 0%, rgba(255,255,255,0.025) 45%, rgba(12,18,30,0.72) 100%);
    --glass-hover:linear-gradient(155deg, rgba(255,255,255,0.13) 0%, rgba(255,255,255,0.045) 48%, rgba(16,24,38,0.82) 100%);
    --glass-bar:linear-gradient(145deg, rgba(255,255,255,0.12), rgba(255,255,255,0.03) 55%, rgba(14,20,32,0.68));
    --panel:rgba(8, 12, 20, 0.62);
    --input-bg:rgba(9, 13, 21, 0.85);
    --line:rgba(255, 255, 255, 0.1);
    --line-strong:rgba(255, 255, 255, 0.2);
    --rim:inset 0 1px 0 rgba(255, 255, 255, 0.25), inset 1px 0 0 rgba(255, 255, 255, 0.08);
    --shadow:0 16px 40px rgba(0, 0, 0, 0.42);
    --accent:#10b981;
    --accent-txt:#6ee7b7;
    --accent-soft:rgba(16, 185, 129, 0.16);
    --blue:#3b82f6;
    --sky:#38bdf8;
    --amber:#f59e0b;
    --danger:#ef4444;
    --danger-txt:#fecaca;
    --text:#f5f7fa;
    --text-sub:#d5dde8;
    --muted:#8b96a8;
    --radius-card:24px;
    --radius-ctrl:14px;
    --ease:cubic-bezier(0.22, 1, 0.36, 1);
  }}
  body.light {{
    --bg:#eef3f9;
    --bg-elev:#ffffff;
    --glass:linear-gradient(155deg, rgba(255,255,255,0.86) 0%, rgba(255,255,255,0.62) 55%, rgba(241,246,252,0.78) 100%);
    --glass-hover:linear-gradient(155deg, rgba(255,255,255,0.96) 0%, rgba(255,255,255,0.78) 100%);
    --glass-bar:linear-gradient(145deg, rgba(255,255,255,0.88), rgba(245,248,253,0.75));
    --panel:rgba(241, 245, 251, 0.82);
    --input-bg:rgba(255, 255, 255, 0.92);
    --line:rgba(15, 23, 42, 0.09);
    --line-strong:rgba(15, 23, 42, 0.18);
    --rim:inset 0 1px 0 rgba(255, 255, 255, 0.95), inset 1px 0 0 rgba(255, 255, 255, 0.7);
    --shadow:0 14px 36px rgba(15, 23, 42, 0.09);
    --accent:#059669;
    --accent-txt:#047857;
    --accent-soft:rgba(5, 150, 105, 0.12);
    --danger:#dc2626;
    --danger-txt:#b91c1c;
    --text:#0f172a;
    --text-sub:#334155;
    --muted:#64748b;
  }}
  * {{ box-sizing:border-box; -webkit-tap-highlight-color:transparent; }}
  html {{ scroll-behavior:smooth; }}
  body {{
    margin:0; min-height:100vh;
    font-family:-apple-system, BlinkMacSystemFont, "Pretendard Variable", "Pretendard", "Apple SD Gothic Neo", "Noto Sans KR", system-ui, sans-serif;
    background:var(--bg); color:var(--text);
    -webkit-font-smoothing:antialiased; font-feature-settings:"tnum" 1;
    line-height:1.5; position:relative; overflow-x:hidden; transition:background .28s var(--ease), color .28s var(--ease);
  }}
  body::before {{
    content:""; position:fixed; inset:0; z-index:-1; pointer-events:none;
    background:
      radial-gradient(circle 720px at 12% 6%, rgba(16, 185, 129, 0.18), transparent 60%),
      radial-gradient(circle 660px at 88% 10%, rgba(56, 189, 248, 0.17), transparent 58%),
      radial-gradient(circle 800px at 52% 92%, rgba(99, 102, 241, 0.13), transparent 64%);
  }}
  body.light::before {{
    background:
      radial-gradient(circle 760px at 12% 8%, rgba(16, 185, 129, 0.14), transparent 62%),
      radial-gradient(circle 680px at 86% 12%, rgba(56, 189, 248, 0.16), transparent 60%),
      radial-gradient(circle 780px at 50% 90%, rgba(139, 92, 246, 0.10), transparent 65%);
  }}
  body.modal-open {{ overflow:hidden; }}
  .wrap {{ max-width:1320px; margin:0 auto; padding:18px 24px 96px; }}

  /* Apple Liquid Glass Sticky Topbar */
  .topbar {{
    position:sticky; top:12px; z-index:40;
    display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;
    padding:14px 20px; margin-bottom:16px;
    background:var(--glass-bar);
    backdrop-filter:saturate(200%) blur(26px); -webkit-backdrop-filter:saturate(200%) blur(26px);
    border:1px solid var(--line-strong); border-radius:22px;
    box-shadow:var(--shadow), var(--rim);
  }}
  h1 {{ margin:0 0 2px; font-size:20px; font-weight:800; letter-spacing:-0.025em; }}
  h1 span {{
    background:linear-gradient(120deg, #ffffff 0%, #d1fae5 55%, #6ee7b7 100%);
    -webkit-background-clip:text; background-clip:text; color:transparent;
  }}
  body.light h1 span {{
    background:linear-gradient(120deg, #064e3b 0%, #059669 55%, #0284c7 100%);
    -webkit-background-clip:text; background-clip:text; color:transparent;
  }}
  .sub {{ color:var(--muted); font-size:12.5px; letter-spacing:-0.01em; }}
  .top-actions {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
  .navbtn, .icon-pill {{
    text-decoration:none; padding:8px 14px; border-radius:999px;
    border:1px solid var(--line-strong); color:var(--text);
    background:rgba(255, 255, 255, 0.08); font-size:12.5px; font-weight:700;
    cursor:pointer; font-family:inherit; display:inline-flex; align-items:center; gap:6px;
    transition:all .2s var(--ease); white-space:nowrap; box-shadow:var(--rim);
  }}
  body.light .navbtn, body.light .icon-pill {{ background:rgba(255,255,255,0.92); color:#0f172a; }}
  .navbtn:hover, .icon-pill:hover {{ transform:translateY(-1px); border-color:var(--accent); }}

  /* KPI Overview Deck */
  .kpi-deck {{
    display:grid; grid-template-columns:repeat(6, minmax(0, 1fr)); gap:10px; margin-bottom:16px;
  }}
  .kpi {{
    text-align:left; font-family:inherit; cursor:pointer;
    background:var(--glass); backdrop-filter:saturate(180%) blur(18px); -webkit-backdrop-filter:saturate(180%) blur(18px);
    border:1px solid var(--line); border-radius:18px; padding:12px 14px;
    color:var(--text); box-shadow:var(--rim); transition:all .2s var(--ease);
  }}
  .kpi:hover {{ transform:translateY(-2px); border-color:var(--line-strong); }}
  .kpi.on {{ border-color:var(--accent); box-shadow:0 0 0 2px rgba(16,185,129,0.22), var(--rim); }}
  .kpi.warn.on {{ border-color:var(--danger); box-shadow:0 0 0 2px rgba(239,68,68,0.22), var(--rim); }}
  .kpi-lbl {{ font-size:11.5px; color:var(--muted); font-weight:700; display:flex; align-items:center; gap:5px; }}
  .kpi-val {{ font-size:21px; font-weight:800; letter-spacing:-0.03em; margin-top:3px; font-variant-numeric:tabular-nums; }}
  .kpi.warn .kpi-val {{ color:var(--danger-txt); }}
  .kpi.good .kpi-val {{ color:var(--accent-txt); }}

  .banner {{
    background:linear-gradient(90deg, rgba(16,185,129,.14), rgba(59,130,246,.09));
    border:1px solid rgba(16,185,129,.32); border-radius:16px;
    padding:11px 16px; font-size:13px; color:var(--accent-txt);
    margin-bottom:14px; display:none; backdrop-filter:blur(14px);
  }}

  /* Segmented Tabs */
  .cats {{
    display:inline-flex; flex-wrap:wrap; gap:4px; padding:4px; margin-bottom:12px;
    background:var(--panel); border:1px solid var(--line); border-radius:16px;
  }}
  .cat {{
    background:transparent; color:var(--muted); border:0; border-radius:12px;
    padding:8px 15px; font-size:13px; font-weight:700; cursor:pointer;
    transition:all .2s var(--ease); letter-spacing:-0.01em; font-family:inherit;
  }}
  .cat:hover {{ color:var(--text); }}
  .cat.on {{
    background:linear-gradient(135deg, #10b981, #059669); color:#ffffff;
    box-shadow:0 4px 14px rgba(16, 185, 129, 0.32);
  }}

  /* Control Deck */
  .toolbar {{
    display:grid; grid-template-columns:minmax(230px, 1.9fr) repeat(4, minmax(125px, 1fr));
    gap:10px; align-items:center; margin-bottom:12px;
    background:var(--glass); backdrop-filter:saturate(180%) blur(20px); -webkit-backdrop-filter:saturate(180%) blur(20px);
    padding:13px; border-radius:20px; border:1px solid var(--line);
    box-shadow:var(--shadow), var(--rim);
  }}
  .search-wrap {{ position:relative; display:flex; align-items:center; }}
  .search-ico {{ position:absolute; left:13px; font-size:14px; opacity:.65; pointer-events:none; }}
  .search-kbd {{
    position:absolute; right:10px; font-size:11px; font-weight:700; color:var(--muted);
    background:rgba(148,163,184,0.14); border:1px solid var(--line); border-radius:6px;
    padding:1px 6px; pointer-events:none;
  }}
  .search-clear {{
    position:absolute; right:10px; display:none; border:0; background:rgba(148,163,184,0.22);
    color:var(--text); width:22px; height:22px; border-radius:999px; cursor:pointer;
    font-size:12px; align-items:center; justify-content:center;
  }}
  .search-wrap.has-val .search-kbd {{ display:none; }}
  .search-wrap.has-val .search-clear {{ display:inline-flex; }}
  input[type=search], select {{
    width:100%; min-height:42px;
    background:var(--input-bg); color:var(--text);
    border:1px solid var(--line); border-radius:var(--radius-ctrl);
    padding:9px 13px; font-size:13.5px; font-family:inherit;
    outline:none; transition:border-color .2s var(--ease), box-shadow .2s var(--ease);
  }}
  input[type=search] {{ padding-left:36px; padding-right:38px; }}
  input[type=search]:focus, select:focus {{
    border-color:var(--accent); box-shadow:0 0 0 3px rgba(16, 185, 129, 0.16);
  }}
  input[type=search]::placeholder {{ color:var(--muted); }}

  /* Filter Chips */
  .chips {{ display:flex; flex-wrap:wrap; gap:7px; margin-bottom:10px; }}
  .chip {{
    background:var(--panel); color:var(--text-sub);
    border:1px solid var(--line); border-radius:999px;
    padding:7px 13px; font-size:12.5px; font-weight:600; cursor:pointer;
    transition:all .18s var(--ease); white-space:nowrap; font-family:inherit;
  }}
  .chip:hover {{ border-color:var(--line-strong); transform:translateY(-1px); }}
  .chip.on {{
    background:var(--accent-soft); color:var(--accent-txt);
    border-color:rgba(16, 185, 129, 0.55); box-shadow:0 0 0 1px rgba(16, 185, 129, 0.22);
  }}
  .chip.warn-chip.on {{
    background:rgba(239, 68, 68, 0.16); color:var(--danger-txt);
    border-color:rgba(248, 113, 113, 0.55); box-shadow:0 0 0 1px rgba(239, 68, 68, 0.2);
  }}
  .dept-chips {{ display:flex; flex-wrap:wrap; gap:6px; margin-bottom:14px; align-items:center; }}
  .dept-chips .lbl {{ font-size:12px; color:var(--muted); margin-right:4px; font-weight:700; white-space:nowrap; }}
  .dchip {{
    background:var(--panel); color:var(--text-sub);
    border:1px solid var(--line); border-radius:10px;
    padding:5px 10px; font-size:12px; cursor:pointer; white-space:nowrap; font-family:inherit;
    transition:all .18s var(--ease);
  }}
  .dchip:hover {{ border-color:var(--line-strong); }}
  .dchip.on {{ background:rgba(59,130,246,.2); border-color:var(--blue); color:#60a5fa; font-weight:700; }}
  body.light .dchip.on {{ color:#1d4ed8; }}

  .summary-bar {{
    display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;
    margin-bottom:16px; padding:4px 4px; font-size:13px; color:var(--muted);
  }}
  #shownCount {{ font-weight:700; color:var(--text-sub); font-variant-numeric:tabular-nums; }}
  .grp-opt {{
    display:inline-flex; align-items:center; gap:7px; font-size:12.5px; color:var(--text-sub); font-weight:600;
    cursor:pointer; user-select:none; padding:5px 10px; border-radius:10px;
    background:var(--panel); border:1px solid var(--line); transition:all .18s var(--ease);
  }}
  .grp-opt:hover {{ border-color:var(--line-strong); }}
  .grp-opt input {{ accent-color:var(--accent); width:15px; height:15px; cursor:pointer; }}

  /* Grid & Apple Liquid Glass + Samsung One UI Cards */
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(375px, 1fr)); gap:18px; }}
  .card {{
    position:relative;
    background:var(--glass);
    backdrop-filter:saturate(185%) blur(22px); -webkit-backdrop-filter:saturate(185%) blur(22px);
    border:1px solid var(--line-strong); border-radius:var(--radius-card);
    padding:20px; display:flex; flex-direction:column; gap:11px;
    box-shadow:var(--shadow), var(--rim);
    transition:transform .24s var(--ease), border-color .24s var(--ease), background .24s var(--ease), box-shadow .24s var(--ease);
  }}
  .card:hover {{
    transform:translateY(-3px); background:var(--glass-hover);
    border-color:rgba(16, 185, 129, 0.38);
  }}
  .card.has-cons {{ border-top-color:rgba(248, 113, 113, 0.35); }}
  .head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:14px; }}
  .title {{
    font-size:17px; font-weight:800; line-height:1.35; letter-spacing:-0.02em; color:var(--text);
    cursor:pointer; transition:color .15s var(--ease);
  }}
  .title:hover {{ color:var(--accent-txt); }}
  .sec-pill {{
    display:inline-block; font-size:11px; font-weight:700; padding:2px 8px;
    border-radius:999px; background:rgba(148,163,184,0.16); color:var(--text-sub);
    margin-left:5px; vertical-align:middle;
  }}
  .meta {{ font-size:12.5px; color:var(--muted); margin-top:6px; line-height:1.55; }}
  .cattag {{
    display:inline-flex; align-items:center; font-size:11px; font-weight:700;
    padding:2px 8px; border-radius:7px; margin:0 5px 3px 0; letter-spacing:-0.01em;
  }}
  .cattag.lib {{ background:rgba(56,189,248,.16); color:#7dd3fc; }}
  .cattag.maj {{ background:rgba(16,185,129,.16); color:#6ee7b7; }}
  .cattag.etc {{ background:rgba(245,158,11,.16); color:#fcd34d; }}
  .cattag.pnp {{ background:rgba(168,85,247,.18); color:#d8b4fe; border:1px solid rgba(168,85,247,.32); }}
  .cattag.abcd {{ background:rgba(45,212,191,.13); color:#5eead4; border:1px solid rgba(45,212,191,.26); }}
  .cattag.et {{ background:rgba(245,158,11,.16); color:#fde68a; border:1px solid rgba(245,158,11,.35); }}
  .cattag.warn-pill {{ background:rgba(239,68,68,.18); color:#fecaca; border:1px solid rgba(248,113,113,.38); }}
  body.light .cattag.lib {{ color:#0369a1; }}
  body.light .cattag.maj {{ color:#047857; }}
  body.light .cattag.etc {{ color:#b45309; }}
  body.light .cattag.pnp {{ color:#7e22ce; }}
  body.light .cattag.abcd {{ color:#0f766e; }}
  body.light .cattag.et {{ color:#b45309; background:rgba(245,158,11,0.14); }}
  body.light .cattag.warn-pill {{ color:#b91c1c; }}

  /* Liquid Glass Score Capsule */
  .score-box {{
    text-align:center; flex:none; min-width:78px; padding:9px 11px; border-radius:18px;
    background:linear-gradient(155deg, rgba(255,255,255,0.14), rgba(255,255,255,0.03));
    border:1px solid var(--line-strong); box-shadow:var(--rim), 0 6px 16px rgba(0,0,0,0.2);
  }}
  .score-box.S {{ border-color:rgba(16,185,129,0.46); background:linear-gradient(155deg, rgba(16,185,129,0.22), rgba(16,185,129,0.05)); }}
  .score-box.A {{ border-color:rgba(59,130,246,0.46); background:linear-gradient(155deg, rgba(59,130,246,0.22), rgba(59,130,246,0.05)); }}
  .score-box.C {{ border-color:rgba(239,68,68,0.48); background:linear-gradient(155deg, rgba(239,68,68,0.22), rgba(239,68,68,0.05)); }}
  .score {{ font-size:25px; font-weight:800; line-height:1.05; letter-spacing:-0.03em; font-variant-numeric:tabular-nums; color:#34d399; }}
  body.light .score {{ color:#059669; }}
  .score.A {{ color:#60a5fa; }}
  body.light .score.A {{ color:#2563eb; }}
  .score.B {{ color:var(--text-sub); }}
  .score.C {{ color:#f87171; }}
  body.light .score.C {{ color:#dc2626; }}
  .tier {{
    display:inline-block; margin-top:4px; font-size:10.5px; font-weight:700;
    padding:2px 8px; border-radius:999px; background:rgba(16,185,129,.22); color:#a7f3d0; white-space:nowrap;
  }}
  body.light .tier {{ color:#065f46; }}
  .tier.A {{ background:rgba(59,130,246,.2); color:#bfdbfe; }}
  body.light .tier.A {{ color:#1e40af; }}
  .tier.B {{ background:rgba(148,163,184,.2); color:var(--text-sub); }}
  .tier.C {{ background:rgba(239,68,68,.22); color:#fecaca; }}
  body.light .tier.C {{ color:#991b1b; }}

  /* Prominent Caution & Drawback Callout */
  .con-box {{
    font-size:12px; color:var(--danger-txt);
    background:linear-gradient(145deg, rgba(239,68,68,0.19), rgba(245,158,11,0.08));
    border:1px solid rgba(248,113,113,0.48); border-left:4px solid var(--danger);
    border-radius:14px; padding:10px 12px; line-height:1.52;
    box-shadow:var(--rim);
  }}
  .con-box strong {{ font-weight:800; display:inline-block; margin-right:4px; }}
  .con-tags {{ display:flex; flex-wrap:wrap; gap:5px; margin-top:5px; }}
  .ctag {{
    font-size:11px; font-weight:700; padding:2px 8px; border-radius:7px;
    background:rgba(239,68,68,0.16); border:1px solid rgba(248,113,113,0.34); color:var(--danger-txt);
  }}

  /* Hyundai Cluster Ratio Cockpit */
  .rates-wrap {{
    background:var(--panel); border:1px solid var(--line);
    border-radius:14px; padding:10px 12px; display:flex; flex-direction:column; gap:7px;
  }}
  .rate-bar {{
    height:6px; width:100%; border-radius:999px; overflow:hidden;
    background:rgba(148,163,184,0.14); display:flex; gap:1px;
  }}
  .rb-exam {{ background:#fb7185; }}
  .rb-task {{ background:#fbbf24; }}
  .rb-att {{ background:#34d399; }}
  .rb-etc {{ background:#60a5fa; }}
  .rates {{ display:flex; flex-wrap:wrap; gap:5px 12px; font-size:12px; color:var(--text-sub); font-variant-numeric:tabular-nums; }}

  .badges {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .b {{ font-size:11.5px; font-weight:600; padding:4px 9px; border-radius:9px; background:var(--panel); border:1px solid var(--line); color:var(--text-sub); }}
  .b.ok {{ border-color:rgba(16,185,129,.35); background:rgba(16,185,129,.11); color:var(--accent-txt); }}
  .b.no {{ border-color:rgba(248,113,113,.45); background:rgba(239,68,68,.14); color:var(--danger-txt); }}

  .oneline {{ font-size:13px; line-height:1.55; color:var(--text-sub); margin:0; font-weight:500; }}

  /* Multi-Perspective Everytime Panel */
  .et-box {{
    font-size:12.2px; color:var(--text-sub);
    background:var(--panel); border:1px solid var(--line-strong);
    border-radius:16px; padding:11px 12px; line-height:1.52;
    display:flex; flex-direction:column; gap:7px;
  }}
  .et-head {{
    display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;
    font-size:11.5px; font-weight:700; color:#fde68a;
  }}
  body.light .et-head {{ color:#b45309; }}
  .et-split-pill {{
    font-size:10.5px; font-weight:700; padding:2px 7px; border-radius:999px;
    background:rgba(245,158,11,0.16); border:1px solid rgba(245,158,11,0.35); color:#fcd34d;
  }}
  body.light .et-split-pill {{ color:#b45309; }}
  .et-angle {{
    border-radius:10px; padding:7px 9px; font-size:12px; line-height:1.5;
  }}
  .et-angle b {{ display:inline-block; margin-right:4px; font-size:11px; letter-spacing:-0.01em; }}
  .et-warn-row {{
    color:var(--danger-txt); background:rgba(239,68,68,0.14);
    border:1px solid rgba(248,113,113,0.34);
  }}
  .et-tip-row {{
    color:#fde68a; background:rgba(245,158,11,0.11);
    border:1px solid rgba(245,158,11,0.28);
  }}
  body.light .et-tip-row {{ color:#92400e; }}
  .et-pos-row {{
    color:var(--accent-txt); background:rgba(16,185,129,0.10);
    border:1px solid rgba(16,185,129,0.26);
  }}
  .et-prof-gap {{
    font-size:11.5px; color:var(--text-sub); display:flex; align-items:center; justify-content:space-between;
    gap:8px; padding:5px 8px; border-radius:8px; background:rgba(255,255,255,0.03); border:1px dashed var(--line);
  }}

  /* Card Actions Footer */
  .card-foot {{
    display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;
    margin-top:auto; padding-top:9px; border-top:1px solid var(--line);
  }}
  .foot-left {{ display:flex; align-items:center; gap:6px; flex-wrap:wrap; }}
  .act-btn, .et-btn {{
    font-family:inherit; text-decoration:none; font-size:11.5px; font-weight:700; color:var(--text-sub);
    background:rgba(148,163,184,0.10); border:1px solid var(--line);
    border-radius:999px; padding:5px 11px; white-space:nowrap; cursor:pointer;
    transition:all .18s var(--ease); display:inline-flex; align-items:center; gap:4px;
  }}
  .act-btn:hover, .et-btn:hover {{ color:var(--text); border-color:var(--line-strong); transform:translateY(-1px); }}
  .act-btn.saved-on {{ background:rgba(244,63,94,0.18); border-color:rgba(244,63,94,0.5); color:#fda4af; }}
  body.light .act-btn.saved-on {{ color:#be123c; }}
  .act-btn.cmp-on {{ background:rgba(59,130,246,0.2); border-color:var(--blue); color:#93c5fd; }}
  body.light .act-btn.cmp-on {{ color:#1d4ed8; }}
  .act-btn.detail-btn {{ background:var(--accent-soft); border-color:rgba(16,185,129,0.34); color:var(--accent-txt); }}

  /* Load More + Floating Compare Dock + Top Button */
  .load-more-wrap {{ display:flex; justify-content:center; margin-top:24px; }}
  .load-more-btn {{
    padding:12px 28px; border-radius:999px; font-size:14px; font-weight:700; cursor:pointer; font-family:inherit;
    color:var(--text); background:var(--glass); border:1px solid var(--line-strong);
    backdrop-filter:blur(18px); box-shadow:var(--shadow), var(--rim); transition:all .2s var(--ease);
  }}
  .load-more-btn:hover {{ transform:translateY(-2px); border-color:var(--accent); }}

  .compare-dock {{
    position:fixed; left:50%; bottom:18px; transform:translateX(-50%) translateY(120%);
    z-index:55; width:min(94vw, 760px);
    background:var(--glass-bar); backdrop-filter:saturate(200%) blur(28px); -webkit-backdrop-filter:saturate(200%) blur(28px);
    border:1px solid var(--line-strong); border-radius:20px; padding:11px 16px;
    box-shadow:0 20px 50px rgba(0,0,0,0.5), var(--rim);
    display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;
    transition:transform .28s var(--ease);
  }}
  .compare-dock.show {{ transform:translateX(-50%) translateY(0); }}
  .cmp-pills {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; }}
  .cmp-chip {{
    font-size:12px; font-weight:700; padding:4px 10px; border-radius:999px;
    background:var(--accent-soft); border:1px solid rgba(16,185,129,0.4); color:var(--accent-txt);
    display:inline-flex; align-items:center; gap:6px;
  }}
  .cmp-chip button {{ border:0; background:none; color:inherit; cursor:pointer; font-weight:800; padding:0; font-size:13px; }}
  .cmp-go {{
    border:0; border-radius:999px; padding:9px 18px; font-size:13px; font-weight:800; cursor:pointer;
    background:linear-gradient(135deg, #10b981, #059669); color:#ffffff; font-family:inherit;
    box-shadow:0 6px 18px rgba(16,185,129,0.38);
  }}
  .top-btn {{
    position:fixed; right:20px; bottom:24px; z-index:45;
    width:44px; height:44px; border-radius:999px; border:1px solid var(--line-strong);
    background:var(--glass-bar); color:var(--text); backdrop-filter:blur(18px);
    box-shadow:var(--shadow), var(--rim); cursor:pointer; font-size:18px; font-weight:800;
    display:none; align-items:center; justify-content:center;
  }}
  .top-btn.show {{ display:flex; }}

  /* Liquid Glass Modal (Detail + Compare) */
  .modal-back {{
    position:fixed; inset:0; z-index:80; background:rgba(3, 6, 12, 0.7);
    backdrop-filter:blur(10px); -webkit-backdrop-filter:blur(10px);
    display:none; align-items:center; justify-content:center; padding:18px;
  }}
  .modal-back.open {{ display:flex; }}
  .modal-box {{
    width:min(96vw, 880px); max-height:88vh; overflow-y:auto;
    background:var(--bg-elev);
    background-image:var(--glass);
    border:1px solid var(--line-strong); border-radius:26px; padding:24px;
    box-shadow:0 28px 80px rgba(0,0,0,0.6), var(--rim);
    display:flex; flex-direction:column; gap:16px;
  }}
  .modal-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:14px; border-bottom:1px solid var(--line); padding-bottom:14px; }}
  .modal-close {{
    flex:none; width:36px; height:36px; border-radius:999px; border:1px solid var(--line-strong);
    background:var(--panel); color:var(--text); cursor:pointer; font-size:17px; font-weight:700;
  }}
  .modal-sec {{ background:var(--panel); border:1px solid var(--line); border-radius:16px; padding:14px 16px; }}
  .modal-sec h3 {{ margin:0 0 10px; font-size:14px; font-weight:800; color:var(--text); display:flex; align-items:center; gap:6px; }}
  .angle-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:10px; }}
  .angle-col {{ border-radius:14px; padding:11px 12px; display:flex; flex-direction:column; gap:7px; }}
  .angle-col.warn {{ background:rgba(239,68,68,0.11); border:1px solid rgba(248,113,113,0.34); }}
  .angle-col.tip {{ background:rgba(245,158,11,0.10); border:1px solid rgba(245,158,11,0.30); }}
  .angle-col.pos {{ background:rgba(16,185,129,0.10); border:1px solid rgba(16,185,129,0.28); }}
  .angle-quote {{ font-size:12.2px; line-height:1.5; padding-bottom:6px; border-bottom:1px dashed var(--line); }}
  .angle-quote:last-child {{ border-bottom:0; padding-bottom:0; }}
  .cmp-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:12px; }}
  .cmp-card {{ background:var(--panel); border:1px solid var(--line-strong); border-radius:18px; padding:14px; display:flex; flex-direction:column; gap:9px; }}
  .cmp-row {{ font-size:12.2px; display:flex; justify-content:space-between; gap:8px; padding:5px 0; border-bottom:1px dashed var(--line); }}

  details {{ font-size:12.5px; color:var(--muted); }}
  summary {{ cursor:pointer; color:var(--accent-txt); font-weight:700; list-style:none; }}
  summary::-webkit-details-marker {{ display:none; }}
  summary::before {{ content:'▸ '; font-size:11px; opacity:.8; }}
  details[open] summary::before {{ content:'▾ '; }}
  .sec-list {{
    list-style:none; margin:8px 0 0; padding:8px 10px;
    background:var(--panel); border-radius:12px; border:1px solid var(--line);
    max-height:240px; overflow:auto;
  }}
  .sec-list li {{ padding:6px 2px; border-bottom:1px dashed var(--line); display:flex; justify-content:space-between; gap:10px; font-size:12px; color:var(--text-sub); }}
  .sec-list li:last-child {{ border-bottom:0; }}

  /* Tablet */
  @media (max-width: 1080px) {{
    .kpi-deck {{ grid-template-columns:repeat(3, minmax(0, 1fr)); }}
    .toolbar {{ grid-template-columns:1fr 1fr; }}
    .toolbar .search-wrap {{ grid-column:1 / -1; }}
    .grid {{ grid-template-columns:repeat(auto-fill, minmax(320px, 1fr)); gap:14px; }}
  }}

  /* Mobile (Samsung One UI / iOS Ergonomic Layout) */
  @media (max-width: 640px) {{
    .wrap {{ padding:12px 14px 86px; }}
    .topbar {{ position:static; padding:14px 15px; border-radius:18px; margin-bottom:12px; }}
    h1 {{ font-size:17px; }}
    .kpi-deck {{ display:flex; overflow-x:auto; flex-wrap:nowrap; gap:8px; padding-bottom:4px; scrollbar-width:none; }}
    .kpi-deck::-webkit-scrollbar {{ display:none; }}
    .kpi {{ flex:0 0 132px; padding:10px 12px; border-radius:15px; }}
    .kpi-val {{ font-size:18px; }}
    .cats {{ display:flex; width:100%; overflow-x:auto; flex-wrap:nowrap; scrollbar-width:none; }}
    .cats::-webkit-scrollbar {{ display:none; }}
    .cat {{ flex:none; padding:8px 14px; font-size:13px; }}
    .toolbar {{ grid-template-columns:1fr 1fr; gap:8px; padding:11px; border-radius:18px; }}
    input[type=search] {{ font-size:16px; min-height:44px; }}
    select {{ min-height:42px; font-size:13px; }}
    .chips, .dept-chips {{ flex-wrap:nowrap; overflow-x:auto; padding-bottom:4px; scrollbar-width:none; }}
    .chips::-webkit-scrollbar, .dept-chips::-webkit-scrollbar {{ display:none; }}
    .grid {{ grid-template-columns:1fr; gap:12px; }}
    .card {{ padding:16px; border-radius:20px; }}
    .title {{ font-size:16px; }}
    .score-box {{ min-width:68px; padding:7px 8px; border-radius:14px; }}
    .score {{ font-size:21px; }}
    .modal-box {{ padding:16px; border-radius:20px; }}
    .compare-dock {{ bottom:10px; padding:10px 12px; }}
    .top-btn {{ right:14px; bottom:74px; width:40px; height:40px; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1>🍯 <span>공지 줍줍 · 로컬 AI 꿀과목 분석 리포트</span></h1>
      <div class="sub" id="metaLine"></div>
    </div>
    <div class="top-actions">
      <button type="button" class="icon-pill" id="themeBtn" title="라이트/다크 글래스 전환">☀️ 라이트</button>
      <a class="navbtn" href="index.html" id="homeLink">← 공지 줍줍 홈</a>
    </div>
  </div>
  <div class="banner" id="aiBanner"></div>
  <div class="kpi-deck" id="kpiDeck"></div>
  <div class="cats" id="catTabs"></div>
  <div class="toolbar">
    <div class="search-wrap" id="searchWrap">
      <span class="search-ico">🔍</span>
      <input type="search" id="q" placeholder="과목명 · 교수명 · 학과 · 단점 · 에타 후기 검색…">
      <span class="search-kbd">/</span>
      <button type="button" class="search-clear" id="qClear" aria-label="검색어 지우기">✕</button>
    </div>
    <select id="deptSelect"><option value="all">전체 학과/학부</option></select>
    <select id="kindSelect"><option value="all">이수구분 전체</option></select>
    <select id="gradeSelect">
      <option value="all">평가방식 전체</option>
      <option value="ABCD">ABCD 학점만</option>
      <option value="P/NP">P/NP (패스/논패스)</option>
    </select>
    <select id="sort">
      <option value="score">꿀지수 높은 순</option>
      <option value="et">⭐ 에타 평점·후기 순</option>
      <option value="lowcons">🛡 단점 적은·높은 점수 순</option>
      <option value="exam">시험 비중 낮은 순</option>
      <option value="name">과목명 순</option>
    </select>
  </div>
  <div class="chips" id="chips"></div>
  <div class="dept-chips" id="deptChips"></div>
  <div class="summary-bar">
    <span id="shownCount"></span>
    <span style="display:inline-flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <label class="grp-opt"><input type="checkbox" id="excludeSports"> 운동·구기 제외</label>
      <label class="grp-opt"><input type="checkbox" id="groupSame" checked> 같은 과목(분반) 묶기</label>
      <span id="resetBtn" style="cursor:pointer;color:var(--accent-txt);font-weight:700;display:none" onclick="resetFilters()">필터 초기화 ↺</span>
    </span>
  </div>
  <div class="grid" id="grid"></div>
  <div class="load-more-wrap" id="loadMoreWrap" style="display:none">
    <button class="load-more-btn" id="loadMoreBtn" type="button"></button>
  </div>
</div>

<div class="compare-dock" id="compareDock">
  <div class="cmp-pills" id="cmpPills"></div>
  <div style="display:flex;gap:8px;align-items:center;">
    <button type="button" class="act-btn" id="cmpClearBtn">비우기</button>
    <button type="button" class="cmp-go" id="cmpGoBtn">⚖️ 나란히 비교하기</button>
  </div>
</div>
<button type="button" class="top-btn" id="topBtn" title="맨 위로">↑</button>

<div class="modal-back" id="detailModal" role="dialog" aria-modal="true">
  <div class="modal-box" id="detailBody"></div>
</div>
<div class="modal-back" id="compareModal" role="dialog" aria-modal="true">
  <div class="modal-box" id="compareBody"></div>
</div>

<script>
const DATA = {payload_json};
let cat = 'all';
let deptVal = 'all';
let kindVal = 'all';
let gradeVal = 'all';
let cond = 'all';

const LS_SAVED = 'kku_honey_saved_v1';
const LS_CMP = 'kku_honey_cmp_v1';
const LS_THEME = 'kku_honey_theme_v1';
let savedSet = new Set(JSON.parse(localStorage.getItem(LS_SAVED) || '[]'));
let compareIds = JSON.parse(localStorage.getItem(LS_CMP) || '[]');

if (localStorage.getItem(LS_THEME) === 'light') {{
  document.body.classList.add('light');
}}
const syncThemeBtn = () => {{
  const isLight = document.body.classList.contains('light');
  document.getElementById('themeBtn').textContent = isLight ? '🌙 다크' : '☀️ 라이트';
}};
syncThemeBtn();
document.getElementById('themeBtn').addEventListener('click', () => {{
  document.body.classList.toggle('light');
  localStorage.setItem(LS_THEME, document.body.classList.contains('light') ? 'light' : 'dark');
  syncThemeBtn();
}});

const CONDS = [
  ['all', '전체 조건'],
  ['top', 'S·A급 꿀과목'],
  ['nocons', '🛡 단점·주의 없음'],
  ['hascons', '⚠ 단점·주의 모아보기', 'warn-chip'],
  ['noexam', '시험 없음(0%)'],
  ['noteam', '팀플 없음'],
  ['nopres', '발표 없음'],
  ['elearn', '이러닝/비대면'],
  ['rated', '⭐ 에타 평점'],
  ['reviews', '💬 다각도 후기'],
  ['saved', '♥ 찜한 과목']
];

const esc = (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const courseKey = (c) => `${{String(c.name || '').replace(/\\s+/g,'')}}|${{c.credit || 0}}`;
const courseCat = (c) => c.category || (/기초|심화|소양|교양|교필|교선|창의|융합/.test((c.kind||'') + (c.dept||'')) ? '교양' : (/전필|전선|전기|전공|전탐/.test(c.kind||'') ? '전공' : '기타'));
const courseGrade = (c) => c.gradeScale || 'ABCD';
const isSportsCourse = (c) => {{
  const n = String(c.name || '');
  if (!n || /바이오헬스|머신러닝|딥러닝|대학생활지도/.test(n)) return false;
  return /(?:구기스포츠|라켓스포츠|레저스포츠|수상스키|스키|스노우|스케이트|빙상|농구|배구|축구|야구|풋살|테니스|스쿼시|배드민턴|탁구|볼링|수영|요가|필라테스|클라이밍|헬스앤휘트니스|휘트니스|웨이트|조깅|트레이닝|골프(?!산업론|심리학|학개론|규칙|이벤트|분석장비|스윙분석)|운동과다이어트|등산및캠핑|호신술|무도\\d*|태권도|유도|검도|체력육성|실전골프|숏게임)/.test(n);
}};
const fmtRate = (v, explicit) => (v !== null && v !== undefined) ? `${{v}}%` : (explicit ? '0%' : '-');

const negStripRe = /(?:안\\s*빡\\S*|빡세지\\s*않\\S*|안\\s*어렵\\S*|어렵지\\s*않\\S*|힘들지\\s*않\\S*|과제.{0,3}없\\S*|팀플.{0,3}없\\S*|조모임.{0,3}없\\S*|발표.{0,3}없\\S*|시험.{0,3}없\\S*|퀴즈.{0,3}없\\S*|부담.{0,3}(?:없|적)\\S*)/g;
const critRe = /최악|아깝|말릴|도망|거르|거름|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡세|빡셈|깐깐|어렵|어려웠|과제.{0,6}많|매주\\s*과제|밤샘|밤을.{0,4}샜|팀플.{0,6}많|발표.{0,6}많|매일\\s*발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜게|성적.{0,5}짜|학점.{0,5}짜/;
const tipRe = /소감문|감상문|보고서|레포트|현장\\s*(?:답사|실습)|체험|외부\\s*특강|직접\\s*(?:구해|호명)|출결|전자출결|교재|원서|노트북|준비물|재료비|영어|암기|호불호|절대평가|일찍\\s*끝|예습|면담|상담|인턴|발표|ppt|피피티/i;

function classifyReviewAngle(text) {{
  const cleaned = String(text || '').replace(negStripRe, ' ');
  if (critRe.test(cleaned)) return 'crit';
  if (tipRe.test(cleaned)) return 'tip';
  return 'pos';
}}

function gatherCourseCons(item) {{
  const c = item.rep || item;
  const best = item.bestRated;
  const low = item.lowestRated;
  const extraCons = (c.cons || []).filter(x => !/^(?:팀플\\/조별활동\\s*있음|발표\\s*포함)$/.test(String(x).trim()));
  const out = [...extraCons];
  if (low && best && best.etRating >= 3.8 && low.etRating <= 2.9) {{
    out.unshift(`교수 편차 큼 (최고 ${{best.prof||'미상'}} ⭐${{best.etRating}} ↔ ${{low.prof||'미상'}} ⭐${{low.etRating}})`);
  }}
  if (Array.isArray(item.secs) && item.secs.some(s => (s.etReviews || []).some(r => classifyReviewAngle(r) === 'crit')) && !out.some(x => /에타|부담|비추/.test(x))) {{
    out.push('일부 분반 에타 주의 후기');
  }}
  if (c.hasTeamProject && !out.some(x => /팀플|조모임/.test(x))) out.push('팀플 있음');
  if (c.hasPresentation && !out.some(x => /발표|PPT/i.test(x))) out.push('발표 포함');
  return [...new Set(out)];
}}

function collectMultiAngleReviews(item) {{
  const secs = item.secs || [item.rep || item];
  const seen = new Set();
  const pos = [], crit = [], tip = [];
  const sortedSecs = [...secs].sort((a, b) => ((a.etRating ?? 99) - (b.etRating ?? 99)));
  for (const s of sortedSecs) {{
    for (const raw of (s.etReviews || [])) {{
      const t = String(raw || '').trim();
      if (!t || seen.has(t)) continue;
      seen.add(t);
      const entry = {{ text: t, prof: s.prof || '', rating: s.etRating }};
      const angle = classifyReviewAngle(t);
      if (angle === 'crit') crit.push(entry);
      else if (angle === 'tip') tip.push(entry);
      else pos.push(entry);
    }}
  }}
  return {{ pos, crit, tip, total: seen.size }};
}}

if (location.protocol === 'file:') document.getElementById('homeLink').style.display = 'none';
const updateMetaLine = () => {{
  document.getElementById('metaLine').textContent =
    `분석 모델: ${{DATA.model || '규칙 기반'}} · 총 ${{DATA.count}}분반${{DATA.etCount ? ` · 에타 평점 ${{DATA.etCount}}건 반영` : ''}} · 생성: ${{(DATA.generatedAt||'').slice(0,16).replace('T',' ')}}`;
}};
updateMetaLine();

function applyFreshData(fresh) {{
  if (!fresh || !Array.isArray(fresh.courses)) return;
  DATA.courses = fresh.courses;
  DATA.count = fresh.count;
  DATA.etCount = fresh.etCount;
  DATA.model = fresh.model;
  DATA.generatedAt = fresh.generatedAt;
  DATA.analyzing = fresh.analyzing;
  DATA.aiDone = fresh.aiDone;
  updateMetaLine();
  renderCatTabs();
  rebuildSelects();
  render();
  const b = document.getElementById('aiBanner');
  if (!DATA.analyzing) b.style.display = 'none';
}}

if (DATA.analyzing && location.protocol.startsWith('http')) {{
  const b = document.getElementById('aiBanner');
  let latestFresh = null;
  const drawBanner = (analyzing, done, total, readyToApply) => {{
    b.style.display = 'flex';
    b.style.justifyContent = 'space-between';
    b.style.alignItems = 'center';
    b.style.gap = '10px';
    b.style.flexWrap = 'wrap';
    const msg = analyzing
      ? `🤖 로컬 AI가 강의계획서+에타 수강평을 정밀 분석 중입니다 (${{done || 0}}/${{total}} 완료 · 검색/필터는 방해 없이 그대로 이용하세요)`
      : `✅ 최신 AI·에타 강의평 분석이 완료되었습니다 (${{total}}건)`;
    b.innerHTML = `<span>${{msg}}</span>` + (readyToApply
      ? `<button type="button" id="applyFreshBtn" style="background:var(--accent);color:#06281a;border:0;border-radius:8px;padding:6px 13px;font-weight:800;cursor:pointer;font-size:12.5px">🔄 최신 결과 적용</button>`
      : '');
    const btn = document.getElementById('applyFreshBtn');
    if (btn && latestFresh) btn.onclick = () => applyFreshData(latestFresh);
  }};
  drawBanner(true, DATA.aiDone || 0, DATA.count, false);
  const poll = async () => {{
    try {{
      const res = await fetch('data/honey_courses.json?_=' + Date.now(), {{ cache: 'no-store' }});
      if (res.ok) {{
        const fresh = await res.json();
        if (fresh && Array.isArray(fresh.courses)) {{
          latestFresh = fresh;
          drawBanner(Boolean(fresh.analyzing), fresh.aiDone || 0, fresh.count, true);
          if (!fresh.analyzing) return;
        }}
      }}
    }} catch {{}}
    setTimeout(poll, 15000);
  }};
  setTimeout(poll, 15000);
}}

function renderKpiDeck() {{
  const base = DATA.courses.filter(c => cat === 'all' || courseCat(c) === cat);
  const topN = base.filter(c => c.honeyScore >= 65).length;
  const noConsN = base.filter(c => gatherCourseCons({{rep:c}}).length === 0).length;
  const hasConsN = base.filter(c => gatherCourseCons({{rep:c}}).length > 0).length;
  const revN = base.filter(c => (c.etReviews || []).length > 0).length;
  const savedN = DATA.courses.filter(c => savedSet.has(courseKey(c))).length;
  const pills = [
    ['all', '📚 현재 범위', `${{base.length.toLocaleString('ko-KR')}}분반`, ''],
    ['top', '🍯 S·A급 추천', `${{topN.toLocaleString('ko-KR')}}건`, 'good'],
    ['nocons', '🛡 단점 없음', `${{noConsN.toLocaleString('ko-KR')}}건`, 'good'],
    ['hascons', '⚠ 단점·주의 있음', `${{hasConsN.toLocaleString('ko-KR')}}건`, 'warn'],
    ['reviews', '💬 에타 후기 연동', `${{revN.toLocaleString('ko-KR')}}건`, ''],
    ['saved', '♥ 내 찜 목록', `${{savedN.toLocaleString('ko-KR')}}개`, '']
  ];
  document.getElementById('kpiDeck').innerHTML = pills.map(([k, lbl, val, cls]) =>
    `<button type="button" class="kpi ${{cls}} ${{cond===k?'on':''}}" onclick="cond='${{k}}';renderChips();render();"><div class="kpi-lbl">${{lbl}}</div><div class="kpi-val">${{val}}</div></button>`
  ).join('');
}}

function renderCatTabs() {{
  const counts = {{ all: DATA.courses.length, '교양': 0, '전공': 0, '기타': 0 }};
  for (const c of DATA.courses) counts[courseCat(c)] = (counts[courseCat(c)] || 0) + 1;
  const tabs = [['all','전체'], ['교양','교양'], ['전공','전공'], ['기타','일선·기타']];
  document.getElementById('catTabs').innerHTML = tabs.map(([k, l]) =>
    `<button class="cat ${{cat===k?'on':''}}" onclick="setCat('${{k}}')">${{l}} (${{counts[k]||0}})</button>`
  ).join('');
}}

function setCat(next) {{
  cat = next; deptVal = 'all'; kindVal = 'all';
  renderCatTabs(); rebuildSelects(); render();
}}

function rebuildSelects() {{
  const inCat = DATA.courses.filter(c => cat === 'all' || courseCat(c) === cat);
  const deptMap = new Map();
  const kindMap = new Map();
  for (const c of inCat) {{
    const d = (c.dept || '미분류').trim();
    deptMap.set(d, (deptMap.get(d) || 0) + 1);
    const k = (c.kind || '기타').trim();
    kindMap.set(k, (kindMap.get(k) || 0) + 1);
  }}
  const depts = [...deptMap.entries()].sort((a, b) => a[0].localeCompare(b[0], 'ko'));
  const kinds = [...kindMap.entries()].sort((a, b) => b[1] - a[1]);

  const dSel = document.getElementById('deptSelect');
  dSel.innerHTML = `<option value="all">학과/학부 전체 (${{depts.length}}개)</option>` +
    depts.map(([d, n]) => `<option value="${{esc(d)}}">${{esc(d)}} (${{n}})</option>`).join('');
  dSel.value = deptMap.has(deptVal) ? deptVal : 'all';
  deptVal = dSel.value;

  const kSel = document.getElementById('kindSelect');
  kSel.innerHTML = `<option value="all">이수구분 전체</option>` +
    kinds.map(([k, n]) => `<option value="${{esc(k)}}">${{esc(k)}} (${{n}})</option>`).join('');
  kSel.value = kindMap.has(kindVal) ? kindVal : 'all';
  kindVal = kSel.value;

  const topDepts = [...deptMap.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12);
  const box = document.getElementById('deptChips');
  box.innerHTML = topDepts.length > 1
    ? `<span class="lbl">학과 빠른 선택:</span>` + topDepts.map(([d, n]) =>
        `<button class="dchip ${{deptVal===d?'on':''}}" onclick="pickDept(this.dataset.d)" data-d="${{esc(d)}}">${{esc(d)}} (${{n}})</button>`
      ).join('')
    : '';
}}

function pickDept(d) {{
  deptVal = deptVal === d ? 'all' : d;
  document.getElementById('deptSelect').value = deptVal;
  rebuildSelects();
  render();
}}

function renderChips() {{
  document.getElementById('chips').innerHTML = CONDS.map(([k, l, extraCls]) =>
    `<button class="chip ${{extraCls||''}} ${{cond===k?'on':''}}" onclick="cond='${{k}}';renderChips();render();">${{l}}</button>`
  ).join('');
}}

function resetFilters() {{
  cat = 'all'; deptVal = 'all'; kindVal = 'all'; gradeVal = 'all'; cond = 'all';
  document.getElementById('q').value = '';
  document.getElementById('searchWrap').classList.remove('has-val');
  document.getElementById('gradeSelect').value = 'all';
  document.getElementById('excludeSports').checked = false;
  renderCatTabs(); rebuildSelects(); renderChips(); render();
}}

function matches(c) {{
  if (document.getElementById('excludeSports').checked && isSportsCourse(c)) return false;
  if (cat !== 'all' && courseCat(c) !== cat) return false;
  const d = (c.dept || '미분류').trim();
  if (deptVal !== 'all' && d !== deptVal) return false;
  const k = (c.kind || '기타').trim();
  if (kindVal !== 'all' && k !== kindVal) return false;
  if (gradeVal !== 'all' && courseGrade(c) !== gradeVal) return false;
  const q = document.getElementById('q').value.trim().toLowerCase();
  if (q && !`${{c.name}} ${{c.prof}} ${{c.dept}} ${{c.kind}} ${{c.time}} ${{c.oneLine}} ${{(c.cons||[]).join(' ')}} ${{(c.etReviews || []).join(' ')}}`.toLowerCase().includes(q)) return false;
  if (cond === 'top') return c.honeyScore >= 65;
  if (cond === 'nocons') return gatherCourseCons({{rep:c}}).length === 0;
  if (cond === 'hascons') return gatherCourseCons({{rep:c}}).length > 0;
  if (cond === 'noexam') return (c.hasExplicitExam !== false) && (c.examTotal || 0) === 0;
  if (cond === 'noteam') return !c.hasTeamProject;
  if (cond === 'nopres') return !c.hasPresentation;
  if (cond === 'elearn') return c.mode === 'elearn' || /이러닝/.test(c.method || '');
  if (cond === 'rated') return (c.etRating != null) || ((c.etReviews || []).length > 0) || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  if (cond === 'reviews') return (c.etReviews || []).length > 0;
  if (cond === 'saved') return savedSet.has(courseKey(c));
  return true;
}}

function groupRows(list) {{
  const map = new Map();
  for (const c of list) {{
    const key = courseKey(c);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(c);
  }}
  return [...map.values()].map((secs) => {{
    const sorted = [...secs].sort((a, b) =>
      ((b.etRating ?? -1) - (a.etRating ?? -1)) ||
      (b.honeyScore - a.honeyScore) ||
      String(a.bunban || '').localeCompare(String(b.bunban || ''))
    );
    const rep = sorted[0];
    const withRules = sorted.find(x => x.rules || x.desc) || rep;
    const profs = [...new Set(sorted.map(x => x.prof).filter(Boolean))];
    const depts = [...new Set(sorted.map(x => x.dept).filter(Boolean))];
    const kinds = [...new Set(sorted.map(x => x.kind).filter(Boolean))];
    const hasEval = x => x.etRating != null || (x.etReviews || []).length > 0 || Object.keys(x.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
    const ratedSecs = sorted.filter(hasEval).sort((a, b) =>
      ((b.etRating ?? -1) - (a.etRating ?? -1)) ||
      ((b.etReviews || []).length - (a.etReviews || []).length)
    );
    const ratedWithNum = ratedSecs.filter(x => x.etRating != null && x.etRating > 0);
    const lowestRated = ratedWithNum.length > 1 ? ratedWithNum[ratedWithNum.length - 1] : null;
    return {{ key: courseKey(rep), rep, secs: sorted, withRules, profs, depts, kinds, bestRated: ratedSecs[0] || null, lowestRated }};
  }});
}}

function sortGroups(groups, mode) {{
  return groups.sort((A, B) => {{
    const a = A.rep, b = B.rep;
    if (mode === 'et') {{
      const ar = A.bestRated?.etRating ?? a.etRating ?? -1;
      const br = B.bestRated?.etRating ?? b.etRating ?? -1;
      const ac = collectMultiAngleReviews(A).total;
      const bc = collectMultiAngleReviews(B).total;
      return (br - ar) || (bc - ac) || (b.honeyScore - a.honeyScore);
    }}
    if (mode === 'lowcons') {{
      return (gatherCourseCons(A).length - gatherCourseCons(B).length) || (b.honeyScore - a.honeyScore);
    }}
    if (mode === 'exam') return (a.examTotal - b.examTotal) || (b.honeyScore - a.honeyScore);
    if (mode === 'name') return a.name.localeCompare(b.name, 'ko');
    return (b.honeyScore - a.honeyScore) || ((b.etRating ?? -1) - (a.etRating ?? -1)) || (a.examTotal - b.examTotal);
  }});
}}

let currentItems = [];
let itemByKey = new Map();
let renderedCount = 0;
const BATCH_SIZE = 90;

function renderCardHtml(item) {{
  const {{ key, rep: c, secs, withRules, profs, depts, kinds, bestRated, lowestRated }} = item;
  const tierCls = c.honeyTier.startsWith('A') ? 'A' : (c.honeyTier.startsWith('B') ? 'B' : (c.honeyTier.startsWith('C') ? 'C' : ''));
  const r = c.rates || {{}};
  const rExam = (Number(r.examMid)||0) + (Number(r.examFinal)||0);
  const rTask = Number(r.task)||0;
  const rAtt = Number(r.attend)||0;
  const rEtc = (Number(r.prac)||0) + (Number(r.discuss)||0) + (Number(r.etc)||0);
  const rTot = Math.max(100, rExam + rTask + rAtt + rEtc);
  const barHtml = (rExam + rTask + rAtt + rEtc) > 0 ? `<div class="rate-bar" title="시험·과제·출석·기타 비율">${{rExam ? `<i class="rb-exam" style="width:${{(rExam*100/rTot).toFixed(1)}}%"></i>` : ''}}${{rTask ? `<i class="rb-task" style="width:${{(rTask*100/rTot).toFixed(1)}}%"></i>` : ''}}${{rAtt ? `<i class="rb-att" style="width:${{(rAtt*100/rTot).toFixed(1)}}%"></i>` : ''}}${{rEtc ? `<i class="rb-etc" style="width:${{(rEtc*100/rTot).toFixed(1)}}%"></i>` : ''}}</div>` : '';
  const explicit = c.hasExplicitExam !== false;
  const cc = courseCat(c);
  const ccCls = cc === '교양' ? 'lib' : (cc === '전공' ? 'maj' : 'etc');
  const gs = courseGrade(c);
  const gsCls = gs === 'P/NP' ? 'pnp' : 'abcd';
  const gsLabel = gs === 'P/NP' ? 'P/NP' : 'ABCD 학점';
  const multi = secs.length > 1;
  const profText = profs.length > 2 ? `${{profs.slice(0,2).join(', ')}} 외 ${{profs.length - 2}}명` : (profs.join(', ') || '교수미상');
  const deptText = depts.length > 2 ? `${{depts[0]}} 외 ${{depts.length - 1}}개 학과` : (depts.join(', ') || '미분류');
  const kindText = kinds.join('/') || c.kind || '기타';
  const titleSub = multi
    ? `<span class="sec-pill">${{secs.length}}분반${{profs.length > 1 ? ' · 교수 ' + profs.length + '명' : ''}}</span>`
    : (c.bunban ? `<small style="color:var(--muted);font-weight:500">(${{esc(c.bunban)}})</small>` : '');

  const conItems = gatherCourseCons(item);
  const angles = collectMultiAngleReviews(item);
  const etMetaObj = (bestRated?.etMeta && Object.keys(bestRated.etMeta).length ? bestRated.etMeta : c.etMeta) || {{}};
  const etMetaText = Object.entries(etMetaObj).filter(([k, v]) => k !== 'origin' && v).map(([k, v]) => `${{k}}:${{v}}`).join(' · ');
  const etTag = bestRated
    ? `<span class="cattag et">${{bestRated.etRating != null ? '⭐ 에타 ' + bestRated.etRating : '💬 후기 ' + angles.total + '건'}}${{multi && bestRated.prof ? ' · ' + esc(bestRated.prof) : ''}}</span>`
    : '';
  const warnBadge = conItems.length ? `<span class="cattag warn-pill">⚠ 주의 ${{conItems.length}}</span>` : '';

  const conBox = conItems.length
    ? `<div class="con-box"><strong>⚠ 단점 · 수강 전 주의</strong><div class="con-tags">${{conItems.map(x => `<span class="ctag">${{esc(x)}}</span>`).join('')}}</div></div>`
    : '';

  const extraPros = (c.pros || []).filter(p => !/^(?:팀플|발표)\\s*없음$/.test(String(p).trim()));

  const etParts = [];
  if (bestRated || angles.total > 0 || etMetaText) {{
    const splitDiff = (lowestRated && bestRated && bestRated.etRating - lowestRated.etRating >= 0.7)
      ? `<span class="et-split-pill">교수격차 ⭐${{bestRated.etRating}} ↔ ⭐${{lowestRated.etRating}}</span>`
      : '';
    etParts.push(`<div class="et-head"><span>📊 에브리타임 다각도 평가 (후기 ${{angles.total}}건${{etMetaText ? ' · ' + esc(etMetaText) : ''}})</span>${{splitDiff}}</div>`);
  }}
  if (angles.crit.length) {{
    etParts.push(`<div class="et-angle et-warn-row"><b>👎 단점 · 경고</b> "${{esc(angles.crit[0].text.slice(0, 125))}}"${{angles.crit[0].prof ? ` <small style="opacity:.8">(${{esc(angles.crit[0].prof)}})</small>` : ''}}</div>`);
  }}
  if (angles.tip.length) {{
    etParts.push(`<div class="et-angle et-tip-row"><b>📌 조건 · 현실 팁</b> "${{esc(angles.tip[0].text.slice(0, 120))}}"</div>`);
  }}
  if (angles.pos.length) {{
    etParts.push(`<div class="et-angle et-pos-row"><b>👍 호평</b> "${{esc(angles.pos[0].text.slice(0, 120))}}"</div>`);
  }}
  if (lowestRated && bestRated && lowestRated.prof !== bestRated.prof && (bestRated.etRating - lowestRated.etRating) >= 0.4) {{
    etParts.push(`<div class="et-prof-gap"><span>추천: <b>${{esc(bestRated.prof||'미상')}}</b> ⭐${{bestRated.etRating}}</span><span>주의: <b>${{esc(lowestRated.prof||'미상')}}</b> ⭐${{lowestRated.etRating}}</span></div>`);
  }}
  const etBox = etParts.length ? `<div class="et-box">${{etParts.join('')}}</div>` : '';
  const etSearchUrl = `https://everytime.kr/lecture/search?keyword=${{encodeURIComponent(c.name || '')}}`;
  const isSaved = savedSet.has(key);
  const isCmp = compareIds.includes(key);

  return `<div class="card ${{conItems.length ? 'has-cons' : ''}}">
    <div class="head">
      <div>
        <div class="title" onclick="openDetail('${{esc(key)}}')">${{esc(c.name)}} ${{titleSub}}</div>
        <div class="meta">
          <span class="cattag ${{ccCls}}">${{cc}}</span><span class="cattag ${{gsCls}}">${{gsLabel}}</span>${{etTag}}${{warnBadge}}${{esc(deptText)}} · ${{esc(kindText)}} · ${{c.credit || 0}}학점 · ${{esc(profText)}}
          ${{!multi && c.time ? `<br>🕒 ${{esc(c.time)}}` : ''}}
        </div>
      </div>
      <div class="score-box ${{tierCls || 'S'}}">
        <div class="score ${{tierCls}}">${{c.honeyScore}}</div>
        <span class="tier ${{tierCls}}">${{esc(c.honeyTier)}}</span>
      </div>
    </div>
    ${{conBox}}
    <div class="rates-wrap">
      ${{barHtml}}
      <div class="rates">
        <span>중간 ${{fmtRate(r.examMid, explicit)}}</span><span>기말 ${{fmtRate(r.examFinal, explicit)}}</span>
        <span>출석 ${{fmtRate(r.attend, explicit)}}</span><span>과제 ${{fmtRate(r.task, explicit)}}</span>
        ${{(r.prac||0)?`<span>실습 ${{r.prac}}%</span>`:''}}
        ${{(r.discuss||0)?`<span>토론 ${{r.discuss}}%</span>`:''}}
        ${{!explicit ? `<span style="color:#fbbf24">· 비율 일부 미표기(합계 ${{c.rateSum ?? 0}}%)</span>` : ''}}
      </div>
    </div>
    <div class="badges">
      <span class="b ${{c.hasTeamProject?'no':'ok'}}">${{c.hasTeamProject?'⚠ 팀플 있음':'✓ 팀플 없음'}}</span>
      <span class="b ${{c.hasPresentation?'no':'ok'}}">${{c.hasPresentation?'🎤 발표 있음':'✓ 발표 없음'}}</span>
      ${{extraPros.slice(0, 3).map(p=>`<span class="b ok">${{esc(p)}}</span>`).join('')}}
    </div>
    <p class="oneline">${{esc(c.oneLine)}}</p>
    ${{etBox}}
    <div class="card-foot">
      <div class="foot-left">
        <button type="button" class="act-btn ${{isSaved ? 'saved-on' : ''}}" onclick="toggleSave('${{esc(key)}}')">${{isSaved ? '♥ 찜됨' : '♡ 찜'}}</button>
        <button type="button" class="act-btn ${{isCmp ? 'cmp-on' : ''}}" onclick="toggleCompare('${{esc(key)}}')">${{isCmp ? '✓ 비교중' : '⚖ 비교'}}</button>
        <button type="button" class="act-btn detail-btn" onclick="openDetail('${{esc(key)}}')">🔍 상세·다각도 보기${{multi ? ' (' + secs.length + ')' : ''}}</button>
      </div>
      <a class="et-btn" href="${{etSearchUrl}}" target="_blank" rel="noopener">에타 ↗</a>
    </div>
  </div>`;
}}

function appendMoreCards() {{
  const g = document.getElementById('grid');
  const slice = currentItems.slice(renderedCount, renderedCount + BATCH_SIZE);
  if (slice.length) {{
    g.insertAdjacentHTML('beforeend', slice.map(renderCardHtml).join(''));
    renderedCount += slice.length;
  }}
  const rem = currentItems.length - renderedCount;
  const wrap = document.getElementById('loadMoreWrap');
  const btn = document.getElementById('loadMoreBtn');
  if (rem > 0) {{
    wrap.style.display = 'flex';
    btn.textContent = `더 보기 (남은 ${{rem.toLocaleString('ko-KR')}}개 과목)`;
  }} else {{
    wrap.style.display = 'none';
  }}
}}

function toggleSave(key) {{
  if (savedSet.has(key)) savedSet.delete(key);
  else savedSet.add(key);
  localStorage.setItem(LS_SAVED, JSON.stringify([...savedSet]));
  render();
}}

function toggleCompare(key) {{
  const idx = compareIds.indexOf(key);
  if (idx >= 0) compareIds.splice(idx, 1);
  else {{
    if (compareIds.length >= 3) compareIds.shift();
    compareIds.push(key);
  }}
  localStorage.setItem(LS_CMP, JSON.stringify(compareIds));
  renderCompareDock();
  render();
}}

function renderCompareDock() {{
  const dock = document.getElementById('compareDock');
  const pills = document.getElementById('cmpPills');
  const active = compareIds.map(k => itemByKey.get(k)).filter(Boolean);
  if (!active.length) {{
    dock.classList.remove('show');
    return;
  }}
  dock.classList.add('show');
  pills.innerHTML = `<span style="font-size:12px;font-weight:700;color:var(--muted)">비교 (${{active.length}}/3):</span>` +
    active.map(it => `<span class="cmp-chip">${{esc(it.rep.name)}} <button type="button" onclick="toggleCompare('${{esc(it.key)}}')">×</button></span>`).join('');
  document.getElementById('cmpGoBtn').textContent = active.length >= 2 ? `⚖️ ${{active.length}}과목 나란히 비교` : '1개 더 담아 비교';
}}

function openDetail(key) {{
  const item = itemByKey.get(key) || groupRows(DATA.courses.filter(c => courseKey(c) === key))[0];
  if (!item) return;
  const {{ rep: c, secs, withRules, profs, depts, kinds }} = item;
  const conItems = gatherCourseCons(item);
  const angles = collectMultiAngleReviews(item);
  const etSearchUrl = `https://everytime.kr/lecture/search?keyword=${{encodeURIComponent(c.name || '')}}`;
  const renderQuoteList = (arr, emptyMsg) => arr.length
    ? arr.map(e => `<div class="angle-quote">"${{esc(e.text)}}"${{e.prof || e.rating ? `<div style="margin-top:3px;font-size:11px;color:var(--muted)">— ${{esc(e.prof || '미상')}}${{e.rating != null ? ' · ⭐' + e.rating : ''}}</div>` : ''}}</div>`).join('')
    : `<div style="font-size:12px;color:var(--muted)">${{emptyMsg}}</div>`;

  const secRows = [...secs].sort((x, y) => ((y.etRating ?? -1) - (x.etRating ?? -1)) || (y.honeyScore - x.honeyScore))
    .map(s => `<li><span>${{s.term ? '[' + (s.year ? String(s.year).slice(-2) + '-' : '') + (s.term==='B01011'?'1학기':'2학기') + '] ' : ''}}<b>${{esc(s.bunban || '-')}}분반</b> · ${{esc(s.dept||'')}} · <b>${{esc(s.prof || '미상')}}</b>${{s.etRating != null ? ' · <span style="color:#fbbf24">⭐' + s.etRating + '</span>' : ''}}${{(s.etReviews||[]).length ? ' · 💬' + s.etReviews.length : ''}}${{s.time ? ' · ' + esc(s.time) : ''}}</span><b style="color:var(--accent-txt);flex:none">${{s.honeyScore}}점 (${{esc(s.honeyTier)}})</b></li>`).join('');

  document.getElementById('detailBody').innerHTML = `
    <div class="modal-head">
      <div>
        <div style="font-size:20px;font-weight:800;letter-spacing:-0.02em">${{esc(c.name)}} <span class="sec-pill">${{secs.length}}분반</span></div>
        <div class="meta">${{esc(depts.join(', '))}} · ${{esc(kinds.join('/'))}} · ${{c.credit||0}}학점 · ${{esc(courseGrade(c))}} · 교수: ${{esc(profs.join(', ')||'미상')}}</div>
        <div style="display:flex;gap:7px;flex-wrap:wrap;margin-top:10px">
          <button type="button" class="act-btn ${{savedSet.has(key)?'saved-on':''}}" onclick="toggleSave('${{esc(key)}}');openDetail('${{esc(key)}}')">${{savedSet.has(key)?'♥ 찜됨':'♡ 찜하기'}}</button>
          <button type="button" class="act-btn ${{compareIds.includes(key)?'cmp-on':''}}" onclick="toggleCompare('${{esc(key)}}');openDetail('${{esc(key)}}')">${{compareIds.includes(key)?'✓ 비교 담김':'⚖ 비교 담기'}}</button>
          <a class="et-btn" href="${{etSearchUrl}}" target="_blank" rel="noopener">에타에서 전체 보기 ↗</a>
        </div>
      </div>
      <div style="display:flex;align-items:center;gap:10px">
        <div class="score-box ${{c.honeyTier.startsWith('A')?'A':(c.honeyTier.startsWith('B')?'B':(c.honeyTier.startsWith('C')?'C':'S'))}}">
          <div class="score">${{c.honeyScore}}</div>
          <span class="tier">${{esc(c.honeyTier)}}</span>
        </div>
        <button type="button" class="modal-close" onclick="closeModals()">✕</button>
      </div>
    </div>
    ${{conItems.length ? `<div class="con-box"><strong>⚠ 수강 전 반드시 확인할 단점 · 주의사항</strong><div class="con-tags">${{conItems.map(x => `<span class="ctag">${{esc(x)}}</span>`).join('')}}</div></div>` : `<div class="et-angle et-pos-row"><b>🛡 특이 단점 없음</b> 현재 수집된 기준에서 뚜렷한 위험·부담 요소가 적습니다.</div>`}}
    <div class="modal-sec">
      <h3>💬 에브리타임 다각도 리뷰 (${{angles.total}}건 교차 분석)</h3>
      <div class="angle-grid">
        <div class="angle-col warn"><b style="color:var(--danger-txt);font-size:12.5px">👎 단점 · 경고 (${{angles.crit.length}})</b>${{renderQuoteList(angles.crit, '수집된 비판 후기 없음')}}</div>
        <div class="angle-col tip"><b style="color:#fbbf24;font-size:12.5px">📌 현실 조건 · 팁 (${{angles.tip.length}})</b>${{renderQuoteList(angles.tip, '추가 조건 팁 없음')}}</div>
        <div class="angle-col pos"><b style="color:var(--accent-txt);font-size:12.5px">👍 호평 · 추천 (${{angles.pos.length}})</b>${{renderQuoteList(angles.pos, '수집된 호평 후기 없음')}}</div>
      </div>
    </div>
    <div class="modal-sec">
      <h3>👨‍🏫 전체 분반 · 교수별 비교 (${{secs.length}}건)</h3>
      <ul class="sec-list" style="max-height:240px">${{secRows}}</ul>
    </div>
    <div class="modal-sec">
      <h3>📄 강의계획서 핵심 요약 · 원문</h3>
      <p class="oneline" style="margin-bottom:8px">${{esc(c.oneLine)}}</p>
      <div style="white-space:pre-line;font-size:12.5px;color:var(--muted);line-height:1.6">${{esc(((withRules.rules || '') + (withRules.desc ? '\\n\\n' + withRules.desc : '')).trim() || '상세 강의개요 미제공')}}</div>
    </div>`;
  document.getElementById('detailModal').classList.add('open');
  document.body.classList.add('modal-open');
}}

function openCompareModal() {{
  const items = compareIds.map(k => itemByKey.get(k)).filter(Boolean);
  if (!items.length) return;
  document.getElementById('compareBody').innerHTML = `
    <div class="modal-head">
      <div>
        <div style="font-size:19px;font-weight:800">⚖️ 선택 과목 나란히 비교 (${{items.length}}과목)</div>
        <div class="meta">단점·시험 비중·에타 별점과 실제 후기를 한 화면에서 바로 비교하세요.</div>
      </div>
      <button type="button" class="modal-close" onclick="closeModals()">✕</button>
    </div>
    <div class="cmp-grid">${{items.map(it => {{
      const c = it.rep;
      const cons = gatherCourseCons(it);
      const angles = collectMultiAngleReviews(it);
      return `<div class="cmp-card">
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
          <div><div style="font-weight:800;font-size:15px">${{esc(c.name)}}</div><div class="meta">${{esc(it.profs.join(', ')||'미상')}} · ${{c.credit||0}}학점</div></div>
          <div class="score-box" style="min-width:60px;padding:5px 7px"><div class="score" style="font-size:20px">${{c.honeyScore}}</div></div>
        </div>
        <div class="cmp-row"><span>에타 별점</span><b>${{it.bestRated?.etRating != null ? '⭐ ' + it.bestRated.etRating : '미연동'}}</b></div>
        <div class="cmp-row"><span>시험 합계</span><b>${{c.hasExplicitExam===false ? '일부 미표기' : (c.examTotal||0) + '%'}}</b></div>
        <div class="cmp-row"><span>팀플 / 발표</span><b>${{c.hasTeamProject?'있음':'없음'}} / ${{c.hasPresentation?'있음':'없음'}}</b></div>
        <div class="con-box" style="padding:8px 10px"><strong>⚠ 단점</strong>${{cons.length ? cons.map(esc).join(' · ') : '특이 단점 없음'}}</div>
        ${{angles.crit.length ? `<div class="et-angle et-warn-row"><b>👎 주의:</b> "${{esc(angles.crit[0].text.slice(0,95))}}"</div>` : ''}}
        ${{angles.pos.length ? `<div class="et-angle et-pos-row"><b>👍 호평:</b> "${{esc(angles.pos[0].text.slice(0,95))}}"</div>` : ''}}
      </div>`;
    }}).join('')}}</div>`;
  document.getElementById('compareModal').classList.add('open');
  document.body.classList.add('modal-open');
}}

function closeModals() {{
  document.getElementById('detailModal').classList.remove('open');
  document.getElementById('compareModal').classList.remove('open');
  document.body.classList.remove('modal-open');
}}

function render() {{
  renderKpiDeck();
  const mode = document.getElementById('sort').value;
  const grouped = document.getElementById('groupSame').checked;
  const filtered = DATA.courses.filter(matches);
  const hasEval = c => c.etRating != null || (c.etReviews || []).length > 0 || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  currentItems = grouped
    ? sortGroups(groupRows(filtered), mode)
    : sortGroups(filtered.map(c => ({{ key: courseKey(c), rep: c, secs: [c], withRules: c, profs: c.prof ? [c.prof] : [], depts: c.dept ? [c.dept] : [], kinds: c.kind ? [c.kind] : [], bestRated: hasEval(c) ? c : null, lowestRated: null }})), mode);
  itemByKey = new Map(currentItems.map(it => [it.key, it]));
  renderedCount = 0;

  document.getElementById('shownCount').textContent = grouped
    ? `표시 중: ${{currentItems.length.toLocaleString('ko-KR')}}개 과목 (총 ${{filtered.length.toLocaleString('ko-KR')}}분반)`
    : `표시 중: ${{filtered.length.toLocaleString('ko-KR')}}개 분반`;
  const hasFilter = cat !== 'all' || deptVal !== 'all' || kindVal !== 'all' || gradeVal !== 'all' || cond !== 'all' || document.getElementById('excludeSports').checked || document.getElementById('q').value.trim() !== '';
  document.getElementById('resetBtn').style.display = hasFilter ? 'inline' : 'none';

  const g = document.getElementById('grid');
  g.innerHTML = '';
  if (!currentItems.length) {{
    g.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:42px 20px;color:var(--muted);background:var(--glass);border-radius:22px;border:1px solid var(--line)">조건에 맞는 과목이 없습니다. 상단 필터를 변경해 보세요.</div>';
    document.getElementById('loadMoreWrap').style.display = 'none';
    renderCompareDock();
    return;
  }}
  appendMoreCards();
  renderCompareDock();
}}

document.getElementById('loadMoreBtn').addEventListener('click', appendMoreCards);
if ('IntersectionObserver' in window) {{
  new IntersectionObserver((entries) => {{
    if (entries[0]?.isIntersecting && renderedCount < currentItems.length) appendMoreCards();
  }}, {{ rootMargin: '320px' }}).observe(document.getElementById('loadMoreWrap'));
}}
const qInput = document.getElementById('q');
qInput.addEventListener('input', () => {{
  document.getElementById('searchWrap').classList.toggle('has-val', qInput.value.trim().length > 0);
  render();
}});
document.getElementById('qClear').addEventListener('click', () => {{
  qInput.value = '';
  document.getElementById('searchWrap').classList.remove('has-val');
  qInput.focus();
  render();
}});
document.getElementById('deptSelect').addEventListener('change', (e) => {{ deptVal = e.target.value; rebuildSelects(); render(); }});
document.getElementById('kindSelect').addEventListener('change', (e) => {{ kindVal = e.target.value; render(); }});
document.getElementById('gradeSelect').addEventListener('change', (e) => {{ gradeVal = e.target.value; render(); }});
document.getElementById('excludeSports').addEventListener('change', render);
document.getElementById('groupSame').addEventListener('change', render);
document.getElementById('sort').addEventListener('change', render);
document.getElementById('cmpGoBtn').addEventListener('click', openCompareModal);
document.getElementById('cmpClearBtn').addEventListener('click', () => {{
  compareIds = [];
  localStorage.setItem(LS_CMP, '[]');
  renderCompareDock();
  render();
}});
document.getElementById('detailModal').addEventListener('click', (e) => {{ if (e.target.id === 'detailModal') closeModals(); }});
document.getElementById('compareModal').addEventListener('click', (e) => {{ if (e.target.id === 'compareModal') closeModals(); }});
document.getElementById('topBtn').addEventListener('click', () => window.scrollTo({{ top: 0, behavior: 'smooth' }}));
window.addEventListener('scroll', () => {{
  document.getElementById('topBtn').classList.toggle('show', window.scrollY > 420);
}}, {{ passive: true }});
window.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape') closeModals();
  if (e.key === '/' && document.activeElement !== qInput && !['INPUT','SELECT','TEXTAREA'].includes(document.activeElement?.tagName)) {{
    e.preventDefault();
    qInput.focus();
  }}
}});

renderCatTabs(); rebuildSelects(); renderChips(); render();
</script>
</body>
</html>"""
    _atomic_write(out_path, doc)


_PURE_POS_CON_RE = re.compile(r'^(?:학점\s*잘\s*줌|성적\s*잘\s*줌|꿀과목|꿀강|팀플\s*없음|발표\s*없음)$')


def _clean_cons(cons: list) -> list[str]:
    return [str(c).strip() for c in cons if c and not _PURE_POS_CON_RE.match(str(c).strip())]


def apply_everytime_evaluation(score: int, analysis: dict, rev: dict | None) -> tuple[int, dict]:
    """에브리타임 별점 + 평가항목(과제·조모임·성적·시험) + 실제 수강평 내용을 점수/태그에 반영"""
    if not rev:
        return score, analysis
    adj = 0
    out = dict(analysis)
    pros = list(out.get('pros') or [])
    cons = list(out.get('cons') or [])
    et_rating = rev.get('rating')
    if et_rating is not None and float(et_rating) <= 0:
        et_rating = None
    details = rev.get('details') or {}
    reviews = [str(r) for r in (rev.get('reviews') or []) if r]
    joined = ' '.join(reviews)

    score_cap = 100
    rev_count = len(reviews)
    if et_rating is not None:
        r_val = float(et_rating)
        if r_val >= 4.5:
            adj += 6 if rev_count >= 2 else 3
        elif r_val >= 4.2:
            adj += 4 if rev_count >= 2 else 2
        elif r_val >= 3.8:
            adj += 2 if rev_count >= 2 else 1
        elif r_val <= 1.5:
            adj -= 28
            score_cap = min(score_cap, 47)
        elif r_val <= 2.2:
            adj -= 20
            score_cap = min(score_cap, 55)
        elif r_val <= 2.8:
            adj -= 12
            score_cap = min(score_cap, 63)
        elif r_val <= 3.2:
            adj -= 6
            score_cap = min(score_cap, 72)

    def _add_unique(lst: list[str], item: str, cap: int) -> None:
        if item not in lst and len(lst) < cap:
            lst.append(item)

    d_team = str(details.get('조모임') or details.get('team') or '')
    if '없음' in d_team:
        adj += 2
        _add_unique(pros, '에타 조모임 없음', 4)
    elif '많음' in d_team:
        adj -= 5
        out['hasTeamProject'] = True
        _add_unique(cons, '에타 조모임 많음', 4)

    d_hw = str(details.get('과제') or details.get('homework') or '')
    if '없음' in d_hw:
        adj += 2
        _add_unique(pros, '에타 과제 없음', 4)
    elif '많음' in d_hw:
        adj -= 5
        _add_unique(cons, '에타 과제 많음', 4)

    d_grade = str(details.get('성적') or details.get('grade') or '')
    if re.search(r'너그러|잘\s*줌|꿀', d_grade):
        adj += 3
        _add_unique(pros, '에타 학점 너그러움', 4)
    elif re.search(r'깐깐|짜', d_grade):
        adj -= 5
        _add_unique(cons, '에타 학점 깐깐', 4)

    d_exam = str(details.get('시험') or details.get('exam') or '')
    if '없음' in d_exam:
        adj += 3
        _add_unique(pros, '에타 시험 없음', 4)
    elif re.search(r'세\s*번|네\s*번|3번|4번', d_exam):
        adj -= 4
        _add_unique(cons, '에타 시험 잦음', 4)

    # 부정문('안 빡세', '과제 없음', '발표 없음' 등) 제거 후 실제 부담/주의 키워드만 집계
    joined_clean = re.sub(
        r'(?:안\s*빡\S*|빡세지\s*않\S*|안\s*어렵\S*|어렵지\s*않\S*|힘들지\s*않\S*|'
        r'과제.{0,3}없\S*|팀플.{0,3}없\S*|조모임.{0,3}없\S*|발표.{0,3}없\S*|시험.{0,3}없\S*|퀴즈.{0,3}없\S*|부담.{0,3}(?:없|적)\S*)',
        ' ',
        joined,
    )

    neg_strong_hits = len(re.findall(
        r'최악|다시는\s*듣고\s*싶지|시간이?\s*아깝|등록금.{0,6}아깝|말릴|도망|거르|거름|지뢰|헬강|비추|절대\s*듣지|편파|불친절|성의\s*없|감점|눈치',
        joined_clean,
    ))
    neg_work_hits = len(re.findall(
        r'매주\s*과제|과제.{0,6}많|밤을.{0,6}샜|밤샘|팀플.{0,6}많|조별\s*과제|발표.{0,6}많|매일\s*발표|발표\s*시킵|퀴즈|쪽지시험|스피드퀴즈|빡세|빡셈|깐깐|학점.{0,6}짜|성적.{0,6}짜|안\s*찝어|시험.{0,6}어렵|난이도.{0,6}장난|늦으시|지각|지루|단조|호불호|힘들었',
        joined_clean,
    ))
    pos_hits = len(re.findall(
        r'꿀강|꿀과목|학점\s*잘|성적\s*잘|너그러|시험\s*없|시험\s*쉽|만점|팀플\s*없|조모임\s*없|과제\s*없|강추|추천합니다|손에\s*꼽|안\s*빡',
        joined,
    ))
    teach_hits = len(re.findall(r'친절|열정|설명.{0,8}잘|이해.{0,6}잘|꼼꼼히\s*봐|좋으십니다', joined))

    if neg_strong_hits >= 1:
        adj -= min(16, neg_strong_hits * 8)
        score_cap = min(score_cap, 64)
        _add_unique(cons, '⚠ 에타 비추/주의', 5)
    if neg_work_hits >= 1:
        adj -= min(12, neg_work_hits * 4)
        _add_unique(cons, '에타 과제·부담 후기', 5)
    if re.search(r'매일\s*발표|발표.{0,4}많|발표.{0,4}필수|발표\s*시킵|발표.{0,4}번|(?:ppt|피피티).{0,6}(?:만들|발표)', joined_clean, re.I):
        out['hasPresentation'] = True
        _add_unique(cons, 'PPT·발표 참여 필요', 5)

    # 고평점 후기 속에 숨은 세부 단점·유의사항도 빠짐없이 추출
    if re.search(r'직접\s*구해|인턴.{0,6}구해|현장\s*실습', joined_clean):
        _add_unique(cons, '현장실습·인턴 자력 참여', 5)
    if re.search(r'소감문|감상문|성찰일지|보고서|레포트|에세이', joined_clean):
        _add_unique(cons, '소감문·보고서 제출 필요', 5)
    if re.search(r'체험\s*학습|현장\s*답사|현장답사|견학|봉사|외부\s*특강|외부특강', joined_clean):
        _add_unique(cons, '현장·외부활동 참여', 5)
    if re.search(r'직접\s*호명|출결.{0,5}엄격|출석.{0,5}빡|지각.{0,5}감점|결석.{0,5}감점', joined_clean):
        adj -= 3
        _add_unique(cons, '출결·지각 엄격', 5)
    if re.search(r'책.{0,5}사야|교재.{0,5}필수|교재.{0,5}구매|원서|노트북.{0,5}필수|재료비|준비물', joined_clean):
        adj -= 2
        _add_unique(cons, '교재·준비물 필요', 5)
    if re.search(r'영어.{0,4}수업|영어로|원어', joined_clean):
        adj -= 3
        _add_unique(cons, '영어 진행 부담', 5)
    if re.search(r'암기|외울|외워야|범위.{0,5}많', joined_clean):
        adj -= 3
        _add_unique(cons, '암기량·시험범위 많음', 5)
    if re.search(r'호불호|개인차|성격.{0,4}안\s*맞', joined_clean):
        adj -= 3
        _add_unique(cons, '수업 스타일 호불호', 5)

    if (et_rating is None or float(et_rating) >= 3.4) and neg_strong_hits == 0:
        if pos_hits >= 1 and neg_work_hits == 0:
            adj += min(4, pos_hits * 2)
            _add_unique(pros, '에타 꿀강/호평', 4)
        if teach_hits >= 2:
            adj += 2
            _add_unique(pros, '에타 강의력·친절', 4)
    elif et_rating is not None and float(et_rating) <= 2.5:
        _add_unique(cons, f'에타 저평점(⭐{et_rating})', 5)

    cons = _clean_cons(cons)

    out['pros'] = pros
    out['cons'] = cons
    if cons:
        score_cap = min(score_cap, 96)
    new_score = max(0, min(score_cap, score + adj))
    return new_score, out


def build_course_row(s: dict, analysis: dict, reviews_by_np: dict | None = None, reviews_by_n: dict | None = None) -> dict:
    # 시수·실습 등 정량적 단점이 AI 캐시에서 빠졌어도 보강
    rs = rate_summary(s)
    an = dict(analysis)
    cons_init = _clean_cons(list(an.get('cons') or []))
    wk_hrs = parse_weekly_hours(s.get('time', ''))
    cred = float(s.get('credit') or 0)
    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        tag_hr = f'학점 대비 시수 김({wk_hrs:g}시간/{int(cred) if cred.is_integer() else cred}학점)'
        if tag_hr not in cons_init:
            cons_init.append(tag_hr)
    if rs['prac'] >= 60:
        tag_pr = f'실습/참여 비중 높음({rs["prac"]}%)'
        if tag_pr not in cons_init:
            cons_init.append(tag_pr)
    an['cons'] = cons_init[:5]

    score, tier = compute_honey_score(s, an)
    if an['cons']:
        score = min(score, 96)
        tier = 'S급 꿀과목' if score >= 80 else ('A급 추천' if score >= 65 else ('B급 무난' if score >= 48 else 'C급 빡셈'))
    rates = s.get('rates') or {}
    rev = match_review(s, reviews_by_np, reviews_by_n)
    raw_rat = rev.get('rating') if rev else None
    et_rating = float(raw_rat) if (raw_rat is not None and float(raw_rat) > 0) else None
    bad_rev_re = re.compile(r'아직 등록된 강의평이 없습니다|등록된 강의평이 없|첫 번째 강의평|작성된 강의평이 없')
    et_reviews = [r for r in (rev.get('reviews') or []) if isinstance(r, str) and r.strip() and not bad_rev_re.search(r)] if rev else []
    if rev:
        score, an = apply_everytime_evaluation(score, an, {**rev, 'reviews': et_reviews})
        tier = 'S급 꿀과목' if score >= 80 else ('A급 추천' if score >= 65 else ('B급 무난' if score >= 48 else 'C급 빡셈'))
    analysis = an
    return {
        'sbjtId': s.get('sbjtId', ''),
        'haksuId': s.get('haksuId', ''),
        'year': s.get('year', ''),
        'term': s.get('term', ''),
        'bunban': s.get('bunban', ''),
        'name': s.get('name', ''),
        'prof': s.get('prof', ''),
        'dept': s.get('dept', ''),
        'kind': s.get('kind', ''),
        'category': classify_course(s),
        'gradeScale': detect_grade_scale(s),
        'grade': s.get('grade', ''),
        'credit': s.get('credit', 0),
        'time': s.get('time', ''),
        'mode': s.get('mode', ''),
        'method': s.get('method', ''),
        'evalType': s.get('evalType', ''),
        'rates': rates,
        'rateSum': rs['knownSum'],
        'hasExplicitExam': rs['hasExplicitExam'],
        'examTotal': rs['examSum'],
        'etRating': et_rating,
        'etReviews': et_reviews,
        'etMeta': rev.get('details', {}) if rev else {},
        'rules': s.get('rules', ''),
        'desc': s.get('desc', ''),
        'honeyScore': score,
        'honeyTier': tier,
        **analysis,
    }


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
    tmp.write_text(text, encoding='utf-8')
    try:
        for attempt in range(8):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 7:
                    path.write_text(text, encoding='utf-8')
                    return
                time.sleep(0.1 * (attempt + 1))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_honey_outputs(payload: dict, out_json: Path, out_js: Path, out_html: Path) -> None:
    _atomic_write(out_json, json.dumps(payload, ensure_ascii=False, indent=2))
    _atomic_write(
        out_js,
        '// 공지 줍줍 · 로컬 AI 꿀과목 분석 데이터\nwindow.GONGJI_HONEY = ' + json.dumps(payload, ensure_ascii=False) + ';\n',
    )
    generate_html_report(payload, out_html)
    site_dir = out_html.parent / '_site'
    if site_dir.is_dir():
        import shutil
        if (site_dir / 'data').is_dir():
            shutil.copy2(out_json, site_dir / 'data' / out_json.name)
            shutil.copy2(out_js, site_dir / 'data' / out_js.name)
        shutil.copy2(out_html, site_dir / out_html.name)


def load_cached_ai(s: dict, model: str, rev: dict | None = None, allow_stale: bool = False) -> dict | None:
    if not SYL_CACHE_DIR.is_dir():
        return None
    prompt = build_prompt(s, rev)
    key_hash = hashlib.sha256(f"{model}|{prompt}".encode('utf-8')).hexdigest()[:16]
    exact = SYL_CACHE_DIR / f"{s.get('sbjtId', 'x')}_{key_hash}.json"
    if exact.is_file():
        try:
            return json.loads(exact.read_text(encoding='utf-8'))
        except Exception:
            pass
    if rev and not allow_stale:
        return None
    sbjt = str(s.get('sbjtId') or '').strip()
    if sbjt:
        for p in SYL_CACHE_DIR.glob(f"{sbjt}_*.json"):
            try:
                return json.loads(p.read_text(encoding='utf-8'))
            except Exception:
                continue
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='KIS 강의계획서 로컬 AI 꿀과목 분석기')
    ap.add_argument('--input', '-i', default='', help='강의계획서 JSON 경로 (미지정 시 Downloads/collected 자동 탐색)')
    ap.add_argument('--scope', choices=['all', 'mine'], default='all', help='all=전체, mine=교양+컴공만 필터')
    ap.add_argument('--dept', default='컴퓨터', help='전공 필터 키워드 (기본: 컴퓨터)')
    ap.add_argument('--model', default=os.environ.get('GONGJI_MODEL', 'qwen3:8b'), help='Ollama 모델명')
    ap.add_argument('--no-ai', action='store_true', help='Ollama 없이 규칙/평가비율 기반만으로 분석')
    ap.add_argument('--cached-only', action='store_true', help='저장된 AI 캐시 + 규칙만으로 즉시 리포트 생성')
    ap.add_argument('--no-cache', action='store_true', help='캐시 무시하고 다시 AI 호출')
    args = ap.parse_args(argv)

    if args.input:
        in_path = Path(args.input)
        if not in_path.exists():
            print(f'! 강의계획서 JSON 파일을 찾지 못했습니다: {in_path}')
            return 1
        raw_data = json.loads(in_path.read_text(encoding='utf-8'))
        raw_list = raw_data.get('syllabuses') if isinstance(raw_data, dict) else raw_data
        source_name = in_path.name
    else:
        raw_list, source_name = load_all_syllabuses()
    if not isinstance(raw_list, list) or not raw_list:
        print('! 강의계획서 JSON 파일을 찾지 못했습니다. 확장에서 먼저 수집/저장하세요.')
        return 1

    by_hb, by_h = load_timetable_index()
    rev_np, rev_n = load_reviews_index()
    enriched = [enrich_syllabus(item, by_hb, by_h) for item in raw_list if isinstance(item, dict)]
    targets = [s for s in enriched if is_target_course(s, args.scope, args.dept)]

    ai = None
    if not args.no_ai and not args.cached_only:
        cand = gp.Ollama(args.model, think=False, timeout=180)
        if cand.alive() and cand.has_model():
            ai = cand
        elif cand.alive():
            models = cand.installed_models()
            if models:
                print(f'! 지정 모델 {args.model} 없음 -> {models[0]} 사용')
                ai = gp.Ollama(models[0], think=False, timeout=180)
        if ai is None:
            print('! Ollama 서버가 꺼져 있어 정량·규칙 기반 분석으로 진행합니다. (Ollama 실행 후 다시 돌리면 AI 정밀 분석 추가)')

    out_json = ROOT / 'data' / 'honey_courses.json'
    out_js = ROOT / 'data' / 'honey_courses.js'
    out_html = ROOT / 'honey_courses_report.html'

    print(f'=== 강의계획서 분석 시작: {source_name} ({len(targets)}/{len(enriched)}과목 · 모델={ai.model if ai else ("캐시+" + args.model if args.cached_only else "규칙")}) ===', flush=True)
    # 1차 즉시 정량/규칙(+기존 AI 캐시) 결과 출력 → 사용자가 AI 진행 중에도 바로 /honey에서 확인 가능
    cached_hits = 0
    results = []
    for s in targets:
        rev = match_review(s, rev_np, rev_n)
        cached = None if (args.no_ai or args.no_cache) else load_cached_ai(s, ai.model if ai else args.model, rev=rev, allow_stale=args.cached_only)
        if cached:
            cached_hits += 1
        results.append(build_course_row(s, cached or heuristic_analyze(s), rev_np, rev_n))
    et_matched = sum(1 for r in results if r.get('etRating') is not None or r.get('etReviews'))
    def save_snapshot(analyzing: bool, ai_done: int) -> None:
        ordered = sorted(results, key=lambda x: (-x['honeyScore'], x['examTotal'], x['name']))
        payload = {
            'schema': 1,
            'generatedAt': datetime.now().isoformat(timespec='seconds'),
            'sourceFile': source_name,
            'model': ai.model if ai else (f'{args.model}(부분캐시 {cached_hits})' if args.cached_only and cached_hits else 'rules-only'),
            'scope': args.scope,
            'analyzing': analyzing,
            'aiDone': ai_done,
            'etCount': et_matched,
            'count': len(ordered),
            'courses': ordered,
        }
        write_honey_outputs(payload, out_json, out_js, out_html)

    save_snapshot(analyzing=bool(ai and targets), ai_done=cached_hits)

    ai_calls = 0
    if ai:
        for idx, s in enumerate(targets, 1):
            rev = match_review(s, rev_np, rev_n)
            analysis, called = ai_analyze(s, ai, use_cache=not args.no_cache, rev=rev)
            if called:
                ai_calls += 1
            results[idx - 1] = build_course_row(s, analysis, rev_np, rev_n)
            row = results[idx - 1]
            print(f"[{idx}/{len(targets)}] {s.get('name', '')} -> {row['honeyScore']}점 ({row['honeyTier']})", flush=True)
            if idx % 10 == 0 and idx < len(targets):
                save_snapshot(analyzing=True, ai_done=idx)

    save_snapshot(analyzing=False, ai_done=len(targets))
    ordered = sorted(results, key=lambda x: (-x['honeyScore'], x['examTotal'], x['name']))

    print(f'\n완료! ({len(ordered)}과목 · 신규 AI 호출 {ai_calls}건)')
    print(f'- 리포트: {out_html}')
    print(f'- JSON:   {out_json}')
    print('\n[꿀과목 TOP 10]')
    for i, c in enumerate(ordered[:10], 1):
        print(f" {i:2d}. [{c['honeyScore']:3d}점 {c['honeyTier']}] {c['name']} ({c['prof'] or '-'}) | {c['category']}/{c['dept']}/{c['kind']} | {c['oneLine']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
