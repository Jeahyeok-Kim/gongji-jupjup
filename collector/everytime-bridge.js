// 공지 줍줍 수집기 - 에브리타임 시간표 원클릭 수집 브리지
// 에브리타임(everytime.kr) 시간표 페이지에서 과목명, 담당 교수명, 요일/시간, 강의실을 자동으로 추출하여
// 공지 줍줍 웹 앱 및 서버로 원클릭 전달합니다.
(() => {
  if (window.__gongjiEverytimeBridge) return;
  window.__gongjiEverytimeBridge = true;

  const DAYS_MAP = { '월': 1, '화': 2, '수': 3, '목': 4, '금': 5, '토': 6, '일': 0 };

  // 에브리타임 시간표 파싱 함수
  function parseEverytimeTable() {
    const courses = [];
    // 1) 시간표 테이블 셀 또는 과목 목록 DOM 탐색
    const subjectCards = document.querySelectorAll('.grid .subject, #timetableList .subject, .tableview .subject, div[class*="subject"]');
    
    // 에브리타임 전역 timetable 객체가 있는 경우 최우선 활용
    if (window.timetable && Array.isArray(window.timetable.subjects)) {
      window.timetable.subjects.forEach(s => {
        const name = String(s.name || s.subject_name || '').trim();
        const prof = String(s.professor || s.prof || '').trim();
        const timePlace = String(s.timePlace || s.time || '').trim();
        if (name) {
          courses.push({
            name,
            prof,
            timePlace,
            source: 'everytime_js'
          });
        }
      });
      if (courses.length > 0) return courses;
    }

    // 2) DOM 기반 파싱
    const seenKeys = new Set();
    const cells = document.querySelectorAll('.grid td, .table_data td, .subject');
    cells.forEach(cell => {
      const nameEl = cell.querySelector('h3, .name, strong, .title');
      const profEl = cell.querySelector('.professor, .prof, em');
      const placeEl = cell.querySelector('.place, .room');

      if (nameEl) {
        const name = nameEl.textContent.trim();
        const prof = profEl ? profEl.textContent.trim() : '';
        const room = placeEl ? placeEl.textContent.trim() : '';
        const key = `${name}|${prof}`;
        if (name && !seenKeys.has(key)) {
          seenKeys.add(key);
          courses.push({
            name,
            prof,
            room,
            source: 'everytime_dom'
          });
        }
      }
    });

    return courses;
  }

  const INVALID_ET_NAMES = new Set([
    '내 강의', '내강의', '강의평가', '강의평', '최근 강의평', '인기 강의',
    '강의 검색', '에브리타임', '교재', '교재 정보', '시험', '시험 정보', '책', '과목명', '개요', '별점'
  ]);
  const INVALID_REVIEW_RE = /아직 등록된 강의평이 없습니다|등록된 강의평이 없|첫 번째 강의평|작성된 강의평이 없/i;

  // 에브리타임 강의평가 DOM 파싱 (검색 결과 목록 & 상세 페이지 모두 대응)
  function parseEverytimeReviewsDom() {
    const out = [];
    const seen = new Set();
    const parseStar = (el) => {
      if (!el) return null;
      const m = String(el.textContent || '').match(/\b([0-4]\.\d{1,2}|5(?:\.0{1,2})?)\b/);
      return m ? Number(m[1]) : null;
    };
    const isBoilerplate = (el) => !el || Boolean(el.closest('.side, nav, aside, header, #gongji-rev-panel, #gongji-tt-btn'));
    const viewId = location.pathname.match(/\/lecture\/view\/(\d+)/)?.[1] || '';

    // 1) 상세 페이지 (단일 과목의 강의평 페이지)
    let headName = '';
    const titleCands = document.querySelectorAll('.pane.info h2, .section.info h2, .lecture_info h2, .info h2, main h1, main h2, [class*="lecture"] h1, [class*="lecture"] h2, .head h2, h1, h2');
    for (const el of titleCands) {
      if (isBoilerplate(el)) continue;
      const txt = String(el.textContent || '').replace(/\s+/g, ' ').trim();
      if (txt && txt.length <= 60 && !INVALID_ET_NAMES.has(txt)) {
        headName = txt;
        break;
      }
    }
    let headProf = '';
    for (const el of document.querySelectorAll('.professor, [class*="professor"], [class*="prof"], .info p, .head p, dd')) {
      if (isBoilerplate(el)) continue;
      const txt = String(el.textContent || '').replace(/^교수명?\s*[:·]?\s*/, '').split(/[/·,|]/)[0].trim();
      if (txt && txt.length >= 2 && txt.length <= 24 && !/\d{4}|학점|강의평|별점/.test(txt) && txt !== headName) {
        headProf = txt;
        break;
      }
    }
    let headRate = null;
    for (const el of document.querySelectorAll('.rating .value, .star .value, .rating, [class*="rating"], [class*="rate"]')) {
      if (isBoilerplate(el)) continue;
      const r = parseStar(el);
      if (r != null) { headRate = r; break; }
    }
    // 과제·조모임·성적·출결·시험 요약 태그 추출
    const details = {};
    const detailKeys = /^(과제|조모임|팀플|학점|성적|출결|시험|시험\s*횟수)$/;
    const detailValRe = /^(없음|보통|많음|너그러움|깐깐함|잘\s*줌|직접호명|전자출결|혼합|지정좌석|반영안함|한\s*번|두\s*번|세\s*번|네\s*번(?:\s*이상)?)(?:\s*\(\d+%\))?$/;
    document.querySelectorAll('dt, th, .label, [class*="label"], [class*="title"], [class*="key"]').forEach((lblEl) => {
      if (isBoilerplate(lblEl)) return;
      const k = String(lblEl.textContent || '').replace(/\s+/g, ' ').trim();
      if (!detailKeys.test(k)) return;
      const valEl = lblEl.nextElementSibling || lblEl.parentElement?.querySelector('dd, td, .value, [class*="value"], span:last-child');
      const v = String(valEl?.textContent || '').replace(/\s+/g, ' ').trim();
      const vm = v.match(detailValRe);
      if (vm) details[k.replace(/\s*횟수$/, '').replace('학점', '성적').replace('팀플', '조모임')] = vm[1];
    });
    const detailLines = String(document.querySelector('main, .pane, .section, #container, body')?.innerText || '')
      .split(/\n+/).map((x) => x.trim()).filter(Boolean);
    for (let li = 0; li < detailLines.length; li++) {
      const m = detailLines[li].match(/^(과제|조모임|팀플|성적|학점|출결|시험(?:\s*횟수)?)\s*[:·]?\s*(없음|보통|많음|너그러움|깐깐함|잘\s*줌|직접호명|전자출결|혼합|지정좌석|반영안함|한\s*번|두\s*번|세\s*번|네\s*번(?:\s*이상)?)(?:\s*\(\d+%\))?$/);
      if (m) {
        const nk = m[1].replace(/\s*횟수$/, '').replace('학점', '성적').replace('팀플', '조모임');
        if (!details[nk]) details[nk] = m[2];
      } else if (detailKeys.test(detailLines[li]) && li + 1 < detailLines.length) {
        const vm = detailLines[li + 1].match(detailValRe);
        if (vm) {
          const nk = detailLines[li].replace(/\s*횟수$/, '').replace('학점', '성적').replace('팀플', '조모임');
          if (!details[nk]) details[nk] = vm[1];
        }
      }
    }
    const detailReviews = [...document.querySelectorAll('.articles .article .text, .articles .article p, [class*="review"] p, [class*="article"] p')]
      .filter((p) => !isBoilerplate(p))
      .map((p) => p.textContent.replace(/\s+/g, ' ').trim())
      .filter((t) => t.length >= 6 && t.length <= 350 && t !== headName && t !== headProf && !INVALID_REVIEW_RE.test(t))
      .slice(0, 8);
    if ((headName && !INVALID_ET_NAMES.has(headName)) && (headProf || headRate != null || detailReviews.length || Object.keys(details).length)) {
      const k = `${headName}|${headProf}`;
      seen.add(k);
      out.push({ id: viewId, name: headName, prof: headProf, rating: headRate, details, reviews: [...new Set(detailReviews)], source: 'everytime_dom_detail' });
    } else if (viewId && (detailReviews.length || Object.keys(details).length)) {
      out.push({ id: viewId, name: '', prof: headProf, rating: headRate, details, reviews: [...new Set(detailReviews)], source: 'everytime_dom_detail' });
    }

    // 2) 강의평가 목록 / 검색 결과 카드
    const cards = document.querySelectorAll('a.lecture, .lectures .lecture, a[href*="/lecture/view/"], [class*="LectureCard"], [class*="lecture_item"]');
    cards.forEach((card) => {
      if (isBoilerplate(card)) return;
      const nEl = card.querySelector('h3, .name, .title, strong');
      const pEl = card.querySelector('.professor, .prof, p.info, em, span[class*="prof"]');
      const name = nEl ? nEl.textContent.replace(/\s+/g, ' ').trim() : '';
      if (!name || INVALID_ET_NAMES.has(name)) return;
      let prof = pEl ? pEl.textContent.trim() : '';
      prof = prof.replace(/^교수명?\s*[:·]?\s*/, '').split(/[/·,|]/)[0].trim();
      const rating = parseStar(card.querySelector('.rating, .star, .rate, [class*="rate"], [class*="score"]')) ?? parseStar(card);
      const revEls = [...card.querySelectorAll('.text, .review, p')].map((p) => p.textContent.replace(/\s+/g, ' ').trim())
        .filter((t) => t && t !== name && t !== prof && t.length >= 8 && t.length <= 240);
      const href = card.getAttribute('href') || card.querySelector('a[href*="/lecture/view/"]')?.getAttribute('href') || '';
      const cardId = href.match(/\/lecture\/view\/(\d+)/)?.[1] || '';
      if (name && (prof || rating != null || revEls.length)) {
        const k = `${name}|${prof}`;
        if (!seen.has(k)) {
          seen.add(k);
          out.push({ id: cardId, name, prof, rating, details: {}, reviews: revEls.slice(0, 6), source: 'everytime_dom_list' });
        }
      }
    });
    return out;
  }

  // 애드캠퍼스(addcampus.com) 학과·교수 리뷰 DOM 파싱
  function parseAddCampusDom() {
    const out = [];
    const title = document.querySelector('h1, .univ-name, .dept-name, [class*="title"]')?.textContent?.replace(/\s+/g, ' ').trim() || '';
    const snippets = [...document.querySelectorAll('p, [class*="review"], [class*="comment"], li')]
      .map((el) => el.textContent.replace(/\s+/g, ' ').trim())
      .filter((t) => /교수|학점|강의|수업|과제|팀플/.test(t) && t.length >= 12 && t.length <= 240);
    if (snippets.length) {
      out.push({
        name: title || document.title.replace(/\s*-.*$/, '').trim() || '애드캠퍼스 학과리뷰',
        prof: '',
        rating: null,
        details: { origin: 'addcampus' },
        reviews: [...new Set(snippets)].slice(0, 8),
        source: 'addcampus_dom'
      });
    }
    return out;
  }

  async function saveReviewsToStorage(items, syncMode = 'debounce') {
    if (!Array.isArray(items) || items.length === 0) return 0;
    const all = await chrome.storage.local.get(null);
    const byIdKey = new Map();
    const badKeys = [];
    for (const [k, v] of Object.entries(all)) {
      if (!k.startsWith('rev:')) continue;
      if (INVALID_ET_NAMES.has(String(v?.name || '').trim())) {
        badKeys.push(k);
        continue;
      }
      if (v?.id) byIdKey.set(String(v.id), k);
    }
    if (badKeys.length) await chrome.storage.local.remove(badKeys);

    const saveObj = {};
    let saved = 0;
    for (const it of items) {
      let name = String(it.name || '').trim();
      let prof = String(it.prof || '').trim();
      const id = String(it.id || '').trim();
      if (INVALID_ET_NAMES.has(name)) continue;

      let k = name ? `rev:${name}|${prof}` : (id ? byIdKey.get(id) : '');
      if (!k) continue;
      const prev = saveObj[k] || all[k] || {};
      name = name || prev.name || '';
      prof = prof || prev.prof || '';
      if (!name || INVALID_ET_NAMES.has(name)) continue;

      const mergedAll = [...new Set([...(it.reviews || []), ...(prev.reviews || [])])].filter((t) => t && !INVALID_REVIEW_RE.test(t));
      const critRe = /최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|어려웠|과제|팀플|조별|발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜/;
      const crit = mergedAll.filter((t) => critRe.test(t));
      const rest = mergedAll.filter((t) => !critRe.test(t));
      const mergedReviews = [...crit.slice(0, 4), ...rest.slice(0, 6)];
      for (const t of mergedAll) {
        if (mergedReviews.length >= 10) break;
        if (!mergedReviews.includes(t)) mergedReviews.push(t);
      }
      const nextRate = (it.rating != null && it.rating > 0) ? it.rating : ((prev.rating != null && prev.rating > 0) ? prev.rating : null);
      saveObj[k] = {
        id: id || prev.id || '',
        name,
        prof,
        rating: nextRate,
        details: { ...(prev.details || {}), ...(it.details || {}) },
        reviews: mergedReviews,
        source: it.source || prev.source || 'everytime',
        collectedAt: Date.now()
      };
      if (saveObj[k].id) byIdKey.set(saveObj[k].id, k);
      saved += 1;
    }
    if (saved > 0) {
      await chrome.storage.local.set(saveObj);
      if (syncMode) {
        chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: saved, immediate: syncMode === 'immediate' }).catch(() => {});
      }
    }
    return saved;
  }

  function makeFloatingBtn(id, htmlText, bg = '#10b981') {
    if (document.getElementById(id)) return null;
    const btn = document.createElement('button');
    btn.id = id;
    btn.type = 'button';
    btn.innerHTML = htmlText;
    btn.style.cssText = `
      position: fixed;
      bottom: 24px;
      right: 24px;
      z-index: 999999;
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 10px 16px;
      background: ${bg};
      color: #ffffff;
      border: 0;
      border-radius: 24px;
      box-shadow: 0 4px 18px rgba(16, 185, 129, 0.42);
      font-family: -apple-system, BlinkMacSystemFont, "Pretendard", sans-serif;
      font-size: 12.5px;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
    `;
    btn.addEventListener('mouseenter', () => { btn.style.transform = 'translateY(-2px) scale(1.03)'; });
    btn.addEventListener('mouseleave', () => { btn.style.transform = 'none'; });
    document.body.appendChild(btn);
    return btn;
  }

  // 시간표 플로팅 위젯
  function injectTimetableButton() {
    const defaultLabel = `<span style="font-size:15px;">📦</span><span>공지줍줍으로 시간표 보내기</span>`;
    const btn = makeFloatingBtn('gongji-tt-btn', defaultLabel);
    if (!btn) return;
    btn.addEventListener('click', async () => {
      btn.textContent = '⏳ 시간표 읽는 중…';
      btn.style.background = '#059669';
      const items = parseEverytimeTable();
      const payload = { source: 'everytime', collectedAt: Date.now(), count: items.length, items };
      try {
        await chrome.storage.local.set({ 'timetable:everytime': payload });
        chrome.runtime.sendMessage({ type: 'everytimeSync', data: payload });
        btn.textContent = `✓ ${items.length}개 과목 전달 완료!`;
        btn.style.background = '#10b981';
      } catch {
        btn.textContent = '! 전송 실패';
        btn.style.background = '#ef4444';
      }
      setTimeout(() => { btn.innerHTML = defaultLabel; btn.style.background = '#10b981'; }, 3000);
    });
  }

  // 강의평가/리뷰 수집 플로팅 위젯 + 자동 감지 + 사용자 시작 순회 수집
  function initReviewCollector() {
    const isAddCampus = /addcampus\.com$/i.test(location.hostname);
    let panel = null;
    let statusEl = null;
    let startBtn = null;
    let stopBtn = null;
    let scopeSel = null;
    let busyBatch = false;
    let apiModeFailed = false;
    const etTpl = { hasSearch: false, hasDetail: false };
    const pendingApiReqs = new Map();
    let apiSeq = 0;

    const callHookApi = (type, payload) => new Promise((resolve) => {
      const reqId = `et_${++apiSeq}_${Date.now()}`;
      const timer = setTimeout(() => {
        pendingApiReqs.delete(reqId);
        resolve({ ok: false, timeout: true });
      }, 12000);
      pendingApiReqs.set(reqId, (res) => {
        clearTimeout(timer);
        resolve(res);
      });
      window.postMessage({ source: 'kku-et-cmd', type, reqId, ...payload }, location.origin);
    });

    const hasChallengeOrLogin = () => {
      const txt = String(document.body?.innerText || '');
      if (/로봇이 아닙니다|captcha|비정상적인 접근|잠시 후 다시|로그인이 필요/i.test(txt)) return true;
      if (!isAddCampus && location.pathname.includes('/login')) return true;
      return false;
    };

    const refreshPanel = async () => {
      if (!statusEl) return;
      const all = await chrome.storage.local.get(null);
      const revEntries = Object.entries(all).filter(([k, v]) => k.startsWith('rev:') && v?.name && !INVALID_ET_NAMES.has(String(v.name).trim()));
      const cnt = revEntries.length;
      const detailCnt = revEntries.filter(([, v]) => (v.reviews?.length || 0) > 0 || Object.keys(v.details || {}).length > 0).length;
      const crawl = all.etCrawl;
      if (crawl?.active && !isAddCampus) {
        statusEl.textContent = `🔍 에타 탐색 (${crawl.idx}/${crawl.queue.length}) · 평점 ${cnt} / 상세평가 ${detailCnt}`;
        if (startBtn) startBtn.hidden = true;
        if (stopBtn) stopBtn.hidden = false;
      } else {
        statusEl.textContent = cnt ? `⭐ 에타 평점 ${cnt}과목 · 상세평가 ${detailCnt}과목` : '⭐ 강의평 자동 감지 대기';
        if (startBtn) startBtn.hidden = false;
        if (stopBtn) stopBtn.hidden = true;
      }
    };

    const scanDomNow = async (silentSync = false) => {
      const items = isAddCampus ? parseAddCampusDom() : parseEverytimeReviewsDom();
      const all = await chrome.storage.local.get('etCrawl');
      const syncMode = !silentSync
        ? 'immediate'
        : ((all.etCrawl?.idx || 0) % 10 === 0 ? 'debounce' : false);
      const saved = await saveReviewsToStorage(items, syncMode);
      await refreshPanel();
      return saved;
    };

    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    async function trySpaSearch(keyword) {
      const inp = document.querySelector('input[name="keyword"], input[type="search"], form input[type="text"]');
      if (!inp) return false;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
      if (setter) setter.call(inp, keyword);
      else inp.value = keyword;
      inp.dispatchEvent(new Event('input', { bubbles: true }));
      inp.dispatchEvent(new Event('change', { bubbles: true }));
      const form = inp.closest('form');
      const submitBtn = form?.querySelector('button[type="submit"], input[type="submit"], button.submit, button');
      if (submitBtn) {
        submitBtn.click();
        return true;
      }
      if (form) {
        if (typeof form.requestSubmit === 'function') form.requestSubmit();
        else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        return true;
      }
      inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
      return true;
    }

    async function collectViewLinksFromSearch(kw) {
      const all = await chrome.storage.local.get(null);
      const doneIds = new Set();
      for (const [k, v] of Object.entries(all)) {
        if (k.startsWith('rev:') && v?.id && ((v.reviews?.length || 0) > 0 || Object.keys(v.details || {}).length > 0)) {
          doneIds.add(String(v.id));
        }
      }
      const links = [];
      const seenId = new Set();
      const normKw = String(kw || '').replace(/\s+/g, '').toLowerCase();
      document.querySelectorAll('a[href*="/lecture/view/"]').forEach((a) => {
        const href = a.getAttribute('href') || '';
        const m = href.match(/\/lecture\/view\/(\d+)/);
        if (!m || seenId.has(m[1]) || doneIds.has(m[1])) return;
        const txt = String(a.textContent || '').replace(/\s+/g, '').toLowerCase();
        const prefix = normKw.slice(0, Math.min(4, normKw.length));
        if (normKw && !txt.includes(normKw) && !(prefix.length >= 2 && txt.includes(prefix))) return;
        seenId.add(m[1]);
        links.push(`https://everytime.kr/lecture/view/${m[1]}`);
      });
      return links.slice(0, 6);
    }

    async function markKwSearched(kw) {
      const norm = String(kw || '').replace(/\s+/g, '').trim();
      if (!norm) return;
      const { etSearched = [] } = await chrome.storage.local.get('etSearched');
      if (!etSearched.includes(norm)) {
        etSearched.push(norm);
        await chrome.storage.local.set({ etSearched: etSearched.slice(-3000) });
      }
    }

    async function stepBatch() {
      if (busyBatch || isAddCampus) return;
      busyBatch = true;
      try {
        // 직전 페이지가 /lecture/view/:id 상세 페이지였다면 먼저 DOM 리뷰를 저장
        if (/\/lecture\/view\/\d+/.test(location.pathname)) {
          await sleep(600);
          await scanDomNow(true);
        } else if (/\/lecture\/search/.test(location.pathname)) {
          const cur = (await chrome.storage.local.get('etCrawl')).etCrawl;
          if (cur?.active && cur.needsSearchScan) {
            await sleep(700);
            await scanDomNow(true);
            const kwPrev = cur.queue?.[Math.max(0, (cur.idx || 1) - 1)] || '';
            const foundViews = await collectViewLinksFromSearch(kwPrev);
            await chrome.storage.local.set({ etCrawl: { ...cur, needsSearchScan: false, viewQueue: foundViews } });
          }
        }
        while (true) {
          const { etCrawl } = await chrome.storage.local.get('etCrawl');
          const viewQueue = Array.isArray(etCrawl?.viewQueue) ? [...etCrawl.viewQueue] : [];
          if (!etCrawl?.active || (!viewQueue.length && (!Array.isArray(etCrawl.queue) || etCrawl.idx >= etCrawl.queue.length))) {
            if (etCrawl?.active) {
              await chrome.storage.local.set({ etCrawl: { ...etCrawl, active: false, viewQueue: [], needsSearchScan: false } });
              chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: etCrawl.queue?.length || 0, immediate: true, runAi: true }).catch(() => {});
            }
            await refreshPanel();
            break;
          }
          if (hasChallengeOrLogin()) {
            await chrome.storage.local.set({ etCrawl: { ...etCrawl, active: false } });
            if (statusEl) statusEl.textContent = '⚠ 로그인·보안 확인이 필요해 일시중지했습니다.';
            await refreshPanel();
            break;
          }
          if (viewQueue.length > 0) {
            const viewUrl = viewQueue.shift();
            await chrome.storage.local.set({ etCrawl: { ...etCrawl, viewQueue } });
            const vid = viewUrl.match(/\/lecture\/view\/(\d+)/)?.[1] || '';
            const linkEl = vid ? document.querySelector(`a[href*="/lecture/view/${vid}"]`) : null;
            if (linkEl) {
              linkEl.click();
              await sleep(1600);
              await scanDomNow(true);
              if (/\/lecture\/view\/\d+/.test(location.pathname) && viewQueue.length > 0) {
                history.back();
                await sleep(900);
              }
              continue;
            }
            location.href = viewUrl;
            return;
          }
          const kw = etCrawl.queue[etCrawl.idx];
          const nextCrawl = { ...etCrawl, idx: etCrawl.idx + 1, viewQueue: [], needsSearchScan: true };
          await chrome.storage.local.set({ etCrawl: nextCrawl });
          await markKwSearched(kw);
          await refreshPanel();

          // Fast API path (사용자 로그인 세션에서 가로챈 읽기 전용 검색·상세 템플릿 활용)
          if (etTpl.hasSearch && !apiModeFailed) {
            const sRes = await callHookApi('etApiSearch', { keyword: kw });
            if (sRes?.blocked) {
              await chrome.storage.local.set({ etCrawl: { ...nextCrawl, active: false, needsSearchScan: false } });
              if (statusEl) statusEl.textContent = `⚠ 에타 접근 제한(${sRes.status || 429}) 감지로 일시중지했습니다.`;
              chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: nextCrawl.idx, immediate: true }).catch(() => {});
              await refreshPanel();
              break;
            }
            if (sRes?.ok) {
              const allNow = await chrome.storage.local.get(null);
              const doneIds = new Set(
                Object.entries(allNow)
                  .filter(([k, v]) => k.startsWith('rev:') && v?.id && ((v.reviews?.length || 0) > 0 || Object.keys(v.details || {}).length > 0))
                  .map(([, v]) => String(v.id))
              );
              const detailTargets = (sRes.items || []).filter((it) => it.id && !doneIds.has(String(it.id))).slice(0, 6);
              if (etTpl.hasDetail) {
                for (const dt of detailTargets) {
                  await sleep(250);
                  const dRes = await callHookApi('etApiDetail', { id: dt.id, name: dt.name, prof: dt.prof });
                  if (dRes?.blocked) {
                    await chrome.storage.local.set({ etCrawl: { ...nextCrawl, active: false, needsSearchScan: false } });
                    if (statusEl) statusEl.textContent = `⚠ 에타 접근 제한(${dRes.status || 429}) 감지로 일시중지했습니다.`;
                    chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: nextCrawl.idx, immediate: true }).catch(() => {});
                    await refreshPanel();
                    return;
                  }
                }
              } else if (detailTargets.length > 0) {
                // 첫 상세 페이지 1건만 UI로 열어 상세 API 템플릿을 확보
                await chrome.storage.local.set({
                  etCrawl: {
                    ...nextCrawl,
                    needsSearchScan: false,
                    viewQueue: [`https://everytime.kr/lecture/view/${detailTargets[0].id}`]
                  }
                });
                continue;
              }
              if (nextCrawl.idx % 15 === 0) {
                chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: 15, immediate: false }).catch(() => {});
              }
              await sleep(260);
              continue;
            } else {
              apiModeFailed = true;
            }
          }

          const usedSpa = await trySpaSearch(kw);
          if (!usedSpa) {
            location.href = `https://everytime.kr/lecture/search?keyword=${encodeURIComponent(kw)}`;
            return;
          }
          await sleep(1700);
          await scanDomNow(true);
          const foundViews = await collectViewLinksFromSearch(kw);
          await chrome.storage.local.set({ etCrawl: { ...nextCrawl, needsSearchScan: false, viewQueue: foundViews } });
        }
      } finally {
        busyBatch = false;
      }
    }

    window.addEventListener('message', async (ev) => {
      if (ev.source !== window || ev.data?.source !== 'kku-everytime') return;
      if (ev.data.type === 'tplStatus') {
        if (ev.data.hasSearch) etTpl.hasSearch = true;
        if (ev.data.hasDetail) etTpl.hasDetail = true;
        return;
      }
      if (ev.data.type === 'etApiResult') {
        const fn = pendingApiReqs.get(ev.data.reqId);
        if (fn) {
          pendingApiReqs.delete(ev.data.reqId);
          fn(ev.data);
        }
        return;
      }
      if (ev.data.type === 'reviews') {
        await saveReviewsToStorage(ev.data.items, 'debounce');
        await refreshPanel();
      }
    });

    const mount = async () => {
      if (document.getElementById('gongji-rev-panel')) return;
      panel = document.createElement('div');
      panel.id = 'gongji-rev-panel';
      panel.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:999999;background:#111a15;color:#ecf5f0;border:1px solid #25382e;border-radius:14px;padding:12px 14px;box-shadow:0 8px 28px rgba(0,0,0,.45);font-family:-apple-system,BlinkMacSystemFont,"Pretendard",sans-serif;font-size:12.5px;display:flex;flex-direction:column;gap:8px;min-width:230px;';

      statusEl = document.createElement('div');
      statusEl.style.cssText = 'font-weight:700;color:#6ee7b7;';
      panel.append(statusEl);

      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;align-items:center;';

      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.textContent = '지금 화면 담기';
      saveBtn.style.cssText = 'background:#16231c;color:#ecf5f0;border:1px solid #2d4438;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:600;cursor:pointer;';
      saveBtn.addEventListener('click', async () => {
        saveBtn.textContent = '읽는 중…';
        const n = await scanDomNow(false);
        saveBtn.textContent = n ? `✓ ${n}건 저장` : '새 강의평 없음';
        setTimeout(() => { saveBtn.textContent = '지금 화면 담기'; }, 2000);
      });
      row.append(saveBtn);

      if (!isAddCampus) {
        scopeSel = document.createElement('select');
        scopeSel.style.cssText = 'background:#0b100d;color:#ecf5f0;border:1px solid #2d4438;border-radius:8px;padding:5px 7px;font-size:11.5px;';
        scopeSel.innerHTML = '<option value="all">전체과목 (교양+전공)</option><option value="mine">교양+컴공만</option>';
        row.append(scopeSel);

        startBtn = document.createElement('button');
        startBtn.type = 'button';
        startBtn.textContent = '▶ 에타 전체 강의평 수집';
        startBtn.style.cssText = 'background:#10b981;color:#06281a;border:0;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:700;cursor:pointer;';
        startBtn.addEventListener('click', async () => {
          startBtn.textContent = '목록 확인 중…';
          let res = await chrome.runtime.sendMessage({ type: 'getReviewTargets', scope: scopeSel.value });
          let names = res?.names || [];
          if (!names.length) {
            // 이미 다 탐색했는데 사용자가 다시 눌렀다면 미수집 평가 보완용 재탐색 여부 확인
            await chrome.storage.local.remove('etSearched');
            res = await chrome.runtime.sendMessage({ type: 'getReviewTargets', scope: scopeSel.value, resetSearched: true });
            names = res?.names || [];
            if (!names.length) {
              statusEl.textContent = '✓ KIS 대상 과목 상세평가까지 이미 모두 수집되었습니다!';
              startBtn.textContent = '▶ 에타 전체 강의평 수집';
              return;
            }
          }
          await chrome.storage.local.set({ etCrawl: { active: true, queue: names, idx: 0, viewQueue: [], needsSearchScan: false } });
          startBtn.textContent = '▶ 에타 전체 강의평 수집';
          stepBatch();
        });
        row.append(startBtn);

        stopBtn = document.createElement('button');
        stopBtn.type = 'button';
        stopBtn.hidden = true;
        stopBtn.textContent = '⏸ 중지';
        stopBtn.style.cssText = 'background:#ef4444;color:#fff;border:0;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:700;cursor:pointer;';
        stopBtn.addEventListener('click', async () => {
          const { etCrawl } = await chrome.storage.local.get('etCrawl');
          if (etCrawl) await chrome.storage.local.set({ etCrawl: { ...etCrawl, active: false } });
          chrome.runtime.sendMessage({ type: 'everytimeReviewSync', count: 1, immediate: true }).catch(() => {});
          await refreshPanel();
        });
        row.append(stopBtn);
      }

      panel.append(row);
      document.body.append(panel);
      await refreshPanel();
      setTimeout(() => scanDomNow(false), 1100);

      let timer = null;
      const obs = new MutationObserver(() => {
        clearTimeout(timer);
        timer = setTimeout(() => scanDomNow(true), 850);
      });
      if (document.body) obs.observe(document.body, { childList: true, subtree: true });

      const { etCrawl } = await chrome.storage.local.get('etCrawl');
      if (etCrawl?.active) setTimeout(stepBatch, 1400);
    };

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(mount, 700));
    else setTimeout(mount, 700);
  }

  const onReady = (fn) => {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(fn, 800));
    else setTimeout(fn, 800);
  };

  if (/addcampus\.com$/i.test(location.hostname) || location.pathname.includes('/lecture')) {
    initReviewCollector();
  } else if (location.pathname.includes('/timetable') || location.pathname === '/' || location.pathname.includes('/table')) {
    onReady(injectTimetableButton);
  }
})();
