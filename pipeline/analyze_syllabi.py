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
                if not nn or nn in bad_names:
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
                cur['reviews'] = cur['reviews'][:10]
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
    if disc >= 30:
        cons.append(f'참여/토론 비중({disc}%)')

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
    if prac >= 45 and not (has_explicit_exam and exam_sum == 0):
        score -= 5
    if disc >= 30:
        score -= 3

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
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>공지 줍줍 · 로컬 AI 꿀전공·꿀교양 분석 리포트</title>
<style>
  :root {{ --bg:#0d1310; --card:#141e19; --line:#25382e; --accent:#34d399; --blue:#60a5fa; --amber:#fbbf24; --text:#ecf5f0; --muted:#9bb5a6; --danger:#f87171; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:"Noto Sans KR",system-ui,sans-serif; background:var(--bg); color:var(--text); }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:26px 20px 64px; }}
  .topbar {{ display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:12px; margin-bottom:14px; }}
  h1 {{ margin:0 0 6px; font-size:26px; color:var(--accent); }}
  .sub {{ color:var(--muted); font-size:13.5px; }}
  .navbtn {{ text-decoration:none; padding:8px 14px; border-radius:9px; border:1px solid var(--line); color:var(--text); background:var(--card); font-size:13px; font-weight:600; }}
  .navbtn:hover {{ border-color:var(--accent); color:var(--accent); }}
  .banner {{ background:rgba(52,211,153,.1); border:1px solid rgba(52,211,153,.35); border-radius:11px; padding:10px 14px; font-size:13px; color:#a7f3d0; margin-bottom:16px; display:none; }}
  .cats {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }}
  .cat {{ background:var(--card); color:var(--muted); border:1px solid var(--line); border-radius:11px; padding:9px 16px; font-size:14px; font-weight:700; cursor:pointer; }}
  .cat.on {{ background:var(--accent); color:#06281a; border-color:var(--accent); }}
  .toolbar {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:12px; background:var(--card); padding:14px; border-radius:14px; border:1px solid var(--line); }}
  input[type=search], select {{ background:#0b100d; color:var(--text); border:1px solid var(--line); border-radius:9px; padding:9px 12px; font-size:13.5px; }}
  input[type=search] {{ flex:1; min-width:220px; }}
  select {{ max-width:260px; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:7px; margin-bottom:10px; }}
  .chip {{ background:#16231c; color:var(--muted); border:1px solid var(--line); border-radius:999px; padding:6px 13px; font-size:12.5px; font-weight:600; cursor:pointer; }}
  .chip.on {{ background:var(--accent); color:#06281a; border-color:var(--accent); }}
  .dept-chips {{ display:flex; flex-wrap:wrap; gap:6px; margin-bottom:16px; align-items:center; }}
  .dept-chips .lbl {{ font-size:12px; color:var(--muted); margin-right:4px; }}
  .dchip {{ background:#101914; color:#cbd5e1; border:1px solid var(--line); border-radius:8px; padding:4px 10px; font-size:12px; cursor:pointer; }}
  .dchip.on {{ background:rgba(96,165,250,.18); border-color:var(--blue); color:#93c5fd; font-weight:700; }}
  .summary-bar {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:12px; font-size:13px; color:var(--muted); }}
  .grp-opt {{ display:inline-flex; align-items:center; gap:6px; font-size:13px; color:var(--text); cursor:pointer; user-select:none; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(360px,1fr)); gap:14px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px; display:flex; flex-direction:column; gap:9px; }}
  .head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:10px; }}
  .title {{ font-size:16.5px; font-weight:700; line-height:1.35; }}
  .sec-pill {{ display:inline-block; font-size:11.5px; font-weight:700; padding:1px 7px; border-radius:999px; background:rgba(148,163,184,.16); color:#cbd5e1; margin-left:4px; vertical-align:middle; }}
  .meta {{ font-size:12.5px; color:var(--muted); margin-top:4px; line-height:1.5; }}
  .cattag {{ display:inline-block; font-size:11px; font-weight:700; padding:1px 7px; border-radius:5px; margin-right:5px; }}
  .cattag.lib {{ background:rgba(96,165,250,.16); color:#93c5fd; }}
  .cattag.maj {{ background:rgba(52,211,153,.16); color:#6ee7b7; }}
  .cattag.etc {{ background:rgba(251,191,36,.16); color:#fcd34d; }}
  .cattag.pnp {{ background:rgba(192,132,252,.18); color:#d8b4fe; border:1px solid rgba(192,132,252,.35); }}
  .cattag.abcd {{ background:rgba(45,212,191,.14); color:#5eead4; border:1px solid rgba(45,212,191,.28); }}
  .score-box {{ text-align:right; flex:none; }}
  .score {{ font-size:22px; font-weight:800; color:var(--accent); }}
  .tier {{ font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:999px; background:rgba(52,211,153,.15); color:var(--accent); display:inline-block; }}
  .tier.B {{ background:rgba(148,163,184,.15); color:#cbd5e1; }}
  .tier.C {{ background:rgba(248,113,113,.15); color:var(--danger); }}
  .badges {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .b {{ font-size:11.5px; padding:3px 8px; border-radius:6px; background:#0f1713; border:1px solid var(--line); }}
  .b.ok {{ border-color:rgba(52,211,153,.4); color:#6ee7b7; }}
  .b.no {{ border-color:rgba(248,113,113,.45); color:#fca5a5; }}
  .rates {{ display:flex; flex-wrap:wrap; gap:8px; font-size:12px; color:var(--muted); background:#0f1612; padding:8px 10px; border-radius:8px; }}
  .oneline {{ font-size:13.5px; line-height:1.5; color:#d1fae5; margin:0; }}
  details {{ font-size:12.5px; color:var(--muted); }}
  summary {{ cursor:pointer; color:var(--accent); font-weight:600; }}
  .sec-list {{ list-style:none; margin:8px 0 0; padding:8px 10px; background:#0b100d; border-radius:8px; border:1px solid var(--line); max-height:220px; overflow:auto; }}
  .sec-list li {{ padding:4px 0; border-bottom:1px dashed rgba(37,56,46,.6); display:flex; justify-content:space-between; gap:8px; font-size:12px; }}
  .sec-list li:last-child {{ border-bottom:0; }}
  .cattag.et {{ background:rgba(245,158,11,.18); color:#fde68a; border:1px solid rgba(245,158,11,.35); }}
  .et-box {{ font-size:12px; color:#fde68a; background:rgba(245,158,11,.08); border:1px solid rgba(245,158,11,.25); border-radius:8px; padding:7px 10px; line-height:1.45; }}
  .card-foot {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-top:auto; padding-top:4px; }}
  .et-btn {{ text-decoration:none; font-size:11.5px; font-weight:600; color:#9bb5a6; border:1px solid var(--line); border-radius:7px; padding:3px 9px; }}
  .et-btn:hover {{ color:var(--accent); border-color:var(--accent); }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1>🍯 공지 줍줍 · 로컬 AI 꿀과목 분석 리포트</h1>
      <div class="sub" id="metaLine"></div>
    </div>
    <a class="navbtn" href="index.html" id="homeLink">← 공지 줍줍 홈</a>
  </div>
  <div class="banner" id="aiBanner"></div>
  <div class="cats" id="catTabs"></div>
  <div class="toolbar">
    <input type="search" id="q" placeholder="과목명 · 교수명 · 학과 · 키워드 검색…">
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
      <option value="exam">시험 비중 낮은 순</option>
      <option value="name">과목명 순</option>
    </select>
  </div>
  <div class="chips" id="chips"></div>
  <div class="dept-chips" id="deptChips"></div>
  <div class="summary-bar">
    <span id="shownCount"></span>
    <span style="display:inline-flex;align-items:center;gap:14px;flex-wrap:wrap;">
      <label class="grp-opt"><input type="checkbox" id="excludeSports"> 운동·구기 과목 제외</label>
      <label class="grp-opt"><input type="checkbox" id="groupSame" checked> 같은 과목(분반) 묶어서 보기</label>
      <span id="resetBtn" style="cursor:pointer;color:var(--accent);display:none" onclick="resetFilters()">필터 초기화 ↺</span>
    </span>
  </div>
  <div class="grid" id="grid"></div>
</div>
<script>
const DATA = {payload_json};
let cat = 'all';
let deptVal = 'all';
let kindVal = 'all';
let gradeVal = 'all';
let cond = 'all';

const CONDS = [
  ['all', '전체 조건'],
  ['top', 'S·A급 꿀과목'],
  ['noexam', '시험 없음(0%)'],
  ['noteam', '팀플 없음'],
  ['nopres', '발표 없음'],
  ['elearn', '이러닝/비대면'],
  ['rated', '⭐ 에타 연동'],
  ['reviews', '💬 수강평(후기) 있음']
];

const esc = (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const courseCat = (c) => c.category || (/기초|심화|소양|교양|교필|교선|창의|융합/.test((c.kind||'') + (c.dept||'')) ? '교양' : (/전필|전선|전기|전공|전탐/.test(c.kind||'') ? '전공' : '기타'));
const courseGrade = (c) => c.gradeScale || 'ABCD';
const isSportsCourse = (c) => {{
  const n = String(c.name || '');
  if (!n || /바이오헬스|머신러닝|딥러닝|대학생활지도/.test(n)) return false;
  return /(?:구기스포츠|라켓스포츠|레저스포츠|수상스키|스키|스노우|스케이트|빙상|농구|배구|축구|야구|풋살|테니스|스쿼시|배드민턴|탁구|볼링|수영|요가|필라테스|클라이밍|헬스앤휘트니스|휘트니스|웨이트|조깅|트레이닝|골프(?!산업론|심리학|학개론|규칙|이벤트|분석장비|스윙분석)|운동과다이어트|등산및캠핑|호신술|무도\d*|태권도|유도|검도|체력육성|실전골프|숏게임)/.test(n);
}};
const fmtRate = (v, explicit) => (v !== null && v !== undefined) ? `${{v}}%` : (explicit ? '0%' : '-');

if (location.protocol === 'file:') document.getElementById('homeLink').style.display = 'none';
document.getElementById('metaLine').textContent =
  `분석 모델: ${{DATA.model || '규칙 기반'}} · 총 ${{DATA.count}}분반${{DATA.etCount ? ` · 에타 평점 ${{DATA.etCount}}건 반영` : ''}} · 생성: ${{(DATA.generatedAt||'').slice(0,16).replace('T',' ')}}`;

function applyFreshData(fresh) {{
  if (!fresh || !Array.isArray(fresh.courses)) return;
  DATA.courses = fresh.courses;
  DATA.count = fresh.count;
  DATA.etCount = fresh.etCount;
  DATA.model = fresh.model;
  DATA.generatedAt = fresh.generatedAt;
  DATA.analyzing = fresh.analyzing;
  DATA.aiDone = fresh.aiDone;
  document.getElementById('metaLine').textContent =
    `분석 모델: ${{DATA.model || '규칙 기반'}} · 총 ${{DATA.count}}분반${{DATA.etCount ? ` · 에타 ${{DATA.etCount}}건 반영` : ''}} · 생성: ${{(DATA.generatedAt||'').slice(0,16).replace('T',' ')}}`;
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
      ? `<button type="button" id="applyFreshBtn" style="background:var(--accent);color:#06281a;border:0;border-radius:8px;padding:5px 12px;font-weight:700;cursor:pointer;font-size:12.5px">🔄 최신 결과 적용</button>`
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

function renderCatTabs() {{
  const counts = {{ all: DATA.courses.length, '교양': 0, '전공': 0, '기타': 0 }};
  for (const c of DATA.courses) counts[courseCat(c)] = (counts[courseCat(c)] || 0) + 1;
  const tabs = [['all','전체'], ['교양','교양'], ['전공','전공'], ['기타','일선·기타']];
  document.getElementById('catTabs').innerHTML = tabs.map(([k, l]) =>
    `<button class="cat ${{cat===k?'on':''}}" onclick="setCat('${{k}}')">${{l}} (${{counts[k]||0}})</button>`
  ).join('');
}}

function setCat(next) {{
  cat = next;
  deptVal = 'all';
  kindVal = 'all';
  renderCatTabs();
  rebuildSelects();
  render();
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
  document.getElementById('chips').innerHTML = CONDS.map(([k, l]) =>
    `<button class="chip ${{cond===k?'on':''}}" onclick="cond='${{k}}';renderChips();render();">${{l}}</button>`
  ).join('');
}}

function resetFilters() {{
  cat = 'all'; deptVal = 'all'; kindVal = 'all'; gradeVal = 'all'; cond = 'all';
  document.getElementById('q').value = '';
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
  if (q && !`${{c.name}} ${{c.prof}} ${{c.dept}} ${{c.kind}} ${{c.time}} ${{c.oneLine}} ${{(c.etReviews || []).join(' ')}}`.toLowerCase().includes(q)) return false;
  if (cond === 'top') return c.honeyScore >= 65;
  if (cond === 'noexam') return (c.hasExplicitExam !== false) && (c.examTotal || 0) === 0;
  if (cond === 'noteam') return !c.hasTeamProject;
  if (cond === 'nopres') return !c.hasPresentation;
  if (cond === 'elearn') return c.mode === 'elearn' || /이러닝/.test(c.method || '');
  if (cond === 'rated') return (c.etRating != null) || ((c.etReviews || []).length > 0) || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  if (cond === 'reviews') return (c.etReviews || []).length > 0;
  return true;
}}

function groupRows(list) {{
  const map = new Map();
  for (const c of list) {{
    const normName = String(c.name || '').replace(/\s+/g, '').trim();
    const key = `${{normName}}|${{c.credit || 0}}`;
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
    return {{ rep, secs: sorted, withRules, profs, depts, kinds, bestRated: ratedSecs[0] || null, lowestRated }};
  }});
}}

function sortGroups(groups, mode) {{
  return groups.sort((A, B) => {{
    const a = A.rep, b = B.rep;
    if (mode === 'et') {{
      const ar = A.bestRated?.etRating ?? a.etRating ?? -1;
      const br = B.bestRated?.etRating ?? b.etRating ?? -1;
      const ac = (A.bestRated?.etReviews || a.etReviews || []).length;
      const bc = (B.bestRated?.etReviews || b.etReviews || []).length;
      return (br - ar) || (bc - ac) || (b.honeyScore - a.honeyScore);
    }}
    if (mode === 'exam') return (a.examTotal - b.examTotal) || (b.honeyScore - a.honeyScore);
    if (mode === 'name') return a.name.localeCompare(b.name, 'ko');
    return (b.honeyScore - a.honeyScore) || ((b.etRating ?? -1) - (a.etRating ?? -1)) || (a.examTotal - b.examTotal);
  }});
}}

function render() {{
  const mode = document.getElementById('sort').value;
  const grouped = document.getElementById('groupSame').checked;
  const filtered = DATA.courses.filter(matches);
  const hasEval = c => c.etRating != null || (c.etReviews || []).length > 0 || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  const items = grouped
    ? sortGroups(groupRows(filtered), mode)
    : sortGroups(filtered.map(c => ({{ rep: c, secs: [c], withRules: c, profs: c.prof ? [c.prof] : [], depts: c.dept ? [c.dept] : [], kinds: c.kind ? [c.kind] : [], bestRated: hasEval(c) ? c : null, lowestRated: null }})), mode);

  document.getElementById('shownCount').textContent = grouped
    ? `표시 중: ${{items.length.toLocaleString('ko-KR')}}개 과목 (총 ${{filtered.length.toLocaleString('ko-KR')}}분반)`
    : `표시 중: ${{filtered.length.toLocaleString('ko-KR')}}개 분반`;
  const hasFilter = cat !== 'all' || deptVal !== 'all' || kindVal !== 'all' || gradeVal !== 'all' || cond !== 'all' || document.getElementById('excludeSports').checked || document.getElementById('q').value.trim() !== '';
  document.getElementById('resetBtn').style.display = hasFilter ? 'inline' : 'none';

  const g = document.getElementById('grid');
  if (!items.length) {{ g.innerHTML = '<p style="color:var(--muted)">조건에 맞는 과목이 없습니다.</p>'; return; }}
  const critRe = /최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|어려웠|과제.{0,6}많|매주\s*과제|팀플.{0,6}많|발표.{0,6}많|매일\s*발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜게/;
  g.innerHTML = items.map(({{ rep: c, secs, withRules, profs, depts, kinds, bestRated, lowestRated }}) => {{
    const tierCls = c.honeyTier.startsWith('B') ? 'B' : c.honeyTier.startsWith('C') ? 'C' : '';
    const r = c.rates || {{}};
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
      ? `<span class="sec-pill">총 ${{secs.length}}개 분반${{profs.length > 1 ? ' · 교수 ' + profs.length + '명' : ''}}</span>`
      : (c.bunban ? `<small style="color:var(--muted);font-weight:500">(${{esc(c.bunban)}})</small>` : '');
    const extraPros = (c.pros || []).filter(p => !/^(?:팀플|발표)\s*없음$/.test(String(p).trim()));
    const extraCons = (c.cons || []).filter(p => !/^(?:팀플\/조별활동\s*있음|발표\s*포함)$/.test(String(p).trim()));
    const allCardReviews = [...new Set([...(bestRated?.etReviews || c.etReviews || []), ...(lowestRated?.etReviews || [])])];
    const critReviews = allCardReviews.filter(t => critRe.test(t)).slice(0, 2);
    const posReviews = allCardReviews.filter(t => !critRe.test(t)).slice(0, critReviews.length ? 2 : 3);
    const etMetaObj = (bestRated?.etMeta && Object.keys(bestRated.etMeta).length ? bestRated.etMeta : c.etMeta) || {{}};
    const etMetaText = Object.entries(etMetaObj).filter(([k, v]) => k !== 'origin' && v).map(([k, v]) => `${{k}}:${{v}}`).join(' · ');
    const etTag = bestRated
      ? `<span class="cattag et">${{bestRated.etRating != null ? '⭐ 에타 ' + bestRated.etRating : '💬 에타 평가 ' + Math.max(allCardReviews.length, 1) + '건'}}${{multi && bestRated.prof ? ' · ' + esc(bestRated.prof) + ' 추천' : ''}}</span>`
      : '';
    const hasProfSplit = Boolean(lowestRated && bestRated && bestRated.etRating >= 3.8 && lowestRated.etRating <= 2.9);
    const splitBadge = hasProfSplit ? `<span class="b no">⚠ 교수 편차 큼 (최저 ${{esc(lowestRated.prof || '미상')}} ⭐${{lowestRated.etRating}})</span>` : '';
    const etParts = [];
    if (etMetaText) etParts.push(`<div style="color:#fde68a;margin-bottom:4px">📊 ${{esc(etMetaText)}}</div>`);
    if (posReviews.length) etParts.push(`<div>💬 ${{posReviews.map(t => `"${{esc(t.slice(0,115))}}"`).join(' / ')}}</div>`);
    if (critReviews.length) etParts.push(`<div style="color:#fca5a5;margin-top:4px">⚠ 주의/비판 후기: ${{critReviews.map(t => `"${{esc(t.slice(0,115))}}"`).join(' / ')}}</div>`);
    const etBox = etParts.length ? `<div class="et-box">${{etParts.join('')}}</div>` : '';
    const secHtml = multi ? `<details><summary>👨‍🏫 전체 ${{secs.length}}개 분반 · 교수별 비교 (${{profs.length}}명)</summary><ul class="sec-list">${{
      [...secs].sort((x, y) => ((y.etRating ?? -1) - (x.etRating ?? -1)) || (y.honeyScore - x.honeyScore) || String(x.term||'').localeCompare(String(y.term||'')) || String(x.bunban||'').localeCompare(String(y.bunban||''))).map(s =>
        `<li><span>${{s.term ? '<small style="color:var(--muted)">[' + (s.year ? String(s.year).slice(-2) + '-' : '') + (s.term==='B01011'?'1학기':'2학기') + ']</small> ' : ''}}<b>${{esc(s.bunban || '-')}}분반</b>${{depts.length > 1 && s.dept ? ' [' + esc(s.dept) + ']' : ''}} · <b>${{esc(s.prof || '미상')}}</b>${{s.etRating != null ? ' <span style="color:#fde68a">⭐' + s.etRating + '</span>' : ''}}${{(s.etReviews||[]).length ? ' <span style="color:#93c5fd">💬' + s.etReviews.length + '</span>' : ''}}${{s.time ? ' · ' + esc(s.time) : ''}}</span><span style="color:var(--accent);flex:none">${{s.honeyScore}}점</span></li>`
      ).join('')
    }}</ul></details>` : '';
    const etSearchUrl = `https://everytime.kr/lecture/search?keyword=${{encodeURIComponent(c.name || '')}}`;

    return `<div class="card">
      <div class="head">
        <div>
          <div class="title">${{esc(c.name)}} ${{titleSub}}</div>
          <div class="meta">
            <span class="cattag ${{ccCls}}">${{cc}}</span><span class="cattag ${{gsCls}}">${{gsLabel}}</span>${{etTag}}${{esc(deptText)}} · ${{esc(kindText)}} · ${{c.credit || 0}}학점 · ${{esc(profText)}}
            ${{!multi && c.time ? `<br>🕒 ${{esc(c.time)}}` : ''}}
          </div>
        </div>
        <div class="score-box">
          <div class="score">${{c.honeyScore}}</div>
          <span class="tier ${{tierCls}}">${{esc(c.honeyTier)}}</span>
        </div>
      </div>
      <div class="rates">
        <span>중간 ${{fmtRate(r.examMid, explicit)}}</span><span>기말 ${{fmtRate(r.examFinal, explicit)}}</span>
        <span>출석 ${{fmtRate(r.attend, explicit)}}</span><span>과제 ${{fmtRate(r.task, explicit)}}</span>
        ${{(r.prac||0)?`<span>실습 ${{r.prac}}%</span>`:''}}
        ${{(r.discuss||0)?`<span>토론 ${{r.discuss}}%</span>`:''}}
        ${{!explicit ? `<span style="color:#fcd34d">· 비율 일부 미표기(합계 ${{c.rateSum ?? 0}}%)</span>` : ''}}
      </div>
      <div class="badges">
        <span class="b ${{c.hasTeamProject?'no':'ok'}}">${{c.hasTeamProject?'⚠ 팀플 있음':'✓ 팀플 없음'}}</span>
        <span class="b ${{c.hasPresentation?'no':'ok'}}">${{c.hasPresentation?'🎤 발표 있음':'✓ 발표 없음'}}</span>
        ${{splitBadge}}
        ${{extraPros.map(p=>`<span class="b ok">${{esc(p)}}</span>`).join('')}}
        ${{extraCons.map(p=>`<span class="b no">${{esc(p)}}</span>`).join('')}}
      </div>
      <p class="oneline">${{esc(c.oneLine)}}</p>
      ${{etBox}}
      ${{secHtml}}
      <div class="card-foot">
        ${{(withRules.rules || withRules.desc) ? `<details><summary>수업규칙·강의개요 보기</summary><p style="white-space:pre-line">${{esc((withRules.rules || '') + (withRules.desc ? '\\n\\n' + withRules.desc : '')).trim()}}</p></details>` : '<span></span>'}}
        <a class="et-btn" href="${{etSearchUrl}}" target="_blank" rel="noopener">에타 강의평 ↗</a>
      </div>
    </div>`;
  }}).join('');
}}
document.getElementById('q').addEventListener('input', render);
document.getElementById('deptSelect').addEventListener('change', (e) => {{ deptVal = e.target.value; rebuildSelects(); render(); }});
document.getElementById('kindSelect').addEventListener('change', (e) => {{ kindVal = e.target.value; render(); }});
document.getElementById('gradeSelect').addEventListener('change', (e) => {{ gradeVal = e.target.value; render(); }});
document.getElementById('excludeSports').addEventListener('change', render);
document.getElementById('groupSame').addEventListener('change', render);
document.getElementById('sort').addEventListener('change', render);
renderCatTabs(); rebuildSelects(); renderChips(); render();
</script>
</body>
</html>"""
    tmp = out_path.with_suffix('.tmp')
    tmp.write_text(doc, encoding='utf-8')
    tmp.replace(out_path)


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
    if et_rating is not None:
        r_val = float(et_rating)
        if r_val >= 4.5:
            adj += 8
        elif r_val >= 4.2:
            adj += 5
        elif r_val >= 3.8:
            adj += 2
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

    neg_strong_hits = len(re.findall(
        r'최악|다시는\s*듣고\s*싶지|시간이?\s*아깝|등록금.{0,6}아깝|말릴|도망|거르|거름|지뢰|헬강|비추|절대\s*듣지|편파|불친절|성의\s*없|감점|눈치',
        joined,
    ))
    neg_work_hits = len(re.findall(
        r'매주\s*과제|과제.{0,6}많|밤을.{0,6}샜|밤샘|팀플.{0,6}많|조별\s*과제|발표.{0,6}많|매일\s*발표|발표\s*시킵|퀴즈|쪽지시험|스피드퀴즈|빡세|빡셈|깐깐|학점.{0,6}짜|성적.{0,6}짜|안\s*찝어|시험.{0,6}어렵|난이도.{0,6}장난|늦으시|지각|지루|단조|호불호|힘들었',
        joined,
    ))
    pos_hits = len(re.findall(
        r'꿀강|꿀과목|학점\s*잘|성적\s*잘|너그러|시험\s*없|시험\s*쉽|만점|팀플\s*없|조모임\s*없|과제\s*없|강추|추천합니다|손에\s*꼽',
        joined,
    ))
    teach_hits = len(re.findall(r'친절|열정|설명.{0,8}잘|이해.{0,6}잘|꼼꼼히\s*봐|좋으십니다', joined))

    if neg_strong_hits >= 1:
        adj -= min(16, neg_strong_hits * 8)
        score_cap = min(score_cap, 64)
        _add_unique(cons, '⚠ 에타 비추/주의', 4)
    if neg_work_hits >= 1:
        adj -= min(12, neg_work_hits * 4)
        _add_unique(cons, '에타 과제·부담 후기', 4)
    if re.search(r'매일\s*발표|발표\s*많|발표\s*필수|발표\s*시킵', joined):
        out['hasPresentation'] = True

    if (et_rating is None or float(et_rating) >= 3.4) and neg_strong_hits == 0:
        if pos_hits >= 1:
            adj += min(4, pos_hits * 2)
            _add_unique(pros, '에타 꿀강/호평', 4)
        if teach_hits >= 2:
            adj += 2
            _add_unique(pros, '에타 강의력·친절', 4)
    elif et_rating is not None and float(et_rating) <= 2.5:
        _add_unique(cons, f'에타 저평점(⭐{et_rating})', 4)

    out['pros'] = pros
    out['cons'] = cons
    new_score = max(0, min(score_cap, score + adj))
    return new_score, out


def build_course_row(s: dict, analysis: dict, reviews_by_np: dict | None = None, reviews_by_n: dict | None = None) -> dict:
    score, tier = compute_honey_score(s, analysis)
    rs = rate_summary(s)
    rates = s.get('rates') or {}
    rev = match_review(s, reviews_by_np, reviews_by_n)
    raw_rat = rev.get('rating') if rev else None
    et_rating = float(raw_rat) if (raw_rat is not None and float(raw_rat) > 0) else None
    bad_rev_re = re.compile(r'아직 등록된 강의평이 없습니다|등록된 강의평이 없|첫 번째 강의평|작성된 강의평이 없')
    et_reviews = [r for r in (rev.get('reviews') or []) if isinstance(r, str) and r.strip() and not bad_rev_re.search(r)] if rev else []
    if rev:
        score, analysis = apply_everytime_evaluation(score, analysis, {**rev, 'reviews': et_reviews})
        tier = 'S급 꿀과목' if score >= 80 else ('A급 추천' if score >= 65 else ('B급 무난' if score >= 48 else 'C급 빡셈'))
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
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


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
