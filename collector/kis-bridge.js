// 공지 줍줍 수집기 - 학사정보시스템 강의 목록 저장·자동 받기 (확장 안에서 실행)
// - kis-hook.js 가 보낸 강의 목록에서 필요한 칸만 골라 chrome.storage.local 에 저장합니다. 저장되면 서비스 워커가 내 컴퓨터로 전달합니다.
// - KIS에 로그인한 상태로 이 사이트를 열면 오늘 아직 안 받았을 때 자동으로 한 번 받습니다 (끄려면 팝업의 자동 수집).
// - 담당 교수명·과목명·요일시간·강의실을 수집하며, 개인 식별자(학생 본인 이름·학번)는 읽지 않습니다.
(() => {
  const AUTO_MS = (globalThis.KKU_AUTO_HOURS ?? 12) * 3600000;
  const slim = (r) => {
    const t = String(r.ROOM_NM ?? r.LT_DAY_TIME ?? '').trim();
    // 이러닝 / 원격 수업 여부 판별 (강의시간이 없거나 방식·비고에 원격/이러닝 표기)
    const method = String(r.LT_MTHD_NM ?? r.LSSN_FORM_NM ?? r.CLS_MTHD ?? r.CYBER_DIV_NM ?? r.CYBER_AT ?? r.LSSN_MTHD_NM ?? r.RMK ?? r.REMK ?? '').trim();
    const isElearn = !t || /이러닝|원격|온라인|cyber|사이버|e-learning/i.test(method) || /이러닝|원격|사이버/i.test(t);
    // 담당 교수명 다각적 필드 감지 (종합강의시간표 KOR_NM, 개설과목 LTPROF 대응)
    let rawProf = '';
    if (Array.isArray(r.PROF_LIST) && r.PROF_LIST.length > 0) {
      rawProf = r.PROF_LIST.map((p) => (typeof p === 'object' ? (p.PROF_NM || p.EMP_NM || p.NAME || p.KOR_NM || '') : String(p))).filter(Boolean).join(', ');
    } else {
      rawProf = String(
        r.KOR_NM ?? r.LTPROF ?? r.LT_PROF ?? r.PROF_KOR_NM ??
        r.PROF_NM ?? r.LCTR_PROF_NM ?? r.RESP_PROF_NM ?? r.EMP_NM ?? r.STAFF_NM ??
        r.CHRG_PROF_NM ?? r.PROF_KRN_NM ?? r.PROF ?? r.TEACHER_NM ?? r.INSTR_NM ??
        r.STAFF_KRN_NM ?? r.EMP_KORN_NM ?? r.PROFESSOR ?? r.PROF_NAME ?? r.PROFS_NM ??
        r.LCTR_EMP_NM ?? r.LCTR_PROFR_NM ?? r.CHRG_EMP_NM ?? r.LECTURER ?? r.INSTRUCTOR ??
        r.USER_NM ?? r.KORN_NM ?? r.LESSON_PROF ?? r.LSSN_PROF ?? r.LCTR_PROF_KRN_NM ?? ''
      ).trim();
    }
    const prof = rawProf.replace(/\(.*?\)/g, '').replace(/\[.*?\]/g, '').trim();

    const name = String(r.TYPL_KOR_NM ?? r.CORS_NM ?? r.SBJT_NM ?? r.SUBJ_NM ?? r.CORS_KOR_NM ?? '').trim();
    const bunban = String(r.BUNBAN ?? r.CLSS_NO ?? '').trim();
    const sbjtId = String(r.SBJT_ID ?? '').trim();

    const item = {
      n: name,                                                      // 과목명
      t: t,                                                         // 강의시간(강의실) 예: 월0900-1030(인문사회관 101)
      d: String(r.OPEN_SUST_NM ?? r.DEPT_NM ?? '').trim(),          // 개설 학과
      k: String(r.POBT_DIV_NM ?? r.COMP_DIV_NM ?? '').trim(),       // 이수구분 (전선·전필·교양 등)
      y: String(r.OPEN_SHYR ?? r.SHYR ?? '').trim(),                // 개설 학년
      c: Number(r.PNT ?? r.CDT) || 0,                               // 학점
      h: String(r.HAKSU_ID ?? '').trim(),                           // 학수번호
      s: bunban || (sbjtId.length >= 2 ? sbjtId.slice(-2) : '01')   // 분반
    };
    if (sbjtId) item.id = sbjtId;                                   // 과목번호 (강의계획서 조회 키)
    if (r.RPST_SPRF_NO || r.SPRF_NO) item.sprfNo = String(r.RPST_SPRF_NO || r.SPRF_NO).trim(); // 교수 교번
    if (prof) item.p = prof;                                        // 담당 교수명 (정제됨)
    if (isElearn && !t) item.m = 'elearn';
    else if (method && /실시간\s*온라인/i.test(method)) item.m = 'live';
    return item;
  };

  const setStatus = (patch) => chrome.storage.local.set({ 'kis:status': { ...patch, at: Date.now() } });
  const setSylStatus = (patch) => chrome.storage.local.set({ 'syl:status': { ...patch, at: Date.now() } });
  if (window === window.top) {
    chrome.storage.local.get('syl:status').then(({ 'syl:status': st }) => {
      if (st?.state === 'running' && Date.now() - (st.at || 0) > 45000) {
        setSylStatus({ ...st, state: 'stopped', message: '이전 강의계획서 수집이 중단되었습니다. 다시 누르면 못 받은 과목만 이어서 받습니다.' });
      }
    }).catch(() => {});
  }

  function buildSyllabusRecord(msg, metaFallback) {
    const main = msg.main || {};
    const m = metaFallback || msg.meta || {};
    const yr = String(msg.year || main.LT_YY || m.year || currentTerm().year);
    const sm = String(msg.term || main.LT_SHTM || m.term || currentTerm().term);
    const sbjt = String(msg.sbjtId || main.SBJT_ID || m.id || '').trim();
    if (!sbjt) return null;
    if (msg.unavailable) {
      return {
        key: `syl:${yr}:${sm}:${sbjt}`,
        year: yr,
        term: sm,
        sbjtId: sbjt,
        hasMain: false,
        unavailable: true,
        record: { sbjtId: sbjt, year: yr, term: sm, unavailable: true, collectedAt: Date.now() }
      };
    }

    const cleanProf = String(main.KOR_NM || m.p || '').replace(/\(.*?\)/g, '').replace(/\[.*?\]/g, '').trim();
    const weeks = Array.isArray(msg.weeks) ? msg.weeks.map((w) => ({
      week: w.WEEK_NO ?? w.WEEK ?? '',
      theme: String(w.THEME ?? '').trim(),
      goal: String(w.LT_PURP ?? '').trim(),
      content: String(w.LT_CTNT ?? '').trim(),
      method: String(w.LT_MTHD ?? '').trim(),
      ref: String(w.PRJT_REF_DATA ?? '').trim(),
      prep: String(w.PREP_GD ?? '').trim()
    })) : [];

    const hasMain = Boolean(msg.main);
    return {
      key: `syl:${yr}:${sm}:${sbjt}`,
      year: yr,
      term: sm,
      sbjtId: sbjt,
      hasMain,
      record: {
        sbjtId: sbjt,
        year: yr,
        term: sm,
        haksuId: String(main.HAKSU_ID || m.h || '').trim(),
        bunban: String(main.BUNBAN || main.CLSS_NO || m.s || '').trim(),
        name: String(main.CORS_KOR_NM || m.n || '').trim(),
        prof: cleanProf,
        sprfNo: String(main.SPRF_NO || main.RPST_SPRF_NO || m.sprfNo || '').trim(),
        dept: String(main.OPEN_SUST_NM || main.DEPT_NM || m.d || '').trim(),
        kind: String(main.POBT_DIV_NM || main.COMP_DIV_NM || m.k || '').trim(),
        grade: String(main.OPEN_SHYR || main.SHYR || m.y || '').trim(),
        credit: Number(main.PNT ?? main.CDT ?? m.c) || 0,
        time: String(main.LT_DAY_TIME || main.ROOM_NM || m.t || '').trim(),
        mode: String(m.m || '').trim(),
        rank: String(main.WKGD_NM || '').trim(),
        tel: String(main.SPRF_TEL || '').trim(),
        evalType: String(
          main.GRD_EVAL_DIV_NM || main.GRD_DIV_NM || main.EVL_DIV_NM || main.EVAL_MTHD_NM ||
          main.EVAL_DIV_NM || main.SCOR_EVAL_DIV_NM || main.PASS_FAIL_YN || main.PN_YN || ''
        ).trim(),
        method: String(main.LT_MTHD_NM || main.LT_TYPE_NM || main.LSSN_MTHD_NM || main.LSSN_FORM_NM || main.LSSN_DIV_NM || '').trim(),
        desc: String(main.LT_DESC || '').trim(),
        goal: String(main.LT_PURP || '').trim(),
        pre: String(main.PRE_LT_CTNT || '').trim(),
        book: String(main.MAIN_BOOK || main.TEXTBOOK || main.REF_BOOK || '').trim(),
        rules: [main.RULE_MANNR, main.RULE_ETC].filter(Boolean).join('\n').trim(),
        rates: {
          examMid: main.RATE_B ?? main.RATE_MID ?? main.MID_RATE ?? null,
          examFinal: main.RATE_E ?? main.RATE_FIN ?? main.RATE_END ?? main.FIN_RATE ?? null,
          attend: main.RATE_JS ?? main.RATE_ATND ?? main.RATE_ATTEND ?? main.RATE_ATD ?? main.ATEND_RATE ?? null,
          task: main.RATE_F ?? main.RATE_ASGN ?? main.RATE_TASK ?? main.RATE_HW ?? main.RATE_REPORT ?? null,
          prac: main.RATE_PRAC ?? null,
          discuss: main.RATE_DISCUSS ?? main.RATE_PART ?? null,
          etc: main.RATE_ETC ?? null
        },
        extraMeta: Object.fromEntries(
          Object.entries(main).filter(([k, v]) =>
            v !== null && v !== '' && /^(?:RATE_|.*(?:EVAL|EVL|GRD|GRADE|PASS|PNP|SCOR|MTHD|TYPE))/i.test(k)
          )
        ),
        weeks,
        collectedAt: Date.now()
      }
    };
  }

  // 지금 학기 (2~7월 1학기, 8~1월 2학기). 코드는 학교 시스템 값: B01011=1학기(추정), B01012=2학기
  function currentTerm() {
    const d = new Date();
    const m = d.getMonth() + 1;
    if (m >= 2 && m <= 7) return { year: String(d.getFullYear()), term: 'B01011' };
    return { year: String(m === 1 ? d.getFullYear() - 1 : d.getFullYear()), term: 'B01012' };
  }

  let waiting = null;
  async function requestFetch(force) {
    if (window !== window.top) return;
    const { year, term } = currentTerm();
    const key = `lec:${year}:${term}`;
    const stored = await chrome.storage.local.get([key, 'kis:catalogTemplate']);
    const cur = stored[key];
    if (!force && cur && Date.now() - cur.collectedAt < AUTO_MS) return;
    await setStatus({ state: 'running', message: `${year}년 강의 목록을 받는 중` });
    clearTimeout(waiting);
    waiting = setTimeout(() => setStatus({ state: 'error', message: '응답이 없습니다. 로그인되어 있는지 확인하세요.' }), 30000);
    window.postMessage({ source: 'kku-collector-cmd', type: 'fetchLectures', year, term, catalogTemplate: stored['kis:catalogTemplate'] || null }, location.origin);
  }

  let bulkQueueState = null;
  let emptyTermSignal = '';

  window.addEventListener('message', async (ev) => {
    if (window !== window.top) return;
    if (ev.data?.source !== 'kku-collector') return;
    const msg = ev.data;
    if (msg.type === 'lecturesEmpty') {
      emptyTermSignal = `${msg.year}:${msg.term}`;
      return;
    }
    if (msg.type === 'catalogTemplate') {
      await chrome.storage.local.set({ 'kis:catalogTemplate': msg.template });
      return;
    }
    if (msg.type === 'sylTemplate') {
      const k = msg.kind === 'sub' ? 'kis:sylSubTemplate' : 'kis:sylMainTemplate';
      await chrome.storage.local.set({ [k]: msg.template });
      return;
    }
    if (msg.type === 'debugLogs') {
      await chrome.storage.local.set({ 'kis:debugLogs': msg.logs });
      return;
    }
    if (msg.type === 'lecturesError') {
      clearTimeout(waiting);
      await setStatus({ state: 'error', message: msg.message });
      await setSylStatus({ state: 'error', message: msg.message });
      return;
    }
    if (msg.type === 'syllabus') {
      const built = buildSyllabusRecord(msg);
      if (!built) return;
      const existing = (await chrome.storage.local.get(built.key))[built.key] || {};
      const merged = built.hasMain
        ? { ...built.record, weeks: built.record.weeks.length ? built.record.weeks : (existing.weeks || []) }
        : { ...existing, ...built.record, weeks: built.record.weeks.length ? built.record.weeks : (existing.weeks || []) };
      await chrome.storage.local.set({ [built.key]: merged });
      await setStatus({ state: 'ok', message: `강의계획서 상세 저장: ${merged.name || built.sbjtId}${merged.prof ? ' (' + merged.prof + ' 교수)' : ''}` });
      return;
    }

    if (msg.type === 'syllabusBatch' && Array.isArray(msg.items)) {
      const batchObj = {};
      for (const item of msg.items) {
        const built = buildSyllabusRecord(item, item.meta);
        if (built) batchObj[built.key] = built.record;
      }
      if (Object.keys(batchObj).length > 0) {
        await chrome.storage.local.set(batchObj);
      }
      return;
    }

    if (msg.type === 'syllabusProgress') {
      const qActive = Boolean(bulkQueueState?.active);
      const tName = msg.term === 'B01011' ? '1학기' : '2학기';
      const curName = qActive
        ? `[${bulkQueueState.idx}/${bulkQueueState.terms.length}학기 · ${msg.year} ${tName}] ${msg.currentName || ''}`
        : (msg.currentName || '');
      await setSylStatus({
        state: 'running',
        year: qActive ? 'ALL' : msg.year,
        term: qActive ? 'ALL' : msg.term,
        activeYear: msg.year,
        activeTerm: msg.term,
        done: qActive ? (bulkQueueState.totalDone + (msg.done || 0)) : msg.done,
        total: qActive ? Math.max(bulkQueueState.grandTotal || 0, bulkQueueState.totalDone + (msg.total || 0)) : msg.total,
        termDone: msg.done,
        termTotal: msg.total,
        okCount: qActive ? (bulkQueueState.totalOk + (msg.okCount || 0)) : msg.okCount,
        failCount: qActive ? (bulkQueueState.totalUnavail + (msg.failCount || 0)) : msg.failCount,
        currentName: curName
      });
      return;
    }

    if (msg.type === 'syllabusDone') {
      const errCount = msg.errCount || 0;
      if (bulkQueueState?.active) {
        bulkQueueState.totalOk += (msg.okCount || 0);
        bulkQueueState.totalUnavail += (msg.failCount || 0);
        bulkQueueState.totalErr += errCount;
        bulkQueueState.totalDone += (msg.done || 0);
        if ((msg.okCount || 0) > 0) bulkQueueState.okTerms.push(`${msg.year.slice(-2)}-${msg.term === 'B01011' ? '1' : '2'}(${msg.okCount})`);
        if (!msg.stopped && bulkQueueState.idx < bulkQueueState.terms.length) {
          const tName = msg.term === 'B01011' ? '1학기' : '2학기';
          await setSylStatus({
            state: 'running', year: 'ALL', term: 'ALL',
            done: bulkQueueState.totalDone,
            total: Math.max(bulkQueueState.grandTotal || 0, bulkQueueState.totalDone),
            okCount: bulkQueueState.totalOk, failCount: bulkQueueState.totalUnavail,
            currentName: `${msg.year} ${tName} 완료 (누적 ${bulkQueueState.totalOk}건) → 다음 학기 준비 중…`
          });
          setTimeout(() => runNextTermInQueue(), 200);
          return;
        }
        const qDone = bulkQueueState.totalDone;
        const qOk = bulkQueueState.totalOk;
        const qUnavail = bulkQueueState.totalUnavail;
        const qErr = bulkQueueState.totalErr;
        const emptyInfo = bulkQueueState.emptyTerms?.length ? ` · 미조회 학기: ${bulkQueueState.emptyTerms.join(', ')}` : '';
        bulkQueueState.active = false;
        await setSylStatus({
          state: msg.stopped ? 'stopped' : 'ok',
          year: 'ALL',
          term: 'ALL',
          done: qDone,
          total: Math.max(qDone, bulkQueueState.grandTotal || qDone),
          okCount: qOk,
          failCount: qUnavail,
          errCount: qErr,
          message: msg.stopped
            ? `전체 학기 수집 일시중지 (누적 ${qOk}건 저장됨)`
            : qOk > 0
              ? `전체 학기 강의계획서 수집 완료 (신규 ${qOk}건 저장 · 미제공 ${qUnavail}건${qErr ? ` · 일시오류 ${qErr}건` : ''}${emptyInfo})`
              : `선택한 학기 처리 완료${emptyInfo ? ` (${emptyInfo.slice(3)} — KIS [종합강의시간표조회]에서 해당 학기 [조회]를 한 번 누르면 수집됩니다)` : ' (이미 모두 보유 중)'}`
        });
        return;
      }
      await setSylStatus({
        state: msg.stopped ? 'stopped' : (errCount > 0 && msg.okCount === 0 ? 'error' : 'ok'),
        year: msg.year,
        term: msg.term,
        done: msg.done,
        total: msg.total,
        okCount: msg.okCount,
        failCount: msg.failCount,
        errCount,
        message: msg.stopped
          ? `수집 일시중지 (${msg.done}/${msg.total}건 확인 · ${msg.okCount}건 저장됨)`
          : errCount > 0
            ? `일부 누락 있음 (${msg.okCount}건 저장 · 미제공 ${msg.failCount}건 · 일시오류 ${errCount}건 — 다시 누르면 재시도)`
            : `전체 강의계획서 수집 완료 (${msg.okCount}/${msg.total}건 저장 · 미제공 ${msg.failCount}건)`
      });
      return;
    }

    if (msg.type !== 'lectures' || !Array.isArray(msg.rows)) return;
    if (!/^\d{4}$/.test(String(msg.year || ''))) return;
    clearTimeout(waiting);
    const key = `lec:${msg.year}:${msg.term}`;
    const cleanedRows = msg.rows.map(slim).filter((r) => r.n);
    const profCount = cleanedRows.filter((r) => r.p).length;
    const prev = (await chrome.storage.local.get(key))[key];
    const saveObj = {};
    // 개인 수강시간표(7과목 등)가 이미 받아둔 전체 개설 과목(1,500+과목)을 덮어쓰지 않도록 보호
    if (!msg.isPersonal || !prev?.rows?.length || cleanedRows.length >= prev.rows.length) {
      saveObj[key] = { year: msg.year, term: msg.term, count: cleanedRows.length, rows: cleanedRows, collectedAt: Date.now() };
    }
    if (msg.isPersonal) {
      saveObj['timetable:kis_mine'] = {
        source: 'kis_personal',
        year: msg.year,
        term: msg.term,
        count: cleanedRows.length,
        items: cleanedRows,
        collectedAt: Date.now()
      };
    }
    if (Object.keys(saveObj).length) await chrome.storage.local.set(saveObj);
    const label = msg.isPersonal ? '내 수강 시간표' : '개설 강의';
    await setStatus({ state: 'ok', message: `${msg.year}년 ${cleanedRows.length}개 ${label}(담당 교수 ${profCount}명 매칭 완료)을 저장했습니다.` });
  });

  function matchesScope(r, scope) {
    if (scope !== 'mine') return true;
    const kind = String(r.k || '').trim();
    const dept = String(r.d || '').trim();
    if (/컴퓨터/.test(dept)) return true;
    if (/^(기초|심화|소양|교양|교필|교선)/.test(kind) || /교양|기초|심화|소양/.test(dept)) return true;
    return false;
  }

  async function ensureTermCatalog(year, term, stored, catTpl, quiet = false) {
    const lecKey = `lec:${year}:${term}`;
    let rows = stored[lecKey]?.rows || [];
    const withIdCount = rows.filter((r) => r.id).length;
    if (rows.length >= 50 && withIdCount >= 20) return rows;
    emptyTermSignal = '';
    if (!quiet) {
      await setSylStatus({
        state: 'running', year, term, done: 0, total: 0, okCount: 0, failCount: 0,
        currentName: `${year}년 ${term === 'B01011' ? '1학기' : '2학기'} 개설 과목 목록 조회 중…`
      });
    }
    window.postMessage({ source: 'kku-collector-cmd', type: 'fetchLectures', year, term, catalogOnly: true, catalogTemplate: catTpl || null }, location.origin);
    for (let i = 0; i < 24; i++) {
      await new Promise((r) => setTimeout(r, 450));
      if (emptyTermSignal === `${year}:${term}`) break;
      const cur = await chrome.storage.local.get(lecKey);
      const curRows = cur[lecKey]?.rows || [];
      if (curRows.length >= 20 && curRows.some((r) => r.id)) {
        return curRows;
      }
    }
    return [];
  }

  async function runNextTermInQueue() {
    if (!bulkQueueState?.active) return;
    while (bulkQueueState.active && bulkQueueState.idx < bulkQueueState.terms.length) {
      const [y, t] = bulkQueueState.terms[bulkQueueState.idx++];
      const started = await runSingleTermSyllabi(bulkQueueState.force, y, t, bulkQueueState.scope, false);
      if (started) return;
    }
    if (bulkQueueState?.active) {
      const qOk = bulkQueueState.totalOk;
      const qUnavail = bulkQueueState.totalUnavail;
      const qDone = bulkQueueState.totalDone;
      const emptyInfo = bulkQueueState.emptyTerms?.length ? ` · 미조회 학기: ${bulkQueueState.emptyTerms.join(', ')}` : '';
      bulkQueueState.active = false;
      await setSylStatus({
        state: 'ok',
        year: 'ALL',
        term: 'ALL',
        done: qDone,
        total: Math.max(qDone, bulkQueueState.grandTotal || qDone),
        okCount: qOk,
        failCount: qUnavail,
        message: qOk > 0
          ? `전체 학기 강의계획서 수집 완료 (신규 ${qOk}건 저장 · 미제공 ${qUnavail}건${emptyInfo})`
          : `선택한 학기 확인 완료${emptyInfo ? ` (${emptyInfo.slice(3)} — KIS [종합강의시간표조회]에서 해당 학기 [조회]를 한 번 누르면 수집됩니다)` : ' (선택한 모든 학기의 강의계획서를 이미 보유 중입니다)'}`
      });
    }
  }

  async function startBulkSyllabi(force = false, targetYear = '', targetTerm = '', scope = 'all') {
    if (window !== window.top) return;
    if (String(targetYear) === 'ALL') {
      const years = String(targetTerm) === '2022'
        ? ['2026', '2025', '2024', '2023', '2022']
        : (String(targetTerm) === '2023' ? ['2026', '2025', '2024', '2023'] : ['2026', '2025', '2024']);
      const terms = [];
      for (const y of years) {
        terms.push([y, 'B01012'], [y, 'B01011']);
      }
      const stored = await chrome.storage.local.get(null);
      const catTpl = stored['kis:catalogTemplate'] || null;
      let grandTotal = 0;
      const emptyTerms = [];
      for (let ti = 0; ti < terms.length; ti++) {
        const [y, t] = terms[ti];
        const tLabel = `${y.slice(-2)}-${t === 'B01011' ? '1' : '2'}`;
        await setSylStatus({
          state: 'running', year: 'ALL', term: 'ALL', done: 0, total: 0, okCount: 0, failCount: 0,
          currentName: `전체 학기 과목 목록 사전 확인 중 (${ti + 1}/${terms.length}: ${y}년 ${t === 'B01011' ? '1학기' : '2학기'})…`
        });
        const rows = await ensureTermCatalog(y, t, stored, catTpl, true);
        const seen = new Set();
        for (const r of rows) {
          if (!matchesScope(r, scope)) continue;
          const sid = String(r.id || '').trim();
          if (!sid || seen.has(sid)) continue;
          seen.add(sid);
          const sylKey = `syl:${y}:${t}:${sid}`;
          if (force || !stored[sylKey]?.collectedAt) grandTotal += 1;
        }
        if (seen.size === 0) emptyTerms.push(tLabel);
      }
      bulkQueueState = { active: true, force, scope, terms, idx: 0, grandTotal, okTerms: [], emptyTerms, totalOk: 0, totalUnavail: 0, totalErr: 0, totalDone: 0 };
      await runNextTermInQueue();
      return;
    }
    bulkQueueState = null;
    await runSingleTermSyllabi(force, targetYear, targetTerm, scope, !targetYear);
  }

  async function runSingleTermSyllabi(force = false, targetYear = '', targetTerm = '', scope = 'all', allowCrossTermFallback = true) {
    if (window !== window.top) return false;
    const def = currentTerm();
    const year = String(targetYear || def.year);
    const term = String(targetTerm || def.term);
    let stored = await chrome.storage.local.get(null);
    let rows = await ensureTermCatalog(year, term, stored, stored['kis:catalogTemplate'] || null, !allowCrossTermFallback);
    stored = await chrome.storage.local.get(null);

    // 2) 단일 학기 모드에서 id 있는 목록이 없다면 다른 학기 / 내장 카탈로그 폴백
    let activeYear = year;
    let activeTerm = term;
    if (!rows.some((r) => r.id)) {
      if (!allowCrossTermFallback) return false;
      const alt = Object.entries(stored)
        .filter(([k, v]) => k.startsWith('lec:') && Array.isArray(v?.rows) && v.rows.some((r) => r.id))
        .sort((a, b) => b[1].rows.length - a[1].rows.length)[0];
      if (alt) {
        rows = alt[1].rows;
        activeYear = alt[1].year;
        activeTerm = alt[1].term;
      } else {
        try {
          const fb = await chrome.runtime.sendMessage({ type: 'getFallbackCatalog' });
          if (fb?.ok && Array.isArray(fb.data?.rows) && fb.data.rows.length) {
            rows = fb.data.rows;
            activeYear = year;
            activeTerm = term;
            await chrome.storage.local.set({
              [`lec:${activeYear}:${activeTerm}`]: {
                year: activeYear, term: activeTerm, count: rows.length, rows, collectedAt: Date.now()
              }
            });
          }
        } catch {}
      }
    }

    const seen = new Set();
    const targets = [];
    for (const r of rows) {
      if (!matchesScope(r, scope)) continue;
      const sbjtId = String(r.id || '').trim();
      if (!sbjtId || seen.has(sbjtId)) continue;
      seen.add(sbjtId);
      const sylKey = `syl:${activeYear}:${activeTerm}:${sbjtId}`;
      if (!force && stored[sylKey]?.collectedAt) continue;
      targets.push(r);
    }

    if (seen.size === 0) {
      if (!allowCrossTermFallback) {
        const tLabel = `${activeYear}년 ${activeTerm === 'B01011' ? '1학기' : '2학기'}`;
        await setSylStatus({
          state: 'error',
          message: `${tLabel} 개설 과목(과목번호)을 찾지 못했습니다. KIS [종합강의시간표조회]에서 해당 학기 [조회]를 한 번 누른 뒤 다시 시도해 주세요.`
        });
        return false;
      }
      await setSylStatus({
        state: 'error',
        message: '과목번호(sbjtId)가 포함된 전체 강의 목록을 찾지 못했습니다. KIS [종합강의시간표조회] 또는 [강의계획서조회]에서 [조회] 버튼을 한 번 누른 뒤 다시 시도해 주세요.'
      });
      return false;
    }

    if (targets.length === 0) {
      if (!allowCrossTermFallback) return false;
      await setSylStatus({
        state: 'ok', year: activeYear, term: activeTerm, done: seen.size, total: seen.size, okCount: seen.size, failCount: 0,
        message: `이미 ${activeYear}년 ${activeTerm === 'B01011' ? '1학기' : '2학기'} 전 과목(${seen.size}개) 강의계획서를 모두 보유 중입니다.`
      });
      return false;
    }

    const tpls = await chrome.storage.local.get(['kis:sylMainTemplate', 'kis:sylSubTemplate']);
    const mainTpl = tpls['kis:sylMainTemplate'] || null;
    const subTpl = tpls['kis:sylSubTemplate'] || null;
    const targetWin = findSyllabusTargetWindow(mainTpl?.frameHref || subTpl?.frameHref || '');
    await setSylStatus({
      state: 'running', year: activeYear, term: activeTerm, done: 0, total: targets.length, okCount: 0, failCount: 0,
      currentName: `${activeYear} ${activeTerm === 'B01011' ? '1학기' : '2학기'} · ${targets.length}과목 수집 시작…`
    });
    targetWin.postMessage({
      source: 'kku-collector-cmd',
      type: 'fetchAllSyllabi',
      year: activeYear,
      term: activeTerm,
      targets,
      sylMainTemplate: mainTpl,
      sylSubTemplate: subTpl
    }, location.origin);
    return true;
  }

  function listSameOriginWindows() {
    const out = [];
    const seen = new Set();
    const walk = (w) => {
      if (!w || seen.has(w)) return;
      seen.add(w);
      try {
        if (w.location?.origin === location.origin) out.push(w);
      } catch {
        return;
      }
      try {
        for (let i = 0; i < w.frames.length; i++) walk(w.frames[i]);
      } catch {}
    };
    walk(window.top || window);
    return out;
  }

  function findSyllabusTargetWindow(targetHref) {
    const wins = listSameOriginWindows();
    if (targetHref) {
      const exact = wins.find((w) => { try { return w.location.href === targetHref; } catch { return false; } });
      if (exact) return exact;
      try {
        const tp = new URL(targetHref).pathname;
        const byPath = wins.find((w) => { try { return w.location.pathname === tp; } catch { return false; } });
        if (byPath) return byPath;
      } catch {}
    }
    const subFrames = wins.filter((w) => w !== window.top && !/^(?:\/|\/index\.do|blank)$/i.test(w.location.pathname));
    const lecFrame = subFrames.find((w) => /Plan|Syllabus|Cour|Lec/i.test(w.location.href));
    return lecFrame || subFrames[subFrames.length - 1] || window;
  }

  chrome.runtime.onMessage.addListener((msg, _s, sendResponse) => {
    if (msg?.type === 'kisFetch') { requestFetch(true); sendResponse({ ok: true }); }
    else if (msg?.type === 'kisFetchAllSyllabi') {
      startBulkSyllabi(!!msg.force, msg.year, msg.term, msg.scope || 'all');
      sendResponse({ ok: true, supportsAllTerms: true });
    }
    else if (msg?.type === 'kisStopSyllabi') {
      if (bulkQueueState) bulkQueueState.active = false;
      if (window === window.top) {
        for (const w of listSameOriginWindows()) {
          try { w.postMessage({ source: 'kku-collector-cmd', type: 'stopSyllabi' }, location.origin); } catch {}
        }
      }
      sendResponse({ ok: true });
    }
    return false;
  });

  // 로그인된 화면이 준비될 시간을 주고 자동으로 한 번 받는다 (설정이 꺼져 있으면 하지 않음)
  if (window === window.top) {
    setTimeout(async () => {
      if (!(await globalThis.kkuSettings()).auto) return;
      requestFetch(false);
    }, 6000);
  }
})();
