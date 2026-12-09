// 공지 줍줍 수집기 - 에브리타임 시간표 원클릭 수집 브리지
// 에브리타임(everytime.kr) 시간표 페이지에서 과목명, 담당 교수명, 요일/시간, 강의실을 자동으로 추출하여
// 공지 줍줍 웹 앱 및 서버로 원클릭 전달합니다.
(() => {
  if (window.__gongjiEverytimeBridge) return;
  window.__gongjiEverytimeBridge = true;

  const DAYS_MAP = { '월': 1, '화': 2, '수': 3, '목': 4, '금': 5, '토': 6, '일': 0 };

  let ctxInvalid = false;
  let activeObserver = null;
  let activeScanTimer = null;

  function markCtxInvalid() {
    ctxInvalid = true;
    if (activeScanTimer) { clearTimeout(activeScanTimer); activeScanTimer = null; }
    if (activeObserver) { try { activeObserver.disconnect(); } catch {} activeObserver = null; }
    const st = document.querySelector('#gongji-rev-panel > div');
    if (st) st.textContent = '🔄 확장 새로고침됨 · 탭 F5 후 사용';
  }

  function isCtxAlive() {
    if (ctxInvalid) return false;
    try {
      if (typeof chrome !== 'undefined' && chrome?.runtime?.id && chrome?.storage?.local) return true;
    } catch {}
    markCtxInvalid();
    return false;
  }

  async function safeGet(keys) {
    if (!isCtxAlive()) return {};
    try { return (await chrome.storage.local.get(keys)) || {}; }
    catch { markCtxInvalid(); return {}; }
  }

  async function safeSet(obj) {
    if (!isCtxAlive()) return false;
    try { await chrome.storage.local.set(obj); return true; }
    catch { markCtxInvalid(); return false; }
  }

  async function safeRemove(keys) {
    if (!isCtxAlive()) return false;
    try { await chrome.storage.local.remove(keys); return true; }
    catch { markCtxInvalid(); return false; }
  }

  async function safeSend(msg) {
    if (!isCtxAlive()) return null;
    try { return await chrome.runtime.sendMessage(msg); }
    catch (e) {
      const em = String(e?.message || e);
      if (/invalidated|receiving end|context/i.test(em)) markCtxInvalid();
      return null;
    }
  }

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
    const titleCands = document.querySelectorAll('.pane.info h2, .section.info h2, .lecture_info h2, .info h2, main h1, main h2, [class*="lecture"] h1, [class*="lecture"] h2, [class*="title"] h1, [class*="title"] h2, .head h2, h1, h2, [class*="subject"] [class*="name"], [class*="lecture"] [class*="name"]');
    for (const el of titleCands) {
      if (isBoilerplate(el)) continue;
      const txt = String(el.textContent || '').replace(/\s+/g, ' ').trim();
      if (txt && txt.length <= 60 && !INVALID_ET_NAMES.has(txt)) {
        headName = txt;
        break;
      }
    }
    if (!headName && viewId && document.title) {
      const dt = String(document.title).replace(/\s*[-–|]\s*에브리타임.*$/i, '').trim();
      if (dt && dt.length <= 60 && !INVALID_ET_NAMES.has(dt)) headName = dt;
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
    const detailReviews = [...document.querySelectorAll('.articles .article .text, .articles .article p, [class*="review"] p, [class*="article"] p, [class*="article"] [class*="text"], [class*="review"] [class*="text"], [class*="article"] [class*="content"], [class*="review"] [class*="content"]')]
      .filter((p) => !isBoilerplate(p) && !p.querySelector('p, [class*="text"]'))
      .map((p) => {
        const txt = p.textContent.replace(/\s+/g, ' ').trim();
        if (txt.length < 6 || txt.length > 2000 || txt === headName || txt === headProf || INVALID_REVIEW_RE.test(txt) || /티켓\s*\d+장|이 정보를 열람하기/.test(txt)) return '';
        if (/^(?:\d{2}년\s*[12여름겨울]+학기\s*수강자|추천|신고|평가하기|전체|등록순|공감순)$/.test(txt)) return '';
        const wrap = p.closest('.article, [class*="review"], [class*="article"]');
        const sem = String(wrap?.querySelector('.semester, [class*="semester"]')?.textContent || '').replace(/\s+/g, ' ').trim();
        const rEl = wrap?.querySelector('.star .on, [class*="star"]');
        const styleW = String(rEl?.getAttribute('style') || '').match(/width:\s*(\d+)%/);
        const rNum = styleW ? Math.round(Number(styleW[1]) / 20 * 10) / 10 : parseStar(wrap?.querySelector('.rating, .rate'));
        const metaParts = [];
        if (sem && sem.length <= 20) metaParts.push(sem);
        if (rNum != null && rNum > 0) metaParts.push(`⭐${rNum}`);
        return (metaParts.length && !txt.startsWith('[')) ? `[${metaParts.join(' · ')}] ${txt}` : txt;
      })
      .filter(Boolean)
      .slice(0, 500);

    // 시험정보 무료 메타(건수·중간/기말·학기·추천수)만 읽기 전용 추출 (열람 버튼 클릭/블러 우회 절대 없음)
    const extractExamMetaFromDom = () => {
      let total = 0, mid = 0, finalCnt = 0, maxLikes = 0, latestTerm = '';
      const tabText = [...document.querySelectorAll('a, button, [role="tab"], h2, h3, .tab, [class*="tab"]')]
        .filter((el) => !isBoilerplate(el))
        .map((el) => String(el.textContent || '').replace(/\s+/g, ' ').trim())
        .find((t) => /시험\s*정보\s*\(?\s*\d+\s*\)?/.test(t));
      const tabMatch = tabText?.match(/시험\s*정보\s*\(?\s*(\d+)\s*\)?/);
      if (tabMatch) total = Number(tabMatch[1]) || 0;

      const rootTxt = String(document.querySelector('main, .pane, .section, #container, body')?.innerText || '');
      const cardMatches = [...rootTxt.matchAll(/(?:^|\n)\s*(중간고사|기말고사|수시평가|계절학기)\s*(?:\n+|\s+)(\d{2}년\s*[12여름겨울]+학기)?\s*수강자([^\n]*)/g)];
      for (const m of cardMatches) {
        if (/중간/.test(m[1])) mid += 1;
        else if (/기말/.test(m[1])) finalCnt += 1;
        if (m[2] && m[2].trim() > latestTerm) latestTerm = m[2].trim();
        const tailNums = String(m[3] || '').match(/\d+/g);
        if (tailNums) {
          const lk = Number(tailNums[0]);
          if (Number.isFinite(lk) && lk < 1000 && lk > maxLikes) maxLikes = lk;
        }
      }
      const onExamTab = /tab=exam/i.test(location.search) ||
        [...document.querySelectorAll('[aria-selected="true"], .active, [class*="active"]')].some((el) => /시험\s*정보/.test(el.textContent || ''));
      const emptyExam = onExamTab && /아직\s*등록된\s*시험정보가\s*없습니다|등록된\s*시험정보가\s*없/i.test(rootTxt);
      const tot = Math.max(total, mid + finalCnt, cardMatches.length);
      if (tot > 0 || emptyExam) {
        return { total: tot, mid, final: finalCnt, latestTerm, maxLikes, checked: true };
      }
      return null;
    };
    const examMeta = extractExamMetaFromDom();

    if ((headName && !INVALID_ET_NAMES.has(headName)) && (headProf || headRate != null || detailReviews.length || Object.keys(details).length || examMeta)) {
      const k = `${headName}|${headProf}`;
      seen.add(k);
      out.push({ id: viewId, name: headName, prof: headProf, rating: headRate, details, examMeta, reviews: [...new Set(detailReviews)], source: 'everytime_dom_detail' });
    } else if (viewId && (detailReviews.length || Object.keys(details).length || examMeta)) {
      out.push({ id: viewId, name: '', prof: headProf, rating: headRate, details, examMeta, reviews: [...new Set(detailReviews)], source: 'everytime_dom_detail' });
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
          out.push({ id: cardId, name, prof, rating, details: {}, reviews: revEls.slice(0, 500), source: 'everytime_dom_list' });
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
        reviews: [...new Set(snippets)].slice(0, 500),
        source: 'addcampus_dom'
      });
    }
    return out;
  }

  // 메모리 리뷰 색인 (매번 chrome.storage.local.get(null) 로 수십 MB 를 읽는 병목·충돌 제거)
  const revIndex = new Map();   // key -> { id, name, prof, hasDetail, examTotal, examChecked, fullRevChecked, revCount }
  const idToRevKey = new Map(); // id -> key
  let revIndexPromise = null;

  function indexRevEntry(k, v) {
    if (!k || !k.startsWith('rev:') || !v) return;
    const name = String(v.name || '').trim();
    if (!name || INVALID_ET_NAMES.has(name)) return;
    const id = String(v.id || '').trim();
    const revCount = Array.isArray(v.reviews) ? v.reviews.length : 0;
    const hasDetail = revCount > 0 || Object.keys(v.details || {}).length > 0;
    const examTotal = Number(v.examMeta?.total || 0);
    const examChecked = Boolean(v.examMeta?.checked);
    revIndex.set(k, {
      id,
      name,
      prof: String(v.prof || '').trim(),
      hasDetail,
      examTotal,
      examChecked,
      fullRevChecked: Boolean(v.fullRevChecked),
      revCount
    });
    if (id) idToRevKey.set(id, k);
  }

  async function ensureRevIndex(force = false) {
    if (!isCtxAlive()) return revIndex;
    if (revIndexPromise && !force) return revIndexPromise;
    revIndexPromise = (async () => {
      try {
        revIndex.clear();
        idToRevKey.clear();
        const badKeys = [];
        if (typeof chrome?.storage?.local?.getKeys === 'function') {
          const allKeys = await chrome.storage.local.getKeys();
          const revKeys = allKeys.filter((k) => k.startsWith('rev:'));
          for (let i = 0; i < revKeys.length; i += 600) {
            const chunk = await safeGet(revKeys.slice(i, i + 600));
            for (const [k, v] of Object.entries(chunk)) {
              if (INVALID_ET_NAMES.has(String(v?.name || '').trim())) badKeys.push(k);
              else indexRevEntry(k, v);
            }
          }
        } else {
          const all = await safeGet(null);
          for (const [k, v] of Object.entries(all)) {
            if (!k.startsWith('rev:')) continue;
            if (INVALID_ET_NAMES.has(String(v?.name || '').trim())) badKeys.push(k);
            else indexRevEntry(k, v);
          }
        }
        if (badKeys.length) await safeRemove(badKeys);
      } catch (e) {
        if (/invalidated|context|undefined/i.test(String(e?.message || e))) markCtxInvalid();
      }
      return revIndex;
    })();
    return revIndexPromise;
  }

  function revStats() {
    let cnt = 0, detailCnt = 0, examCnt = 0;
    for (const meta of revIndex.values()) {
      cnt += 1;
      if (meta.hasDetail) detailCnt += 1;
      if (meta.examTotal > 0) examCnt += 1;
    }
    return { cnt, detailCnt, examCnt };
  }

  async function saveReviewsToStorage(items, syncMode = 'debounce') {
    if (!Array.isArray(items) || items.length === 0 || !isCtxAlive()) return 0;
    await ensureRevIndex();
    if (!isCtxAlive()) return 0;

    const targetKeys = new Set();
    for (const it of items) {
      const name = String(it.name || '').trim();
      const prof = String(it.prof || '').trim();
      const id = String(it.id || '').trim();
      if (INVALID_ET_NAMES.has(name)) continue;
      const k = name ? `rev:${name}|${prof}` : (id ? idToRevKey.get(id) : '');
      if (k) targetKeys.add(k);
    }
    if (targetKeys.size === 0) return 0;

    const existingMap = await safeGet([...targetKeys]);
    if (!isCtxAlive()) return 0;

    const saveObj = {};
    let saved = 0;
    for (const it of items) {
      let name = String(it.name || '').trim();
      let prof = String(it.prof || '').trim();
      const id = String(it.id || '').trim();
      if (INVALID_ET_NAMES.has(name)) continue;

      const idKey = id ? idToRevKey.get(id) : '';
      let k = (idKey && (!prof || !name)) ? idKey : (name ? `rev:${name}|${prof}` : idKey);
      if (!k) continue;
      const prev = saveObj[k] || existingMap[k] || {};
      name = name || prev.name || '';
      prof = prof || prev.prof || '';
      if (!name || INVALID_ET_NAMES.has(name)) continue;

      const dedupMap = new Map();
      const reviewScore = (s) => (/년\s*[12여름겨울]+학기/.test(s) ? 4 : 0) + (/⭐/.test(s) ? 2 : 0) + (/\.\.\.$/.test(s) ? 0 : 1);
      for (const rawT of [...(it.reviews || []), ...(prev.reviews || [])]) {
        const t = String(rawT || '').replace(/\s+/g, ' ').trim();
        if (!t || INVALID_REVIEW_RE.test(t)) continue;
        const bodyKey = t.replace(/^\[[^\]]+\]\s*/, '')
          .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#0?39;/g, "'")
          .trim();
        if (!bodyKey) continue;
        const bodyNoDots = bodyKey.replace(/\.{3}$/, '');
        let matchKey = bodyKey;
        if (!dedupMap.has(matchKey)) {
          for (const [ek] of dedupMap.entries()) {
            const ekNoDots = ek.replace(/\.{3}$/, '');
            if (ekNoDots.length >= 20 && bodyNoDots.length >= 20 && (ek.startsWith(bodyNoDots) || bodyKey.startsWith(ekNoDots))) {
              matchKey = ek;
              break;
            }
          }
        }
        const existing = dedupMap.get(matchKey);
        if (!existing || reviewScore(t) > reviewScore(existing) || (reviewScore(t) === reviewScore(existing) && t.length > existing.length)) {
          if (matchKey !== bodyKey) dedupMap.delete(matchKey);
          dedupMap.set(bodyKey, t);
        }
      }
      const mergedAll = [...dedupMap.values()];
      const critRe = /최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|어려웠|과제|팀플|조별|발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜|⭐[12](?:\.\d+)?\b|⭐3\.[0-3]\b/;
      const crit = mergedAll.filter((t) => critRe.test(t));
      const rest = mergedAll.filter((t) => !critRe.test(t));
      const mergedReviews = [...crit.slice(0, 250), ...rest.slice(0, 250)];
      for (const t of mergedAll) {
        if (mergedReviews.length >= 500) break;
        if (!mergedReviews.includes(t)) mergedReviews.push(t);
      }
      const nextRate = (it.rating != null && it.rating > 0) ? it.rating : ((prev.rating != null && prev.rating > 0) ? prev.rating : null);
      const prevEx = prev.examMeta || {};
      const nextExRaw = it.examMeta || {};
      const exTotal = Math.max(Number(prevEx.total || 0), Number(nextExRaw.total || 0), Number(prevEx.mid || 0) + Number(prevEx.final || 0), Number(nextExRaw.mid || 0) + Number(nextExRaw.final || 0));
      const exMid = Math.max(Number(prevEx.mid || 0), Number(nextExRaw.mid || 0));
      const exFin = Math.max(Number(prevEx.final || 0), Number(nextExRaw.final || 0));
      const exLikes = Math.max(Number(prevEx.maxLikes || 0), Number(nextExRaw.maxLikes || 0));
      const exTerm = [String(prevEx.latestTerm || ''), String(nextExRaw.latestTerm || '')].sort().reverse()[0] || '';
      const exChecked = Boolean(prevEx.checked || nextExRaw.checked || exTotal > 0);
      const mergedExamMeta = exChecked ? { total: exTotal, mid: exMid, final: exFin, latestTerm: exTerm, maxLikes: exLikes, checked: true } : null;
      saveObj[k] = {
        id: id || prev.id || '',
        name,
        prof,
        rating: nextRate,
        details: { ...(prev.details || {}), ...(it.details || {}) },
        ...(mergedExamMeta ? { examMeta: mergedExamMeta } : {}),
        ...(it.fullRevChecked || prev.fullRevChecked ? { fullRevChecked: true } : {}),
        reviews: mergedReviews,
        source: it.source || prev.source || 'everytime',
        collectedAt: Date.now()
      };
      indexRevEntry(k, saveObj[k]);
      saved += 1;
    }
    if (saved > 0) {
      await safeSet(saveObj);
      if (syncMode) {
        safeSend({ type: 'everytimeReviewSync', count: saved, immediate: syncMode === 'immediate' });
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
        if (!isCtxAlive()) throw new Error('context invalidated');
        const okSet = await safeSet({ 'timetable:everytime': payload });
        if (!okSet) throw new Error('storage failed');
        await safeSend({ type: 'everytimeSync', data: payload });
        btn.textContent = `✓ ${items.length}개 과목 전달 완료!`;
        btn.style.background = '#10b981';
      } catch {
        btn.textContent = ctxInvalid ? '🔄 탭 F5 필요' : '! 전송 실패';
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
    let examBtn = null;
    let stopBtn = null;
    let scopeSel = null;
    let busyBatch = false;
    let apiModeFailed = false;
    let apiExamFailed = false;
    const etTpl = { hasSearch: false, hasDetail: false, hasArticle: false, hasExam: false };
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
      if (!statusEl || !isCtxAlive()) return;
      await ensureRevIndex();
      const { etCrawl: crawl } = await safeGet('etCrawl');
      if (!isCtxAlive()) return;
      const { cnt, detailCnt, examCnt } = revStats();
      if (crawl?.active && !isAddCampus) {
        const tag = crawl.mode === 'exam' ? '📝 시험메타' : '🔍 에타 탐색';
        const qLen = Array.isArray(crawl.queue) ? crawl.queue.length : 0;
        statusEl.textContent = `${tag} (${crawl.idx || 0}/${qLen}) · 평점 ${cnt} · 시험메타 ${examCnt}`;
        if (startBtn) startBtn.hidden = true;
        if (examBtn) examBtn.hidden = true;
        if (stopBtn) stopBtn.hidden = false;
      } else {
        statusEl.textContent = cnt ? `⭐ 평점 ${cnt} · 상세 ${detailCnt} · 시험메타 ${examCnt}` : '⭐ 강의평 자동 감지 대기';
        if (startBtn) startBtn.hidden = false;
        if (examBtn) examBtn.hidden = false;
        if (stopBtn) stopBtn.hidden = true;
      }
    };

    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    async function scrollLoadAllReviews(maxRounds = 18) {
      if (!/\/lecture\/view\/\d+/.test(location.pathname) || /tab=exam/i.test(location.search)) return;
      const getRevNodes = () => [...document.querySelectorAll('.articles .article, [class*="article"] [class*="text"], [class*="review"] [class*="text"], article')].filter((el) => !el.closest('#gongji-rev-panel, nav, aside, header'));
      const findBestScroller = () => {
        let best = document.scrollingElement || document.documentElement;
        let bestDiff = Math.max(0, (best?.scrollHeight || 0) - (best?.clientHeight || 0));
        for (const el of document.querySelectorAll('div, main, section')) {
          if (el.closest('#gongji-rev-panel')) continue;
          const st = getComputedStyle(el);
          if (!/(auto|scroll|overlay)/.test(st.overflowY)) continue;
          if (el.clientHeight < 200) continue;
          const diff = el.scrollHeight - el.clientHeight;
          if (diff > bestDiff && diff > 60) {
            best = el;
            bestDiff = diff;
          }
        }
        return best;
      };
      let prevCnt = getRevNodes().length;
      let stagnant = 0;
      for (let r = 0; r < maxRounds; r++) {
        try {
          const nodes = getRevNodes();
          const last = nodes[nodes.length - 1];
          if (last) last.scrollIntoView({ behavior: 'instant', block: 'end' });
          const scroller = findBestScroller();
          if (scroller) {
            scroller.scrollTop = scroller.scrollHeight;
            scroller.dispatchEvent(new Event('scroll', { bubbles: true }));
          }
          window.dispatchEvent(new Event('scroll'));
        } catch {}
        await sleep(450);
        const curCnt = getRevNodes().length;
        if (curCnt > prevCnt) {
          prevCnt = curCnt;
          stagnant = 0;
        } else {
          stagnant += 1;
          if (stagnant >= 2) break;
        }
      }
    }

    const scanDomNow = async (silentSync = false) => {
      if (!isCtxAlive()) return 0;
      if (!silentSync && /\/lecture\/view\/\d+/.test(location.pathname)) {
        await scrollLoadAllReviews(18);
      }
      const items = isAddCampus ? parseAddCampusDom() : parseEverytimeReviewsDom();
      const all = await safeGet('etCrawl');
      if (!isCtxAlive()) return 0;
      const syncMode = !silentSync
        ? 'immediate'
        : ((all.etCrawl?.idx || 0) % 50 === 0 ? 'debounce' : false);
      let saved = await saveReviewsToStorage(items, syncMode);
      const vid = !isAddCampus ? location.pathname.match(/\/lecture\/view\/(\d+)/)?.[1] : '';
      if (!silentSync && vid && (etTpl.hasDetail || etTpl.hasArticle)) {
        const firstIt = items[0] || {};
        const dRes = await callHookApi('etApiDetail', { id: vid, name: firstIt.name || '', prof: firstIt.prof || '' });
        if (dRes?.ok && Array.isArray(dRes.items) && dRes.items.length > 0) {
          saved += await saveReviewsToStorage(dRes.items, 'immediate');
        }
      }
      await refreshPanel();
      return saved;
    };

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
      await ensureRevIndex();
      if (!isCtxAlive()) return [];
      const doneIds = new Set();
      for (const meta of revIndex.values()) {
        if (meta.id && meta.fullRevChecked && (meta.examChecked || !etTpl.hasExam)) doneIds.add(meta.id);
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
      return links.slice(0, 24);
    }

    async function markKwSearched(kw) {
      const norm = String(kw || '').replace(/\s+/g, '').trim();
      if (!norm || !isCtxAlive()) return;
      const { etSearched = [] } = await safeGet('etSearched');
      if (!isCtxAlive()) return;
      if (!etSearched.includes(norm)) {
        etSearched.push(norm);
        await safeSet({ etSearched: etSearched.slice(-3000) });
      }
    }

    function clickExamTabIfPresent() {
      const candidates = [...document.querySelectorAll('a, button, [role="tab"], .tab, [class*="tab"]')];
      const tabEl = candidates.find((el) => {
        if (el.closest('#gongji-rev-panel, #gongji-tt-btn, nav, aside, header')) return false;
        const txt = String(el.textContent || '').replace(/\s+/g, ' ').trim();
        return /^시험\s*정보(?:\s*\(?\d+\)?)?$/.test(txt);
      });
      if (tabEl) {
        tabEl.click();
        return true;
      }
      return false;
    }

    async function stepBatch() {
      if (busyBatch || isAddCampus || !isCtxAlive()) return;
      busyBatch = true;
      try {
        // 직전 페이지가 /lecture/view/:id 상세 페이지였다면 먼저 끝까지 스크롤 + DOM 리뷰(+exam 모드면 시험정보 탭 메타) 저장
        if (/\/lecture\/view\/\d+/.test(location.pathname)) {
          await sleep(700);
          if (!/tab=exam/i.test(location.search)) {
            await scrollLoadAllReviews(18);
          }
          await scanDomNow(true);
          const curCrawl = (await safeGet('etCrawl')).etCrawl;
          if (!isCtxAlive()) return;
          if (curCrawl?.active && (curCrawl.mode === 'exam' || /tab=exam/i.test(location.search) || (!etTpl.hasExam && !apiExamFailed))) {
            if (clickExamTabIfPresent()) {
              await sleep(950);
              await scanDomNow(true);
            }
          }
        } else if (/\/lecture\/search/.test(location.pathname)) {
          const cur = (await safeGet('etCrawl')).etCrawl;
          if (!isCtxAlive()) return;
          if (cur?.active && cur.mode !== 'exam' && cur.needsSearchScan) {
            await sleep(700);
            await scanDomNow(true);
            const kwPrev = cur.queue?.[Math.max(0, (cur.idx || 1) - 1)] || '';
            const foundViews = await collectViewLinksFromSearch(kwPrev);
            await safeSet({ etCrawl: { ...cur, needsSearchScan: false, viewQueue: foundViews } });
          }
        }
        while (isCtxAlive()) {
          const { etCrawl } = await safeGet('etCrawl');
          if (!isCtxAlive()) break;
          const viewQueue = Array.isArray(etCrawl?.viewQueue) ? [...etCrawl.viewQueue] : [];
          if (!etCrawl?.active || (!viewQueue.length && (!Array.isArray(etCrawl.queue) || etCrawl.idx >= etCrawl.queue.length))) {
            if (etCrawl?.active) {
              await safeSet({ etCrawl: { ...etCrawl, active: false, viewQueue: [], needsSearchScan: false } });
              safeSend({ type: 'everytimeReviewSync', count: etCrawl.queue?.length || 0, immediate: true, runAi: true });
            }
            await refreshPanel();
            break;
          }
          if (hasChallengeOrLogin()) {
            await safeSet({ etCrawl: { ...etCrawl, active: false } });
            if (statusEl) statusEl.textContent = '⚠ 로그인·보안 확인이 필요해 일시중지했습니다.';
            await refreshPanel();
            break;
          }

          if (viewQueue.length > 0) {
            const viewUrl = viewQueue.shift();
            await safeSet({ etCrawl: { ...etCrawl, viewQueue } });
            const vid = viewUrl.match(/\/lecture\/view\/(\d+)/)?.[1] || '';
            const linkEl = vid ? document.querySelector(`a[href*="/lecture/view/${vid}"]`) : null;
            if (linkEl) {
              linkEl.click();
              await sleep(1600);
              if (!/tab=exam/i.test(location.search)) await scrollLoadAllReviews(18);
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

          // 무료 시험정보 메타 보강 모드 (6과목 동시 병렬 수집 · 티켓 차감/열람 클릭 절대 없음)
          if (etCrawl.mode === 'exam') {
            if (etTpl.hasExam && !apiExamFailed) {
              const slice = etCrawl.queue.slice(etCrawl.idx, etCrawl.idx + 6).filter((t) => t && t.id);
              const nextIdx = Math.min(etCrawl.queue.length, etCrawl.idx + 6);
              const nextCrawl = { ...etCrawl, idx: nextIdx };
              await safeSet({ etCrawl: nextCrawl });
              await refreshPanel();
              if (!slice.length) continue;
              const results = await Promise.all(slice.map(async (target) => {
                const needDet = (!target.fullRevChecked || (target.revCount || 0) === 0) && etTpl.hasDetail;
                const [eRes, dRes] = await Promise.all([
                  callHookApi('etApiExam', target),
                  needDet ? callHookApi('etApiDetail', target) : Promise.resolve(null)
                ]);
                if (eRes?.ok && dRes && etTpl.hasArticle) {
                  const kTarget = `rev:${target.name}|${target.prof}`;
                  const gotMap = await safeGet(kTarget);
                  if (gotMap[kTarget] && ((gotMap[kTarget].reviews?.length || 0) > 0 || (dRes?.items?.some((x) => (x.reviews?.length || 0) > 0)))) {
                    const updatedRec = { ...gotMap[kTarget], fullRevChecked: true };
                    await safeSet({ [kTarget]: updatedRec });
                    indexRevEntry(kTarget, updatedRec);
                  }
                }
                return eRes;
              }));
              const blockedRes = results.find((r) => r?.blocked);
              if (blockedRes) {
                await safeSet({ etCrawl: { ...nextCrawl, active: false } });
                if (statusEl) statusEl.textContent = `⚠ 에타 접근 제한(${blockedRes.status || 429}) 감지로 일시중지했습니다.`;
                safeSend({ type: 'everytimeReviewSync', count: nextCrawl.idx, immediate: true });
                await refreshPanel();
                return;
              }
              if (results.every((r) => r?.ok)) {
                if (Math.floor(etCrawl.idx / 50) !== Math.floor(nextCrawl.idx / 50)) {
                  safeSend({ type: 'everytimeReviewSync', count: 50, immediate: false });
                }
                await sleep(20);
                continue;
              }
              apiExamFailed = true;
              location.href = `https://everytime.kr/lecture/view/${slice[0].id}?tab=exam`;
              return;
            }
            const target = etCrawl.queue[etCrawl.idx];
            const nextCrawl = { ...etCrawl, idx: etCrawl.idx + 1 };
            await safeSet({ etCrawl: nextCrawl });
            await refreshPanel();
            if (!target || !target.id) continue;
            location.href = `https://everytime.kr/lecture/view/${target.id}?tab=exam`;
            return;
          }

          // Fast API 병렬 탐색 (검색·상세·시험 템플릿이 모두 준비되면 최대 5개 과목 동시 처리)
          if (etTpl.hasSearch && !apiModeFailed) {
            const batchSize = (etTpl.hasDetail && etTpl.hasArticle && (etTpl.hasExam || apiExamFailed || etCrawl.examTplTried)) ? 5 : 1;
            const kws = etCrawl.queue.slice(etCrawl.idx, etCrawl.idx + batchSize).filter(Boolean);
            const nextIdx = Math.min(etCrawl.queue.length, etCrawl.idx + batchSize);
            const nextCrawl = { ...etCrawl, idx: nextIdx, viewQueue: [], needsSearchScan: true };
            await safeSet({ etCrawl: nextCrawl });
            if (!kws.length) continue;
            await refreshPanel();

            const searchResults = await Promise.all(kws.map((kw) => callHookApi('etApiSearch', { keyword: kw }).then((sRes) => ({ kw, sRes }))));
            const blockedSearch = searchResults.find((x) => x.sRes?.blocked);
            if (blockedSearch) {
              await safeSet({ etCrawl: { ...nextCrawl, active: false, needsSearchScan: false } });
              if (statusEl) statusEl.textContent = `⚠ 에타 접근 제한(${blockedSearch.sRes.status || 429}) 감지로 일시중지했습니다.`;
              safeSend({ type: 'everytimeReviewSync', count: nextCrawl.idx, immediate: true });
              await refreshPanel();
              break;
            }
            if (searchResults.every((x) => x.sRes?.ok)) {
              for (const x of searchResults) await markKwSearched(x.kw);
              await ensureRevIndex();
              if (!isCtxAlive()) return;
              const doneIds = new Set();
              for (const meta of revIndex.values()) {
                if (meta.id && meta.fullRevChecked && (meta.examChecked || !etTpl.hasExam)) doneIds.add(meta.id);
              }
              const detailTargets = [];
              const seenDt = new Set();
              for (const x of searchResults) {
                for (const it of (x.sRes.items || [])) {
                  if (it.id && !doneIds.has(String(it.id)) && !seenDt.has(String(it.id))) {
                    seenDt.add(String(it.id));
                    detailTargets.push(it);
                  }
                }
              }
              if (!etTpl.hasExam && !apiExamFailed && !nextCrawl.examTplTried && detailTargets.length > 0) {
                await safeSet({
                  etCrawl: {
                    ...nextCrawl,
                    examTplTried: true,
                    needsSearchScan: false,
                    viewQueue: [`https://everytime.kr/lecture/view/${detailTargets[0].id}?tab=exam`]
                  }
                });
                continue;
              }
              if (etTpl.hasDetail && etTpl.hasArticle) {
                for (let i = 0; i < detailTargets.length; i += 5) {
                  const chunk = detailTargets.slice(i, i + 5);
                  const dtRes = await Promise.all(chunk.map((dt) => Promise.all([
                    callHookApi('etApiDetail', { id: dt.id, name: dt.name, prof: dt.prof }),
                    (etTpl.hasExam && !apiExamFailed)
                      ? callHookApi('etApiExam', { id: dt.id, name: dt.name, prof: dt.prof })
                      : Promise.resolve(null)
                  ])));
                  const blockedDt = dtRes.flat().find((r) => r?.blocked);
                  if (blockedDt) {
                    await safeSet({ etCrawl: { ...nextCrawl, active: false, needsSearchScan: false } });
                    if (statusEl) statusEl.textContent = `⚠ 에타 접근 제한(${blockedDt.status || 429}) 감지로 일시중지했습니다.`;
                    safeSend({ type: 'everytimeReviewSync', count: nextCrawl.idx, immediate: true });
                    await refreshPanel();
                    return;
                  }
                  if (i + 5 < detailTargets.length) await sleep(20);
                }
              } else if (detailTargets.length > 0) {
                // 첫 상세 페이지 1건만 UI로 열어 상세 + 강의평 목록 API 템플릿을 함께 확보
                await safeSet({
                  etCrawl: {
                    ...nextCrawl,
                    needsSearchScan: false,
                    viewQueue: [`https://everytime.kr/lecture/view/${detailTargets[0].id}?tab=article`]
                  }
                });
                continue;
              }
              if (Math.floor(etCrawl.idx / 50) !== Math.floor(nextCrawl.idx / 50)) {
                safeSend({ type: 'everytimeReviewSync', count: 50, immediate: false });
              }
              await sleep(20);
              continue;
            } else {
              apiModeFailed = true;
            }
          }

          const kw = etCrawl.queue[etCrawl.idx];
          const nextCrawl = { ...etCrawl, idx: etCrawl.idx + 1, viewQueue: [], needsSearchScan: true };
          await safeSet({ etCrawl: nextCrawl });
          if (!kw) continue;
          await refreshPanel();

          const usedSpa = await trySpaSearch(kw);
          if (!usedSpa) {
            location.href = `https://everytime.kr/lecture/search?keyword=${encodeURIComponent(kw)}`;
            return;
          }
          await sleep(1700);
          await scanDomNow(true);
          await markKwSearched(kw);
          const foundViews = await collectViewLinksFromSearch(kw);
          await safeSet({ etCrawl: { ...nextCrawl, needsSearchScan: false, viewQueue: foundViews } });
        }
      } catch (e) {
        if (/invalidated|context|undefined/i.test(String(e?.message || e))) markCtxInvalid();
      } finally {
        busyBatch = false;
      }
    }

    window.addEventListener('message', async (ev) => {
      try {
        if (ev.source !== window || ev.data?.source !== 'kku-everytime' || !isCtxAlive()) return;
        if (ev.data.type === 'tplStatus') {
          if (ev.data.hasSearch) etTpl.hasSearch = true;
          if (ev.data.hasDetail) etTpl.hasDetail = true;
          if (ev.data.hasArticle) etTpl.hasArticle = true;
          if (ev.data.hasExam) {
            etTpl.hasExam = true;
            apiExamFailed = false;
          }
          if (ev.data.templates) {
            const { 'et:tplCache': prevTpl = {} } = await safeGet('et:tplCache');
            if (!isCtxAlive()) return;
            const mergedTpl = {
              search: ev.data.templates.search || prevTpl.search || null,
              detail: ev.data.templates.detail || prevTpl.detail || null,
              article: ev.data.templates.article || prevTpl.article || null,
              exam: ev.data.templates.exam || prevTpl.exam || null
            };
            await safeSet({ 'et:tplCache': mergedTpl });
          }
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
      } catch (e) {
        if (/invalidated|context|undefined/i.test(String(e?.message || e))) markCtxInvalid();
      }
    });

    const mount = async () => {
      if (!isCtxAlive() || document.getElementById('gongji-rev-panel')) return;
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
        try {
          if (!isCtxAlive()) return;
          saveBtn.textContent = '읽는 중…';
          const n = await scanDomNow(false);
          if (!isCtxAlive()) return;
          saveBtn.textContent = n ? `✓ ${n}건 저장` : '새 강의평 없음';
          setTimeout(() => { saveBtn.textContent = '지금 화면 담기'; }, 2000);
        } catch {}
      });
      row.append(saveBtn);

      if (!isAddCampus) {
        scopeSel = document.createElement('select');
        scopeSel.style.cssText = 'background:#0b100d;color:#ecf5f0;border:1px solid #2d4438;border-radius:8px;padding:5px 7px;font-size:11.5px;';
        scopeSel.innerHTML = '<option value="all">전체과목 (교양+전공)</option><option value="mine">교양+컴공만</option>';
        row.append(scopeSel);

        const startReviewCrawl = async (scopeVal, force = false) => {
          if (!isCtxAlive()) return { ok: false, error: '탭 새로고침 필요' };
          if (startBtn) startBtn.textContent = '목록 확인 중…';
          if (force) await safeRemove('etSearched');
          let res = await safeSend({ type: 'getReviewTargets', scope: scopeVal || 'all', force: !!force });
          if (!isCtxAlive()) return { ok: false, error: '탭 새로고침 필요' };
          let names = res?.names || [];
          if (!names.length) {
            await safeRemove('etSearched');
            res = await safeSend({ type: 'getReviewTargets', scope: scopeVal || 'all', resetSearched: true, force: !!force });
            if (!isCtxAlive()) return { ok: false, error: '탭 새로고침 필요' };
            names = res?.names || [];
            if (!names.length) {
              if (statusEl) statusEl.textContent = '✓ KIS 대상 과목 상세평가까지 이미 모두 수집되었습니다!';
              if (startBtn) startBtn.textContent = '▶ 에타 전체 강의평 수집';
              return { ok: true, count: 0, message: '이미 모두 수집되었습니다.' };
            }
          }
          await safeSet({ etCrawl: { active: true, queue: names, idx: 0, viewQueue: [], needsSearchScan: false } });
          if (startBtn) startBtn.textContent = '▶ 에타 전체 강의평 수집';
          stepBatch().catch(() => {});
          return { ok: true, count: names.length };
        };

        const startExamBoost = async () => {
          if (!isCtxAlive()) return { ok: false, error: '탭 새로고침 필요' };
          if (examBtn) examBtn.textContent = '대상 확인 중…';
          await ensureRevIndex(true);
          if (!isCtxAlive()) return { ok: false, error: '탭 새로고침 필요' };
          const targets = [];
          const seenId = new Set();
          for (const meta of revIndex.values()) {
            if (!meta.id) continue;
            const needsMoreRev = (meta.revCount === 0) || !meta.fullRevChecked;
            if (seenId.has(meta.id) || (meta.examChecked && !needsMoreRev)) continue;
            seenId.add(meta.id);
            targets.push({ id: meta.id, name: meta.name, prof: meta.prof, revCount: meta.revCount, fullRevChecked: meta.fullRevChecked });
          }
          if (examBtn) examBtn.textContent = '📝 시험·후기 전수 보강';
          if (!targets.length) {
            if (statusEl) statusEl.textContent = '✓ 저장된 모든 강의의 시험정보 메타·전체 후기 확인 완료!';
            return { ok: true, count: 0, message: '이미 모두 확인 완료되었습니다.' };
          }
          apiExamFailed = false;
          const initViewQueue = (!etTpl.hasArticle && targets[0]?.id)
            ? [`https://everytime.kr/lecture/view/${targets[0].id}?tab=article`]
            : [];
          await safeSet({ etCrawl: { active: true, mode: 'exam', queue: targets, idx: 0, viewQueue: initViewQueue, needsSearchScan: false } });
          stepBatch().catch(() => {});
          return { ok: true, count: targets.length };
        };

        const stopAnyCrawl = async () => {
          if (!isCtxAlive()) return { ok: false };
          const { etCrawl } = await safeGet('etCrawl');
          if (etCrawl) await safeSet({ etCrawl: { ...etCrawl, active: false } });
          safeSend({ type: 'everytimeReviewSync', count: 1, immediate: true });
          await refreshPanel();
          return { ok: true };
        };

        if (chrome?.runtime?.onMessage) {
          chrome.runtime.onMessage.addListener((msg, _s, sendResponse) => {
            if (msg?.type === 'etPing') {
              sendResponse({ ok: true, stats: revStats(), hasSearch: etTpl.hasSearch, hasDetail: etTpl.hasDetail });
              return false;
            }
            if (msg?.type === 'etStartCrawl') {
              startReviewCrawl(msg.scope || scopeSel?.value || 'all', !!msg.force).then(sendResponse).catch(() => sendResponse({ ok: false }));
              return true;
            }
            if (msg?.type === 'etStartExam') {
              startExamBoost().then(sendResponse).catch(() => sendResponse({ ok: false }));
              return true;
            }
            if (msg?.type === 'etStopCrawl') {
              stopAnyCrawl().then(sendResponse).catch(() => sendResponse({ ok: false }));
              return true;
            }
            return false;
          });
        }

        startBtn = document.createElement('button');
        startBtn.type = 'button';
        startBtn.textContent = '▶ 에타 전체 강의평 수집';
        startBtn.style.cssText = 'background:#10b981;color:#06281a;border:0;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:700;cursor:pointer;';
        startBtn.addEventListener('click', () => { startReviewCrawl(scopeSel.value).catch(() => {}); });
        row.append(startBtn);

        examBtn = document.createElement('button');
        examBtn.type = 'button';
        examBtn.textContent = '📝 시험·후기 전수 보강';
        examBtn.title = '이미 모아둔 강의 ID를 순회하며 시험정보 메타와 페이지네이션된 전체 후기를 보강합니다 (티켓 소모 없음)';
        examBtn.style.cssText = 'background:#4f46e5;color:#eef2ff;border:0;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:700;cursor:pointer;';
        examBtn.addEventListener('click', () => { startExamBoost().catch(() => {}); });
        row.append(examBtn);

        stopBtn = document.createElement('button');
        stopBtn.type = 'button';
        stopBtn.hidden = true;
        stopBtn.textContent = '⏸ 중지';
        stopBtn.style.cssText = 'background:#ef4444;color:#fff;border:0;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:700;cursor:pointer;';
        stopBtn.addEventListener('click', () => { stopAnyCrawl().catch(() => {}); });
        row.append(stopBtn);
      }

      panel.append(row);
      document.body.append(panel);
      await refreshPanel();
      if (!isCtxAlive()) return;
      setTimeout(() => { if (isCtxAlive()) scanDomNow(true).catch(() => {}); }, 1100);

      activeObserver = new MutationObserver(() => {
        if (!isCtxAlive()) return;
        clearTimeout(activeScanTimer);
        activeScanTimer = setTimeout(() => { if (isCtxAlive()) scanDomNow(true).catch(() => {}); }, 850);
      });
      if (document.body) activeObserver.observe(document.body, { childList: true, subtree: true });

      const { 'et:tplCache': tplCache, etCrawl } = await safeGet(['et:tplCache', 'etCrawl']);
      if (!isCtxAlive()) return;
      if (tplCache) {
        if (tplCache.search) etTpl.hasSearch = true;
        if (tplCache.detail) etTpl.hasDetail = true;
        if (tplCache.article) etTpl.hasArticle = true;
        if (tplCache.exam) etTpl.hasExam = true;
        window.postMessage({ source: 'kku-et-cmd', type: 'etSetTemplates', templates: tplCache }, location.origin);
      }
      if (etCrawl?.active) setTimeout(() => { if (isCtxAlive()) stepBatch().catch(() => {}); }, 1400);
    };

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(() => mount().catch(() => {}), 700));
    else setTimeout(() => mount().catch(() => {}), 700);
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
