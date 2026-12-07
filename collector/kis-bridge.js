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

  const isCtxAlive = () => {
    try { return Boolean(typeof chrome !== 'undefined' && chrome?.runtime?.id && chrome?.storage?.local); }
    catch { return false; }
  };
  const safeGet = async (keys) => {
    if (!isCtxAlive()) return {};
    try { return (await chrome.storage.local.get(keys)) || {}; }
    catch { return {}; }
  };
  const safeSet = async (obj) => {
    if (!isCtxAlive()) return false;
    try { await chrome.storage.local.set(obj); return true; }
    catch { return false; }
  };
  const safeSend = async (msg) => {
    if (!isCtxAlive()) return null;
    try { return await chrome.runtime.sendMessage(msg); }
    catch { return null; }
  };

  const setStatus = (patch) => safeSet({ 'kis:status': { ...patch, at: Date.now() } });
  const setSylStatus = (patch) => safeSet({ 'syl:status': { ...patch, at: Date.now() } });
  if (window === window.top && isCtxAlive()) {
    safeGet('syl:status').then(({ 'syl:status': st }) => {
      if (st?.state === 'running' && Date.now() - (st.at || 0) > 45000) {
        setSylStatus({ ...st, state: 'stopped', message: '이전 강의계획서 수집이 중단되었습니다. 다시 누르면 못 받은 과목만 이어서 받습니다.' });
      }
    }).catch(() => {});
  }

  function toNum(v) {
    if (v === null || v === undefined || v === '') return null;
    const n = Number(String(v).replace(/,/g, '').trim());
    return Number.isFinite(n) ? n : null;
  }

  function extractMethodRates(main) {
    const m = {
      lecture: toNum(main.RATE_LT),
      discuss: toNum(main.RATE_DISCUSS),
      prac: toNum(main.RATE_PRAC),
      field: toNum(main.RATE_JS),
      elearn: toNum(main.RATE_E),
      blearn: toNum(main.RATE_B),
      flipped: toNum(main.RATE_F)
    };
    const hasAny = Object.values(m).some((v) => v !== null && v > 0);
    return hasAny ? m : null;
  }

  function pickEvalField(row, re) {
    for (const [k, v] of Object.entries(row || {})) {
      if (re.test(k) && v !== null && v !== undefined && String(v).trim() !== '') return v;
    }
    return null;
  }

  function parseOpenFlag(v) {
    if (v === null || v === undefined || String(v).trim() === '') return null;
    const s = String(v).trim();
    if (/^(?:Y|1|true|T)$/i.test(s)) return true;
    if (/^(?:N|0|false|F)$/i.test(s)) return false;
    return null;
  }

  function pickFirstNum(row, cols) {
    for (const col of cols) {
      if (col in (row || {})) {
        const n = toNum(row[col]);
        if (n !== null) return n;
      }
    }
    return null;
  }

  function pickFirstRaw(row, cols) {
    for (const col of cols) {
      if (col in (row || {}) && row[col] !== null && row[col] !== undefined && String(row[col]).trim() !== '') {
        return row[col];
      }
    }
    return null;
  }

  function addRateBucket(rates, label, val) {
    if (val === null) return;
    if (/출석|출결/.test(label)) rates.attend = (rates.attend ?? 0) + val;
    else if (/중간/.test(label)) rates.examMid = (rates.examMid ?? 0) + val;
    else if (/기말/.test(label)) rates.examFinal = (rates.examFinal ?? 0) + val;
    else if (/과제|리포트|보고서|프로젝트/.test(label)) rates.task = (rates.task ?? 0) + val;
    else if (/참여|토론|태도|질문/.test(label)) rates.participate = (rates.participate ?? 0) + val;
    else if (/발표|실습|실험|실기|팀/.test(label)) rates.prac = (rates.prac ?? 0) + val;
    else rates.etc = (rates.etc ?? 0) + val;
  }

  function extractEvalAndExtras(main, datasets) {
    const dsObj = datasets && typeof datasets === 'object' ? datasets : {};
    const evalItems = [];
    const competencies = [];
    const majorCaps = [];
    const books = [];
    const extraDatasets = {};
    let lectureRow = null;

    const rates = {
      examMid: null,
      examFinal: null,
      attend: null,
      task: null,
      participate: null,
      prac: null,
      discuss: null,
      etc: null,
      openFlags: {},
      evalItems: [],
      rateSource: 'missing',
      evalSchemaV: 2
    };

    const evalNameRe = /^(?:출석률?|출결|중간고사|중간시험|중간|기말고사|기말시험|기말|과제물?|리포트|수업참여도?|참여도|발표|토론|실습|실험|퀴즈|수시|기타\d*)$/;
    const colEvalKeyRe = /^(?:MEXM_RATE|FLEXM_RATE|ATND_RATE|RPRT_RATE|PTCP_RATE|MID_?(?:EXAM_?)?RATE|FIN_?(?:EXAM_?)?RATE|ATEND_?RATE|TASK_?RATE|ASGN_?RATE|HW_?RATE|PART_?RATE|EVAL_?RATE)$/i;

    for (const [dsKey, dsVal] of Object.entries(dsObj)) {
      if (!Array.isArray(dsVal) || dsVal.length === 0 || !dsVal[0] || typeof dsVal[0] !== 'object') continue;
      if (/^DS_SPRF_SBJT_LIST$|^DS_WEEKPLAN$|^DS_TIME_COUNT$/i.test(dsKey)) continue;

      const sample = dsVal[0];
      const keys = Object.keys(sample);

      // 0) 교재 데이터셋 (DS_BOOK) 분리 — BOOK_DIV가 majorCaps(/DIV/)에 오탐되는 문제 방지
      if (/^DS_BOOK$/i.test(dsKey) || keys.includes('BOOK_NM')) {
        for (const b of dsVal.slice(0, 10)) {
          const nm = String(b.BOOK_NM || '').trim();
          if (!nm) continue;
          const meta = [String(b.AUTH || '').trim(), String(b.PUBL_CO || '').trim(), String(b.PUBL_YY || '').trim()].filter(Boolean).join(', ');
          books.push(meta ? `${nm} (${meta})` : nm);
        }
        continue;
      }

      // 1) 컬럼 기반 ▶ 성적평가방법 (DS_LECTUREOPEN 등) 우선 파싱
      const isColEval = /^DS_LECTUREOPEN$/i.test(dsKey) || keys.some((k) => colEvalKeyRe.test(k));
      if (isColEval) {
        const r = sample;
        if (/^DS_LECTUREOPEN$/i.test(dsKey) || !lectureRow) lectureRow = r;
        const stdSpecs = [
          ['출석률', ['ATND_RATE', 'ATEND_RATE', 'ATTEND_RATE', 'RATE_ATND', 'RATE_ATTEND'], ['ATND_FMAK'], ['ATND_OPEN_FG'], 'attend'],
          ['중간고사', ['MEXM_RATE', 'MID_RATE', 'MID_EXAM_RATE', 'RATE_MID', 'EXAM_MID_RATE'], ['MEXM_FMAK'], ['MEXM_OPEN_FG'], 'examMid'],
          ['기말고사', ['FLEXM_RATE', 'FIN_RATE', 'END_RATE', 'FIN_EXAM_RATE', 'RATE_FIN', 'EXAM_FIN_RATE'], ['FLEXM_FMAK'], ['FLEXM_OPEN_FG'], 'examFinal'],
          ['과제물', ['RPRT_RATE', 'TASK_RATE', 'ASGN_RATE', 'HW_RATE', 'REPORT_RATE', 'RATE_TASK', 'RATE_ASGN'], ['RPRT_FMAK'], ['RPRT_OPEN_FG'], 'task'],
          ['수업참여도', ['PTCP_RATE', 'PART_RATE', 'PARTICIPATE_RATE', 'DISCUSS_EVAL_RATE'], ['PTCP_FMAK'], ['PTCP_OPEN_FG'], 'participate']
        ];
        let foundAny = false;
        for (const [label, rateCols, fmakCols, openCols, bucket] of stdSpecs) {
          const pct = pickFirstNum(r, rateCols);
          const fmak = pickFirstNum(r, fmakCols);
          const isOpen = parseOpenFlag(pickFirstRaw(r, openCols));
          if (pct !== null) {
            rates[bucket] = pct;
            foundAny = true;
          }
          if (isOpen !== null) rates.openFlags[label] = isOpen;
          if (pct !== null || fmak !== null || isOpen !== null) {
            evalItems.push({ name: label, rate: pct, maxScore: fmak, open: isOpen });
          }
        }
        let hasIndexedEtc = false;
        for (let idx = 1; idx <= 5; idx++) {
          const rKey = `ETC${idx}_RATE`;
          const nKey = `ETC${idx}_NM`;
          const fKey = `ETC${idx}_FMAK`;
          const oKey = `ETC${idx}_OPEN_FG`;
          if (!(rKey in r) && !(nKey in r) && !(fKey in r) && !(oKey in r)) continue;
          hasIndexedEtc = true;
          const nm = String(r[nKey] ?? '').trim() || `기타${idx}`;
          const pct = toNum(r[rKey]);
          const fmak = toNum(r[fKey]);
          const isOpen = parseOpenFlag(r[oKey]);
          if (pct !== null) {
            addRateBucket(rates, nm, pct);
            foundAny = true;
          }
          if (isOpen !== null) rates.openFlags[nm] = isOpen;
          if (pct !== null || (fmak !== null && fmak > 0) || String(r[nKey] ?? '').trim()) {
            evalItems.push({ name: nm, rate: pct, maxScore: fmak, open: isOpen });
          }
        }
        if (!hasIndexedEtc) {
          const fallbackEtc = pickFirstNum(r, ['ETC_RATE', 'RATE_ETC']);
          if (fallbackEtc !== null) {
            rates.etc = (rates.etc ?? 0) + fallbackEtc;
            evalItems.push({ name: '기타', rate: fallbackEtc, maxScore: null, open: null });
            foundAny = true;
          }
        }
        if (foundAny) rates.rateSource = 'eval';
        continue;
      }

      // 2) 행 기반 ▶ 성적평가방법 데이터셋 감지 (항목명 + 비중 + 만점 + 공개여부)
      const looksRowEval = dsVal.some((r) =>
        Object.values(r).some((v) => evalNameRe.test(String(v ?? '').replace(/\s+/g, '')))
      );
      if (looksRowEval) {
        for (const r of dsVal) {
          let label = '';
          for (const [k, v] of Object.entries(r)) {
            const sv = String(v ?? '').replace(/\s+/g, '');
            if (evalNameRe.test(sv) || (/NM|ITEM|DIV|MTHD|GUBUN/i.test(k) && sv && !/^\d+$/.test(sv))) {
              label = sv;
              break;
            }
          }
          if (!label) continue;
          const pct = toNum(pickEvalField(r, /(?:RATE|PCT|WGHT|RATIO|BIZUNG|PROPR|EVAL_RT|EVL_RT|SCOR_RT|SHARE)/i));
          const maxScore = toNum(pickEvalField(r, /(?:MAX|FULL|PERF|TOT_SCOR|ALLOT|BASS|MANJM|MARK|SCOR(?:E)?$)/i));
          const isOpen = parseOpenFlag(pickEvalField(r, /(?:OPEN|PUB|SHOW|DISP|YN|AT)$/i));
          evalItems.push({ name: label, rate: pct, maxScore, open: isOpen });
          if (pct !== null) rates.rateSource = 'eval';
          if (isOpen !== null) rates.openFlags[label] = isOpen;
          addRateBucket(rates, label, pct);
        }
        continue;
      }

      // 3) 인재상 / 핵심역량 데이터셋
      if (keys.some((k) => /TALENT|CORE|ABLT|CAPA|COMP_?NM|INJAE/i.test(k)) && !keys.some((k) => /POBT|SUBJ/i.test(k))) {
        for (const r of dsVal.slice(0, 12)) competencies.push(r);
        continue;
      }

      // 4) 전공역량 / 교양이수구분 데이터셋
      if (keys.some((k) => /MAJ|AREA|CAP|COMP|LIB|POBT|DIV/i.test(k)) && !keys.some((k) => /^BOOK_/i.test(k))) {
        for (const r of dsVal.slice(0, 12)) majorCaps.push(r);
        continue;
      }

      extraDatasets[dsKey] = dsVal.slice(0, 20);
    }

    // 5) main 객체 자체에 명시적 성적평가 컬럼(RATE_B/E/F/JS/LT/PRAC/DISCUSS 제외!)이 있는 경우 폴백
    if (rates.rateSource === 'missing' && main && typeof main === 'object') {
      const mMid = pickFirstNum(main, ['MEXM_RATE', 'RATE_MID', 'MID_RATE', 'MID_EXAM_RATE']);
      const mFin = pickFirstNum(main, ['FLEXM_RATE', 'RATE_FIN', 'RATE_END', 'FIN_RATE', 'FIN_EXAM_RATE']);
      const mAtt = pickFirstNum(main, ['ATND_RATE', 'RATE_ATND', 'RATE_ATTEND', 'RATE_ATD', 'ATEND_RATE']);
      const mTsk = pickFirstNum(main, ['RPRT_RATE', 'RATE_ASGN', 'RATE_TASK', 'RATE_HW', 'RATE_REPORT', 'TASK_RATE']);
      const mPart = pickFirstNum(main, ['PTCP_RATE', 'RATE_PART', 'PART_RATE']);
      const mEtc = pickFirstNum(main, ['RATE_ETC', 'ETC_RATE']);
      if ([mMid, mFin, mAtt, mTsk, mPart, mEtc].some((v) => v !== null)) {
        if (mMid !== null) rates.examMid = mMid;
        if (mFin !== null) rates.examFinal = mFin;
        if (mAtt !== null) rates.attend = mAtt;
        if (mTsk !== null) rates.task = mTsk;
        if (mPart !== null) rates.participate = mPart;
        if (mEtc !== null) rates.etc = mEtc;
        rates.rateSource = 'eval';
      }
    }

    rates.evalItems = evalItems;
    return {
      rates,
      competencies,
      majorCaps,
      bookText: books.join(' / '),
      lectureRow,
      extraDatasets: Object.keys(extraDatasets).length ? extraDatasets : undefined,
      datasetKeys: Object.keys(dsObj)
    };
  }

  function buildSyllabusRecord(msg, metaFallback) {
    const main = msg.main || {};
    const m = metaFallback || msg.meta || {};
    const pickYear = (...vals) => vals.map((v) => String(v || '').trim()).find((v) => /^\d{4}$/.test(v)) || '';
    const pickTerm = (...vals) => vals.map((v) => String(v || '').trim()).find((v) => /^B0101[1-4]$/.test(v)) || '';
    const yr = pickYear(msg.year, main.LT_YY, m.year, currentTerm().year);
    const sm = pickTerm(msg.term, main.LT_SHTM, m.term, currentTerm().term);
    const sbjt = String(msg.sbjtId || main.SBJT_ID || m.id || '').trim();
    if (!sbjt || !yr) return null;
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

    const methodRates = extractMethodRates(main);
    const extracted = extractEvalAndExtras(main, msg.datasets);
    const lRow = extracted.lectureRow || {};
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
        haksuId: String(main.HAKSU_ID || lRow.HAKSU_ID || m.h || '').trim(),
        bunban: String(main.BUNBAN || main.CLSS_NO || lRow.CLSS_NO || m.s || '').trim(),
        name: String(main.CORS_KOR_NM || m.n || '').trim(),
        prof: cleanProf,
        sprfNo: String(main.SPRF_NO || main.RPST_SPRF_NO || m.sprfNo || '').trim(),
        dept: String(main.OPEN_SUST_NM || main.DEPT_NM || m.d || '').trim(),
        kind: String(main.POBT_DIV_NM || main.COMP_DIV_NM || m.k || '').trim(),
        grade: String(main.OPEN_SHYR || main.SHYR || lRow.OPEN_SHYR || m.y || '').trim(),
        credit: Number(main.PNT ?? main.CDT ?? lRow.PNT ?? m.c) || 0,
        time: String(main.LT_DAY_TIME || main.ROOM_NM || lRow.ROOM_NM || m.t || '').trim(),
        mode: String(m.m || '').trim(),
        rank: String(main.WKGD_NM || '').trim(),
        tel: String(main.SPRF_TEL || '').trim(),
        evalType: String(
          main.GRD_EVAL_DIV_NM || main.GRD_DIV_NM || main.EVL_DIV_NM || main.EVAL_MTHD_NM ||
          main.EVAL_DIV_NM || main.SCOR_EVAL_DIV_NM || main.PASS_FAIL_YN || main.PN_YN ||
          lRow.APPR_MTHD_CD || ''
        ).trim(),
        method: String(main.LT_MTHD_NM || main.LT_TYPE_NM || lRow.LT_TYPE_NM || main.LSSN_MTHD_NM || main.LSSN_FORM_NM || main.LSSN_DIV_NM || '').trim(),
        desc: String(main.LT_DESC || '').trim(),
        goal: String(main.LT_PURP || '').trim(),
        pre: String(main.PRE_LT_CTNT || '').trim(),
        book: String(main.MAIN_BOOK || main.TEXTBOOK || main.REF_BOOK || extracted.bookText || '').trim(),
        rules: [main.RULE_MANNR, main.RULE_ETC].filter(Boolean).join('\n').trim(),
        rates: extracted.rates,
        methodRates,
        competencies: extracted.competencies,
        majorCaps: extracted.majorCaps,
        datasetKeys: extracted.datasetKeys,
        ...(extracted.extraDatasets ? { extraDatasets: extracted.extraDatasets } : {}),
        extraMeta: Object.fromEntries(
          [...Object.entries(lRow), ...Object.entries(main)].filter(([k, v]) =>
            v !== null && v !== '' && /^(?:RATE_|APPR_MTHD|THEO_TM|PRAC_TM|LANG_TYPE|.*(?:EVAL|EVL|GRD|GRADE|PASS|PNP|SCOR|MTHD|TYPE))/i.test(k)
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
    if (window !== window.top || !isCtxAlive()) return;
    const { year, term } = currentTerm();
    const key = `lec:${year}:${term}`;
    const stored = await safeGet([key, 'kis:catalogTemplate']);
    if (!isCtxAlive()) return;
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
    try {
      if (window !== window.top || !isCtxAlive()) return;
      if (ev.data?.source !== 'kku-collector') return;
    const msg = ev.data;
    if (msg.type === 'lecturesEmpty') {
      emptyTermSignal = `${msg.year}:${msg.term}`;
      return;
    }
    if (msg.type === 'catalogTemplate') {
      await safeSet({ 'kis:catalogTemplate': msg.template });
      return;
    }
    if (msg.type === 'sylTemplate') {
      if (msg.kind === 'extra' && msg.key && msg.template) {
        const curEx = (await safeGet('kis:sylExtraTemplates'))['kis:sylExtraTemplates'] || {};
        curEx[msg.key] = msg.template;
        await safeSet({ 'kis:sylExtraTemplates': curEx });
      } else {
        const k = msg.kind === 'sub' ? 'kis:sylSubTemplate' : 'kis:sylMainTemplate';
        await safeSet({ [k]: msg.template });
      }
      return;
    }
    if (msg.type === 'debugLogs') {
      await safeSet({ 'kis:debugLogs': msg.logs });
      return;
    }
    if (msg.type === 'lecturesError') {
      clearTimeout(waiting);
      await setStatus({ state: 'error', message: msg.message });
      const curSyl = (await safeGet('syl:status'))['syl:status'];
      if (curSyl?.state === 'running' || /강의계획서|hook-v/i.test(String(msg.message || ''))) {
        await setSylStatus({ state: 'error', message: msg.message });
      }
      return;
    }
    if (msg.type === 'syllabus') {
      const built = buildSyllabusRecord(msg);
      if (!built) return;
      const existing = (await safeGet(built.key))[built.key] || {};
      if (!isCtxAlive()) return;
      const nextRec = built.record;
      const merged = built.hasMain
        ? {
            ...nextRec,
            rates: nextRec.rates?.rateSource === 'eval' ? nextRec.rates : (existing.rates?.rateSource === 'eval' ? existing.rates : nextRec.rates),
            methodRates: nextRec.methodRates || existing.methodRates || null,
            competencies: nextRec.competencies?.length ? nextRec.competencies : (existing.competencies || []),
            majorCaps: nextRec.majorCaps?.length ? nextRec.majorCaps : (existing.majorCaps || []),
            datasetKeys: Array.from(new Set([...(existing.datasetKeys || []), ...(nextRec.datasetKeys || [])])),
            extraDatasets: (existing.extraDatasets || nextRec.extraDatasets) ? { ...(existing.extraDatasets || {}), ...(nextRec.extraDatasets || {}) } : undefined,
            weeks: nextRec.weeks.length ? nextRec.weeks : (existing.weeks || [])
          }
        : {
            ...existing,
            ...Object.fromEntries(Object.entries(nextRec).filter(([, v]) => v !== '' && v !== 0 && v !== null && (!Array.isArray(v) || v.length > 0))),
            rates: nextRec.rates?.rateSource === 'eval' ? nextRec.rates : (existing.rates || nextRec.rates),
            methodRates: existing.methodRates || nextRec.methodRates || null,
            competencies: nextRec.competencies?.length ? nextRec.competencies : (existing.competencies || []),
            majorCaps: nextRec.majorCaps?.length ? nextRec.majorCaps : (existing.majorCaps || []),
            datasetKeys: Array.from(new Set([...(existing.datasetKeys || []), ...(nextRec.datasetKeys || [])])),
            extraDatasets: (existing.extraDatasets || nextRec.extraDatasets) ? { ...(existing.extraDatasets || {}), ...(nextRec.extraDatasets || {}) } : undefined,
            weeks: nextRec.weeks.length ? nextRec.weeks : (existing.weeks || [])
          };
      await safeSet({ [built.key]: merged });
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
        await safeSet(batchObj);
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
        evalOkCount: qActive ? ((bulkQueueState.totalEvalOk || 0) + (msg.evalOkCount || 0)) : (msg.evalOkCount || 0),
        weeksOkCount: qActive ? ((bulkQueueState.totalWeeksOk || 0) + (msg.weeksOkCount || 0)) : (msg.weeksOkCount || 0),
        currentName: curName
      });
      return;
    }

    if (msg.type === 'syllabusDone') {
      const errCount = msg.errCount || 0;
      if (msg.schemaSample) {
        await safeSet({ 'kis:debugSylSchema': { schemaSample: msg.schemaSample, subDiag: msg.subDiag || '', at: Date.now() } });
      }
      if (bulkQueueState?.active) {
        bulkQueueState.totalOk += (msg.okCount || 0);
        bulkQueueState.totalUnavail += (msg.failCount || 0);
        bulkQueueState.totalErr += errCount;
        bulkQueueState.totalDone += (msg.done || 0);
        bulkQueueState.totalEvalOk = (bulkQueueState.totalEvalOk || 0) + (msg.evalOkCount || 0);
        bulkQueueState.totalWeeksOk = (bulkQueueState.totalWeeksOk || 0) + (msg.weeksOkCount || 0);
        if ((msg.okCount || 0) > 0) bulkQueueState.okTerms.push(`${msg.year.slice(-2)}-${msg.term === 'B01011' ? '1' : '2'}(${msg.okCount})`);
        if (!msg.stopped && bulkQueueState.idx < bulkQueueState.terms.length) {
          const tName = msg.term === 'B01011' ? '1학기' : '2학기';
          await setSylStatus({
            state: 'running', year: 'ALL', term: 'ALL',
            done: bulkQueueState.totalDone,
            total: Math.max(bulkQueueState.grandTotal || 0, bulkQueueState.totalDone),
            okCount: bulkQueueState.totalOk, failCount: bulkQueueState.totalUnavail,
            evalOkCount: bulkQueueState.totalEvalOk, weeksOkCount: bulkQueueState.totalWeeksOk,
            currentName: `${msg.year} ${tName} 완료 (누적 ${bulkQueueState.totalOk}건) → 다음 학기 준비 중…`
          });
          setTimeout(() => runNextTermInQueue(), 200);
          return;
        }
        const qDone = bulkQueueState.totalDone;
        const qOk = bulkQueueState.totalOk;
        const qUnavail = bulkQueueState.totalUnavail;
        const qErr = bulkQueueState.totalErr;
        const qEvalOk = bulkQueueState.totalEvalOk || 0;
        const qWeeksOk = bulkQueueState.totalWeeksOk || 0;
        const emptyInfo = bulkQueueState.emptyTerms?.length ? ` · 미조회 학기: ${bulkQueueState.emptyTerms.join(', ')}` : '';
        const detailInfo = qOk > 0 ? ` · 평가비율 ${qEvalOk}건 · 주차계획 ${qWeeksOk}건` : '';
        const evalWarn = (qOk > 0 && qEvalOk === 0)
          ? ' ⚠ KIS [강의계획서조회]에서 과목 1개를 열어 성적평가표를 띄운 뒤 다시 눌러 주세요.'
          : '';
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
          evalOkCount: qEvalOk,
          weeksOkCount: qWeeksOk,
          message: msg.stopped
            ? `전체 학기 수집 일시중지 (누적 ${qOk}건 저장됨${detailInfo})`
            : qOk > 0
              ? `전체 학기 강의계획서 수집 완료 (신규 ${qOk}건 저장${detailInfo} · 미제공 ${qUnavail}건${qErr ? ` · 일시오류 ${qErr}건` : ''}${emptyInfo})${evalWarn}`
              : `선택한 학기 처리 완료${emptyInfo ? ` (${emptyInfo.slice(3)} — KIS [종합강의시간표조회]에서 해당 학기 [조회]를 한 번 누르면 수집됩니다)` : ' (이미 모두 보유 중)'}`
        });
        return;
      }
      const sEvalOk = msg.evalOkCount || 0;
      const sWeeksOk = msg.weeksOkCount || 0;
      const sDetail = msg.okCount > 0 ? ` · 평가비율 ${sEvalOk}건 · 주차계획 ${sWeeksOk}건` : '';
      const sWarn = (msg.okCount > 0 && sEvalOk === 0)
        ? ' ⚠ KIS [강의계획서조회]에서 과목 1개를 열어 본 뒤 다시 눌러 주세요.'
        : '';
      await setSylStatus({
        state: msg.stopped ? 'stopped' : (errCount > 0 && msg.okCount === 0 ? 'error' : 'ok'),
        year: msg.year,
        term: msg.term,
        done: msg.done,
        total: msg.total,
        okCount: msg.okCount,
        failCount: msg.failCount,
        errCount,
        evalOkCount: sEvalOk,
        weeksOkCount: sWeeksOk,
        message: msg.stopped
          ? `수집 일시중지 (${msg.done}/${msg.total}건 확인 · ${msg.okCount}건 저장됨${sDetail})`
          : errCount > 0
            ? `일부 누락 있음 (${msg.okCount}건 저장${sDetail} · 미제공 ${msg.failCount}건 · 일시오류 ${errCount}건 — 다시 누르면 재시도)${sWarn}`
            : `전체 강의계획서 수집 완료 (${msg.okCount}/${msg.total}건 저장${sDetail} · 미제공 ${msg.failCount}건)${sWarn}`
      });
      return;
    }

    if (msg.type !== 'lectures' || !Array.isArray(msg.rows)) return;
    if (!/^\d{4}$/.test(String(msg.year || ''))) return;
    clearTimeout(waiting);
    const key = `lec:${msg.year}:${msg.term}`;
    const cleanedRows = msg.rows.map(slim).filter((r) => r.n);
    const profCount = cleanedRows.filter((r) => r.p).length;
    const prev = (await safeGet(key))[key];
    if (!isCtxAlive()) return;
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
      if (Object.keys(saveObj).length) await safeSet(saveObj);
      const label = msg.isPersonal ? '내 수강 시간표' : '개설 강의';
      await setStatus({ state: 'ok', message: `${msg.year}년 ${cleanedRows.length}개 ${label}(담당 교수 ${profCount}명 매칭 완료)을 저장했습니다.` });
    } catch {}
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
      if (!isCtxAlive()) return [];
      if (emptyTermSignal === `${year}:${term}`) break;
      const cur = await safeGet(lecKey);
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

  function isFreshSylRecord(rec) {
    if (!rec) return false;
    if (rec.unavailable) return true;
    return Boolean(rec.collectedAt && rec.rates && Number(rec.rates.evalSchemaV || 0) >= 2);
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
      const stored = await safeGet(null);
      if (!isCtxAlive()) return;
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
          if (force || !isFreshSylRecord(stored[sylKey])) grandTotal += 1;
        }
        if (seen.size === 0) emptyTerms.push(tLabel);
      }
      bulkQueueState = { active: true, force, scope, terms, idx: 0, grandTotal, okTerms: [], emptyTerms, totalOk: 0, totalUnavail: 0, totalErr: 0, totalDone: 0, totalEvalOk: 0, totalWeeksOk: 0 };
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
    let stored = await safeGet(null);
    if (!isCtxAlive()) return false;
    let rows = await ensureTermCatalog(year, term, stored, stored['kis:catalogTemplate'] || null, !allowCrossTermFallback);
    stored = await safeGet(null);
    if (!isCtxAlive()) return false;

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
          const fb = await safeSend({ type: 'getFallbackCatalog' });
          if (fb?.ok && Array.isArray(fb.data?.rows) && fb.data.rows.length) {
            rows = fb.data.rows;
            activeYear = year;
            activeTerm = term;
            await safeSet({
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
      if (!force && isFreshSylRecord(stored[sylKey])) continue;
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

    const tpls = await safeGet(['kis:sylMainTemplate', 'kis:sylSubTemplate', 'kis:sylExtraTemplates']);
    if (!isCtxAlive()) return false;
    const mainTpl = tpls['kis:sylMainTemplate'] || null;
    if (!mainTpl && window === window.top) {
      await autoNavigateAndQueryKIS();
    }
    const subTpl = tpls['kis:sylSubTemplate'] || null;
    const extraTpls = tpls['kis:sylExtraTemplates'] || {};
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
      sylSubTemplate: subTpl,
      sylExtraTemplates: extraTpls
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

  function kisFullClick(w, el) {
    if (!el) return;
    try {
      const r = el.getBoundingClientRect();
      const opts = { bubbles: true, cancelable: true, view: w, clientX: Math.round(r.left + r.width / 2), clientY: Math.round(r.top + r.height / 2) };
      el.dispatchEvent(new w.PointerEvent('pointerdown', opts));
      el.dispatchEvent(new w.MouseEvent('mousedown', opts));
      el.dispatchEvent(new w.PointerEvent('pointerup', opts));
      el.dispatchEvent(new w.MouseEvent('mouseup', opts));
      el.dispatchEvent(new w.MouseEvent('click', opts));
      if (typeof el.click === 'function') el.click();
    } catch { try { el.click?.(); } catch {} }
  }

  async function autoNavigateAndQueryKIS() {
    if (window !== window.top) return false;
    let acted = false;
    const menuRe = /강의계획서\s*조회|종합강의시간표\s*조회|수업계획서|강의계획서/;
    const parentRe = /^(?:수업|수업\/성적|학사|학사관리|강의|수강)$/;
    const queryRe = /^조회$/;
    const findVisible = (re) => {
      const wins = [window, ...listSameOriginWindows()];
      for (const w of wins) {
        try {
          const doc = w.document;
          if (!doc) continue;
          const els = [...doc.querySelectorAll('.cl-tree-item, .cl-menu-item, .cl-button, a, button, span, div, li, td')];
          const hit = els.find((el) => {
            const t = String(el.textContent || el.value || '').replace(/\s+/g, ' ').trim();
            if (!t || t.length > 26 || !re.test(t)) return false;
            const r = el.getBoundingClientRect?.();
            return r && r.width > 0 && r.height > 0;
          });
          if (hit) return { w, el: hit };
        } catch {}
      }
      return null;
    };
    let menuHit = findVisible(menuRe);
    if (!menuHit) {
      const pHit = findVisible(parentRe);
      if (pHit) {
        kisFullClick(pHit.w, pHit.el);
        acted = true;
        await new Promise((r) => setTimeout(r, 700));
        menuHit = findVisible(menuRe);
      }
    }
    if (menuHit) {
      kisFullClick(menuHit.w, menuHit.el);
      acted = true;
      await new Promise((r) => setTimeout(r, 1400));
    }
    const queryHit = findVisible(queryRe);
    if (queryHit) {
      kisFullClick(queryHit.w, queryHit.el);
      acted = true;
      await new Promise((r) => setTimeout(r, 900));
    }
    return acted;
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
    if (msg?.type === 'kisPing') {
      const hasPw = Boolean(document.querySelector('input[type="password"]'));
      sendResponse({ ok: !hasPw, loginPage: hasPw });
      return false;
    }
    if (msg?.type === 'kisFetch') {
      (async () => {
        if (window === window.top) await autoNavigateAndQueryKIS();
        requestFetch(true).catch(() => {});
      })();
      sendResponse({ ok: true });
    }
    else if (msg?.type === 'kisFetchAllSyllabi') {
      startBulkSyllabi(!!msg.force, msg.year, msg.term, msg.scope || 'all').catch(() => {});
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
      if (!isCtxAlive()) return;
      try {
        if (!(await globalThis.kkuSettings()).auto) return;
        requestFetch(false);
      } catch {}
    }, 6000);
  }
})();
