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
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
ROOT = PIPELINE_DIR.parent
sys.path.insert(0, str(PIPELINE_DIR))

import gongji_pipeline as gp  # noqa: E402

SYL_CACHE_DIR = PIPELINE_DIR / 'cache' / 'syllabi'
PROMPT_VER = 'v5_evalopen'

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
        'pros': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 4},
        'cons': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 8},
        'auditReasons': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 10},
        'oneLine': {'type': 'string'},
    },
    'required': [
        'hasTeamProject', 'hasPresentation', 'examBurden', 'taskBurden',
        'difficulty', 'isAbsoluteOrPF', 'aiAdj', 'pros', 'cons', 'auditReasons', 'oneLine',
    ],
}

HONEY_SYSTEM = (
    '너는 건국대학교 GLOCAL캠퍼스 학생이 수강신청 실수로 학점을 망치지 않도록 위험 요소를 샅샅이 검증하는 냉정하고 비판적인 강의 감사관이다. '
    '입력으로 주어진 [평가비율], [평가방식], [수업규칙], [교재/선수학습], [강의개요/목표], [1~16주차 계획], [에브리타임 강의평 및 시험정보]를 하나도 빠짐없이 대조해 엄격하게 판정하라. '
    '좋은 말로 포장하거나 과대평가하지 말고, 오히려 숨은 부담·감점 요소·불확실성·부정적 후기를 최우선으로 부각하라: '
    '1) 평가비율 합계가 100% 미만이거나 시험·과제 비율이 비어 있으면 "숨은 시험·과제 위험"으로 반드시 감점·경고하라. '
    '2) 계획서상 시험 0%인데 에타 [시험정보] 건수가 존재하면 모순/실제 시험 존재 위험으로 강하게 경고하라. '
    '3) 주차별 계획에서 퀴즈·발표·팀활동·실습·보고서·현장답사 등이 한 주라도 보이면 빠짐없이 잡아내어 hasTeamProject/hasPresentation/cons/auditReasons에 반영하라. '
    '4) 에타 별점 < 3.8이거나 비판적 후기(과제·퀴즈·암기량·출결·지각 엄격·불친절·편파·독학·지루·타과생 불리·호불호·학점 깐깐·비추)가 단 1건이라도 있으면 cons와 auditReasons에 구체적 사유와 함께 전부 기록하고 aiAdj를 -3 ~ -10으로 깎아라. '
    '5) 팀플·발표·시험이 실제로 전혀 없고 후기 검증까지 끝난 경우에만 긍정 태그를 제한적으로 부여하라(팀플 없음/발표 없음/시험 없음 자체를 단점으로 적지 말 것). '
    'pros(검증된 장점 0~4개, 16자 이내), '
    'cons(발견된 단점·위험·조건·비판 0~8개, 18자 이내), '
    'auditReasons(반별 판별 근거 3~10개: 구체적 비율·주차번호·규칙조항·시험정보·수강평 내용을 인용한 사실 근거 문장), '
    'oneLine(단점·주의사항을 먼저 짚고 실제 난이도와 적합성을 직설적으로 요약한 1~2문장 한국어)를 작성한다. '
    'aiAdj는 냉정한 종합 보정치(-10=매우 빡셈/강력 비추 ~ +6=검증된 저부담)다.'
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
                cur = by_np.get((nn, np), {'id': '', 'name': it.get('name', ''), 'prof': it.get('prof', ''), 'rating': None, 'reviews': [], 'details': {}, 'examMeta': {}})
                if it.get('id') and not cur.get('id'):
                    cur['id'] = str(it.get('id')).strip()
                rat = it.get('rating')
                if rat is not None and float(rat) > 0:
                    cur['rating'] = float(rat)
                cur['details'] = {**cur.get('details', {}), **(it.get('details') or {})}
                ex_in = it.get('examMeta') if isinstance(it.get('examMeta'), dict) else {}
                if ex_in and int(ex_in.get('total') or 0) > 0:
                    ex_cur = cur.get('examMeta') or {}
                    cur['examMeta'] = {
                        'total': max(int(ex_cur.get('total') or 0), int(ex_in.get('total') or 0)),
                        'mid': max(int(ex_cur.get('mid') or 0), int(ex_in.get('mid') or 0)),
                        'final': max(int(ex_cur.get('final') or 0), int(ex_in.get('final') or 0)),
                        'maxLikes': max(int(ex_cur.get('maxLikes') or 0), int(ex_in.get('maxLikes') or 0)),
                        'latestTerm': max(str(ex_cur.get('latestTerm') or ''), str(ex_in.get('latestTerm') or '')),
                    }
                seen_r = set(cur['reviews'])
                for r in it.get('reviews') or []:
                    rt = str(r).strip() if isinstance(r, str) else ''
                    if rt and rt not in seen_r and not bad_rev_re.search(rt):
                        seen_r.add(rt)
                        cur['reviews'].append(rt)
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
                if yr and not re.fullmatch(r'\d{4}', yr):
                    continue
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
CAPSTONE_NAME_RE = re.compile(r'종합설계|캡스톤|졸업작품|졸업설계|졸업논문|졸업연구|프로젝트종합|논문연구|포트폴리오')
FRESHMAN_GUIDE_RE = re.compile(r'대학생활지도|건학정신과대학생활|^LC[12]$|전공설계')
NO_PRE_RE = re.compile(r'^(?:없음|없다|없습니다|해당\s*없음|별도(?:\s*없음|의?\s*선수\s*내용(?:은)?\s*없\S*)|무|[-./\s]+)\.?$')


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
    """성적평가방법 합계 및 시험비중 명시 여부 계산"""
    rates = s.get('rates') or {}
    rate_source = str(rates.get('rateSource') or '').strip()
    eval_schema_v = int(rates.get('evalSchemaV') or 0)
    eval_items = rates.get('evalItems') or []
    open_flags = rates.get('openFlags') if isinstance(rates.get('openFlags'), dict) else {}
    mid_raw = rates.get('examMid')
    fin_raw = rates.get('examFinal')
    mid = int(mid_raw or 0)
    fin = int(fin_raw or 0)
    attend = int(rates.get('attend') or 0)
    task = int(rates.get('task') or 0)
    participate = int(rates.get('participate') or 0)
    prac = int(rates.get('prac') or 0)
    disc = int(rates.get('discuss') or 0)
    etc = int(rates.get('etc') or 0)
    known_sum = mid + fin + attend + task + participate + prac + disc + etc
    exam_sum = mid + fin
    if rate_source == 'missing':
        has_explicit_exam = False
    elif rate_source == 'eval':
        if eval_schema_v >= 2:
            if exam_sum > 0:
                has_explicit_exam = True
            else:
                mid_hidden = open_flags.get('중간고사') is False
                fin_hidden = open_flags.get('기말고사') is False
                has_explicit_exam = (
                    mid_raw is not None and fin_raw is not None
                    and known_sum >= 90
                    and not mid_hidden and not fin_hidden
                )
        else:
            # v1.8.2 이전 DS_LECTUREOPEN 파싱 결함분: examMid=0, examFinal=0 이며 합계가 90 미만이면 미표기로 강제
            if exam_sum > 0:
                has_explicit_exam = True
            elif len(eval_items) == 0 and known_sum < 90:
                has_explicit_exam = False
            else:
                has_explicit_exam = (mid_raw is not None or fin_raw is not None) and known_sum >= 90
    else:
        has_explicit_exam = (mid_raw is not None or fin_raw is not None) or known_sum >= 95
    return {
        'mid': mid, 'fin': fin, 'examSum': exam_sum,
        'attend': attend, 'task': task, 'participate': participate,
        'prac': prac, 'disc': disc, 'etc': etc,
        'knownSum': known_sum, 'hasExplicitExam': has_explicit_exam,
        'rateSource': rate_source or 'legacy',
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
    course_name = str(s.get('name') or '').strip()
    is_capstone = bool(CAPSTONE_NAME_RE.search(course_name))
    has_team = is_capstone or bool(re.search(r'팀\s*플|팀\s*과제|팀\s*프로젝트|조별|그룹\s*과제|모둠|협동\s*프로젝트', clean_text))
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

    if task == 0 and prac == 0 and not is_capstone:
        task_burden = '없음'
    elif is_capstone:
        task_burden = '높음'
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
        'oneLine': '졸업작품·캡스톤 필수 프로젝트 과목으로 장기 개발·발표 부담이 있습니다.' if is_capstone else ' '.join(summary_parts),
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


_SYSTEM_HASH = hashlib.sha256(HONEY_SYSTEM.encode('utf-8')).hexdigest()[:8]


def _prompt_cache_key(model: str, prompt: str) -> str:
    return hashlib.sha256(f"{model}|{PROMPT_VER}|{_SYSTEM_HASH}|{prompt}".encode('utf-8')).hexdigest()[:16]


def build_prompt(s: dict, rev: dict | None = None) -> str:
    rates = s.get('rates') or {}
    rs = rate_summary(s)
    wk_hrs = parse_weekly_hours(s.get('time', ''))
    cred = s.get('credit', '')
    week_lines = []
    for w in (s.get('weeks') or [])[:16]:
        if not isinstance(w, dict):
            continue
        wtxt = f"{w.get('week', '')}주: {w.get('theme', '')} | {w.get('content', '')[:140]} | 방법:{w.get('method', '')}"
        if w.get('prep'):
            wtxt += f" | 준비:{str(w.get('prep'))[:60]}"
        week_lines.append(wtxt.strip())

    lines = [
        f"과목명: {s.get('name', '')} ({s.get('dept', '')} · {s.get('kind', '')} · {cred}학점 · {s.get('year', '')} {s.get('term', '')} {s.get('bunban', '')}분반)",
        f"담당교수: {s.get('prof', '')} | 시간/강의실: {s.get('time', '') or '미표기'} (주당 {wk_hrs:g}h)",
        f"강의방식: {s.get('method', '') or ('이러닝' if s.get('mode') == 'elearn' else '대면')} / 평가방식: {s.get('evalType', '미표기')}",
        (f"성적평가방법(%): 중간={rates.get('examMid', 0)}, 기말={rates.get('examFinal', 0)}, "
         f"출석={rates.get('attend', 0)}, 과제={rates.get('task', 0)}, 수업참여도={rates.get('participate', 0)}, "
         f"실습/발표={rates.get('prac', 0)}, 토론={rates.get('discuss', 0)}, 기타={rates.get('etc', 0)} "
         f"(표기합계={rs['knownSum']}%, 시험명시={'예' if rs['hasExplicitExam'] else '아니오'})"),
        f"주교재: {(s.get('book') or '미기재')[:180]}",
        f"선수학습: {(s.get('pre') or '없음')[:300]}",
        f"수업규칙: {(s.get('rules') or '없음')[:1000]}",
        f"강의개요: {(s.get('desc') or '')[:900]}",
        f"강의목표: {(s.get('goal') or '')[:500]}",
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
            et_parts.append(detail_str[:220])
        exm = rev.get('examMeta') if isinstance(rev.get('examMeta'), dict) else {}
        if exm and int(exm.get('total') or 0) > 0:
            ex_bits = [f"총 {exm.get('total')}건"]
            if exm.get('mid'):
                ex_bits.append(f"중간 {exm['mid']}")
            if exm.get('final'):
                ex_bits.append(f"기말 {exm['final']}")
            if exm.get('latestTerm'):
                ex_bits.append(str(exm['latestTerm']))
            et_parts.append(f"시험정보({', '.join(ex_bits)})")
        if et_parts:
            lines.append(f"[에브리타임 강의평] {' · '.join(et_parts)}")
        raw_revs = [str(r) for r in (rev.get('reviews') or []) if r]
        crit_re_p = re.compile(r'최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|과제|팀플|조별|발표|퀴즈|지각|지루|별로|후회|힘들|소감문|보고서|호불호|독학|불리|암기|⭐[12]|⭐3\.[0-5]')
        crits_p = [r for r in raw_revs if crit_re_p.search(r)]
        rest_p = [r for r in raw_revs if not crit_re_p.search(r)]
        if raw_revs:
            lines.append(f"[수강평 통계] 총 {len(raw_revs)}건 중 주의/부담 언급 {len(crits_p)}건 · 일반/긍정 {len(rest_p)}건")
        ordered_revs = (crits_p + rest_p)[:80]
        for rv in ordered_revs:
            lines.append(f"- 수강평: {rv[:600]}")
    return '\n'.join(lines)


def ai_analyze(s: dict, ai: gp.Ollama | None, use_cache: bool = True, rev: dict | None = None) -> tuple[dict, bool]:
    """(분석딕셔너리, AI실행여부) 반환"""
    h_res = heuristic_analyze(s)
    if ai is None:
        return h_res, False

    SYL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    prompt = build_prompt(s, rev)
    key_hash = _prompt_cache_key(ai.model, prompt)
    cache_file = SYL_CACHE_DIR / f"{s.get('sbjtId', 'x')}_{key_hash}.json"
    if use_cache and cache_file.exists():
        try:
            cached_out = json.loads(cache_file.read_text(encoding='utf-8'))
            if isinstance(cached_out, dict):
                cached_out.pop('_meta', None)
            return cached_out, False
        except Exception:
            pass

    out = ai.chat_json(HONEY_SYSTEM, prompt, HONEY_SCHEMA, num_predict=1024)
    # 원문 숫자 기준(examTotal == 0 등)은 휴리스틱으로 안전 보정 + cons에 '없음' 오기입 필터링
    rates = s.get('rates') or {}
    exam_sum = int(rates.get('examMid') or 0) + int(rates.get('examFinal') or 0)
    if exam_sum == 0 and rate_summary(s)['hasExplicitExam']:
        out['examBurden'] = '없음'
    out['cons'] = [c for c in (out.get('cons') or []) if isinstance(c, str) and c.strip() and not re.search(r'^(?:없음|없어|적음)$|단점\s*없', c)]
    out['pros'] = [p for p in (out.get('pros') or []) if isinstance(p, str) and p.strip()]
    out['auditReasons'] = [r.strip() for r in (out.get('auditReasons') or []) if isinstance(r, str) and r.strip()][:10]
    out['_meta'] = {
        'sbjtId': str(s.get('sbjtId') or '').strip(),
        'year': str(s.get('year') or '').strip(),
        'term': str(s.get('term') or '').strip(),
        'name': str(s.get('name') or '').strip(),
    }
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
    cname = str(s.get('name') or '').strip()
    if CAPSTONE_NAME_RE.search(cname):
        score = min(score, 58)
    elif FRESHMAN_GUIDE_RE.search(cname) or (detect_grade_scale(s) == 'P/NP' and 0 < cred <= 1):
        score = min(score, 64)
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
<title>수강픽 · CoursePick — 건국대 글로컬 강의·수강평 통합 가이드</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0%25' stop-color='%2310b981'/%3E%3Cstop offset='100%25' stop-color='%230284c7'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='18' fill='url(%23g)'/%3E%3Cpath d='M18 33l9 9 19-20' fill='none' stroke='%23ffffff' stroke-width='6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
  :root {{
    --bg:#080c14;
    --bg-elev:#0f1623;
    --glass:linear-gradient(160deg, rgba(255,255,255,0.06) 0%, rgba(255,255,255,0.018) 50%, rgba(13,19,31,0.84) 100%);
    --glass-hover:linear-gradient(160deg, rgba(255,255,255,0.09) 0%, rgba(255,255,255,0.03) 50%, rgba(17,25,40,0.92) 100%);
    --glass-bar:linear-gradient(145deg, rgba(20,27,41,0.82), rgba(13,18,29,0.74));
    --panel:rgba(13, 19, 30, 0.65);
    --input-bg:rgba(9, 13, 22, 0.92);
    --line:rgba(255, 255, 255, 0.08);
    --line-strong:rgba(255, 255, 255, 0.14);
    --rim:inset 0 1px 0 rgba(255, 255, 255, 0.16);
    --shadow:0 12px 32px rgba(0, 0, 0, 0.34);
    --accent:#10b981;
    --accent-txt:#34d399;
    --accent-soft:rgba(16, 185, 129, 0.13);
    --blue:#3b82f6;
    --sky:#38bdf8;
    --amber:#f59e0b;
    --danger:#ef4444;
    --danger-txt:#fca5a5;
    --text:#f3f6fb;
    --text-sub:#cbd5e1;
    --muted:#8a96a8;
    --radius-card:20px;
    --radius-ctrl:12px;
    --ease:cubic-bezier(0.22, 1, 0.36, 1);
  }}
  body.light {{
    --bg:#f4f6f9;
    --bg-elev:#ffffff;
    --glass:linear-gradient(165deg, rgba(255,255,255,0.95) 0%, rgba(250,252,255,0.88) 100%);
    --glass-hover:linear-gradient(165deg, #ffffff 0%, #f8fafc 100%);
    --glass-bar:linear-gradient(145deg, rgba(255,255,255,0.9), rgba(248,250,252,0.84));
    --panel:#f8fafc;
    --input-bg:#ffffff;
    --line:rgba(15, 23, 42, 0.08);
    --line-strong:rgba(15, 23, 42, 0.13);
    --rim:inset 0 1px 0 rgba(255, 255, 255, 1);
    --shadow:0 8px 24px rgba(15, 23, 42, 0.05);
    --accent:#059669;
    --accent-txt:#047857;
    --accent-soft:rgba(5, 150, 105, 0.10);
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
    line-height:1.5; position:relative; overflow-x:hidden;
  }}
  body::before {{
    content:""; position:fixed; inset:0; z-index:-1; pointer-events:none;
    background:
      radial-gradient(circle 680px at 10% 4%, rgba(16, 185, 129, 0.10), transparent 62%),
      radial-gradient(circle 620px at 90% 8%, rgba(37, 99, 235, 0.09), transparent 60%);
  }}
  body.light::before {{
    background:
      radial-gradient(circle 720px at 12% 6%, rgba(16, 185, 129, 0.06), transparent 64%),
      radial-gradient(circle 660px at 88% 8%, rgba(59, 130, 246, 0.06), transparent 62%);
  }}
  body.modal-open {{ overflow:hidden; }}
  .wrap {{ max-width:1320px; margin:0 auto; padding:18px 24px 96px; }}
  .ico {{ width:14px; height:14px; flex:none; vertical-align:-2px; }}

  /* Corporate Editorial Sticky Topbar */
  .topbar {{
    position:sticky; top:12px; z-index:40;
    display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;
    padding:12px 18px; margin-bottom:16px;
    background:var(--glass-bar);
    backdrop-filter:saturate(180%) blur(24px); -webkit-backdrop-filter:saturate(180%) blur(24px);
    border:1px solid var(--line-strong); border-radius:20px;
    box-shadow:var(--shadow), var(--rim);
  }}
  .brand {{ display:flex; align-items:center; gap:12px; }}
  .brand-mark {{
    width:38px; height:38px; flex:none; border-radius:12px;
    box-shadow:0 6px 16px rgba(16,185,129,0.28), inset 0 1px 0 rgba(255,255,255,0.35);
  }}
  .brand-title-row {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
  h1 {{ margin:0; font-size:19px; font-weight:800; letter-spacing:-0.03em; color:var(--text); }}
  .brand-subtag {{
    font-size:10.5px; font-weight:700; letter-spacing:0.04em; text-transform:uppercase;
    padding:2px 8px; border-radius:999px;
    background:var(--accent-soft); color:var(--accent-txt); border:1px solid rgba(16,185,129,0.25);
  }}
  .sub {{ color:var(--muted); font-size:12px; letter-spacing:-0.01em; margin-top:2px; }}
  .top-actions {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
  .navbtn, .icon-pill {{
    text-decoration:none; padding:8px 13px; border-radius:12px;
    border:1px solid var(--line-strong); color:var(--text);
    background:rgba(255, 255, 255, 0.05); font-size:12.5px; font-weight:600;
    cursor:pointer; font-family:inherit; display:inline-flex; align-items:center; gap:6px;
    transition:all .18s var(--ease); white-space:nowrap;
  }}
  body.light .navbtn, body.light .icon-pill {{ background:#ffffff; color:#0f172a; box-shadow:0 1px 2px rgba(15,23,42,0.04); }}
  .navbtn:hover, .icon-pill:hover {{ border-color:var(--accent); transform:translateY(-1px); }}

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
    display:grid; grid-template-columns:minmax(210px, 1.7fr) repeat(5, minmax(112px, 1fr));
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
    display:inline-flex; align-items:center; gap:5px;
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
    display:inline-flex; align-items:center; gap:4px; font-size:11px; font-weight:700;
    padding:2px 8px; border-radius:7px; margin:0 5px 3px 0; letter-spacing:-0.01em;
  }}
  .cattag .ico, .b .ico, .con-box strong .ico, .et-angle b .ico {{ width:12px; height:12px; vertical-align:0; }}
  .cattag.lib {{ background:rgba(56,189,248,.16); color:#7dd3fc; }}
  .cattag.maj {{ background:rgba(16,185,129,.16); color:#6ee7b7; }}
  .cattag.etc {{ background:rgba(245,158,11,.16); color:#fcd34d; }}
  .cattag.pnp {{ background:rgba(168,85,247,.18); color:#d8b4fe; border:1px solid rgba(168,85,247,.32); }}
  .cattag.abcd {{ background:rgba(45,212,191,.13); color:#5eead4; border:1px solid rgba(45,212,191,.26); }}
  .cattag.et {{ background:rgba(245,158,11,.16); color:#fde68a; border:1px solid rgba(245,158,11,.35); }}
  .cattag.exinfo {{ background:rgba(99,102,241,.18); color:#c7d2fe; border:1px solid rgba(129,140,248,.38); }}
  .cattag.term-pill {{ background:rgba(14,165,233,.16); color:#7dd3fc; border:1px solid rgba(56,189,248,.32); }}
  .cattag.warn-pill {{ background:rgba(239,68,68,.18); color:#fecaca; border:1px solid rgba(248,113,113,.38); }}
  .cattag.cap-pill {{ background:rgba(234,88,12,.2); color:#fdba74; border:1px solid rgba(251,146,60,.4); }}
  .cattag.fresh-pill {{ background:rgba(139,92,246,.2); color:#ddd6fe; border:1px solid rgba(167,139,250,.4); }}
  .cattag.req-pill {{ background:rgba(244,63,94,.16); color:#fda4af; border:1px solid rgba(244,63,94,.36); }}
  body.light .cattag.lib {{ color:#0369a1; }}
  body.light .cattag.maj {{ color:#047857; }}
  body.light .cattag.etc {{ color:#b45309; }}
  body.light .cattag.pnp {{ color:#7e22ce; }}
  body.light .cattag.abcd {{ color:#0f766e; }}
  body.light .cattag.et {{ color:#b45309; background:rgba(245,158,11,0.14); }}
  body.light .cattag.exinfo {{ color:#4338ca; background:rgba(99,102,241,0.12); }}
  body.light .cattag.term-pill {{ color:#0369a1; background:rgba(14,165,233,0.12); }}
  body.light .cattag.warn-pill {{ color:#b91c1c; }}
  body.light .cattag.cap-pill {{ color:#c2410c; background:rgba(234,88,12,0.12); }}
  body.light .cattag.fresh-pill {{ color:#6d28d9; background:rgba(139,92,246,0.12); }}
  body.light .cattag.req-pill {{ color:#be123c; background:rgba(244,63,94,0.12); }}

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
  .con-box strong {{ font-weight:800; display:inline-flex; align-items:center; gap:5px; margin-right:4px; }}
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
  .b {{ display:inline-flex; align-items:center; gap:4px; font-size:11.5px; font-weight:600; padding:4px 9px; border-radius:9px; background:var(--panel); border:1px solid var(--line); color:var(--text-sub); }}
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
  .et-angle b {{ display:inline-flex; align-items:center; gap:4px; margin-right:4px; font-size:11px; letter-spacing:-0.01em; vertical-align:middle; }}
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
  .et-more-wrap {{
    margin-top:4px; border-top:1px dashed var(--line); padding-top:6px;
  }}
  .et-more-wrap summary {{
    cursor:pointer; font-size:11.5px; font-weight:700; color:var(--accent-txt); list-style:none;
    display:inline-flex; align-items:center; gap:4px;
  }}
  .et-more-wrap summary::-webkit-details-marker {{ display:none; }}
  .et-more-list {{ display:flex; flex-direction:column; gap:5px; margin-top:7px; }}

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
  .axis-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:10px; }}
  .axis-item {{ background:rgba(255,255,255,0.03); border:1px solid var(--line); border-radius:12px; padding:9px 11px; }}
  .axis-top {{ display:flex; justify-content:space-between; font-size:11.5px; font-weight:700; margin-bottom:6px; color:var(--text-sub); }}
  .axis-bar {{ height:6px; border-radius:999px; background:rgba(148,163,184,0.18); overflow:hidden; }}
  .axis-bar i {{ display:block; height:100%; border-radius:999px; }}
  .fit-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(240px, 1fr)); gap:10px; }}
  .fit-box {{ border-radius:14px; padding:10px 12px; font-size:12.5px; line-height:1.55; }}
  .fit-box.good {{ background:rgba(16,185,129,0.10); border:1px solid rgba(16,185,129,0.3); color:var(--accent-txt); }}
  .fit-box.avoid {{ background:rgba(239,68,68,0.12); border:1px solid rgba(248,113,113,0.35); color:var(--danger-txt); }}
  .cmp-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:12px; }}
  .cmp-card {{ background:var(--panel); border:1px solid var(--line-strong); border-radius:18px; padding:14px; display:flex; flex-direction:column; gap:9px; }}
  .cmp-row {{ font-size:12.2px; display:flex; justify-content:space-between; gap:8px; padding:5px 0; border-bottom:1px dashed var(--line); }}
  .ev-sec-wrap {{ display:flex; flex-direction:column; gap:10px; max-height:380px; overflow-y:auto; padding-right:4px; }}
  .ev-sec {{ background:rgba(255,255,255,0.025); border:1px solid var(--line-strong); border-radius:14px; padding:11px 13px; }}
  body.light .ev-sec {{ background:#ffffff; }}
  .ev-head {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; font-size:12.5px; padding-bottom:7px; border-bottom:1px dashed var(--line); margin-bottom:7px; }}
  .ev-list {{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:5px; }}
  .ev-item {{ display:flex; align-items:flex-start; gap:7px; font-size:12px; line-height:1.48; color:var(--text-sub); }}
  .ev-lvl {{ flex:none; font-size:10.5px; font-weight:800; padding:1px 7px; border-radius:6px; margin-top:1px; white-space:nowrap; }}
  .ev-lvl.danger {{ background:rgba(239,68,68,0.18); color:var(--danger-txt); border:1px solid rgba(248,113,113,0.4); }}
  .ev-lvl.warn {{ background:rgba(245,158,11,0.16); color:#fbbf24; border:1px solid rgba(245,158,11,0.35); }}
  body.light .ev-lvl.warn {{ color:#b45309; }}
  .ev-lvl.info {{ background:rgba(148,163,184,0.14); color:var(--muted); border:1px solid var(--line-strong); }}
  .ev-lvl.ok {{ background:rgba(16,185,129,0.14); color:var(--accent-txt); border:1px solid rgba(16,185,129,0.32); }}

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
  .card:hover {{ transform:translateY(-2px); border-color:rgba(16,185,129,0.28); box-shadow:0 16px 36px rgba(0,0,0,0.38), var(--rim); }}
  body.light .card:hover {{ box-shadow:0 14px 30px rgba(15,23,42,0.09), var(--rim); }}
  @keyframes cardIn {{ from {{ opacity:0; transform:translateY(6px); }} to {{ opacity:1; transform:none; }} }}
  .card {{ animation:cardIn .22s var(--ease) both; transition:transform .18s var(--ease), border-color .18s var(--ease), box-shadow .18s var(--ease); }}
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
    <div class="brand">
      <svg class="brand-mark" viewBox="0 0 40 40" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <defs>
          <linearGradient id="cpBrandGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#10b981"/>
            <stop offset="100%" stop-color="#0284c7"/>
          </linearGradient>
        </defs>
        <rect width="40" height="40" rx="11" fill="url(#cpBrandGrad)"/>
        <path d="M11 13.5c0-1.1.9-2 2-2h5.2c1.2 0 2.3.6 2.8 1.6.5-1 1.6-1.6 2.8-1.6H27c1.1 0 2 .9 2 2v12.2c0 1.1-.9 2-2 2h-4.5c-1.1 0-2 .6-2.5 1.4-.5-.8-1.4-1.4-2.5-1.4H13c-1.1 0-2-.9-2-2V13.5z" fill="rgba(255,255,255,0.16)" stroke="#ffffff" stroke-width="1.7" stroke-linejoin="round"/>
        <path d="M15.2 20.3l3.1 3.1 6.5-6.6" fill="none" stroke="#ffffff" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <div>
        <div class="brand-title-row">
          <h1>수강픽</h1>
          <span class="brand-subtag">CoursePick</span>
        </div>
        <div class="sub" id="metaLine"></div>
      </div>
    </div>
    <div class="top-actions">
      <button type="button" class="icon-pill" id="themeBtn" title="라이트/다크 전환"></button>
      <a class="navbtn" href="index.html" id="homeLink"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5"/><path d="m12 19-7-7 7-7"/></svg> 공지 줍줍으로 돌아가기</a>
    </div>
  </div>
  <div class="banner" id="aiBanner"></div>
  <div class="kpi-deck" id="kpiDeck"></div>
  <div class="cats" id="catTabs"></div>
  <div class="toolbar">
    <div class="search-wrap" id="searchWrap">
      <span class="search-ico" aria-hidden="true"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg></span>
      <input type="search" id="q" placeholder="과목명 · 교수명 · 학과 · 주의사항 · 후기 검색…">
      <span class="search-kbd">/</span>
      <button type="button" class="search-clear" id="qClear" aria-label="검색어 지우기">✕</button>
    </div>
    <select id="deptSelect"><option value="all">전체 학과/학부</option></select>
    <select id="kindSelect"><option value="all">이수구분 전체</option></select>
    <select id="termSelect">
      <option value="all">개설학기 전체</option>
      <option value="1">1학기 개설</option>
      <option value="2">2학기 개설</option>
      <option value="both">1·2학기 모두 개설</option>
    </select>
    <select id="gradeSelect">
      <option value="all">평가방식 전체</option>
      <option value="ABCD">ABCD 학점만</option>
      <option value="P/NP">P/NP (패스/논패스)</option>
    </select>
    <select id="sort">
      <option value="score">추천 지수 높은 순</option>
      <option value="et">에타 평점·후기 순</option>
      <option value="lowcons">주의사항 적은 순</option>
      <option value="exam">시험 비중 낮은 순</option>
      <option value="name">과목명 순</option>
    </select>
  </div>
  <div class="chips" id="chips"></div>
  <div class="dept-chips" id="deptChips"></div>
  <div class="summary-bar">
    <span id="shownCount"></span>
    <span style="display:inline-flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <label class="grp-opt"><input type="checkbox" id="excludeMed"> 의학과·의예과 제외</label>
      <label class="grp-opt"><input type="checkbox" id="excludeSports"> 운동·구기 제외</label>
      <label class="grp-opt"><input type="checkbox" id="groupSame" checked> 같은 과목(분반) 묶기</label>
      <span id="resetBtn" style="cursor:pointer;color:var(--accent-txt);font-weight:700;display:none" onclick="resetFilters()">필터 초기화</span>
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
    <button type="button" class="cmp-go" id="cmpGoBtn">나란히 비교하기</button>
  </div>
</div>
<button type="button" class="top-btn" id="topBtn" title="맨 위로"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m18 15-6-6-6 6"/></svg></button>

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
let termVal = 'all';
let gradeVal = 'all';
let cond = 'all';

const LS_SAVED = 'kku_honey_saved_v1';
const LS_CMP = 'kku_honey_cmp_v1';
const LS_THEME = 'kku_honey_theme_v1';
let savedSet = new Set(JSON.parse(localStorage.getItem(LS_SAVED) || '[]'));
let compareIds = JSON.parse(localStorage.getItem(LS_CMP) || '[]');

const svgIco = (d, fill = 'none') => `<svg class="ico" viewBox="0 0 24 24" fill="${{fill}}" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${{d}}</svg>`;
const ICO = {{
  sun: svgIco('<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'),
  moon: svgIco('<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>'),
  layers: svgIco('<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/>'),
  award: svgIco('<circle cx="12" cy="8" r="6"/><path d="M15.477 12.89 17 22l-5-3-5 3 1.523-9.11"/>'),
  shield: svgIco('<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>'),
  alert: svgIco('<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>'),
  star: svgIco('<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>'),
  chat: svgIco('<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'),
  file: svgIco('<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>'),
  heart: svgIco('<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>'),
  heartFill: svgIco('<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>', 'currentColor'),
  calendar: svgIco('<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>'),
  clock: svgIco('<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>'),
  scale: svgIco('<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="M7 21h10"/><path d="M12 3v18"/><path d="M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2"/>'),
  search: svgIco('<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>'),
  check: svgIco('<path d="M20 6 9 17l-5-5"/>'),
  target: svgIco('<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>'),
  thumbUp: svgIco('<path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/>'),
  thumbDown: svgIco('<path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/>'),
  info: svgIco('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>'),
  chart: svgIco('<path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/>'),
  users: svgIco('<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>'),
  book: svgIco('<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>'),
  refresh: svgIco('<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>')
}};

if (localStorage.getItem(LS_THEME) === 'light') {{
  document.body.classList.add('light');
}}
const syncThemeBtn = () => {{
  const isLight = document.body.classList.contains('light');
  document.getElementById('themeBtn').innerHTML = isLight ? `${{ICO.moon}} 다크 모드` : `${{ICO.sun}} 라이트 모드`;
}};
syncThemeBtn();
document.getElementById('themeBtn').addEventListener('click', () => {{
  document.body.classList.toggle('light');
  localStorage.setItem(LS_THEME, document.body.classList.contains('light') ? 'light' : 'dark');
  syncThemeBtn();
}});

const CONDS = [
  ['all', '전체 조건'],
  ['top', 'S·A급 추천'],
  ['nocons', `${{ICO.shield}} 주의사항 없음`],
  ['hascons', `${{ICO.alert}} 주의사항 모아보기`, 'warn-chip'],
  ['noexam', '시험 없음(0%)'],
  ['noteam', '팀플 없음'],
  ['nopres', '발표 없음'],
  ['elearn', '이러닝/비대면'],
  ['rated', `${{ICO.star}} 에타 평점`],
  ['reviews', `${{ICO.chat}} 다각도 후기`],
  ['examinfo', `${{ICO.file}} 시험정보 보유`],
  ['capstone', '🎓 졸업필수·졸작'],
  ['saved', `${{ICO.heart}} 찜한 과목`]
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
const isMedCourse = (c) => /^의학(?:과|부)?$|^의예과$|의과대학/.test(String(c.dept || '').trim());
if (localStorage.getItem('kku_honey_exmed_v1') === '1') {{
  const exMedEl = document.getElementById('excludeMed');
  if (exMedEl) exMedEl.checked = true;
}}
const fmtRate = (v, explicit) => (v !== null && v !== undefined) ? `${{v}}%` : (explicit ? '0%' : '-');

const negStripRe = /(?:안\\s*빡\\S*|빡세지\\s*않\\S*|안\\s*어렵\\S*|어렵지\\s*않\\S*|힘들지\\s*않\\S*|과제.{0,3}없\\S*|팀플.{0,3}없\\S*|조모임.{0,3}없\\S*|발표.{0,3}없\\S*|시험.{0,3}없\\S*|퀴즈.{0,3}없\\S*|부담.{0,3}(?:없|적)\\S*)/g;
const critRe = /최악|아깝|말릴|도망|거르|거름|걸러|지뢰|헬강|비추|듣지\\s*마|들으면\\s*안|피하|노답|답\\s*없|쓰레기|개판|엉망|문제.{0,4}많|성격.{0,6}(?:문제|이상|괴팍|별나|짜증|무서)|갑질|무시|반말|꼰대|불편|불쾌|짜증|빡치|열받|화나|답답|한숨|실망|노잼|졸림|잠옴|수면제|독학|방치|대충|성의\\s*없|무성의|똑같은\\s*거|재탕|우려먹|복붙|편파|불친절|성의|감점|눈치|빡세|빡셈|깐깐|어렵|어려웠|과제.{0,6}많|매주\\s*과제|밤샘|밤을.{0,4}샜|팀플.{0,6}많|발표.{0,6}많|매일\\s*발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜게|성적.{0,6}(?:안\\s*주|짜|박|낮)|학점.{0,6}(?:안\\s*주|짜|박|낮)|재수강|드랍|철회|배운\\s*게\\s*없|남는\\s*게\\s*없|도움.{0,4}안|이해.{0,4}안|못\\s*알아듣|두서없|중구난방|버겁|과부하|극악|지옥|⭐[12](?:\\.\\d+)?\\b|⭐3\\.[0-3]\\b/;
const posRe = /꿀강|꿀과목|꿀팁|추천|강추|최고|좋아|좋음|좋았|좋은|좋으|만족|유익|재밌|재미있|흥미롭|친절|열정|자상|천사|레전드|최애|취저|취향|너그럽|너그러|잘\\s*주|퍼주|혜자|편하|편함|편했|수월|무난|깔끔|명강의|명강|이해.{0,4}(?:잘|쏙쏙|쉽)|쉽고|쉽게|배려|감사|다정|유쾌|재치|핵심만|알차|보람|들으세요|꼭\\s*들|후회\\s*없|⭐4\\.[5-9]\\b|⭐5(?:\\.0)?\\b/;
const tipRe = /소감문|감상문|보고서|레포트|현장\\s*(?:답사|실습)|체험|외부\\s*특강|직접\\s*(?:구해|호명)|출결|전자출결|교재|원서|노트북|준비물|재료비|영어|암기|호불호|절대평가|일찍\\s*끝|예습|면담|상담|인턴|발표|ppt|피피티/i;

function classifyReviewAngle(text) {{
  const cleaned = String(text || '').replace(negStripRe, ' ');
  if (critRe.test(cleaned)) return 'crit';
  if (tipRe.test(cleaned)) return 'tip';
  if (posRe.test(cleaned)) return 'pos';
  return 'tip';
}}

function gatherCourseCons(item) {{
  const c = item.rep || item;
  const best = item.bestRated;
  const low = item.lowestRated;
  const extraCons = (c.cons || []).filter(x => !/^(?:팀플\\/조별활동\\s*있음|발표\\s*포함)$/.test(String(x).trim()));
  const out = [...extraCons];
  if (low && best && best.etRating >= 3.8 && low.etRating <= 2.9) {{
    out.unshift(`교수 편차 큼 (최고 ${{best.prof||'미상'}} ★${{best.etRating}} ↔ ${{low.prof||'미상'}} ★${{low.etRating}})`);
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
  const byBody = new Map();
  const revRank = (s) => (/년\s*[12여름겨울]+학기/.test(s) ? 2 : 0) + (/⭐/.test(s) ? 1 : 0);
  const normBody = (s) => s
    .replace(/^\[[^\]]+\]\s*/, '')
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#0?39;/g, "'")
    .replace(/\\s+/g, ' ').trim();
  const sortedSecs = [...secs].sort((a, b) => ((a.etRating ?? 99) - (b.etRating ?? 99)));
  for (const s of sortedSecs) {{
    for (const raw of (s.etReviews || [])) {{
      const t = String(raw || '').replace(/\\s+/g, ' ').trim();
      if (!t) continue;
      const bodyKey = normBody(t);
      if (!bodyKey) continue;
      const prev = byBody.get(bodyKey);
      if (!prev || revRank(t) > revRank(prev.text) || (revRank(t) === revRank(prev.text) && t.length > prev.text.length)) {{
        byBody.set(bodyKey, {{ text: t, prof: s.prof || '', rating: s.etRating }});
      }}
    }}
  }}
  const pos = [], crit = [], tip = [];
  for (const entry of byBody.values()) {{
    const angle = classifyReviewAngle(entry.text);
    if (angle === 'crit') crit.push(entry);
    else if (angle === 'tip') tip.push(entry);
    else pos.push(entry);
  }}
  return {{ pos, crit, tip, total: byBody.size }};
}}

function termCodeToLabel(t) {{
  if (t === 'B01011') return '1학기';
  if (t === 'B01012') return '2학기';
  if (t === 'B01014') return '여름학기';
  if (t === 'B01015') return '겨울학기';
  return '';
}}

let allOfferingsByKey = new Map();
function buildOfferingIndex() {{
  const tmp = new Map();
  for (const c of (DATA.courses || [])) {{
    const k = courseKey(c);
    if (!tmp.has(k)) tmp.set(k, []);
    tmp.get(k).push(c);
  }}
  const out = new Map();
  for (const [k, list] of tmp.entries()) {{
    const slots = [];
    const seenSlot = new Set();
    let has1 = false, has2 = false, latestYear = '', latestTerm = '';
    for (const s of list) {{
      const yr = String(s.year || '').trim();
      const tm = String(s.term || '').trim();
      const tLbl = termCodeToLabel(tm);
      if (tm === 'B01011') has1 = true;
      if (tm === 'B01012') has2 = true;
      if (yr && (yr > latestYear || (yr === latestYear && tm > latestTerm))) {{
        latestYear = yr;
        latestTerm = tm;
      }}
      if (yr || tLbl) {{
        const slotStr = `${{yr ? yr.slice(-2) + '년 ' : ''}}${{tLbl || tm}}`.trim();
        if (!seenSlot.has(slotStr)) {{
          seenSlot.add(slotStr);
          slots.push({{ sortKey: `${{yr}}_${{tm}}`, text: slotStr }});
        }}
      }}
    }}
    slots.sort((a, b) => b.sortKey.localeCompare(a.sortKey));
    const pattern = (has1 && has2) ? '1·2학기 개설' : (has1 ? '1학기 개설' : (has2 ? '2학기 개설' : (slots[0]?.text || '')));
    const latestLbl = latestYear ? `${{latestYear}}년${{termCodeToLabel(latestTerm) ? ' ' + termCodeToLabel(latestTerm) : ''}}` : termCodeToLabel(latestTerm);
    const shortLast = latestYear ? `${{latestYear.slice(-2)}}년${{termCodeToLabel(latestTerm) ? ' ' + termCodeToLabel(latestTerm) : ''}}` : '';
    out.set(k, {{ has1, has2, pattern, latestYear, latestTerm, latestLbl, shortLast, history: slots.map(x => x.text) }});
  }}
  allOfferingsByKey = out;
}}
buildOfferingIndex();

if (location.protocol.startsWith('http')) {{
  document.getElementById('homeLink').href = '/';
}}
const updateMetaLine = () => {{
  document.getElementById('metaLine').textContent =
    `건국대 글로컬 · 총 ${{(DATA.count||0).toLocaleString('ko-KR')}}분반${{DATA.etCount ? ` · 수강후기 ${{DATA.etCount.toLocaleString('ko-KR')}}건 연동` : ''}} · 업데이트 ${{(DATA.generatedAt||'').slice(0,16).replace('T',' ')}}`;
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
  buildOfferingIndex();
  indexCourses();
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
      ? `${{ICO.refresh}} 최신 강의계획서와 수강평 데이터를 반영하는 중입니다 (${{done || 0}}/${{total}} 완료 · 검색과 필터는 바로 이용할 수 있습니다)`
      : `${{ICO.check}} 최신 강의·수강평 업데이트가 준비되었습니다 (${{total}}건)`;
    b.innerHTML = `<span style="display:inline-flex;align-items:center;gap:6px">${{msg}}</span>` + (readyToApply
      ? `<button type="button" id="applyFreshBtn" style="display:inline-flex;align-items:center;gap:5px;background:var(--accent);color:#06281a;border:0;border-radius:9px;padding:6px 13px;font-weight:800;cursor:pointer;font-size:12.5px">${{ICO.refresh}} 최신 결과 적용</button>`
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

const indexCourses = () => {{
  for (const c of DATA.courses) {{
    c._searchBlob = `${{c.name || ''}} ${{c.prof || ''}} ${{c.dept || ''}} ${{c.kind || ''}} ${{c.time || ''}} ${{c.oneLine || ''}} ${{(c.cons || []).join(' ')}} ${{(c.etReviews || []).join(' ')}}`.toLowerCase();
    c._conCount = gatherCourseCons({{ rep: c }}).length;
    c._revCount = (c.etReviews || []).length;
    c._hasEval = c.etRating != null || c._revCount > 0 || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  }}
}};
indexCourses();

const visiblePool = () => {{
  const exMed = document.getElementById('excludeMed')?.checked;
  return exMed ? DATA.courses.filter(c => !isMedCourse(c)) : DATA.courses;
}};

function renderKpiDeck() {{
  const pool = visiblePool();
  let baseLen = 0, topN = 0, noConsN = 0, hasConsN = 0, revN = 0, savedN = 0;
  for (const c of pool) {{
    if (savedSet.has(courseKey(c))) savedN += 1;
    if (cat !== 'all' && courseCat(c) !== cat) continue;
    baseLen += 1;
    if (c.honeyScore >= 65) topN += 1;
    const cc = c._conCount ?? gatherCourseCons({{ rep: c }}).length;
    if (cc === 0) noConsN += 1;
    else hasConsN += 1;
    if ((c._revCount ?? (c.etReviews || []).length) > 0) revN += 1;
  }}
  const pills = [
    ['all', `${{ICO.layers}} 전체 과목`, `${{baseLen.toLocaleString('ko-KR')}}분반`, ''],
    ['top', `${{ICO.award}} S·A급 추천`, `${{topN.toLocaleString('ko-KR')}}건`, 'good'],
    ['nocons', `${{ICO.shield}} 주의사항 없음`, `${{noConsN.toLocaleString('ko-KR')}}건`, 'good'],
    ['hascons', `${{ICO.alert}} 주의사항 있음`, `${{hasConsN.toLocaleString('ko-KR')}}건`, 'warn'],
    ['reviews', `${{ICO.chat}} 수강평 보유`, `${{revN.toLocaleString('ko-KR')}}건`, ''],
    ['saved', `${{ICO.heart}} 찜한 과목`, `${{savedN.toLocaleString('ko-KR')}}개`, '']
  ];
  document.getElementById('kpiDeck').innerHTML = pills.map(([k, lbl, val, cls]) =>
    `<button type="button" class="kpi ${{cls}} ${{cond===k?'on':''}}" onclick="cond='${{k}}';renderChips();render();"><div class="kpi-lbl">${{lbl}}</div><div class="kpi-val">${{val}}</div></button>`
  ).join('');
}}

function renderCatTabs() {{
  const pool = visiblePool();
  const counts = {{ all: pool.length, '교양': 0, '전공': 0, '기타': 0 }};
  for (const c of pool) counts[courseCat(c)] = (counts[courseCat(c)] || 0) + 1;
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
  const inCat = visiblePool().filter(c => cat === 'all' || courseCat(c) === cat);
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
  cat = 'all'; deptVal = 'all'; kindVal = 'all'; termVal = 'all'; gradeVal = 'all'; cond = 'all';
  document.getElementById('q').value = '';
  document.getElementById('searchWrap').classList.remove('has-val');
  document.getElementById('termSelect').value = 'all';
  document.getElementById('gradeSelect').value = 'all';
  document.getElementById('excludeMed').checked = false;
  localStorage.setItem('kku_honey_exmed_v1', '0');
  document.getElementById('excludeSports').checked = false;
  renderCatTabs(); rebuildSelects(); renderChips(); render();
}}

let _flt = {{ exMed: false, exSports: false, q: '' }};
function matches(c) {{
  if (_flt.exMed && isMedCourse(c)) return false;
  if (_flt.exSports && isSportsCourse(c)) return false;
  if (cat !== 'all' && courseCat(c) !== cat) return false;
  const d = (c.dept || '미분류').trim();
  if (deptVal !== 'all' && d !== deptVal) return false;
  const k = (c.kind || '기타').trim();
  if (kindVal !== 'all' && k !== kindVal) return false;
  if (termVal !== 'all') {{
    const off = allOfferingsByKey.get(courseKey(c));
    if (termVal === '1' && c.term !== 'B01011') return false;
    if (termVal === '2' && c.term !== 'B01012') return false;
    if (termVal === 'both' && !(off?.has1 && off?.has2)) return false;
  }}
  if (gradeVal !== 'all' && courseGrade(c) !== gradeVal) return false;
  if (_flt.q && !(c._searchBlob || '').includes(_flt.q)) return false;
  if (cond === 'top') return c.honeyScore >= 65;
  if (cond === 'nocons') return (c._conCount ?? gatherCourseCons({{rep:c}}).length) === 0;
  if (cond === 'hascons') return (c._conCount ?? gatherCourseCons({{rep:c}}).length) > 0;
  if (cond === 'noexam') return (c.hasExplicitExam !== false) && (c.examTotal || 0) === 0;
  if (cond === 'noteam') return !c.hasTeamProject;
  if (cond === 'nopres') return !c.hasPresentation;
  if (cond === 'elearn') return c.mode === 'elearn' || /이러닝/.test(c.method || '');
  if (cond === 'rated') return (c.etRating != null) || ((c.etReviews || []).length > 0) || Object.keys(c.etMeta || {{}}).filter(k => k !== 'origin').length > 0;
  if (cond === 'reviews') return (c.etReviews || []).length > 0;
  if (cond === 'examinfo') return Number((c.examMeta || {{}}).total || 0) > 0;
  if (cond === 'capstone') return isCapstoneCourse(c);
  if (cond === 'saved') return savedSet.has(courseKey(c));
  return true;
}}

function getExamMeta(item) {{
  const secs = item.secs || [item.rep || item];
  let total = 0, mid = 0, fin = 0, maxLikes = 0, latestTerm = '';
  for (const s of secs) {{
    const em = s.examMeta || {{}};
    total = Math.max(total, Number(em.total || 0), Number(em.mid || 0) + Number(em.final || 0));
    mid = Math.max(mid, Number(em.mid || 0));
    fin = Math.max(fin, Number(em.final || 0));
    maxLikes = Math.max(maxLikes, Number(em.maxLikes || 0));
    if (em.latestTerm && String(em.latestTerm) > latestTerm) latestTerm = String(em.latestTerm);
  }}
  return total > 0 ? {{ total, mid, final: fin, latestTerm, maxLikes }} : null;
}}

function fmtExamMetaStr(em) {{
  if (!em) return '';
  const parts = [];
  if (em.mid) parts.push(`중간 ${{em.mid}}`);
  if (em.final) parts.push(`기말 ${{em.final}}`);
  if (em.latestTerm) parts.push(esc(em.latestTerm));
  if (em.maxLikes) parts.push(`공감 ${{em.maxLikes}}`);
  return parts.length ? `${{em.total}}건 (${{parts.join(' · ')}})` : `${{em.total}}건`;
}}

function getEtUrl(item) {{
  const secs = item.secs || [item.rep || item];
  const target = (item.bestRated && item.bestRated.etId) ? item.bestRated : secs.find(s => s.etId);
  if (target?.etId) return `https://everytime.kr/lecture/view/${{encodeURIComponent(target.etId)}}`;
  return `https://everytime.kr/lecture/search?keyword=${{encodeURIComponent((item.rep || item).name || '')}}`;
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
      String(b.year || '').localeCompare(String(a.year || '')) ||
      String(b.term || '').localeCompare(String(a.term || '')) ||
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
  if (mode === 'et') {{
    for (const g of groups) g._sortRev = collectMultiAngleReviews(g).total;
    return groups.sort((A, B) => {{
      const ar = A.bestRated?.etRating ?? A.rep.etRating ?? -1;
      const br = B.bestRated?.etRating ?? B.rep.etRating ?? -1;
      return (br - ar) || (B._sortRev - A._sortRev) || (B.rep.honeyScore - A.rep.honeyScore);
    }});
  }}
  if (mode === 'lowcons') {{
    for (const g of groups) g._sortCons = gatherCourseCons(g).length;
    return groups.sort((A, B) => (A._sortCons - B._sortCons) || (B.rep.honeyScore - A.rep.honeyScore));
  }}
  return groups.sort((A, B) => {{
    const a = A.rep, b = B.rep;
    if (mode === 'exam') return (a.examTotal - b.examTotal) || (b.honeyScore - a.honeyScore);
    if (mode === 'name') return a.name.localeCompare(b.name, 'ko');
    return (b.honeyScore - a.honeyScore) || ((b.etRating ?? -1) - (a.etRating ?? -1)) || (a.examTotal - b.examTotal);
  }});
}}

let currentItems = [];
let itemByKey = new Map();
let renderedCount = 0;
const BATCH_SIZE = 60;

const isCapstoneCourse = (c) => /종합설계|캡스톤|졸업작품|졸업설계|졸업논문|졸업연구|프로젝트종합|논문연구|포트폴리오/.test(String(c.name || '').trim());

function roleBadgesHtml(c, kinds = []) {{
  const nm = String(c.name || '').trim();
  const kAll = [String(c.kind || ''), ...(kinds || [])].join(' ');
  const out = [];
  if (isCapstoneCourse(c)) {{
    out.push(`<span class="cattag cap-pill">🎓 졸업필수·졸작</span>`);
  }} else if (/대학생활지도|건학정신과대학생활|^LC[12]$|전공설계/.test(nm) || (courseGrade(c) === 'P/NP' && Number(c.credit || 0) > 0 && Number(c.credit || 0) <= 1)) {{
    out.push(`<span class="cattag fresh-pill">🌱 1학년 필수</span>`);
  }}
  if (/전필/.test(kAll)) out.push(`<span class="cattag req-pill">📌 전공필수</span>`);
  else if (/교필/.test(kAll)) out.push(`<span class="cattag req-pill">📌 교양필수</span>`);
  return out.join('');
}}

function renderCardHtml(item) {{
  const {{ key, rep: c, secs, withRules, profs, depts, kinds, bestRated, lowestRated }} = item;
  const tierCls = c.honeyTier.startsWith('A') ? 'A' : (c.honeyTier.startsWith('B') ? 'B' : (c.honeyTier.startsWith('C') ? 'C' : ''));
  const r = c.rates || {{}};
  const rExam = (Number(r.examMid)||0) + (Number(r.examFinal)||0);
  const rTask = Number(r.task)||0;
  const rAtt = Number(r.attend)||0;
  const rEtc = (Number(r.participate)||0) + (Number(r.prac)||0) + (Number(r.discuss)||0) + (Number(r.etc)||0);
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
    ? `<span class="cattag et">${{bestRated.etRating != null ? ICO.star + ' 에타 ' + bestRated.etRating : ICO.chat + ' 후기 ' + angles.total + '건'}}${{multi && bestRated.prof ? ' · ' + esc(bestRated.prof) : ''}}</span>`
    : '';
  const off = allOfferingsByKey.get(key);
  const termPill = off?.pattern
    ? `<span class="cattag term-pill" title="개설 이력: ${{esc((off.history||[]).join(', '))}}">${{ICO.calendar}} ${{esc(off.pattern)}}${{off.shortLast ? ' · 마지막 ' + esc(off.shortLast) : ''}}</span>`
    : '';
  const examMeta = getExamMeta(item);
  const examTag = examMeta ? `<span class="cattag exinfo" title="사전 요약 정보">${{ICO.file}} 시험정보 ${{examMeta.total}}건</span>` : '';
  const warnBadge = conItems.length ? `<span class="cattag warn-pill">${{ICO.alert}} 주의 ${{conItems.length}}</span>` : '';

  const conBox = (conItems.length || c.fitAvoid)
    ? `<div class="con-box"><strong>${{ICO.alert}} 수강 전 주의사항</strong>${{conItems.length ? `<div class="con-tags">${{conItems.map(x => `<span class="ctag">${{esc(x)}}</span>`).join('')}}</div>` : ''}}${{c.fitAvoid ? `<div style="margin-top:6px;font-size:11.5px;opacity:.92;display:flex;align-items:flex-start;gap:5px">${{ICO.target}} <span><b>피해야 할 유형:</b> ${{esc(c.fitAvoid)}}</span></div>` : ''}}</div>`
    : '';
  const ws = c.weekStats || {{}};
  const wsParts = [];
  if (ws.prac) wsParts.push(`실습 ${{ws.prac}}주`);
  if (ws.pres) wsParts.push(`발표 ${{ws.pres}}주`);
  if (ws.team) wsParts.push(`팀플 ${{ws.team}}주`);
  if (ws.quiz) wsParts.push(`퀴즈 ${{ws.quiz}}주`);
  const wsPill = (ws.total && wsParts.length) ? `<span class="b">${{ICO.calendar}} ${{ws.total}}주(${{wsParts.slice(0,2).join('·')}})</span>` : '';

  const extraPros = (c.pros || []).filter(p => !/^(?:팀플|발표)\\s*없음$/.test(String(p).trim()));

  const etParts = [];
  if (bestRated || angles.total > 0 || etMetaText) {{
    const splitDiff = (lowestRated && bestRated && bestRated.etRating - lowestRated.etRating >= 0.7)
      ? `<span class="et-split-pill">교수별 편차 ${{bestRated.etRating}} ↔ ${{lowestRated.etRating}}</span>`
      : '';
    etParts.push(`<div class="et-head"><span style="display:inline-flex;align-items:center;gap:5px">${{ICO.chart}} 다각도 수강평 요약 (후기 ${{angles.total}}건${{etMetaText ? ' · ' + esc(etMetaText) : ''}})</span>${{splitDiff}}</div>`);
  }}
  if (angles.crit.length) {{
    etParts.push(...angles.crit.slice(0, 2).map((cr, idx) =>
      `<div class="et-angle et-warn-row"><b>${{ICO.thumbDown}} 단점 · 경고${{angles.crit.length > 1 ? ' ' + (idx + 1) : ''}}</b> "${{esc(cr.text)}}"${{cr.prof ? ` <small style="opacity:.8">(${{esc(cr.prof)}})</small>` : ''}}</div>`
    ));
  }}
  if (angles.tip.length) {{
    etParts.push(`<div class="et-angle et-tip-row"><b>${{ICO.info}} 조건 · 참고 팁</b> "${{esc(angles.tip[0].text)}}"</div>`);
  }}
  if (angles.pos.length) {{
    etParts.push(`<div class="et-angle et-pos-row"><b>${{ICO.thumbUp}} 긍정 평가</b> "${{esc(angles.pos[0].text)}}"</div>`);
  }}
  const extraRevs = [
    ...angles.crit.slice(2).map((r) => ({{ ...r, cls: 'et-warn-row', lbl: '단점·경고', ico: ICO.thumbDown }})),
    ...angles.tip.slice(1).map((r) => ({{ ...r, cls: 'et-tip-row', lbl: '참고·팁', ico: ICO.info }})),
    ...angles.pos.slice(1).map((r) => ({{ ...r, cls: 'et-pos-row', lbl: '긍정', ico: ICO.thumbUp }}))
  ];
  if (extraRevs.length) {{
    etParts.push(`<details class="et-more-wrap"><summary>+ 나머지 수강평 ${{extraRevs.length}}건 전체 더보기 (총 ${{angles.total}}건)</summary><div class="et-more-list">${{extraRevs.map((rv) => `<div class="et-angle ${{rv.cls}}"><b>${{rv.ico}} ${{rv.lbl}}</b> "${{esc(rv.text)}}"${{rv.prof ? ` <small style="opacity:.8">(${{esc(rv.prof)}})</small>` : ''}}</div>`).join('')}}</div></details>`);
  }}
  if (lowestRated && bestRated && lowestRated.prof !== bestRated.prof && (bestRated.etRating - lowestRated.etRating) >= 0.4) {{
    etParts.push(`<div class="et-prof-gap"><span>추천: <b>${{esc(bestRated.prof||'미상')}}</b> ${{ICO.star}} ${{bestRated.etRating}}</span><span>주의: <b>${{esc(lowestRated.prof||'미상')}}</b> ${{ICO.star}} ${{lowestRated.etRating}}</span></div>`);
  }}
  if (examMeta) {{
    etParts.push(`<div style="font-size:11.5px;color:var(--text-sub);display:flex;align-items:center;gap:5px;flex-wrap:wrap">${{ICO.file}} <span>시험정보: <b>${{fmtExamMetaStr(examMeta)}}</b> <small style="opacity:.75">(유료 시험정보 · 건수만 표시)</small></span></div>`);
  }}
  const etBox = etParts.length ? `<div class="et-box">${{etParts.join('')}}</div>` : '';
  const etSearchUrl = getEtUrl(item);
  const isSaved = savedSet.has(key);
  const isCmp = compareIds.includes(key);
  const maxEv = secs.reduce((mx, s) => Math.max(mx, (s.sectionEvidence || []).length), 0);

  return `<div class="card ${{conItems.length ? 'has-cons' : ''}}">
    <div class="head">
      <div>
        <div class="title" onclick="openDetail('${{esc(key)}}')">${{esc(c.name)}} ${{titleSub}}</div>
        <div class="meta">
          <span class="cattag ${{ccCls}}">${{cc}}</span><span class="cattag ${{gsCls}}">${{gsLabel}}</span>${{roleBadgesHtml(c, kinds)}}${{termPill}}${{etTag}}${{examTag}}${{warnBadge}}${{esc(deptText)}} · ${{esc(kindText)}} · ${{c.credit || 0}}학점 · ${{esc(profText)}}
          ${{!multi && c.time ? `<br><span style="display:inline-flex;align-items:center;gap:4px;margin-top:2px">${{ICO.clock}} ${{esc(c.time)}}</span>` : ''}}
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
        ${{(r.participate||0)?`<span>참여도 ${{r.participate}}%</span>`:''}}
        ${{(r.prac||0)?`<span>실습 ${{r.prac}}%</span>`:''}}
        ${{(r.discuss||0)?`<span>토론 ${{r.discuss}}%</span>`:''}}
        ${{(r.etc||0)?`<span>기타 ${{r.etc}}%</span>`:''}}
        ${{!explicit ? `<span style="color:var(--amber);font-weight:600">· 성적평가 비율 미표기(합계 ${{c.rateSum ?? 0}}%)</span>` : ''}}
      </div>
    </div>
    <div class="badges">
      <span class="b ${{c.hasTeamProject?'no':'ok'}}">${{c.hasTeamProject?ICO.alert+' 팀플 있음':ICO.check+' 팀플 없음'}}</span>
      <span class="b ${{c.hasPresentation?'no':'ok'}}">${{c.hasPresentation?ICO.alert+' 발표 있음':ICO.check+' 발표 없음'}}</span>
      ${{wsPill}}
      ${{extraPros.slice(0, 3).map(p=>`<span class="b ok">${{esc(p)}}</span>`).join('')}}
    </div>
    <p class="oneline">${{esc(c.oneLine)}}</p>
    ${{etBox}}
    <div class="card-foot">
      <div class="foot-left">
        <button type="button" class="act-btn ${{isSaved ? 'saved-on' : ''}}" onclick="toggleSave('${{esc(key)}}')">${{isSaved ? ICO.heartFill + ' 찜됨' : ICO.heart + ' 찜'}}</button>
        <button type="button" class="act-btn ${{isCmp ? 'cmp-on' : ''}}" onclick="toggleCompare('${{esc(key)}}')">${{isCmp ? ICO.check + ' 비교중' : ICO.scale + ' 비교'}}</button>
        <button type="button" class="act-btn detail-btn" onclick="openDetail('${{esc(key)}}')">${{ICO.search}} 상세${{maxEv ? ' · 근거 ' + maxEv : ''}}${{multi ? ' (' + secs.length + '분반)' : ''}}</button>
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
  document.getElementById('cmpGoBtn').innerHTML = active.length >= 2 ? `${{ICO.scale}} ${{active.length}}과목 비교하기` : '1개 더 담아 비교';
}}

function openDetail(key) {{
  const item = itemByKey.get(key) || groupRows(DATA.courses.filter(c => courseKey(c) === key))[0];
  if (!item) return;
  const {{ rep: c, secs, withRules, profs, depts, kinds }} = item;
  const conItems = gatherCourseCons(item);
  const angles = collectMultiAngleReviews(item);
  const examMeta = getExamMeta(item);
  const off = allOfferingsByKey.get(key);
  const etSearchUrl = getEtUrl(item);
  const renderQuoteList = (arr, emptyMsg) => arr.length
    ? arr.map(e => `<div class="angle-quote" data-prof="${{esc(e.prof || '')}}">"${{esc(e.text)}}"${{e.prof || e.rating ? `<div style="margin-top:3px;font-size:11px;color:var(--muted)">— ${{esc(e.prof || '미상')}}${{e.rating != null ? ' · ★ ' + e.rating : ''}}</div>` : ''}}</div>`).join('')
    : `<div style="font-size:12px;color:var(--muted)">${{emptyMsg}}</div>`;

  const lvlLabel = (l) => (l === 'danger' ? '위험' : (l === 'warn' ? '주의' : (l === 'ok' ? '양호' : '근거')));
  const secCards = [...secs].sort((x, y) => (x.honeyScore - y.honeyScore) || ((y.etRating ?? -1) - (x.etRating ?? -1)))
    .map(s => {{
      const evArr = Array.isArray(s.sectionEvidence) ? s.sectionEvidence : [];
      const evHtml = evArr.length
        ? `<ul class="ev-list">${{evArr.map(e => `<li class="ev-item"><span class="ev-lvl ${{esc(e.level || 'info')}}">${{lvlLabel(e.level)}}</span><span><b>[${{esc(e.tag || '근거')}}]</b> ${{esc(e.text || '')}}</span></li>`).join('')}}</ul>`
        : `<div style="font-size:12px;color:var(--muted)">상세 근거 미집계</div>`;
      return `<div class="ev-sec">
        <div class="ev-head">
          <span>${{s.term ? '[' + (s.year ? String(s.year).slice(-2) + '-' : '') + (s.term==='B01011'?'1학기':'2학기') + '] ' : ''}}<b>${{esc(s.bunban || '-')}}분반</b> · ${{esc(s.dept||'')}} · <b>${{esc(s.prof || '미상')}}</b>${{s.etRating != null ? ' · <span style="color:var(--amber);font-weight:700">★ ' + s.etRating + '</span>' : ''}}${{(s.etReviews||[]).length ? ' · 후기 ' + s.etReviews.length + '건' : ''}}${{s.time ? ' · ' + esc(s.time) : ''}}</span>
          <b style="color:${{s.honeyScore < 55 ? 'var(--danger-txt)' : 'var(--accent-txt)'}};flex:none">${{s.honeyScore}}점 (${{esc(s.honeyTier)}}) · 근거 ${{evArr.length}}건</b>
        </div>
        ${{evHtml}}
      </div>`;
    }}).join('');

  document.getElementById('detailBody').innerHTML = `
    <div class="modal-head">
      <div>
        <div style="font-size:20px;font-weight:800;letter-spacing:-0.02em">${{esc(c.name)}} <span class="sec-pill">${{secs.length}}분반</span></div>
        <div class="meta">${{roleBadgesHtml(c, kinds)}}${{esc(depts.join(', '))}} · ${{esc(kinds.join('/'))}} · ${{c.credit||0}}학점 · ${{esc(courseGrade(c))}} · 교수: ${{esc(profs.join(', ')||'미상')}}</div>
        ${{off?.pattern ? `<div style="margin-top:6px"><span class="cattag term-pill">${{ICO.calendar}} ${{esc(off.pattern)}}${{off.latestLbl ? ' · 마지막 개설: ' + esc(off.latestLbl) : ''}}</span>${{(off.history||[]).length > 1 ? `<small style="color:var(--muted);margin-left:6px">개설이력: ${{esc(off.history.join(', '))}}</small>` : ''}}</div>` : ''}}
        <div style="display:flex;gap:7px;flex-wrap:wrap;margin-top:10px">
          <button type="button" class="act-btn ${{savedSet.has(key)?'saved-on':''}}" onclick="toggleSave('${{esc(key)}}');openDetail('${{esc(key)}}')">${{savedSet.has(key)?ICO.heartFill+' 찜됨':ICO.heart+' 찜하기'}}</button>
          <button type="button" class="act-btn ${{compareIds.includes(key)?'cmp-on':''}}" onclick="toggleCompare('${{esc(key)}}');openDetail('${{esc(key)}}')">${{compareIds.includes(key)?ICO.check+' 비교 담김':ICO.scale+' 비교 담기'}}</button>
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
    ${{conItems.length ? `<div class="con-box"><strong>${{ICO.alert}} 수강 전 확인사항</strong><div class="con-tags">${{conItems.map(x => `<span class="ctag">${{esc(x)}}</span>`).join('')}}</div></div>` : `<div class="et-angle et-pos-row"><b>${{ICO.shield}} 특이 주의사항 없음</b> 현재 수집된 기준에서 뚜렷한 위험·부담 요소가 적습니다.</div>`}}
    <div class="modal-sec">
      <h3>${{ICO.chart}} 5축 핵심 지표 · 수강 적합도</h3>
      ${{(() => {{
        const a5 = c.angles5 || {{}};
        const mkAxis = (lbl, val) => {{
          if (val == null) return `<div class="axis-item"><div class="axis-top"><span>${{lbl}}</span><span style="color:var(--muted)">미집계</span></div><div class="axis-bar"><i style="width:0%"></i></div></div>`;
          const col = val >= 75 ? 'var(--accent)' : (val >= 50 ? 'var(--amber)' : 'var(--danger)');
          return `<div class="axis-item"><div class="axis-top"><span>${{lbl}}</span><span style="color:${{col}}">${{val}}점</span></div><div class="axis-bar"><i style="width:${{val}}%;background:${{col}}"></i></div></div>`;
        }};
        return `<div class="axis-grid" style="margin-bottom:11px">
          ${{mkAxis('시험 부담 여유', a5.exam)}}
          ${{mkAxis('과제·시수 여유', a5.work)}}
          ${{mkAxis('팀플·발표 여유', a5.social)}}
          ${{mkAxis('학점 너그러움', a5.grade)}}
          ${{mkAxis('에타 만족도', a5.et)}}
        </div>`;
      }})()}}
      <div class="fit-grid">
        <div class="fit-box good"><b>${{ICO.thumbUp}} 추천 대상</b><div style="margin-top:3px">${{esc(c.fitGood || '기본적인 성실 참여가 가능한 학생')}}</div></div>
        <div class="fit-box avoid"><b>${{ICO.target}} 피해야 할 유형</b><div style="margin-top:3px">${{esc(c.fitAvoid || '뚜렷한 기피 위험 요소 없음 (단, 개별 교수 편차 확인 권장)')}}</div></div>
      </div>
    </div>
    ${{examMeta ? `<div class="modal-sec" style="border-color:rgba(99,102,241,0.32)"><h3>${{ICO.file}} 시험정보 보유 현황 (사전 요약)</h3><div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-size:13px"><span>등록된 시험정보: <b>${{fmtExamMetaStr(examMeta)}}</b></span><a class="et-btn" href="${{etSearchUrl}}" target="_blank" rel="noopener">에타 시험정보 직접 확인 ↗</a></div></div>` : ''}}
    <div class="modal-sec">
      <h3>${{ICO.chat}} 다각도 수강평 전체 분석 (${{angles.total}}건)</h3>
      ${{(() => {{
        const tot = Math.max(1, angles.total);
        const pCrit = Math.round(angles.crit.length / tot * 100);
        const pTip = Math.round(angles.tip.length / tot * 100);
        const pPos = Math.max(0, 100 - pCrit - pTip);
        const allRevTxt = [...angles.crit, ...angles.tip, ...angles.pos].map(x => x.text || '');
        const kwList = [['과제', /과제|레포트|보고서/], ['팀플·조모임', /팀플|조별|조원|조모임/], ['시험', /시험|중간|기말|퀴즈/], ['출결', /출결|출석|호명|전자출결/], ['학점·성적', /학점|성적|에이플|A\+|꿀/], ['실습·코딩', /실습|코딩|로봇|프로젝트/], ['발표', /발표|피피티|PPT/], ['족보', /족보/]];
        const kwChips = kwList.map(([lbl, re]) => [lbl, allRevTxt.filter(t => re.test(t)).length]).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
        const revProfs = [...new Set([...angles.crit, ...angles.tip, ...angles.pos].map(x => x.prof).filter(Boolean))];
        return angles.total > 0 ? `<div style="margin-bottom:10px;padding:10px 12px;border-radius:12px;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;gap:8px">
          <div style="display:flex;justify-content:space-between;font-size:12px;font-weight:700;gap:8px;flex-wrap:wrap">
            <span style="color:var(--danger-txt)">단점·경고 ${{angles.crit.length}}건 (${{pCrit}}%)</span>
            <span style="color:var(--amber)">조건·팁 ${{angles.tip.length}}건 (${{pTip}}%)</span>
            <span style="color:var(--accent-txt)">긍정 ${{angles.pos.length}}건 (${{pPos}}%)</span>
          </div>
          <div style="display:flex;height:7px;border-radius:99px;overflow:hidden;background:rgba(255,255,255,0.06)">
            <i style="width:${{pCrit}}%;background:var(--danger)"></i>
            <i style="width:${{pTip}}%;background:var(--amber)"></i>
            <i style="width:${{pPos}}%;background:var(--accent)"></i>
          </div>
          ${{kwChips.length ? `<div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center"><span style="font-size:11.5px;color:var(--muted);font-weight:700">빈출 키워드:</span>${{kwChips.map(([l, n]) => `<span class="b">${{l}} ${{n}}건</span>`).join('')}}</div>` : ''}}
          ${{angles.total >= 4 ? `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
            <input type="search" id="modalRevSearch" placeholder="수강평 내용 검색 (예: 족보, 팀플, 과제)…" oninput="filterModalRevs()" style="flex:1;min-width:170px;padding:5px 9px;border-radius:8px;border:1px solid var(--line-strong);background:var(--input-bg);color:var(--text);font-size:12px">
            ${{revProfs.length > 1 ? `<select id="modalRevProf" onchange="filterModalRevs()" style="padding:5px 8px;border-radius:8px;border:1px solid var(--line-strong);background:var(--input-bg);color:var(--text);font-size:12px"><option value="all">교수 전체 (${{revProfs.length}}명)</option>${{revProfs.map(p => `<option value="${{esc(p)}}">${{esc(p)}}</option>`).join('')}}</select>` : ''}}
          </div>` : ''}}
        </div>` : '';
      }})()}}
      <div class="angle-grid" id="modalAngleGrid">
        <div class="angle-col warn"><b style="color:var(--danger-txt);font-size:12.5px;display:inline-flex;align-items:center;gap:4px">${{ICO.thumbDown}} 단점 · 경고 (${{angles.crit.length}})</b>${{renderQuoteList(angles.crit, '수집된 비판 후기 없음')}}</div>
        <div class="angle-col tip"><b style="color:var(--amber);font-size:12.5px;display:inline-flex;align-items:center;gap:4px">${{ICO.info}} 수강 조건 · 팁 (${{angles.tip.length}})</b>${{renderQuoteList(angles.tip, '추가 조건 팁 없음')}}</div>
        <div class="angle-col pos"><b style="color:var(--accent-txt);font-size:12.5px;display:inline-flex;align-items:center;gap:4px">${{ICO.thumbUp}} 긍정 평가 (${{angles.pos.length}})</b>${{renderQuoteList(angles.pos, '수집된 호평 후기 없음')}}</div>
      </div>
    </div>
    <div class="modal-sec">
      <h3>${{ICO.users}} 전체 분반 · 교수별 비교 & 반별 판별 근거 (${{secs.length}}건)</h3>
      <div class="ev-sec-wrap">${{secCards}}</div>
    </div>
    <div class="modal-sec">
      <h3>${{ICO.book}} 강의계획서 요약 · 주차 분석 · 원문</h3>
      <p class="oneline" style="margin-bottom:8px">${{esc(c.oneLine)}}</p>
      ${{(c.weekStats?.total || c.book || c.pre) ? `<div style="font-size:12px;color:var(--text-sub);margin-bottom:8px;padding:8px 10px;border-radius:10px;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;gap:4px">
        ${{c.weekStats?.total ? `<div>${{ICO.calendar}} <b>${{c.weekStats.total}}주 계획 분석:</b> 실습 ${{c.weekStats.prac||0}}주 · 발표 ${{c.weekStats.pres||0}}주 · 팀활동 ${{c.weekStats.team||0}}주 · 퀴즈 ${{c.weekStats.quiz||0}}주 · 토론 ${{c.weekStats.discuss||0}}주</div>` : ''}}
        ${{c.book ? `<div>${{ICO.book}} <b>주교재:</b> ${{esc(c.book)}}</div>` : ''}}
        ${{c.pre ? `<div>${{ICO.alert}} <b>선수학습·유의:</b> ${{esc(c.pre)}}</div>` : ''}}
      </div>` : ''}}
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
        <div style="font-size:19px;font-weight:800;display:flex;align-items:center;gap:7px">${{ICO.scale}} 선택 과목 비교 (${{items.length}}과목)</div>
        <div class="meta">주의사항·시험 비중·에타 평점과 수강후기를 한눈에 비교합니다.</div>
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
        <div class="cmp-row"><span>에타 별점</span><b>${{it.bestRated?.etRating != null ? ICO.star + ' ' + it.bestRated.etRating : '미연동'}}</b></div>
        <div class="cmp-row"><span>시험 합계</span><b>${{c.hasExplicitExam===false ? '일부 미표기' : (c.examTotal||0) + '%'}}</b></div>
        <div class="cmp-row"><span>팀플 / 발표</span><b>${{c.hasTeamProject?'있음':'없음'}} / ${{c.hasPresentation?'있음':'없음'}}</b></div>
        <div class="con-box" style="padding:8px 10px"><strong>${{ICO.alert}} 주의사항</strong>${{cons.length ? cons.map(esc).join(' · ') : '특이 주의사항 없음'}}</div>
        ${{angles.crit.length ? `<div class="et-angle et-warn-row"><b>${{ICO.thumbDown}} 주의:</b> "${{esc(angles.crit[0].text)}}"</div>` : ''}}
        ${{angles.pos.length ? `<div class="et-angle et-pos-row"><b>${{ICO.thumbUp}} 호평:</b> "${{esc(angles.pos[0].text)}}"</div>` : ''}}
      </div>`;
    }}).join('')}}</div>`;
  document.getElementById('compareModal').classList.add('open');
  document.body.classList.add('modal-open');
}}

function filterModalRevs() {{
  const q = (document.getElementById('modalRevSearch')?.value || '').trim().toLowerCase();
  const p = document.getElementById('modalRevProf')?.value || 'all';
  document.querySelectorAll('#modalAngleGrid .angle-quote').forEach((el) => {{
    const matchP = p === 'all' || (el.dataset.prof || '') === p;
    const matchQ = !q || el.textContent.toLowerCase().includes(q);
    el.style.display = (matchP && matchQ) ? '' : 'none';
  }});
}}

function closeModals() {{
  document.getElementById('detailModal').classList.remove('open');
  document.getElementById('compareModal').classList.remove('open');
  document.body.classList.remove('modal-open');
}}

function render() {{
  _flt = {{
    exMed: Boolean(document.getElementById('excludeMed')?.checked),
    exSports: Boolean(document.getElementById('excludeSports')?.checked),
    q: (document.getElementById('q')?.value || '').trim().toLowerCase()
  }};
  renderKpiDeck();
  const mode = document.getElementById('sort').value;
  const grouped = document.getElementById('groupSame').checked;
  const filtered = DATA.courses.filter(matches);
  currentItems = grouped
    ? sortGroups(groupRows(filtered), mode)
    : sortGroups(filtered.map(c => ({{ key: courseKey(c), rep: c, secs: [c], withRules: c, profs: c.prof ? [c.prof] : [], depts: c.dept ? [c.dept] : [], kinds: c.kind ? [c.kind] : [], bestRated: c._hasEval ? c : null, lowestRated: null }})), mode);
  itemByKey = new Map(currentItems.map(it => [it.key, it]));
  renderedCount = 0;

  document.getElementById('shownCount').textContent = grouped
    ? `표시 중: ${{currentItems.length.toLocaleString('ko-KR')}}개 과목 (총 ${{filtered.length.toLocaleString('ko-KR')}}분반)`
    : `표시 중: ${{filtered.length.toLocaleString('ko-KR')}}개 분반`;
  const hasFilter = cat !== 'all' || deptVal !== 'all' || kindVal !== 'all' || termVal !== 'all' || gradeVal !== 'all' || cond !== 'all' || document.getElementById('excludeMed').checked || document.getElementById('excludeSports').checked || document.getElementById('q').value.trim() !== '';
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
let qTimer = null;
qInput.addEventListener('input', () => {{
  document.getElementById('searchWrap').classList.toggle('has-val', qInput.value.trim().length > 0);
  clearTimeout(qTimer);
  qTimer = setTimeout(render, 90);
}});
document.getElementById('qClear').addEventListener('click', () => {{
  qInput.value = '';
  document.getElementById('searchWrap').classList.remove('has-val');
  qInput.focus();
  render();
}});
document.getElementById('deptSelect').addEventListener('change', (e) => {{ deptVal = e.target.value; rebuildSelects(); render(); }});
document.getElementById('kindSelect').addEventListener('change', (e) => {{ kindVal = e.target.value; render(); }});
document.getElementById('termSelect').addEventListener('change', (e) => {{ termVal = e.target.value; render(); }});
document.getElementById('gradeSelect').addEventListener('change', (e) => {{ gradeVal = e.target.value; render(); }});
document.getElementById('excludeMed').addEventListener('change', (e) => {{
  localStorage.setItem('kku_honey_exmed_v1', e.target.checked ? '1' : '0');
  if (e.target.checked && /^의학(?:과|부)?$|^의예과$|의과대학/.test(deptVal)) deptVal = 'all';
  renderCatTabs(); rebuildSelects(); render();
}});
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
            score_cap = min(score_cap, 45)
        elif r_val <= 2.2:
            adj -= 20
            score_cap = min(score_cap, 54)
        elif r_val <= 2.8:
            adj -= 14
            score_cap = min(score_cap, 62)
        elif r_val <= 3.3:
            adj -= 8
            score_cap = min(score_cap, 69)
        elif r_val < 3.8:
            adj -= 4
            score_cap = min(score_cap, 77)

    def _add_unique(lst: list[str], item: str, cap: int) -> None:
        if item not in lst and len(lst) < cap:
            lst.append(item)

    CON_CAP = 10

    d_team = str(details.get('조모임') or details.get('team') or '')
    if '없음' in d_team:
        adj += 2
        _add_unique(pros, '에타 조모임 없음', 4)
    elif '많음' in d_team:
        adj -= 6
        out['hasTeamProject'] = True
        _add_unique(cons, '에타 조모임 많음', CON_CAP)

    d_hw = str(details.get('과제') or details.get('homework') or '')
    if '없음' in d_hw:
        adj += 2
        _add_unique(pros, '에타 과제 없음', 4)
    elif '많음' in d_hw:
        adj -= 6
        _add_unique(cons, '에타 과제 많음', CON_CAP)

    d_grade = str(details.get('성적') or details.get('grade') or '')
    if re.search(r'너그러|잘\s*줌|꿀', d_grade):
        adj += 3
        _add_unique(pros, '에타 학점 너그러움', 4)
    elif re.search(r'깐깐|짜', d_grade):
        adj -= 7
        _add_unique(cons, '에타 학점 깐깐', CON_CAP)

    d_exam = str(details.get('시험') or details.get('exam') or '')
    if '없음' in d_exam:
        adj += 3
        _add_unique(pros, '에타 시험 없음', 4)
    elif re.search(r'세\s*번|네\s*번|3번|4번', d_exam):
        adj -= 5
        _add_unique(cons, '에타 시험 잦음', CON_CAP)

    # 부정문('안 빡세', '과제 없음', '발표 없음' 등) 제거 후 실제 부담/주의 키워드만 집계
    joined_clean = re.sub(
        r'(?:안\s*빡\S*|빡세지\s*않\S*|안\s*어렵\S*|어렵지\s*않\S*|힘들지\s*않\S*|'
        r'과제.{0,3}없\S*|팀플.{0,3}없\S*|조모임.{0,3}없\S*|발표.{0,3}없\S*|시험.{0,3}없\S*|퀴즈.{0,3}없\S*|부담.{0,3}(?:없|적)\S*)',
        ' ',
        joined,
    )

    neg_strong_hits = len(re.findall(
        r'최악|다시는\s*듣고\s*싶지|시간이?\s*아깝|등록금.{0,6}아깝|말릴|도망|거르|거름|걸러|지뢰|헬강|비추|절대\s*듣지|듣지\s*마|들으면\s*안|노답|답\s*없|성격.{0,6}(?:문제|이상|괴팍|별나)|갑질|무시|반말|꼰대|편파|불친절|성의\s*없|무성의|똑같은\s*거|재탕|우려먹|배운\s*게\s*없|남는\s*게\s*없|학점.{0,6}안\s*주|성적.{0,6}안\s*주|감점|눈치',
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
        adj -= min(18, neg_strong_hits * 8)
        score_cap = min(score_cap, 62)
        _add_unique(cons, '⚠ 에타 비추/주의', CON_CAP)
    if neg_work_hits >= 1:
        adj -= min(14, neg_work_hits * 4)
        _add_unique(cons, '에타 과제·부담 후기', CON_CAP)
    if re.search(r'매일\s*발표|발표.{0,4}많|발표.{0,4}필수|발표\s*시킵|발표.{0,4}번|(?:ppt|피피티).{0,6}(?:만들|발표)', joined_clean, re.I):
        out['hasPresentation'] = True
        _add_unique(cons, 'PPT·발표 참여 필요', CON_CAP)

    # 고평점 후기 속에 숨은 세부 단점·유의사항도 빠짐없이 추출
    if re.search(r'직접\s*구해|인턴.{0,6}구해|현장\s*실습', joined_clean):
        _add_unique(cons, '현장실습·인턴 자력 참여', CON_CAP)
    if re.search(r'소감문|감상문|성찰일지|보고서|레포트|에세이', joined_clean):
        _add_unique(cons, '소감문·보고서 제출 필요', CON_CAP)
    if re.search(r'체험\s*학습|현장\s*답사|현장답사|견학|봉사|외부\s*특강|외부특강', joined_clean):
        _add_unique(cons, '현장·외부활동 참여', CON_CAP)
    if re.search(r'직접\s*호명|출결.{0,5}엄격|출석.{0,5}빡|지각.{0,5}감점|결석.{0,5}감점', joined_clean):
        adj -= 3
        _add_unique(cons, '출결·지각 엄격', CON_CAP)
    if re.search(r'책.{0,5}사야|교재.{0,5}필수|교재.{0,5}구매|원서|노트북.{0,5}필수|재료비|준비물', joined_clean):
        adj -= 2
        _add_unique(cons, '교재·준비물 필요', CON_CAP)
    if re.search(r'영어.{0,4}수업|영어로|원어', joined_clean):
        adj -= 3
        _add_unique(cons, '영어 진행 부담', CON_CAP)
    if re.search(r'암기|외울|외워야|범위.{0,5}많|범위.{0,5}방대', joined_clean):
        adj -= 3
        _add_unique(cons, '암기량·시험범위 많음', CON_CAP)
    if re.search(r'호불호|개인차|성격.{0,4}안\s*맞', joined_clean):
        adj -= 3
        _add_unique(cons, '수업 스타일 호불호', CON_CAP)
    if re.search(r'타과생|비전공자|전공자.{0,5}유리|기초.{0,5}없으면', joined_clean):
        adj -= 3
        _add_unique(cons, '비전공자·기초 부족시 불리', CON_CAP)
    if re.search(r'독학|자습|ppt만\s*읽|피피티만\s*읽|강의력.{0,5}별|설명.{0,5}부족|질문.{0,5}회피', joined_clean, re.I):
        adj -= 4
        _add_unique(cons, '독학 필요·전달력 아쉬움', CON_CAP)
    if re.search(r'늦게\s*끝|시간.{0,4}초과|휴강.{0,4}보강\s*많', joined_clean):
        adj -= 2
        _add_unique(cons, '수업시간 초과·연장 우려', CON_CAP)
    if re.search(r'족보|기출.{0,5}타', joined_clean):
        _add_unique(cons, '기출·족보 영향 존재', CON_CAP)

    if (et_rating is None or float(et_rating) >= 3.5) and neg_strong_hits == 0:
        if pos_hits >= 1 and neg_work_hits == 0:
            adj += min(4, pos_hits * 2)
            _add_unique(pros, '에타 꿀강/호평', 4)
        if teach_hits >= 2:
            adj += 2
            _add_unique(pros, '에타 강의력·친절', 4)
    if et_rating is not None and float(et_rating) <= 3.3:
        _add_unique(cons, f'에타 저평점(★{et_rating})', CON_CAP)
    elif et_rating is not None and float(et_rating) < 3.8:
        _add_unique(cons, f'에타 평점 다소 낮음(★{et_rating})', CON_CAP)

    cons = _clean_cons(cons)

    out['pros'] = pros
    out['cons'] = cons
    if cons:
        score_cap = min(score_cap, 96)
    new_score = max(0, min(score_cap, score + adj))
    return new_score, out


def summarize_syllabus_weeks(s: dict) -> dict:
    """1~16주차 계획에서 실습·발표·팀플·퀴즈·토론 등 주간 부담 지표와 해당 주차 목록을 추출"""
    weeks = s.get('weeks')
    if not isinstance(weeks, list) or not weeks:
        return {'total': 0}
    prac = pres = team = quiz = discuss = 0
    prac_w: list[str] = []
    pres_w: list[str] = []
    team_w: list[str] = []
    quiz_w: list[str] = []
    disc_w: list[str] = []
    for idx, w in enumerate(weeks, 1):
        if not isinstance(w, dict):
            continue
        wk_lbl = str(w.get('week') or idx).strip()
        blob = ' '.join(str(w.get(k) or '') for k in ('theme', 'goal', 'content', 'method', 'ref', 'prep'))
        if re.search(r'실습|실험|제작|설계|연습|실기|코딩|촬영', blob):
            prac += 1
            prac_w.append(wk_lbl)
        if re.search(r'발표|프레젠테이션|피피티|ppt|세미나', blob, re.I) and not re.search(r'발표\s*(?:없|미실시)', blob):
            pres += 1
            pres_w.append(wk_lbl)
        if re.search(r'팀|조별|협업|팀플', blob) and not re.search(r'(?:팀|팀플|조별)\s*(?:없|미실시)', blob):
            team += 1
            team_w.append(wk_lbl)
        if re.search(r'퀴즈|쪽지시험|소시험', blob):
            quiz += 1
            quiz_w.append(wk_lbl)
        if re.search(r'토론|토의', blob):
            discuss += 1
            disc_w.append(wk_lbl)
    out = {'total': len(weeks)}
    if prac:
        out['prac'] = prac
        out['pracWeeks'] = prac_w[:10]
    if pres:
        out['pres'] = pres
        out['presWeeks'] = pres_w[:10]
    if team:
        out['team'] = team
        out['teamWeeks'] = team_w[:10]
    if quiz:
        out['quiz'] = quiz
        out['quizWeeks'] = quiz_w[:10]
    if discuss:
        out['discuss'] = discuss
        out['discWeeks'] = disc_w[:10]
    return out


_EV_CRIT_RE = re.compile(
    r'최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|과제|팀플|조별|발표|퀴즈|지각|지루|별로|후회|힘들|소감문|보고서|호불호|독학|불리|암기|⭐[12]|⭐3\.[0-5]'
)


def collect_section_evidence(
    s: dict,
    rs: dict,
    an: dict,
    rev: dict | None,
    week_stats: dict,
    wk_hrs: float,
    cred: float,
    et_rating: float | None,
    et_reviews: list[str],
    has_exam_contradiction: bool,
) -> list[dict]:
    """분반별 모든 수집 근거(비율·모순·주차·규칙·교재·시험메타·에타후기·AI 감사 사유)를 누락 없이 구조화"""
    ev: list[dict] = []
    seen_txt: set[str] = set()

    def add(level: str, tag: str, text: str) -> None:
        t = re.sub(r'\s+', ' ', str(text or '')).strip()
        if not t or t in seen_txt:
            return
        seen_txt.add(t)
        ev.append({'level': level, 'tag': tag, 'text': t})

    # 1. 평가비율 투명성 & 시험 실체
    if not rs['hasExplicitExam']:
        add('danger', '비율 미공개', f"평가비율 {rs['knownSum']}%만 공개(시험 비중 미표기) — 숨겨진 시험·과제 위험")
    else:
        ratio_desc = f"중간 {rs['mid']}% · 기말 {rs['fin']}% · 출석 {rs['attend']}% · 과제 {rs['task']}%"
        if rs.get('participate'):
            ratio_desc += f" · 참여도 {rs['participate']}%"
        if rs['prac']:
            ratio_desc += f" · 실습 {rs['prac']}%"
        if rs['disc']:
            ratio_desc += f" · 토론 {rs['disc']}%"
        if rs['examSum'] >= 65:
            add('danger', '고비중 시험', f"시험 합계 {rs['examSum']}% ({ratio_desc})")
        elif rs['examSum'] >= 45:
            add('warn', '시험 비중', f"시험 합계 {rs['examSum']}% ({ratio_desc})")
        elif rs['knownSum'] < 95:
            add('warn', '일부 미표기', f"표기 합계 {rs['knownSum']}% (잔여 {100 - rs['knownSum']}% 세부항목 누락: {ratio_desc})")
        else:
            add('ok', '평가비율', ratio_desc)

    if rs['task'] >= 25:
        add('warn', '과제 비중', f"과제 평가 비율 {rs['task']}%로 높음")
    if rs['prac'] >= 45:
        add('warn', '실습 비중', f"실습·참여 비중 {rs['prac']}%")
    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        add('warn', '시수 과다', f"{int(cred) if cred.is_integer() else cred}학점 대비 주당 {wk_hrs:g}시간 수업")

    # 2. 계획서 vs 에타 시험정보 대조 (치명적 모순 포함)
    exm = (rev or {}).get('examMeta') if isinstance((rev or {}).get('examMeta'), dict) else {}
    ex_tot = int(exm.get('total') or 0)
    if has_exam_contradiction:
        add('danger', '계획서 불일치', f"계획서상 시험 0% 표기이나 에브리타임에 실제 시험정보 {ex_tot}건(중간 {exm.get('mid',0)} · 기말 {exm.get('final',0)}) 등록됨")
    elif ex_tot > 0:
        add('info', '시험정보 메타', f"에타 시험정보 {ex_tot}건 등록 (중간 {exm.get('mid',0)} · 기말 {exm.get('final',0)}{' · ' + str(exm.get('latestTerm')) if exm.get('latestTerm') else ''})")

    # 3. 주차별 계획 실제 트리거(주 번호 포함)
    if week_stats.get('total'):
        wk_hits = []
        if week_stats.get('quiz'):
            wk_hits.append(('warn', '주차 퀴즈', f"주차계획 내 퀴즈·쪽지시험 {week_stats['quiz']}회 ({','.join(week_stats.get('quizWeeks', []))}주)"))
        if week_stats.get('pres'):
            wk_hits.append(('warn', '주차 발표', f"발표/세미나 일정 {week_stats['pres']}주 ({','.join(week_stats.get('presWeeks', []))}주)"))
        if week_stats.get('team'):
            wk_hits.append(('warn', '주차 팀활동', f"팀·조별활동 일정 {week_stats['team']}주 ({','.join(week_stats.get('teamWeeks', []))}주)"))
        if week_stats.get('prac'):
            wk_hits.append(('info', '주차 실습', f"실습·제작 일정 {week_stats['prac']}주/{week_stats['total']}주"))
        if week_stats.get('discuss'):
            wk_hits.append(('info', '주차 토론', f"토론 일정 {week_stats['discuss']}주 ({','.join(week_stats.get('discWeeks', []))}주)"))
        for lvl, tg, tx in wk_hits:
            add(lvl, tg, tx)

    # 4. 수업규칙 · 출결 · 태도 · 교재 · 선수학습
    rules_txt = str(s.get('rules') or '').strip()
    if rules_txt:
        rule_flags = []
        if re.search(r'F\s*(?:학점|처리)|결석.{0,8}(?:감점|F)|지각.{0,8}감점|전자출결|직접\s*호명', rules_txt, re.I):
            rule_flags.append('출결·지각 제재')
        if re.search(r'핸드폰|스마트폰|휴대폰|태도|잡담|음식|이탈', rules_txt):
            rule_flags.append('수업태도/기기 규제')
        if re.search(r'과제.{0,10}(?:기한|미제출|지연|0점|감점)', rules_txt):
            rule_flags.append('과제 기한·감점 엄격')
        if rule_flags:
            add('warn', '수업규칙', f"{', '.join(rule_flags)}: \"{rules_txt[:95]}\"")
        else:
            add('info', '수업규칙', rules_txt[:95])
    if str(s.get('book') or '').strip():
        add('info', '주교재', f"지정 교재: {str(s.get('book')).strip()[:75]}")
    if str(s.get('pre') or '').strip():
        add('warn', '선수학습', f"사전 요구사항: {str(s.get('pre')).strip()[:90]}")

    # 5. 에타 평점 · 세부평가 · 비판/주의 후기 원문 전수 인용
    if et_rating is not None:
        lvl = 'danger' if et_rating <= 2.8 else ('warn' if et_rating < 3.8 else 'ok')
        add(lvl, '에타 평점', f"에브리타임 평균 별점 ★{et_rating}/5.0 (수집 후기 {len(et_reviews)}건)")
    et_det = (rev or {}).get('details') or {}
    det_pairs = [f"{k}:{v}" for k, v in et_det.items() if k != 'origin' and v]
    if det_pairs:
        has_bad_det = any(re.search(r'많음|깐깐|짜|세\s*번|네\s*번|직접호명', p) for p in det_pairs)
        add('warn' if has_bad_det else 'info', '에타 항목평가', ' · '.join(det_pairs))

    crit_revs = [r for r in et_reviews if _EV_CRIT_RE.search(r)]
    for cr in crit_revs[:6]:
        add('danger', '비판·경고 후기', cr[:150])

    # 6. AI 감사 근거 (`auditReasons`) 누락 없이 병합
    for ar in (an.get('auditReasons') or []):
        ar_lvl = 'warn' if re.search(r'미공개|부담|깐깐|비추|감점|많|팀플|발표|퀴즈|어렵|불리|독학|엄격|모순', ar) else 'info'
        add(ar_lvl, 'AI 감사근거', ar[:150])

    order = {'danger': 0, 'warn': 1, 'info': 2, 'ok': 3}
    ev.sort(key=lambda x: order.get(x['level'], 2))
    return ev[:18]


def compute_multi_angles(s: dict, an: dict, rs: dict, wk_hrs: float, cred: float, rev: dict | None, week_stats: dict) -> dict:
    """5축 다각도 체감 지표(0~100) 및 추천/비추 학생 유형 합성"""
    exam_ease = 92 if (rs['hasExplicitExam'] and rs['examSum'] == 0) else max(8, min(98, 96 - rs['examSum']))
    if not rs['hasExplicitExam']:
        exam_ease = min(exam_ease, 60)

    work_pen = rs['task'] + rs['prac'] * 0.55 + (max(0.0, wk_hrs - cred) * 10 if cred > 0 else 0)
    work_pen += week_stats.get('quiz', 0) * 5
    if any('소감문' in c or '과제' in c for c in an.get('cons') or []):
        work_pen += 14
    work_ease = max(8, min(98, int(round(96 - work_pen))))

    social_ease = 94
    if an.get('hasTeamProject'):
        social_ease -= 42
    if an.get('hasPresentation'):
        social_ease -= 22
    if rs.get('disc', 0) >= 20 or week_stats.get('discuss', 0) >= 3:
        social_ease -= 12
    social_ease = max(10, min(98, social_ease))

    is_pf = bool(an.get('isAbsoluteOrPF')) or detect_grade_scale(s) == 'P/NP'
    grade_ease = 86 if is_pf else 64
    details = (rev or {}).get('details') or {}
    d_grade = str(details.get('성적') or details.get('grade') or '')
    if re.search(r'너그러|잘\s*줌|꿀', d_grade) or '에타 학점 너그러움' in (an.get('pros') or []):
        grade_ease += 12
    elif re.search(r'깐깐|짜', d_grade) or any('깐깐' in c for c in an.get('cons') or []):
        grade_ease -= 26
    grade_ease = max(12, min(98, grade_ease))

    et_rating = rev.get('rating') if rev else None
    et_sat = int(round(float(et_rating) * 20)) if (et_rating is not None and float(et_rating) > 0) else None

    good_pts = []
    if rs['hasExplicitExam'] and rs['examSum'] == 0:
        good_pts.append('시험 암기 부담 없이')
    if not an.get('hasTeamProject') and not an.get('hasPresentation'):
        good_pts.append('팀플·발표 없이 혼자')
    if s.get('mode') == 'elearn' or '이러닝' in str(s.get('method') or ''):
        good_pts.append('이러닝으로 시간 맞춰')
    if is_pf:
        good_pts.append('학점 스트레스 없이 이수')
    elif grade_ease >= 75:
        good_pts.append('출석·참여로 성적 챙기기')
    fit_good = (' '.join(good_pts) + ' 선호하는 학생').strip() if good_pts else '전공·흥미 관심사로 꾸준히 따라갈 수 있는 학생'

    avoid_pts = []
    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        avoid_pts.append(f'{int(cred) if cred.is_integer() else cred}학점 대비 수업시수({wk_hrs:g}h) 긴 게 싫은 분')
    if rs['prac'] >= 60 or week_stats.get('prac', 0) >= 6:
        avoid_pts.append('실습·체험 참여 비중 큰 수업 피하고 싶은 분')
    if an.get('hasTeamProject'):
        avoid_pts.append('조모임/팀플 변수 피하고 싶은 분')
    if an.get('hasPresentation'):
        avoid_pts.append('앞에서 발표/PPT 부담스러운 분')
    if rs['examSum'] >= 65:
        avoid_pts.append('시험 비중(중간·기말) 큰 과목 부담스러운 분')
    if any('소감문' in c or '과제' in c for c in an.get('cons') or []):
        avoid_pts.append('소감문·보고서/과제 제출 번거로운 분')
    if any('출결' in c or '지각' in c for c in an.get('cons') or []):
        avoid_pts.append('지각·결석 잦아 출결 엄격한 수업 곤란한 분')
    fit_avoid = ' · '.join(avoid_pts[:3]) if avoid_pts else ''

    return {
        'angles5': {
            'exam': exam_ease,
            'work': work_ease,
            'social': social_ease,
            'grade': grade_ease,
            'et': et_sat,
        },
        'fitGood': fit_good,
        'fitAvoid': fit_avoid,
    }


def build_course_row(s: dict, analysis: dict, reviews_by_np: dict | None = None, reviews_by_n: dict | None = None) -> dict:
    # 시수·실습·규칙·비율미공개·시험모순 등 정량/정성 단점을 빠짐없이 보강
    rs = rate_summary(s)
    an = dict(analysis)
    cons_init = _clean_cons(list(an.get('cons') or []))
    wk_hrs = parse_weekly_hours(s.get('time', ''))
    cred = float(s.get('credit') or 0)
    is_pf = bool(an.get('isAbsoluteOrPF')) or detect_grade_scale(s) == 'P/NP'

    if cred > 0 and wk_hrs >= max(3.5, cred * 2.0):
        tag_hr = f'학점 대비 시수 김({wk_hrs:g}시간/{int(cred) if cred.is_integer() else cred}학점)'
        if tag_hr not in cons_init:
            cons_init.append(tag_hr)
    if rs['prac'] >= 60:
        tag_pr = f'실습/참여 비중 높음({rs["prac"]}%)'
        if tag_pr not in cons_init:
            cons_init.append(tag_pr)
    if not rs['hasExplicitExam'] and not is_pf:
        tag_op = f'평가비율·시험비중 미공개({rs["knownSum"]}%)'
        if not any('미공개' in c for c in cons_init):
            cons_init.append(tag_op)
    rules_txt = str(s.get('rules') or '')
    if re.search(r'F\s*(?:학점|처리)|결석.{0,8}(?:감점|F)|지각.{0,8}감점|핸드폰|스마트폰|휴대폰', rules_txt, re.I):
        if not any('출결' in c or '규칙' in c for c in cons_init):
            cons_init.append('수업규칙·출결 엄격')
    pre_txt = str(s.get('pre') or '').strip()
    if pre_txt and not NO_PRE_RE.match(pre_txt):
        if not any('선수학습' in c for c in cons_init):
            cons_init.append('선수학습·기초지식 요구')
    cname = str(s.get('name') or '').strip()
    if CAPSTONE_NAME_RE.search(cname):
        an['hasTeamProject'] = True
        if '졸작·캡스톤(장기 프로젝트)' not in cons_init:
            cons_init.insert(0, '졸작·캡스톤(장기 프로젝트)')
        if re.search(r'부담이\s*적어\s*무난', str(an.get('oneLine') or '')):
            an['oneLine'] = '졸업작품·캡스톤 필수 프로젝트 과목으로 장기 개발·발표 부담이 있습니다.'
    elif FRESHMAN_GUIDE_RE.search(cname) or (detect_grade_scale(s) == 'P/NP' and 0 < cred <= 1):
        if '1학년·필수 P/NP(학점 미산입)' not in cons_init:
            cons_init.append('1학년·필수 P/NP(학점 미산입)')
    if not rs['hasExplicitExam']:
        if an.get('examBurden') == '없음':
            an['examBurden'] = '보통'
        an['pros'] = [p for p in (an.get('pros') or []) if not re.search(r'시험\s*(?:없|부담\s*없|미실시)', str(p))]
    elif rs['examSum'] > 0:
        an['examBurden'] = '높음' if rs['examSum'] > 65 else ('보통' if rs['examSum'] > 40 else '낮음')
        an['pros'] = [p for p in (an.get('pros') or []) if not re.search(r'시험\s*(?:없|미실시)', str(p))]
    an['cons'] = cons_init[:10]

    week_stats = summarize_syllabus_weeks(s)
    if week_stats.get('pres', 0) >= 2:
        an['hasPresentation'] = True
    if week_stats.get('team', 0) >= 2:
        an['hasTeamProject'] = True

    score, tier = compute_honey_score(s, an)
    if an['cons']:
        score = min(score, 96)
        tier = 'S급 꿀과목' if score >= 80 else ('A급 추천' if score >= 65 else ('B급 무난' if score >= 48 else 'C급 빡셈'))
    rates = s.get('rates') or {}
    rev = match_review(s, reviews_by_np, reviews_by_n)
    raw_rat = rev.get('rating') if rev else None
    et_rating = float(raw_rat) if (raw_rat is not None and float(raw_rat) > 0) else None
    bad_rev_re = re.compile(r'아직 등록된 강의평이 없습니다|등록된 강의평이 없|첫 번째 강의평|작성된 강의평이 없')
    _rev_by_body: dict[str, str] = {}
    for raw_r in (rev.get('reviews') or [] if rev else []):
        if not isinstance(raw_r, str):
            continue
        t_r = re.sub(r'\s+', ' ', raw_r).strip()
        if not t_r or bad_rev_re.search(t_r):
            continue
        b_key = html.unescape(re.sub(r'^\[[^\]]+\]\s*', '', t_r)).strip()
        if not b_key:
            continue
        prev_r = _rev_by_body.get(b_key)
        r_score = (2 if re.search(r'년\s*[12여름겨울]+학기', t_r) else 0) + (1 if '⭐' in t_r else 0)
        p_score = (2 if prev_r and re.search(r'년\s*[12여름겨울]+학기', prev_r) else 0) + (1 if prev_r and '⭐' in prev_r else 0)
        if not prev_r or r_score > p_score or (r_score == p_score and len(t_r) > len(prev_r)):
            _rev_by_body[b_key] = t_r
    et_reviews = list(_rev_by_body.values())
    if rev:
        score, an = apply_everytime_evaluation(score, an, {**rev, 'reviews': et_reviews})

    ex_meta = rev.get('examMeta', {}) if (rev and isinstance(rev.get('examMeta'), dict)) else {}
    has_exam_contradiction = bool(rs['hasExplicitExam'] and rs['examSum'] == 0 and int(ex_meta.get('total') or 0) > 0)
    if has_exam_contradiction:
        c_tag = '계획서 시험0%·실제 시험정보 존재'
        if c_tag not in (an.get('cons') or []):
            an['cons'] = [c_tag, *(an.get('cons') or [])][:10]
        score = max(0, min(78, score - 12))

    analysis = an
    if any(re.search(r'깐깐|짜|비추|저평점|낮음|불일치|미공개', c) for c in (analysis.get('cons') or [])):
        analysis['pros'] = [p for p in (analysis.get('pros') or []) if not re.search(r'학점\s*잘|성적\s*잘|너그러|꿀강', str(p))]
    if week_stats.get('quiz', 0) >= 2 and not any('퀴즈' in c for c in (analysis.get('cons') or [])):
        analysis['cons'] = [*(analysis.get('cons') or []), f"주차계획 내 퀴즈 {week_stats['quiz']}회"][:10]
        score = min(score, 96)

    analysis['cons'] = _clean_cons(analysis.get('cons') or [])[:10]
    tier = 'S급 꿀과목' if score >= 80 else ('A급 추천' if score >= 65 else ('B급 무난' if score >= 48 else 'C급 빡셈'))
    section_evidence = collect_section_evidence(
        s, rs, analysis, rev, week_stats, wk_hrs, cred, et_rating, et_reviews, has_exam_contradiction
    )
    multi = compute_multi_angles(s, analysis, rs, wk_hrs, cred, rev, week_stats)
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
        'methodRates': s.get('methodRates'),
        'rateSum': rs['knownSum'],
        'hasExplicitExam': rs['hasExplicitExam'],
        'examTotal': rs['examSum'],
        'etId': str(rev.get('id') or '') if rev else '',
        'etRating': et_rating,
        'etReviews': et_reviews,
        'etMeta': rev.get('details', {}) if rev else {},
        'examMeta': ex_meta,
        'weekStats': week_stats,
        'sectionEvidence': section_evidence,
        'book': str(s.get('book') or '')[:90],
        'pre': str(s.get('pre') or '')[:140],
        'rules': s.get('rules', ''),
        'desc': s.get('desc', ''),
        'honeyScore': score,
        'honeyTier': tier,
        **multi,
        **analysis,
    }


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
    tmp.write_text(text, encoding='utf-8')
    try:
        for attempt in range(12):
            try:
                tmp.replace(path)
                return
            except (PermissionError, OSError):
                if attempt >= 8:
                    try:
                        path.write_text(text, encoding='utf-8')
                        return
                    except (PermissionError, OSError):
                        pass
                if attempt == 11:
                    raise
                time.sleep(0.15 * (attempt + 1))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _safe_copy(src: Path, dst: Path) -> None:
    import shutil
    for attempt in range(6):
        try:
            shutil.copy2(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                return
            time.sleep(0.08 * (attempt + 1))


def write_honey_outputs(payload: dict, out_json: Path, out_js: Path, out_html: Path) -> None:
    _atomic_write(out_json, json.dumps(payload, ensure_ascii=False, indent=2))
    _atomic_write(
        out_js,
        '// 공지 줍줍 · 로컬 AI 꿀과목 분석 데이터\nwindow.GONGJI_HONEY = ' + json.dumps(payload, ensure_ascii=False) + ';\n',
    )
    generate_html_report(payload, out_html)
    site_dir = out_html.parent / '_site'
    if site_dir.is_dir():
        if (site_dir / 'data').is_dir():
            _safe_copy(out_json, site_dir / 'data' / out_json.name)
            _safe_copy(out_js, site_dir / 'data' / out_js.name)
        _safe_copy(out_html, site_dir / out_html.name)


def load_cached_ai(s: dict, model: str, rev: dict | None = None, allow_stale: bool = False) -> dict | None:
    if not SYL_CACHE_DIR.is_dir():
        return None
    prompt = build_prompt(s, rev)
    key_hash = _prompt_cache_key(model, prompt)
    sbjt = str(s.get('sbjtId') or '').strip()
    exact = SYL_CACHE_DIR / f"{sbjt or 'x'}_{key_hash}.json"
    if exact.is_file():
        try:
            data = json.loads(exact.read_text(encoding='utf-8'))
            data.pop('_meta', None)
            return data
        except Exception:
            pass
    if not allow_stale or not sbjt:
        return None
    cur_yr = str(s.get('year') or '').strip()
    cur_tm = str(s.get('term') or '').strip()
    cur_nm = str(s.get('name') or '').strip()
    for p in SYL_CACHE_DIR.glob(f"{sbjt}_*.json"):
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            continue
        meta = data.get('_meta') if isinstance(data, dict) else None
        if not isinstance(meta, dict):
            # 구버전 _meta 없는 캐시는 동일 sbjtId 의 타 학기·타 과목 오매칭 위험이 있어 재사용하지 않음
            continue
        if meta.get('name') == cur_nm and meta.get('year') == cur_yr and meta.get('term') == cur_tm:
            data.pop('_meta', None)
            return data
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
    targets.sort(
        key=lambda s: (
            -(int(s['year']) if str(s.get('year') or '').isdigit() else 0),
            -(1 if match_review(s, rev_np, rev_n) else 0),
            -(1 if is_target_course(s, 'mine', args.dept) else 0),
            str(s.get('name') or ''),
        )
    )

    ai = None
    if not args.no_ai and not args.cached_only:
        cand = gp.Ollama(args.model, think=False, timeout=180)
        if not cand.alive():
            ol_exe = shutil.which('ollama') or str(Path.home() / 'AppData' / 'Local' / 'Programs' / 'Ollama' / 'ollama.exe')
            if ol_exe and Path(ol_exe).is_file():
                try:
                    creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
                    subprocess.Popen([ol_exe, 'serve'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags)
                    for _ in range(10):
                        time.sleep(0.5)
                        if cand.alive():
                            break
                except Exception:
                    pass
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
            try:
                analysis, called = ai_analyze(s, ai, use_cache=not args.no_cache, rev=rev)
                if called:
                    ai_calls += 1
            except gp.OllamaError as exc:
                print(f"[{idx}/{len(targets)}] ! {s.get('name', '')} AI 오류({exc}) -> 규칙 분석으로 계속", flush=True)
                analysis = heuristic_analyze(s)
            results[idx - 1] = build_course_row(s, analysis, rev_np, rev_n)
            row = results[idx - 1]
            print(f"[{idx}/{len(targets)}] {s.get('name', '')} -> {row['honeyScore']}점 ({row['honeyTier']})", flush=True)
            if idx % 25 == 0 and idx < len(targets):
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
