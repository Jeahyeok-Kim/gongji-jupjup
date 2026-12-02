"""
공지 줍줍 (Gongji Jupjup) 1080P Full HD 전 기능 고속·무결점 자동 시연 & 영상 녹화 스크립트
- 모든 셀렉터 1.5초 타임아웃 가드 + 가시성(is_visible) 사전 검사로 영상 멈춤(30초 타임아웃) 원천 차단
- 매 스텝 실제 소요 시간 로그 출력으로 프레임 드랍/정지 없는 4분+ 풀시연 보장
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from playwright.sync_api import sync_playwright

DEMO_TT = [
    {"id": "c0a", "name": "이산수학", "day": 0, "start": "10:30", "end": "12:00", "room": "자연과학관 516", "prof": "김창호", "credit": 3, "kind": "전선"},
    {"id": "c0b", "name": "고급웹프로그래밍", "day": 0, "start": "12:15", "end": "13:45", "room": "국제교육관 302-1", "prof": "조도은", "credit": 3, "kind": "전선"},
    {"id": "c1", "name": "빅데이터기초", "day": 1, "start": "09:00", "end": "12:00", "room": "자연과학관 206", "prof": "선우하식", "credit": 3, "kind": "전선"},
    {"id": "c2", "name": "프로젝트종합설계", "day": 2, "start": "10:30", "end": "12:00", "room": "상허연구동 409", "prof": "강현규", "credit": 3, "kind": "전선"},
    {"id": "c3", "name": "컴퓨터네트워크", "day": 3, "start": "13:30", "end": "15:00", "room": "자연과학관 502", "prof": "백우진", "credit": 3, "kind": "전선"},
    {"id": "c4", "name": "자료구조", "day": 3, "start": "15:10", "end": "16:40", "room": "글로컬이음관 302", "prof": "한상철", "credit": 3, "kind": "전필"},
]

DEMO_HIST = [
    {"id": "h1", "term": "2025-1", "name": "컴퓨터공학개론", "kind": "전필", "credit": 3, "grade": "B+"},
    {"id": "h2", "term": "2025-1", "name": "C프로그래밍", "kind": "전선", "credit": 3, "grade": "A0"},
    {"id": "h3", "term": "2025-2", "name": "디지털논리회로", "kind": "전선", "credit": 3, "grade": "A0"},
    {"id": "h4", "term": "2025-2", "name": "글쓰기1", "kind": "기초", "credit": 2, "grade": "A+"},
    {"id": "h5", "term": "2026-1", "name": "Python프로그래밍", "kind": "전선", "credit": 3, "grade": "A+"},
    {"id": "h6", "term": "2026-1", "name": "운영체제", "kind": "전필", "credit": 3, "grade": "A+"},
    {"id": "h7", "term": "2026-2", "name": "데이터베이스", "kind": "전선", "credit": 3, "grade": "A+"},
    {"id": "h8", "term": "2026-2", "name": "슬로리딩과자기돌봄", "kind": "소양", "credit": 2, "grade": "A+"},
]

DEMO_SAVED = ["2-27-120996", "2-27-120995", "2-27-120994", "2-27-120993", "2-27-120992", "2-27-120991"]
DEMO_APPLIED = ["2-27-120992"]
DEMO_TRACK = {
    "2-27-120994": {
        "stage": "prep",
        "checks": [{"t": "지원서", "d": True}, {"t": "성적증명서", "d": False}],
        "memo": "금요일까지 학과 사무실 제출",
        "result": "",
        "at": 1795950000000,
    },
    "2-27-120993": {
        "stage": "prep",
        "checks": [{"t": "자기소개서", "d": True}, {"t": "포트폴리오", "d": False}],
        "memo": "면접 일정 확인 필요",
        "result": "",
        "at": 1795940000000,
    },
    "2-27-120992": {
        "stage": "done",
        "checks": [{"t": "지원서", "d": True}, {"t": "통장 사본", "d": True}],
        "memo": "온라인 접수 완료",
        "result": "",
        "at": 1795930000000,
    },
    "2-27-120991": {
        "stage": "result",
        "checks": [{"t": "재학증명서", "d": True}],
        "memo": "최종 선정 완료!",
        "result": "pass",
        "at": 1795920000000,
    },
}

PROFILE = {
    "set": True,
    "level": "undergrad",
    "grade": 2,
    "status": "enrolled",
    "intl": False,
    "dept": "컴퓨터공학과",
    "multiType": "minor",
    "extraDept": "소방방재융합학과",
}

WAIT_SCALE = 1.48


def pause(page, ms):
    page.wait_for_timeout(max(30, int(ms * WAIT_SCALE)))


def ensure_cursor_overlay(page):
    page.evaluate(
        """() => {
            if (document.getElementById('gj-demo-cursor')) return;
            const style = document.createElement('style');
            style.id = 'gj-demo-cursor-style';
            style.textContent = `
                #gj-demo-cursor {
                    position: fixed;
                    left: 0; top: 0;
                    width: 22px; height: 22px;
                    border-radius: 50%;
                    background: rgba(52, 211, 153, 0.94);
                    border: 2.5px solid #FFFFFF;
                    box-shadow: 0 4px 14px rgba(0,0,0,0.45), 0 0 0 4px rgba(52, 211, 153, 0.25);
                    pointer-events: none;
                    z-index: 2147483647;
                    transform: translate(-50%, -50%);
                    transition: transform 0.08s ease-out;
                }
                .gj-demo-ripple {
                    position: fixed;
                    width: 18px; height: 18px;
                    border-radius: 50%;
                    border: 3px solid #34D399;
                    pointer-events: none;
                    z-index: 2147483646;
                    transform: translate(-50%, -50%) scale(0.5);
                    animation: gjRipple 0.5s ease-out forwards;
                }
                @keyframes gjRipple {
                    to { transform: translate(-50%, -50%) scale(2.9); opacity: 0; }
                }
            `;
            document.head.appendChild(style);
            const cur = document.createElement('div');
            cur.id = 'gj-demo-cursor';
            cur.style.left = '960px';
            cur.style.top = '540px';
            document.body.appendChild(cur);
            window.addEventListener('mousemove', (e) => {
                cur.style.left = e.clientX + 'px';
                cur.style.top = e.clientY + 'px';
            }, { passive: true });
            window.addEventListener('mousedown', (e) => {
                cur.style.transform = 'translate(-50%, -50%) scale(0.75)';
                const rip = document.createElement('div');
                rip.className = 'gj-demo-ripple';
                rip.style.left = e.clientX + 'px';
                rip.style.top = e.clientY + 'px';
                document.body.appendChild(rip);
                setTimeout(() => rip.remove(), 550);
            }, { passive: true });
            window.addEventListener('mouseup', () => {
                cur.style.transform = 'translate(-50%, -50%) scale(1)';
            }, { passive: true });
        }"""
    )


def set_caption(page, step_badge, text):
    ensure_cursor_overlay(page)
    page.evaluate(
        """([badge, txt]) => {
            let box = document.getElementById('gj-demo-caption');
            if (!box) {
                box = document.createElement('div');
                box.id = 'gj-demo-caption';
                Object.assign(box.style, {
                    position: 'fixed',
                    left: '28px',
                    bottom: '22px',
                    zIndex: '2147483645',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '12px',
                    padding: '12px 20px',
                    borderRadius: '14px',
                    background: 'rgba(13, 59, 38, 0.95)',
                    border: '1.5px solid rgba(52, 211, 153, 0.65)',
                    boxShadow: '0 12px 32px rgba(0,0,0,0.5)',
                    color: '#ECFDF5',
                    fontFamily: '"Noto Sans KR", sans-serif',
                    fontSize: '17px',
                    fontWeight: '600',
                    pointerEvents: 'none',
                    maxWidth: '1420px',
                    backdropFilter: 'blur(8px)'
                });
                document.body.appendChild(box);
            }
            box.innerHTML = `<span style="background:#34D399;color:#06281A;padding:4px 12px;border-radius:999px;font-size:14px;font-weight:800;white-space:nowrap;">${badge}</span><span>${txt}</span>`;
        }""",
        [step_badge, text],
    )


def first_visible(page, selector):
    loc = page.locator(selector)
    n = min(loc.count(), 12)
    for i in range(n):
        cand = loc.nth(i)
        try:
            if cand.is_visible():
                return cand
        except Exception:
            pass
    return None


def move_and_hover(page, selector, wait_ms=800):
    loc = first_visible(page, selector)
    if loc is None:
        return False
    try:
        loc.scroll_into_view_if_needed(timeout=1500)
        box = loc.bounding_box()
        if not box:
            return False
        tx = box["x"] + box["width"] / 2
        ty = box["y"] + box["height"] / 2
        page.mouse.move(tx, ty, steps=10)
        loc.evaluate(
            """el => {
                el.dataset._prevOutline = el.style.outline;
                el.dataset._prevShadow = el.style.boxShadow;
                el.style.outline = '3px solid #34D399';
                el.style.boxShadow = '0 0 0 8px rgba(52,211,153,0.22)';
            }"""
        )
        pause(page, wait_ms)
        loc.evaluate(
            """el => {
                el.style.outline = el.dataset._prevOutline || '';
                el.style.boxShadow = el.dataset._prevShadow || '';
            }"""
        )
        return True
    except Exception:
        return False


def move_and_click(page, selector, wait_ms=1100):
    loc = first_visible(page, selector)
    if loc is None:
        return False
    try:
        loc.scroll_into_view_if_needed(timeout=1500)
        box = loc.bounding_box()
        if box:
            tx = box["x"] + box["width"] / 2
            ty = box["y"] + box["height"] / 2
            page.mouse.move(tx, ty, steps=10)
            page.wait_for_timeout(100)
            page.mouse.click(tx, ty)
        else:
            loc.click(timeout=1500)
        pause(page, wait_ms)
        return True
    except Exception:
        return False


def close_welcome(page):
    page.evaluate("() => { const w = document.getElementById('welcome'); if (w && w.open) w.close(); }")


def run_demo(base_url, out_video_path, live=False, record=True):
    os.makedirs(os.path.dirname(os.path.abspath(out_video_path)), exist_ok=True)
    tmp_vid_dir = os.path.join(os.path.dirname(os.path.abspath(out_video_path)), "_tmp_video")
    if os.path.exists(tmp_vid_dir):
        shutil.rmtree(tmp_vid_dir, ignore_errors=True)
    os.makedirs(tmp_vid_dir, exist_ok=True)

    t0 = time.time()
    def mark(label):
        print(f"[{time.time() - t0:6.1f}s] {label}", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not live)
        ctx_kwargs = {
            "viewport": {"width": 1920, "height": 1080},
            "device_scale_factor": 1,
        }
        if record and not live:
            ctx_kwargs["record_video_dir"] = tmp_vid_dir
            ctx_kwargs["record_video_size"] = {"width": 1920, "height": 1080}

        ctx = browser.new_context(**ctx_kwargs)
        ctx.add_init_script(
            f"""
            localStorage.setItem('gongji:lang', '"ko"');
            localStorage.setItem('gongji:theme', '"dark"');
            localStorage.setItem('gongji:welcomed', 'true');
            localStorage.setItem('gongji:onboarded', 'true');
            localStorage.setItem('gongji:profile', {json.dumps(json.dumps(PROFILE, ensure_ascii=False))});
            localStorage.setItem('gongji:dept', '"컴퓨터공학과"');
            localStorage.setItem('gongji:timetable', {json.dumps(json.dumps(DEMO_TT, ensure_ascii=False))});
            localStorage.setItem('gongji:history', {json.dumps(json.dumps(DEMO_HIST, ensure_ascii=False))});
            localStorage.setItem('gongji:saved', {json.dumps(json.dumps(DEMO_SAVED, ensure_ascii=False))});
            localStorage.setItem('gongji:applied', {json.dumps(json.dumps(DEMO_APPLIED, ensure_ascii=False))});
            localStorage.setItem('gongji:track', {json.dumps(json.dumps(DEMO_TRACK, ensure_ascii=False))});
            """
        )

        page = ctx.new_page()

        # 1. 홈 대시보드 & KPI & 알림(#alerts-btn) & 오늘 마감 체크 & 학사일정
        mark("Step 1 Home")
        page.goto(f"{base_url}/#/home", wait_until="domcontentloaded")
        page.wait_for_selector("#home", timeout=8000)
        close_welcome(page)
        set_caption(page, "1/15 · 홈 대시보드 & 알림 & 오늘 마감", "오늘 마감 공지·최대 지원금·다드림 포인트·기말 D-Day를 한눈에 확인하고 즉시 체크합니다.")
        pause(page, 1400)
        move_and_hover(page, ".kpi, .home-kpis > *", 900)
        move_and_click(page, "#home input[type='checkbox']", 1100)
        if move_and_click(page, "#alerts-btn", 1400):
            page.keyboard.press("Escape")
            pause(page, 400)
        page.evaluate("() => window.scrollBy({ top: 440, behavior: 'smooth' })")
        pause(page, 1400)
        page.evaluate("() => window.scrollTo({ top: 0, behavior: 'smooth' })")
        pause(page, 500)

        # 2. 내 조건 맞춤 Q&A (#ask-q, #ask-form button[type='submit'], #ask-result)
        mark("Step 2 Ask Q&A")
        set_caption(page, "2/15 · 맞춤 Q&A & 과거 공지 확장", "자연어로 질문하면 내 학적·이수내역 근거로 답하고, 필요 시 마감된 공지까지 확장 검색합니다.")
        ask_input = first_visible(page, "#ask-q")
        if ask_input is not None:
            for q in ["나 장학금 신청 가능해?", "다드림 포인트 많이 주는 공지", "계절학기"]:
                move_and_click(page, "#ask-q", 250)
                ask_input.fill("", timeout=1500)
                ask_input.type(q, delay=45)
                move_and_click(page, "#ask-form button[type='submit']", 1700)
                move_and_hover(page, "#ask-result", 900)
            move_and_click(page, "#ask-result button:has-text('마감')", 1500)

        # 3. 공지 검색 · 빠른 프리셋 · 카테고리 칩 · 정렬(#sort) · 목록↔표 전환
        mark("Step 3 Notices Search & Filters")
        page.goto(f"{base_url}/#/notices", wait_until="domcontentloaded")
        page.wait_for_selector("#list .cards > li", timeout=8000)
        close_welcome(page)
        set_caption(page, "3/15 · 공지 검색 · 프리셋 필터 · 정렬 · 보기 전환", "키워드 검색, 장학/다드림 필터, 정렬 변경(마감순·혜택순), 목록·표 보기 전환까지 지원합니다.")
        pause(page, 900)
        search_in = first_visible(page, "#q")
        if search_in is not None:
            for kw in ["휴학", "장학", "다드림"]:
                move_and_click(page, "#q", 220)
                search_in.fill("", timeout=1500)
                search_in.type(kw, delay=50)
                pause(page, 1300)
            search_in.fill("", timeout=1500)
            search_in.dispatch_event("input")
            pause(page, 600)

        for chip_txt in ["장학금", "포인트", "지원 가능", "전체"]:
            move_and_click(page, f"[data-view='notices'] button.chip:has-text('{chip_txt}')", 1000)
        sort_sel = first_visible(page, "#sort")
        if sort_sel is not None:
            move_and_hover(page, "#sort", 400)
            for sopt in ["benefit", "deadline"]:
                try:
                    sort_sel.select_option(sopt, timeout=1500)
                    pause(page, 1000)
                except Exception:
                    pass
        move_and_click(page, "[data-view='notices'] button:has-text('표')", 1200)
        move_and_click(page, "[data-view='notices'] button:has-text('목록')", 1000)

        # 4. 공지 상세 · 학사 규정 조문 · 어려운 용어집(GLOSSARY) · TTS · 캘린더
        mark("Step 4 Detail & Rules & Glossary")
        set_caption(page, "4/15 · 학사 규정 · 용어 풀이 · TTS · 캘린더", "공지 속 관련 학사 규정(학칙)과 어려운 행정 용어 풀이를 자동으로 붙여주고 TTS로 읽어줍니다.")
        # 마감 공지(계절학기 등 학사규정 조문 포함)까지 조회 가능하도록 상태 '전체(all)' 선택
        st_sel = first_visible(page, "[data-view='notices'] select:not(#sort)")
        if st_sel is not None:
            try:
                st_sel.select_option("all", timeout=1500)
                pause(page, 600)
            except Exception:
                pass
        if search_in is not None:
            move_and_click(page, "#q", 200)
            search_in.fill("", timeout=1500)
            search_in.type("계절", delay=50)
            pause(page, 1200)
        if not move_and_click(page, "#list .cards > li", 1900):
            if search_in is not None:
                search_in.fill("", timeout=1500)
                search_in.dispatch_event("input")
                pause(page, 700)
            move_and_click(page, "#list .cards > li", 1900)
        print("  VERIFY detail_open:", page.locator("#detail[open]").count() > 0, flush=True)
        page.evaluate("() => { const d = document.getElementById('detail'); if (d) d.scrollBy({ top: 340, behavior: 'smooth' }); }")
        pause(page, 1200)
        print("  VERIFY detail_rules:", page.locator("#detail .reg-box, #detail .rules-box, #detail details").count(), flush=True)
        move_and_hover(page, "#detail .reg-box, #detail .rules-box, #detail details", 1000)
        if move_and_click(page, "#detail details:has(.glossary) summary", 1400):
            move_and_hover(page, "#detail .glossary", 1000)
        move_and_hover(page, "#detail .btn-tts-speak", 850)
        move_and_hover(page, "#detail .btn-gcal", 850)

        # 5. 카드뉴스 생성 모달 풀 시연 (비율·테마 전환 + 저장!)
        mark("Step 5 CardNews Modal")
        set_caption(page, "5/15 · 카드뉴스 PNG 자동 생성 & 공유", "공지 핵심 내용을 인스타/카톡 공유용 카드뉴스 이미지로 즉시 만들어 저장합니다.")
        cn_ok = move_and_click(page, "#detail .btn-card-img", 1500)
        print("  VERIFY cardnews_open:", cn_ok and page.locator(".ncm-btn-download:visible").count() > 0, flush=True)
        if cn_ok:
            move_and_click(page, ".ncm-seg-btn[data-ratio='square']", 1100)
            move_and_click(page, ".ncm-seg-btn[data-theme='white']", 1200)
            move_and_click(page, ".ncm-seg-btn[data-theme='dark']", 1000)
            move_and_click(page, ".ncm-btn-download", 1100)
            move_and_click(page, ".ncm-btn-close", 500)
        move_and_click(page, "#detail button.star", 800)
        page.keyboard.press("Escape")
        pause(page, 350)

        # 6. 지원 보드 (4단계 칸반 + 체크리스트 + 단계 이동)
        mark("Step 6 Track Kanban")
        page.goto(f"{base_url}/#/track", wait_until="domcontentloaded")
        page.wait_for_selector("[data-view='track']", timeout=8000)
        close_welcome(page)
        set_caption(page, "6/15 · 지원 보드 (4단계 칸반)", "관심 → 준비 중 → 지원 완료 → 결과 단계별로 준비물 체크리스트와 메모를 관리합니다.")
        pause(page, 1600)
        move_and_click(page, "[data-view='track'] input[type='checkbox']", 1100)
        move_sel = first_visible(page, "[data-view='track'] select")
        if move_sel is not None:
            move_and_hover(page, "[data-view='track'] select", 450)
            try:
                move_sel.select_option("prep", timeout=1500)
            except Exception:
                pass
            pause(page, 1400)
        page.evaluate("() => window.scrollBy({ top: 320, behavior: 'smooth' })")
        pause(page, 1300)

        # 7. 시간 예산 맞춤 추천
        mark("Step 7 Budget Recommend")
        page.goto(f"{base_url}/#/budget", wait_until="domcontentloaded")
        page.wait_for_selector("#budget-presets", timeout=8000)
        close_welcome(page)
        set_caption(page, "7/15 · 시간 예산 맞춤 추천", "쓸 수 있는 시간(2·4·8시간)과 선발형 포함 여부를 고르면 최고 혜택 공지 조합을 추천합니다.")
        pause(page, 900)
        for hr in ["2시간", "4시간", "8시간"]:
            move_and_click(page, f"#budget-presets button:has-text('{hr}')", 1300)
        move_and_click(page, "#budget-panel input[type='checkbox']", 1100)
        move_and_click(page, "#budget-panel input[type='checkbox']", 1000)
        if move_and_click(page, "#budget-result .picks li button, #budget-result .picks li a", 1500):
            page.keyboard.press("Escape")
            pause(page, 350)

        # 8. 주간 시간표 · 연강 동선 (`헐떡고개 초위험` & `10분 컷 빠듯` 둘 다 클릭!) · 수업추가 · 이미지저장
        mark("Step 8 Timetable & Route Modals")
        page.goto(f"{base_url}/#/timetable", wait_until="domcontentloaded")
        page.wait_for_selector(".tt-route-pill", timeout=8000)
        close_welcome(page)
        set_caption(page, "8/15 · 시간표 · 헐떡고개 경보 & 10분 컷 동선", "연강 강의실 사이의 도보 시간과 헐떡고개 급경사·중원도서관 지름길·엘리베이터 유무를 확인합니다.")
        pause(page, 1200)
        if move_and_click(page, ".tt-route-pill:has-text('헐떡고개')", 2400):
            page.keyboard.press("Escape")
            pause(page, 400)
        if move_and_click(page, ".tt-route-pill:has-text('6분')", 2200):
            page.keyboard.press("Escape")
            pause(page, 400)
        if move_and_click(page, "#timetable-panel button:has-text('수업 추가')", 1400):
            page.keyboard.press("Escape")
            pause(page, 350)
        if move_and_click(page, "#timetable-panel button:has-text('이러닝 추가')", 1400):
            page.keyboard.press("Escape")
            pause(page, 350)
        move_and_hover(page, ".tt-stats, .tt-stat-card", 800)
        move_and_hover(page, "#timetable-panel button:has-text('이미지로 저장'), button:has-text('이미지')", 900)
        move_and_hover(page, "#timetable-panel button:has-text('캘린더'), button:has-text('.ics')", 800)

        # 9. 수강신청 조합 추천 (조건 변경 + 추천 실행 + 전략 순회 + 1안·2안·3안 + 연강 동선 시뮬레이션)
        mark("Step 9 Course Planner")
        move_and_click(page, "[data-sub='plan']", 1300)
        set_caption(page, "9/15 · 맞춤형 수강신청 조합 추천", "공강 요일·학년·이러닝 조건을 고르고 전략별 1~3안과 연강 도보 시뮬레이션까지 비교합니다.")
        for ftxt in ["금", "2학년", "3학년"]:
            move_and_click(page, f"#timetable-panel .chips button:has-text('{ftxt}')", 800)
        move_and_click(page, "#timetable-panel button.plan-run", 1800)
        alt_tabs = page.locator("#timetable-panel .alt-tabs .alt-tab")
        for i in range(min(6, alt_tabs.count())):
            try:
                tab = alt_tabs.nth(i)
                if not tab.is_visible():
                    continue
                tab.scroll_into_view_if_needed(timeout=1500)
                box = tab.bounding_box()
                if box:
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=10)
                    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                pause(page, 1100)
            except Exception:
                pass
        var_pills = page.locator("#timetable-panel .var-pills .var-pill:not([disabled])")
        for i in range(min(3, var_pills.count())):
            try:
                vp = var_pills.nth(i)
                if not vp.is_visible():
                    continue
                box = vp.bounding_box()
                if box:
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=10)
                    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                pause(page, 1000)
            except Exception:
                pass
        move_and_hover(page, ".plan-route-box", 1200)
        page.evaluate("() => window.scrollBy({ top: 360, behavior: 'smooth' })")
        pause(page, 1100)
        move_and_hover(page, ".pr-foot button", 1000)

        # 10. 이수 내역 · 졸업예정학점 · 편입생/다전공 · 전적대 전공 인정 과목 · 목표 GPA 시뮬레이터
        mark("Step 10 History & Transfer & GPA")
        move_and_click(page, "[data-sub='history']", 1300)
        set_caption(page, "10/15 · 졸업예정학점 · 편입/다전공 · 전적대 인정과목", "편입생·부전공 선택 시 72학점 기준과 전적대 전공 인정 교과목 관리(재수강 제외)가 즉시 연동됩니다.")
        pause(page, 900)
        move_and_click(page, "#timetable-panel button:has-text('편입생')", 1400)
        move_and_hover(page, ".tmc-box, [class*='tmc']", 1100)
        tmc_in = first_visible(page, ".tmc-box input, input[placeholder*='과목']")
        if tmc_in is not None:
            try:
                move_and_click(page, ".tmc-box input, input[placeholder*='과목']", 250)
                tmc_in.type("선형대수학", delay=45)
                move_and_click(page, ".tmc-box button:has-text('추가')", 1200)
            except Exception:
                pass
        move_and_click(page, "#timetable-panel button:has-text('일반')", 1100)
        set_caption(page, "10/15 · 졸업 로드맵 & 목표 GPA 시뮬레이터", "이번 학기 학점까지 합산한 졸업예정학점, 학기별 로드맵, 목표 평점(GPA) 시뮬레이터를 제공합니다.")
        page.evaluate("() => window.scrollBy({ top: 440, behavior: 'smooth' })")
        pause(page, 1400)
        gpa_in = first_visible(page, "#timetable-panel input[type='number'][step='0.1'], #timetable-panel input[max='4.5']")
        if gpa_in is not None:
            try:
                move_and_click(page, "#timetable-panel input[type='number'][step='0.1'], #timetable-panel input[max='4.5']", 250)
                gpa_in.fill("4.3", timeout=1500)
                gpa_in.dispatch_event("change")
                pause(page, 1200)
            except Exception:
                pass
        page.evaluate("() => window.scrollBy({ top: 480, behavior: 'smooth' })")
        pause(page, 1400)

        # 11. 수업 연동 셔틀·KTX·시외버스·금요통학 하교 알리미
        mark("Step 11 Transit")
        page.goto(f"{base_url}/#/home", wait_until="domcontentloaded")
        page.wait_for_selector("#home .tc-transit-box", timeout=8000)
        close_welcome(page)
        set_caption(page, "11/15 · 셔틀·KTX·시외버스·금요통학 하교", "마지막 수업 종료 시각에 맞춰 정류장 도보, 교내 셔틀, 충주역 KTX·버스를 자동 매칭합니다.")
        transit = first_visible(page, "#home .tc-transit-box")
        if transit is not None:
            transit.scroll_into_view_if_needed(timeout=1500)
            pause(page, 800)
            for label in ["KTX", "시외버스", "금요통학", "셔틀"]:
                move_and_click(page, f"#home .tc-transit-box button:has-text('{label}')", 1400)

        # 12. 4개국어 실시간 전환 + 유학생용 자동 용어 풀이 & 과목 번역
        mark("Step 12 4 Languages")
        page.evaluate("() => window.scrollTo({ top: 0, behavior: 'smooth' })")
        pause(page, 500)
        set_caption(page, "12/15 · 4개국어(한/영/중/일) & 유학생 자동 용어 풀이", "전 학과 960·이러닝 84과목을 4개국어로 실시간 번역하고 유학생에게는 용어 풀이를 자동 펼칩니다.")
        lang_sel = first_visible(page, "header select")
        if lang_sel is not None:
            move_and_hover(page, "header select", 400)
            for code in ["en", "zh", "ja"]:
                lang_sel.select_option(code, timeout=1500)
                pause(page, 1300)
            page.goto(f"{base_url}/#/notices", wait_until="domcontentloaded")
            page.wait_for_selector("#list .cards > li, #list tbody tr", timeout=8000)
            move_and_click(page, "#list .cards > li, #list tbody tr", 1800)
            page.keyboard.press("Escape")
            pause(page, 350)
            lang_sel = first_visible(page, "header select")
            if lang_sel is not None:
                lang_sel.select_option("ko", timeout=1500)
                pause(page, 900)

        # 13. 라이트 모드 ↔ 다크 모드 실제 전환 시연 (#theme-toggle!)
        mark("Step 13 Light Mode")
        move_and_click(page, "#theme-toggle", 1300)
        set_caption(page, "13/15 · 라이트 모드 ↔ 다크 모드 실시간 전환", "상단 테마 버튼(#theme-toggle)으로 밝은 라이트 모드에서도 모든 화면을 선명하게 사용할 수 있습니다.")
        page.goto(f"{base_url}/#/home", wait_until="domcontentloaded")
        page.wait_for_selector("#home", timeout=6000)
        pause(page, 1500)
        page.evaluate("() => window.scrollBy({ top: 360, behavior: 'smooth' })")
        pause(page, 1200)
        page.goto(f"{base_url}/#/notices", wait_until="domcontentloaded")
        page.wait_for_selector("#list .cards > li, #list tbody tr", timeout=6000)
        pause(page, 1400)
        page.goto(f"{base_url}/#/timetable", wait_until="domcontentloaded")
        page.wait_for_selector("#timetable-panel", timeout=6000)
        pause(page, 1500)
        move_and_click(page, "[data-sub='history']", 1400)
        move_and_click(page, "#theme-toggle", 1100)

        # 14. Ctrl+K 통합 검색 & 설정(KIS·에브리타임·JSON 백업)
        mark("Step 14 Ctrl+K & Settings")
        set_caption(page, "14/15 · Ctrl+K 통합 검색 & 설정 백업", "Ctrl+K로 공지·과목·학사일정을 검색해 바로 이동하고, 설정에서 KIS·JSON 백업을 지원합니다.")
        for qk in ["운영체제", "장학"]:
            page.keyboard.press("Control+k")
            pause(page, 550)
            cmd_in = first_visible(page, "#cmdk input, dialog[open] input[type='search'], dialog[open] input")
            if cmd_in is not None:
                cmd_in.fill("", timeout=1500)
                cmd_in.type(qk, delay=50)
                pause(page, 1200)
            page.keyboard.press("Escape")
            pause(page, 300)
        page.goto(f"{base_url}/#/settings", wait_until="domcontentloaded")
        page.wait_for_selector("#settings-panel", timeout=6000)
        close_welcome(page)
        pause(page, 1400)
        page.evaluate("() => window.scrollBy({ top: 380, behavior: 'smooth' })")
        pause(page, 1400)
        page.evaluate("() => window.scrollBy({ top: 380, behavior: 'smooth' })")
        pause(page, 1300)

        # 15. 모바일 앱(PWA) 3화면 가로 동시 실사용 풀 시연 (6단계 연속 조작)
        mark("Step 15 Mobile 3-Screen Simultaneous")
        page.evaluate(
            """(url) => {
                document.body.innerHTML = '';
                document.body.style.margin = '0';
                document.body.style.background = 'radial-gradient(circle at 50% 35%, #145335 0%, #091E14 100%)';
                document.body.style.display = 'flex';
                document.body.style.alignItems = 'center';
                document.body.style.justifyContent = 'center';
                document.body.style.gap = '48px';
                document.body.style.height = '100vh';
                document.body.style.paddingBottom = '64px';
                document.body.style.boxSizing = 'border-box';

                const screens = [
                    { id: 'mob-home', label: '모바일 홈 · KTX 하교 · 지원보드', hash: '/#/home' },
                    { id: 'mob-tt', label: '모바일 시간표 · 동선 · 수강추천', hash: '/#/timetable' },
                    { id: 'mob-notice', label: '모바일 공지 · 카드뉴스 · 시간 추천', hash: '/#/notices' }
                ];

                screens.forEach((sc) => {
                    const col = document.createElement('div');
                    Object.assign(col.style, {
                        display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '12px'
                    });
                    const tag = document.createElement('div');
                    tag.textContent = sc.label;
                    Object.assign(tag.style, {
                        color: '#A7F3D0', fontFamily: '"Noto Sans KR", sans-serif', fontSize: '18px', fontWeight: '700'
                    });
                    const frameWrap = document.createElement('div');
                    Object.assign(frameWrap.style, {
                        width: '440px', height: '820px', borderRadius: '38px',
                        border: '9px solid #1E293B', boxShadow: '0 24px 60px rgba(0,0,0,0.65)',
                        overflow: 'hidden', background: '#0F1419'
                    });
                    const ifr = document.createElement('iframe');
                    ifr.id = sc.id;
                    ifr.src = url + sc.hash;
                    ifr.style.width = '100%'; ifr.style.height = '100%'; ifr.style.border = '0';
                    frameWrap.appendChild(ifr);
                    col.appendChild(tag); col.appendChild(frameWrap);
                    document.body.appendChild(col);
                });
            }""",
            base_url,
        )
        set_caption(page, "15/15 · 모바일 앱(PWA) 3화면 동시 실사용 시연", "3개 모바일 화면에서 실제로 터치·스크롤·모달·추천·카드뉴스·라이트모드까지 동시에 동작합니다.")
        pause(page, 2200)

        page.evaluate(
            """() => {
                const d1 = document.getElementById('mob-home')?.contentDocument;
                if (d1) {
                    const inp = d1.querySelector('#ask-q');
                    if (inp) { inp.value = '장학금'; inp.dispatchEvent(new Event('input')); }
                    const btn = d1.querySelector('#ask-form button[type="submit"]');
                    if (btn) btn.click();
                }
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    const pill = d2.querySelector('.tt-route-pill');
                    if (pill) pill.click();
                }
                const d3 = document.getElementById('mob-notice')?.contentDocument;
                if (d3) {
                    const card = d3.querySelector('#list .cards > li, #list tbody tr');
                    if (card) card.click();
                }
            }"""
        )
        pause(page, 2800)

        page.evaluate(
            """() => {
                const d1 = document.getElementById('mob-home')?.contentDocument;
                if (d1) {
                    const ktx = [...d1.querySelectorAll('.tc-transit-box button')].find(b => b.textContent.includes('KTX'));
                    if (ktx) { ktx.scrollIntoView({ block: 'center' }); ktx.click(); }
                }
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    d2.querySelectorAll('dialog[open]').forEach(dl => dl.close());
                    const planBtn = d2.querySelector('[data-sub="plan"]');
                    if (planBtn) planBtn.click();
                }
                const d3 = document.getElementById('mob-notice')?.contentDocument;
                if (d3) {
                    const cn = d3.querySelector('#detail .btn-card-img');
                    if (cn) cn.click();
                }
            }"""
        )
        pause(page, 2800)

        page.evaluate(
            """() => {
                const d1 = document.getElementById('mob-home')?.contentDocument;
                if (d1) {
                    const bus = [...d1.querySelectorAll('.tc-transit-box button')].find(b => b.textContent.includes('시외버스'));
                    if (bus) bus.click();
                }
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    const runBtn = d2.querySelector('.plan-run');
                    if (runBtn) runBtn.click();
                }
                const f3 = document.getElementById('mob-notice');
                if (f3 && f3.contentWindow) f3.contentWindow.location.hash = '#/budget';
            }"""
        )
        pause(page, 2600)

        page.evaluate(
            """() => {
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    const tabs = d2.querySelectorAll('.alt-tab');
                    if (tabs[1]) tabs[1].click();
                }
                const d3 = document.getElementById('mob-notice')?.contentDocument;
                if (d3) {
                    const b4 = [...d3.querySelectorAll('#budget-presets button')].find(b => b.textContent.includes('4시간'));
                    if (b4) b4.click();
                }
            }"""
        )
        pause(page, 2600)

        page.evaluate(
            """() => {
                const f1 = document.getElementById('mob-home');
                if (f1 && f1.contentWindow) f1.contentWindow.location.hash = '#/track';
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    const hBtn = d2.querySelector('[data-sub="history"]');
                    if (hBtn) hBtn.click();
                }
                const d3 = document.getElementById('mob-notice')?.contentDocument;
                if (d3) {
                    const th = d3.querySelector('#theme-toggle');
                    if (th) th.click();
                }
            }"""
        )
        pause(page, 2600)

        page.evaluate(
            """() => {
                const d2 = document.getElementById('mob-tt')?.contentDocument;
                if (d2) {
                    const ls = d2.querySelector('header select');
                    if (ls) { ls.value = 'zh'; ls.dispatchEvent(new Event('change')); }
                }
                ['mob-home', 'mob-tt', 'mob-notice'].forEach((id) => {
                    const f = document.getElementById(id);
                    if (f && f.contentWindow) f.contentWindow.scrollBy({ top: 380, behavior: 'smooth' });
                });
            }"""
        )
        pause(page, 2800)

        mark("Done Recording")
        vid_path = page.video.path() if (record and not live and page.video) else None
        ctx.close()
        browser.close()

    elapsed = time.time() - t0
    if vid_path and os.path.exists(vid_path):
        shutil.move(vid_path, out_video_path)
        shutil.rmtree(tmp_vid_dir, ignore_errors=True)
        print(f"DEMO VIDEO SAVED: {out_video_path} ({elapsed:.1f}s)")
    else:
        print(f"LIVE DEMO COMPLETED ({elapsed:.1f}s)")


def main():
    global WAIT_SCALE
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="Run visibly in a browser window without saving video")
    ap.add_argument("--verify", action="store_true", help="Fast dry-run selector/feature verification without recording")
    ap.add_argument("--url", default="", help="Target URL (default: starts local _site server)")
    ap.add_argument("--out", default="demo_final_1080p.webm", help="Output .webm path")
    args = ap.parse_args()
    if args.verify:
        WAIT_SCALE = 0.08

    srv = None
    base_url = args.url.rstrip("/")
    if not base_url:
        srv = subprocess.Popen(
            [sys.executable, "-m", "http.server", "8789", "-d", "_site"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.5)
        base_url = "http://127.0.0.1:8789"

    try:
        run_demo(base_url, args.out, live=args.live, record=not args.verify)
    finally:
        if srv is not None:
            srv.terminate()


if __name__ == "__main__":
    main()
