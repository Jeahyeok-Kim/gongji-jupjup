// 공지 줍줍 수집기 - 학사정보시스템(kis.kku.ac.kr) 강의 및 시간표 목록 (페이지 안에서 실행)
// 1) 내가 '과목조회' 또는 '수강신청/시간표 조회'를 누를 때 화면이 받는 응답을 옆에서 안전하게 읽습니다.
// 2) 확장이 요청하면 그 조회와 같은 요청을 한 번 보냅니다 (읽기 전용, 로그인 세션 유지).
(() => {
  if (window.__kkuKisHook) return;
  window.__kkuKisHook = true;

  const isSyllabusUrl = (url) => {
    const u = String(url || '');
    return /CourLecturePlan|CourSyllabus|LecPlan|LecturePlan|Syllabus|CourPlan/i.test(u);
  };

  const isLecUrl = (url) => {
    const u = String(url || '');
    return u.includes('CourTotalTimetableInq/find.do') ||
           u.includes('CourTotalTimetableInq') ||
           u.includes('CourLectureAplyInqPop/find.do') ||
           u.includes('CourLectureAplyInq/find.do') ||
           u.includes('CourAplyInqPop/find.do') ||
           u.includes('CourTimeTableInqPop/find.do') ||
           u.includes('CourTimeTable/find.do') ||
           u.includes('CourAply/find.do') ||
           isSyllabusUrl(u) ||
           (u.includes('find.do') && (u.includes('Cour') || u.includes('Lec') || u.includes('TimeTable') || u.includes('Syllabus') || u.includes('Plan') || u.includes('Total')));
  };

  let template = null; // 화면이 마지막으로 보낸 강의 조회 요청 (주소·머리글·본문)
  let catalogTemplate = null; // 종합강의시간표조회(/CourTotalTimetableInq) 등 전체 카탈로그 요청 템플릿
  let sylMainTemplate = null; // 강의계획서 기본정보 요청 템플릿
  let sylSubTemplate = null;  // 강의계획서 주차별 계획 요청 템플릿
  let sylExtraTemplates = {}; // 강의계획서 화면의 추가 .do 템플릿들 (pathname -> { url, headers, body, frameHref })
  const recentDoLogs = [];

  function recordSylTemplate(absUrl, headers, bodyStr, kindHint = '') {
    if (!absUrl || !bodyStr || /load\.do|init\.do|menu\.do|common/i.test(absUrl)) return;
    const tpl = { url: absUrl, headers: { ...(headers || {}) }, body: bodyStr, frameHref: location.href };
    const u = absUrl;
    if (kindHint === 'sub' || /findSub\.do/i.test(u)) {
      sylSubTemplate = tpl;
      post({ type: 'sylTemplate', kind: 'sub', template: tpl });
    } else if (kindHint === 'main' || (/\/find\.do(?:\?|$)/i.test(u) && isSyllabusUrl(u))) {
      sylMainTemplate = tpl;
      post({ type: 'sylTemplate', kind: 'main', template: tpl });
    } else if (isSyllabusUrl(u) && /\.do(?:\?|$)/i.test(u)) {
      let pathKey = u;
      try { pathKey = new URL(u).pathname; } catch {}
      sylExtraTemplates[pathKey] = tpl;
      post({ type: 'sylTemplate', kind: 'extra', key: pathKey, template: tpl });
    }
  }

  function bodyToString(b) {
    if (!b) return '';
    if (typeof b === 'string') return b;
    if (b instanceof URLSearchParams) return b.toString();
    if (typeof FormData !== 'undefined' && b instanceof FormData) {
      const p = new URLSearchParams();
      for (const [k, v] of b.entries()) {
        if (typeof v === 'string') p.append(k, v);
      }
      return p.toString();
    }
    try {
      if (ArrayBuffer.isView(b) || b instanceof ArrayBuffer) {
        return new TextDecoder().decode(b);
      }
    } catch {}
    return String(b);
  }

  function isEvalLikeRow(r) {
    if (!r || typeof r !== 'object') return false;
    const keys = Object.keys(r);
    if (keys.some((k) => /^(?:MEXM_?RATE|FLEXM_?RATE|ATND_?RATE|RPRT_?RATE|PTCP_?RATE|ETC[1-5]_?RATE|EVAL|EVL|GRD_?EV|SCOR_?EV|MID_?RATE|FIN_?RATE|ATND|ATTEND|ASGN|TASK|RATE_MID|RATE_FIN|CAPA|ABLT|ABILITY|TALENT|COMP_?DIV)/i.test(k))) {
      return true;
    }
    const vals = Object.values(r).map((v) => String(v ?? '').trim());
    return vals.some((v) => /^(?:출석률?|중간고사|기말고사|과제물?|수업참여도?|참여도|기타[1-5]?)$/.test(v));
  }

  function looksLikeSyllabusJson(parsed, url = '') {
    if (!parsed || typeof parsed !== 'object') return false;
    if (parsed.DS_SPRF_SBJT_LIST || parsed.DS_WEEKPLAN || parsed.DS_TIME_COUNT) return true;
    const fromSylEndpoint = isSyllabusUrl(url);
    for (const [k, v] of Object.entries(parsed)) {
      if (!Array.isArray(v) || v.length === 0 || !v[0] || typeof v[0] !== 'object') continue;
      const r = v[0];
      if ('LT_DESC' in r || 'LT_PURP' in r || 'RATE_B' in r || 'RATE_E' in r || 'RATE_LT' in r || 'WEEK_NO' in r || 'RULE_MANNR' in r) return true;
      if (isEvalLikeRow(r)) return true;
      if (fromSylEndpoint && /^DS_/i.test(k) && !('TYPL_KOR_NM' in r && v.length >= 20)) return true;
    }
    return false;
  }

  function findSyllabusDatasets(parsed) {
    let main = parsed.DS_SPRF_SBJT_LIST?.[0] || null;
    let weeks = Array.isArray(parsed.DS_WEEKPLAN) ? parsed.DS_WEEKPLAN : null;
    const timeCount = parsed.DS_TIME_COUNT || null;
    const datasets = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (Array.isArray(v)) {
        if (v.length > 0 && v[0] && typeof v[0] === 'object') {
          datasets[k] = v;
          const r = v[0];
          if (!main && ('LT_DESC' in r || 'LT_PURP' in r || 'RATE_B' in r || 'RATE_E' in r || 'RATE_LT' in r || 'RULE_MANNR' in r)) {
            main = r;
          }
          if (!weeks && ('WEEK_NO' in r || 'WEEK' in r || 'LT_CTNT' in r || /WEEK/i.test(k))) {
            weeks = v;
          }
        }
      } else if (v && typeof v === 'object' && /^dm/i.test(k)) {
        datasets[k] = v;
      }
    }
    return { main, weeks, timeCount, datasets };
  }

  function recordDoLog(entry) {
    recentDoLogs.push(entry);
    if (recentDoLogs.length > 8) recentDoLogs.shift();
  }

  function safeReadXhrText(xhr) {
    try {
      const rt = xhr.responseType;
      if (!rt || rt === 'text') return xhr.responseText || '';
      if (rt === 'json') return xhr.response != null ? JSON.stringify(xhr.response) : '';
      if (rt === 'arraybuffer' && xhr.response) return new TextDecoder('utf-8').decode(xhr.response);
    } catch {}
    try {
      return typeof xhr.response === 'string' ? xhr.response : '';
    } catch {}
    return '';
  }

  function readInMemorySyllabusMeta() {
    // eXbuilder6 화면에서 방금 조회된 강의계획서 DataSet 직접 탐색
    try {
      const apps = getAllAppInstances();
      let main = null;
      let weeks = null;
      for (const app of apps) {
        if (!app?.getAllDataControls) continue;
        for (const ctrl of app.getAllDataControls() || []) {
          const rows = extractDsRows(ctrl);
          if (rows && rows.length) {
            const r = rows[0];
            if (!main && ('LT_DESC' in r || 'LT_PURP' in r || 'RATE_B' in r || 'RATE_E' in r || 'RULE_MANNR' in r)) main = r;
            if (!weeks && ('WEEK_NO' in r || 'LT_CTNT' in r)) weeks = rows;
          }
          // DataMap (dmParam 등)
          if (typeof ctrl?.getDatas === 'function') {
            const d = ctrl.getDatas();
            if (d && ('LT_DESC' in d || 'RATE_B' in d || 'CORS_KOR_NM' in d) && !main) main = d;
          }
        }
      }
      return (main || weeks) ? { main, weeks } : null;
    } catch {}
    return null;
  }

  function handleIntercepted(url, headers, bodyStr, text, status) {
    const u = String(url || '');
    let parsed = null;
    try { parsed = JSON.parse(text); } catch {}
    const topKeys = parsed && typeof parsed === 'object' ? Object.keys(parsed).slice(0, 10) : [];
    const ct = Object.entries(headers || {}).find(([k]) => k.toLowerCase() === 'content-type')?.[1] || '';
    if (u.includes('.do') || u.includes('Plan') || u.includes('Syllabus')) {
      recordDoLog({
        url: u.replace(location.origin, ''),
        status,
        ct: ct.split(';')[0],
        body: bodyStr.slice(0, 90),
        keys: topKeys.length ? topKeys : [String(text).replace(/\s+/g, ' ').slice(0, 40)]
      });
      post({ type: 'debugLogs', logs: recentDoLogs.slice(-5) });
    }
    const absUrl = (() => { try { return new URL(u, location.href).href; } catch { return u; } })();
    const isCatalogUrl = /CourTotalTimetableInq|CourLectureAplyInqPop|CourLectureAplyInq/i.test(absUrl);
    const sylHit = parsed && looksLikeSyllabusJson(parsed, absUrl);
    if (sylHit) {
      const ds = findSyllabusDatasets(parsed);
      const kindHint = (ds.weeks && !ds.main) || /findSub\.do/i.test(absUrl)
        ? 'sub'
        : (ds.main && !ds.weeks && !/findSub/i.test(absUrl) ? 'main' : '');
      recordSylTemplate(absUrl, headers, bodyStr, kindHint);
      deliver(text, bodyStr, '', '', absUrl);
      return;
    }
    if (isLecUrl(u)) {
      if (bodyStr && isCatalogUrl && !/load\.do/i.test(u)) {
        catalogTemplate = { url: absUrl, headers: { ...(headers || {}) }, body: bodyStr };
        post({ type: 'catalogTemplate', template: catalogTemplate });
      }
      if (bodyStr && !/Sugang|TimeTable|CourAply(?!InqPop)|load\.do/i.test(u)) {
        template = { url: absUrl, headers: { ...(headers || {}) }, body: bodyStr };
      }
      deliver(text, bodyStr, '', '', absUrl);
    }
  }

  const open = XMLHttpRequest.prototype.open;
  const setHeader = XMLHttpRequest.prototype.setRequestHeader;
  const send = XMLHttpRequest.prototype.send;

  XMLHttpRequest.prototype.open = function (method, url) {
    this.__kkuUrl = String(url);
    this.__kkuHeaders = {};
    return open.apply(this, arguments);
  };

  XMLHttpRequest.prototype.setRequestHeader = function (k, v) {
    if (this.__kkuHeaders) this.__kkuHeaders[k] = v;
    return setHeader.apply(this, arguments);
  };

  XMLHttpRequest.prototype.send = function (body) {
    const u = String(this.__kkuUrl || '');
    const absU = (() => { try { return new URL(u, location.href).href; } catch { return u; } })();
    const bodyStr = bodyToString(body);
    if (isLecUrl(u) && bodyStr) {
      if (isSyllabusUrl(u)) {
        recordSylTemplate(absU, this.__kkuHeaders, bodyStr);
      } else if (/CourTotalTimetableInq|CourLectureAplyInqPop|CourLectureAplyInq/i.test(u) && !/load\.do/i.test(u)) {
        catalogTemplate = { url: absU, headers: { ...this.__kkuHeaders }, body: bodyStr };
        template = catalogTemplate;
        post({ type: 'catalogTemplate', template: catalogTemplate });
      } else if (!/load\.do/i.test(u)) {
        template = { url: absU, headers: { ...this.__kkuHeaders }, body: bodyStr };
      }
    }
    this.addEventListener('load', () => {
      try {
        const respText = safeReadXhrText(this);
        handleIntercepted(u, this.__kkuHeaders, bodyStr, respText, this.status);
      } catch {
        /* 화면 동작에는 영향이 없게 무시 */
      }
    });
    return send.apply(this, arguments);
  };

  // window.fetch 도 함께 감시 (페이지가 fetch 를 쓰는 경우 대응, 내부 수집기 호출은 제외)
  if (typeof window.fetch === 'function') {
    const origFetch = window.fetch;
    window.__kkuRawFetch = origFetch;
    window.fetch = async function (input, init) {
      const res = await origFetch.apply(this, arguments);
      try {
        if (init?.__kkuInternal) return res;
        const u = typeof input === 'string' ? input : (input?.url || '');
        if (u.includes('.do') || isLecUrl(u)) {
          const clone = res.clone();
          const text = await clone.text().catch(() => '');
          const bodyStr = bodyToString(init?.body);
          const hdrs = (init?.headers && !(init.headers instanceof Headers)) ? { ...init.headers } : {};
          handleIntercepted(u, hdrs, bodyStr, text, res.status);
        }
      } catch {}
      return res;
    };
  }

  const post = (data) => {
    const payload = { source: 'kku-collector', ...data };
    window.postMessage(payload, location.origin);
    try {
      if (window.top && window.top !== window) window.top.postMessage(payload, location.origin);
    } catch {}
  };

  function extractYearTermFromBody(body) {
    let year = '';
    let term = '';
    let sbjtId = '';
    try {
      const scanObj = (o) => {
        if (!o || typeof o !== 'object') return;
        for (const [k, v] of Object.entries(o)) {
          if (v && typeof v === 'object') { scanObj(v); continue; }
          const sv = String(v ?? '').trim();
          const role = matchSylFieldRole(k);
          if (role === 'year' && /^\d{4}$/.test(sv) && !year) year = sv;
          else if (role === 'term' && sv && !term) term = sv;
          else if (role === 'sbjtId' && sv && !sbjtId) sbjtId = sv;
        }
      };
      const raw = String(body || '').trim();
      if (raw.startsWith('{') || raw.startsWith('[')) {
        scanObj(JSON.parse(raw));
        return { year, term, sbjtId };
      }
      const params = new URLSearchParams(raw);
      for (const [k, v] of params.entries()) {
        const sv = String(v || '').trim();
        if (sv.startsWith('{') || sv.startsWith('[')) {
          try { scanObj(JSON.parse(sv)); } catch {}
        } else {
          const role = matchSylFieldRole(k);
          if (role === 'year' && /^\d{4}$/.test(sv) && !year) year = sv;
          else if (role === 'term' && sv && !term) term = sv;
          else if (role === 'sbjtId' && sv && !sbjtId) sbjtId = sv;
        }
      }
    } catch {}
    return { year, term, sbjtId };
  }

  function deliver(text, body, forcedYear = '', forcedTerm = '', sourceUrl = '') {
    if (!text || typeof text !== 'string') return;

    let parsed = null;
    try {
      parsed = JSON.parse(text);
    } catch {
      return;
    }

    if (parsed.ERRMSGINFO?.ERRMSG) {
      throw new Error(parsed.ERRMSGINFO.ERRMSG || '학교 시스템 오류');
    }

    // 1) 강의계획서 상세 (기본정보/평가 · 성적평가방법 · 주별 계획 · 역량)
    if (looksLikeSyllabusJson(parsed, sourceUrl)) {
      const ds = findSyllabusDatasets(parsed);
      const meta = extractYearTermFromBody(body);
      const safeYr = /^\d{4}$/.test(String(forcedYear || '')) ? String(forcedYear)
        : (/^\d{4}$/.test(String(meta.year || '')) ? String(meta.year)
        : (/^\d{4}$/.test(String(ds.main?.LT_YY || '')) ? String(ds.main.LT_YY) : ''));
      const safeSm = /^B0101[1-4]$/.test(String(forcedTerm || '')) ? String(forcedTerm)
        : (/^B0101[1-4]$/.test(String(meta.term || '')) ? String(meta.term)
        : (/^B0101[1-4]$/.test(String(ds.main?.LT_SHTM || '')) ? String(ds.main.LT_SHTM) : ''));
      post({
        type: 'syllabus',
        year: safeYr,
        term: safeSm,
        sbjtId: meta.sbjtId || ds.main?.SBJT_ID || '',
        main: ds.main,
        weeks: ds.weeks,
        timeCount: ds.timeCount,
        datasets: ds.datasets
      });
      return;
    }

    // 2) KIS 강의 목록 키들 (종합강의시간표, 전체 개설 과목 또는 개인 수강신청 목록)
    // 하드코딩된 키 외에 응답 내 모든 배열 중 강의 필드를 가진 가장 큰 배열을 선택
    const isLecRow = (r) => r && typeof r === 'object' && (r.CORS_KOR_NM || r.TYPL_KOR_NM || r.SBJT_NM || r.CORS_NM || r.HAKSU_ID || r.LT_DAY_TIME || r.ROOM_NM);
    let rows = parsed.DS_SUSTTIMETABLE || parsed.DS_LECTUREINFO || parsed.DS_SUGANGINFO || parsed.DS_TIMETABLE || parsed.DS_COUR_APLY || parsed.DS_LIST;
    let bestKey = '';
    for (const [k, v] of Object.entries(parsed)) {
      if (Array.isArray(v) && v.length > 0 && v.some(isLecRow)) {
        if (!Array.isArray(rows) || v.length > rows.length) {
          rows = v;
          bestKey = k;
        }
      }
    }
    if (!Array.isArray(rows) || rows.length === 0) return;

    const meta = extractYearTermFromBody(body);
    let year = forcedYear || meta.year || '';
    let term = forcedTerm || meta.term || '';
    if (!year) year = String(rows[0].LT_YY || rows[0].OPEN_YY || rows[0].YY || '2026');
    if (!term) term = String(rows[0].LT_SHTM || rows[0].OPEN_SHTM || rows[0].SHTM || 'B01012');

    const isPersonal = Boolean(
      (bestKey ? /SUGANG|TIMETABLE|COUR_APLY/i.test(bestKey) && !/SUST/i.test(bestKey) : false) ||
      (!bestKey && (parsed.DS_SUGANGINFO || parsed.DS_TIMETABLE || parsed.DS_COUR_APLY))
    );

    post({
      type: 'lectures',
      year,
      term,
      rows,
      isPersonal
    });
  }

  // eXbuilder6 DataMap 형식으로 종합강의시간표 요청 (1474개 전 과목 + 담당교수)
  function totalTimetableBody(year, term) {
    const p = new URLSearchParams();
    p.set('dmParam', JSON.stringify({
      ltYy: year,
      ltShtm: term,
      openSust: '',
      pobtDiv: '',
      sbjtId: '',
      corsKorNm: '',
      sprfNo: '',
      argDeptFg: '수강',
      arglangNm: ''
    }));
    return p.toString();
  }

  // eXbuilder6 Submission(@d1#) 파라미터 형식 폴백 (종합강의시간표조회)
  function totalTimetableExBody(year, term) {
    return new URLSearchParams({
      '@d1#ltYy': year,
      '@d1#ltShtm': term,
      '@d1#openSust': '',
      '@d1#pobtDiv': '',
      '@d1#sbjtId': '',
      '@d1#corsKorNm': '',
      '@d1#sprfNo': '',
      '@d1#argDeptFg': '수강',
      '@d#': '@d1#',
      '@d1#': 'dmParam'
    }).toString();
  }

  // eXbuilder6 DataMap 형식으로 전체 과목 요청 (LTPROF 포함)
  function defaultBody(year, term) {
    const p = new URLSearchParams();
    p.set('dmParam', JSON.stringify({
      basiYy: '',
      curDate: '',
      ltYy: year,
      ltShtm: term,
      sbjtId: '',
      haksuId: '',
      campFg: '1'
    }));
    return p.toString();
  }

  // eXbuilder6 메모리 인스턴스 (MDI 탭 및 임베디드 앱 포함) 전수 순회
  function getAllAppInstances() {
    const res = new Set();
    function traverseApp(app) {
      if (!app || res.has(app)) return;
      res.add(app);
      if (app.getEmbeddedAppInstances) {
        try {
          const emb = app.getEmbeddedAppInstances();
          if (Array.isArray(emb)) emb.forEach(traverseApp);
        } catch {}
      }
      if (app.getAllRecursiveChildren) {
        try {
          const children = app.getAllRecursiveChildren();
          for (const c of children) {
            if (c && c.getEmbeddedAppInstance) {
              const sub = c.getEmbeddedAppInstance();
              if (sub) traverseApp(sub);
            }
          }
        } catch {}
      }
    }
    try {
      if (window.cpr && window.cpr.core && window.cpr.core.Platform) {
        const platform = window.cpr.core.Platform.INSTANCE;
        const collect = (list) => {
          if (!list) return;
          if (Array.isArray(list)) list.forEach(traverseApp);
          else if (list instanceof Set || list instanceof Map) list.forEach((v) => traverseApp(v));
          else if (typeof list === 'object') Object.values(list).forEach(traverseApp);
        };
        if (platform.getAllRunningAppInstances) collect(platform.getAllRunningAppInstances());
        if (platform.getMountedAppInstances) collect(platform.getMountedAppInstances());
        if (platform._appInstances) collect(platform._appInstances);
      }
    } catch {}
    return Array.from(res);
  }

  function extractDsRows(ds) {
    if (!ds) return null;
    try {
      const cnt = typeof ds.getRowCount === 'function' ? ds.getRowCount() : 0;
      if (cnt > 0) {
        if (typeof ds.getRowDataRanged === 'function') {
          const data = ds.getRowDataRanged(0, cnt - 1);
          if (Array.isArray(data) && data.length > 0) return data;
        }
        if (typeof ds.getRowData === 'function') {
          const out = [];
          for (let i = 0; i < cnt; i++) {
            const r = ds.getRowData(i);
            if (r) out.push(r);
          }
          if (out.length > 0) return out;
        }
      }
      if (typeof ds.getRowDataRanged === 'function') {
        const data = ds.getRowDataRanged();
        if (Array.isArray(data) && data.length > 0) return data;
      }
    } catch {}
    return null;
  }

  // eXbuilder6 메모리 인스턴스에서 이미 로드된 DataSet 직접 조회 (가장 큰 전체 강의 목록 우선)
  function getInMemoryRows() {
    let bestRows = null;
    const isLecRow = (r) => r && (r.CORS_KOR_NM || r.TYPL_KOR_NM || r.SBJT_NM || r.HAKSU_ID || r.ROOM_NM || r.LT_DAY_TIME);
    const consider = (data) => {
      if (Array.isArray(data) && data.length > 0 && data.some(isLecRow)) {
        if (!bestRows || data.length > bestRows.length) {
          bestRows = data;
        }
      }
    };
    try {
      const apps = getAllAppInstances();
      for (const app of apps) {
        if (!app) continue;
        // 1. 모든 데이터 컨트롤 전수 조사
        if (app.getAllDataControls) {
          try {
            const controls = app.getAllDataControls();
            if (Array.isArray(controls)) {
              for (const ctrl of controls) consider(extractDsRows(ctrl));
            }
          } catch {}
        }
        // 2. 알려진 DataSet ID 직접 조회
        const knownKeys = [
          'DS_SUSTTIMETABLE', 'dsSustTimeTable', 'dsSustTimetable', 'dsCourTotalTimetableInq',
          'DS_LECTUREINFO', 'dsLectureInfo', 'DS_TIMETABLE', 'dsTimetable', 'DS_LIST', 'dsList',
          'dsMain', 'DS_MAIN', 'dsGrid', 'DS_GRID', 'DS_SUGANGINFO', 'dsSugangInfo'
        ];
        if (app.lookup) {
          for (const k of knownKeys) {
            consider(extractDsRows(app.lookup(k)));
          }
        }
      }
    } catch {}
    return bestRows;
  }

  // eXbuilder6 화면 Grid DOM 파싱 (최후의 보루 폴백: KIS 종합강의시간표 및 개설과목 테이블 파싱)
  function getDomRows() {
    try {
      const rows = document.querySelectorAll('.cl-grid-row, .cl-row, .cl-grid-detail-row, div[class*="grid-row"], .cl-grid-body tr, table.grid-table tr, .cl-grid tr, table tr');
      if (!rows || rows.length < 3) return null;
      const parsed = [];
      rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('.cl-grid-cell, .cl-cell, td, th, div[class*="cell"]')).map(td => td.textContent.trim()).filter(Boolean);
        if (cells.length >= 6) {
          // 학수번호 (예: BKSA01709, NDGE14570)
          const haksu = cells.find(c => /^[A-Z0-9]{7,10}$/.test(c)) || '';
          // 교과목명 (숫자나 이수구분, 학수번호가 아닌 2자 이상 명칭)
          const name = cells.find((c, idx) => idx >= 2 && c.length >= 2 && !/^\d+(\.\d+)?$/.test(c) && !/^[A-Z0-9]{7,10}$/.test(c) && !/^(전선|전필|일선|교양|기초|심화|소양|자선|교직)/.test(c)) || '';
          if (name && name !== '교과목명' && name !== '과목명') {
            const roomCandidate = cells.find(c => /(관|호|실|연구동|학군단|스타디움|체육관|\d{3,4})/.test(c)) || '';
            const timeCandidate = cells.find(c => /(월|화|수|목|금|토)\d{4}/.test(c)) || '';
            const profCandidate = cells.find((c, idx) => idx >= 5 && /^[가-힣]{2,4}$/.test(c) && !/^(전선|전필|일선|기초|심화|소양|학부|전공|교양)/.test(c)) || '';
            const deptCandidate = cells.find(c => /(과|학부|전공|GLOCAL)/.test(c)) || '';
            const creditCandidate = cells.find(c => /^\d(\.0)?$/.test(c)) || '2';
            parsed.push({
              TYPL_KOR_NM: name,
              CORS_KOR_NM: name,
              HAKSU_ID: haksu,
              ROOM_NM: roomCandidate,
              LT_DAY_TIME: timeCandidate,
              KOR_NM: profCandidate,
              OPEN_SUST_NM: deptCandidate,
              PNT: Number(creditCandidate) || 2
            });
          }
        }
      });
      return parsed.length >= 2 ? parsed : null;
    } catch {}
    return null;
  }

  async function fetchLectures(year, term, catalogOnly = false) {
    // 1. 이미 화면(종합강의시간표조회) 메모리에 요청 학기와 '명시적으로' 일치하는 전체(100건 이상) 데이터셋이 있을 때만 사용
    const inMem = getInMemoryRows();
    const memY = String(inMem?.[0]?.LT_YY || inMem?.[0]?.OPEN_YY || inMem?.[0]?.YY || '');
    const memT = String(inMem?.[0]?.LT_SHTM || inMem?.[0]?.OPEN_SHTM || inMem?.[0]?.SHTM || '');
    const inMemMatches = inMem && inMem.length >= 100 && inMem.some((r) => r.SBJT_ID) &&
      memY === year && memT === term;
    if (inMemMatches) {
      post({ type: 'lectures', year, term, rows: inMem, isPersonal: false });
      return;
    }

    // 2. 종합강의시간표조회(CourTotalTimetableInq) 전체 카탈로그 엔드포인트 우선 호출
    const endpoints = [];
    const activeCatTpl = catalogTemplate || (template && /CourTotalTimetableInq|CourLectureAplyInqPop|CourLectureAplyInq/i.test(template.url) ? template : null);
    if (activeCatTpl) {
      const catBody = buildSylBody(year, term, '', null, activeCatTpl);
      endpoints.push({ url: activeCatTpl.url, body: catalogOnly ? catBody : (activeCatTpl.body || catBody), headers: activeCatTpl.headers });
    }
    endpoints.push(
      { url: '/CourTotalTimetableInq/find.do', body: totalTimetableBody(year, term), headers: {} },
      { url: '/CourTotalTimetableInq/find.do', body: totalTimetableExBody(year, term), headers: {} },
      { url: 'CourTotalTimetableInq/find.do', body: totalTimetableBody(year, term), headers: {} },
      { url: '/kis/CourTotalTimetableInq/find.do', body: totalTimetableBody(year, term), headers: {} },
      { url: '/CourLectureAplyInqPop/find.do', body: defaultBody(year, term), headers: {} },
      { url: 'CourLectureAplyInqPop/find.do', body: defaultBody(year, term), headers: {} }
    );
    if (template && template !== activeCatTpl && !/Sugang|TimeTable|CourAply(?!InqPop)/i.test(template.url)) {
      const patBody = buildSylBody(year, term, '', null, template);
      const epTpl = { url: template.url, body: catalogOnly ? patBody : template.body, headers: template.headers };
      if (catalogOnly) endpoints.push(epTpl);
      else endpoints.unshift(epTpl);
    }

    let success = false;
    let sawValidEmpty = false;
    for (const ep of endpoints) {
      try {
        const targetUrl = new URL(ep.url, location.href).href;
        const doFetch = window.__kkuRawFetch || window.fetch;
        const reqOpts = {
          method: 'POST', credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest',
            ...(ep.headers || {})
          },
          body: ep.body,
          __kkuInternal: true
        };
        if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) reqOpts.signal = AbortSignal.timeout(12000);
        const res = await doFetch(targetUrl, reqOpts);
        const text = await res.text();
        if (text && (text.includes('"DS_') || text.includes('"CORS_KOR_NM"') || text.includes('"TYPL_KOR_NM"') || text.includes('"HAKSU_ID"'))) {
          const parsedCheck = parseJsonSafe(text);
          const arrList = parsedCheck ? Object.values(parsedCheck).filter((v) => Array.isArray(v) && v.length > 0) : [];
          if (arrList.length > 0) {
            const firstRow = arrList[0][0] || {};
            const rY = String(firstRow.LT_YY || firstRow.OPEN_YY || firstRow.SCHL_YY || firstRow.YY || '').trim();
            const rT = String(firstRow.LT_SHTM || firstRow.OPEN_SHTM || firstRow.SHTM || '').trim();
            if (rY && /^\d{4}$/.test(rY) && rY !== year) continue;
            if (rT && rT !== term) continue;
            deliver(text, ep.body, year, term);
            success = true;
            break;
          }
          if (parsedCheck) sawValidEmpty = true;
        }
      } catch (err) {
        // try next endpoint
      }
    }
    if (!success) {
      if (catalogOnly && sawValidEmpty) {
        post({ type: 'lecturesEmpty', year, term });
        return;
      }
      if (!catalogOnly) {
        // 3. API 호출이 모두 실패했을 때만 소규모 메모리 DataSet 또는 화면 DOM 폴백 사용
        if (inMem && inMem.length) {
          post({ type: 'lectures', year, term, rows: inMem, isPersonal: false });
          return;
        }
        const lateDom = getDomRows();
        if (lateDom && lateDom.length) {
          post({ type: 'lectures', year, term, rows: lateDom, isPersonal: false });
          return;
        }
      }
      if (catalogOnly) {
        post({ type: 'lecturesEmpty', year, term });
        return;
      }
      throw new Error('강의 목록이 비어 있습니다. KIS 종합강의시간표 화면에서 [조회] 버튼을 한 번 눌러주시면 자동으로 감지되어 수집됩니다.');
    }
  }

  function parseJsonSafe(text) {
    if (!text || typeof text !== 'string') return null;
    try {
      const p = JSON.parse(text);
      if (p?.ERRMSGINFO?.ERRMSG) return null;
      return p;
    } catch {
      return null;
    }
  }

  function extractErrMsg(text) {
    if (!text || typeof text !== 'string') return '';
    try {
      const p = JSON.parse(text);
      return String(p?.ERRMSGINFO?.ERRMSG || '').replace(/\s+/g, ' ').trim();
    } catch {
      if (/<html/i.test(text) && /login|로그인|권한/i.test(text)) return '로그인 또는 권한 페이지 응답';
      return '';
    }
  }

  let resolvedMainUrl = null;
  let resolvedSubUrl = null;

  function matchSylFieldRole(key) {
    const bare = String(key || '').includes('#') ? String(key).split('#').pop() : String(key || '');
    if (/^(?:arg_?|str_?)?(?:lt|open|schl|basi|lect|cour)?_?(?:yy|year)$/i.test(bare)) return 'year';
    if (/^(?:arg_?|str_?)?(?:lt|open|schl|basi|lect|cour)?_?(?:shtm|term)(?:_?(?:cd|fg|div))?$/i.test(bare)) return 'term';
    if (/^(?:arg_?|str_?)?(?:lt_?)?sbjt_?(?:id|no|cd)$/i.test(bare)) return 'sbjtId';
    if (/^(?:arg_?|str_?)?haksu_?id$/i.test(bare)) return 'haksuId';
    if (/^(?:arg_?|str_?)?(?:rpst_?)?sprf_?no$/i.test(bare)) return 'sprfNo';
    if (/^(?:arg_?|str_?)?(?:bunban|clss_?no)$/i.test(bare)) return 'bunban';
    return null;
  }

  function resolveFieldVal(role, year, term, sbjtId, tObj) {
    if (role === 'year') return year;
    if (role === 'term') return term;
    if (role === 'sbjtId') return sbjtId;
    if (role === 'haksuId' && tObj.h) return tObj.h;
    if (role === 'sprfNo' && tObj.sprfNo) return String(tObj.sprfNo);
    if (role === 'bunban' && tObj.s) return String(tObj.s);
    return null;
  }

  function patchSylFields(obj, year, term, sbjtId, tObj) {
    if (!obj || typeof obj !== 'object') return false;
    let changed = false;
    if (Array.isArray(obj)) {
      for (const item of obj) {
        if (patchSylFields(item, year, term, sbjtId, tObj)) changed = true;
      }
      return changed;
    }
    for (const k of Object.keys(obj)) {
      const v = obj[k];
      if (v && typeof v === 'object') {
        if (patchSylFields(v, year, term, sbjtId, tObj)) changed = true;
      } else {
        const next = resolveFieldVal(matchSylFieldRole(k), year, term, sbjtId, tObj);
        if (next != null) { obj[k] = next; changed = true; }
      }
    }
    return changed;
  }

  function buildSylBody(year, term, sbjtId, target, tpl) {
    const tObj = typeof target === 'object' && target ? target : {};
    const rawBody = String(tpl?.body || '').trim();
    if (rawBody) {
      if (rawBody.startsWith('{') || rawBody.startsWith('[')) {
        try {
          const parsed = JSON.parse(rawBody);
          if (patchSylFields(parsed, year, term, sbjtId, tObj)) {
            return JSON.stringify(parsed);
          }
        } catch {}
      }
      try {
        const params = new URLSearchParams(rawBody);
        let touched = false;
        for (const [k, v] of Array.from(params.entries())) {
          const trimmed = String(v || '').trim();
          if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
            try {
              const nested = JSON.parse(trimmed);
              if (patchSylFields(nested, year, term, sbjtId, tObj)) {
                params.set(k, JSON.stringify(nested));
                touched = true;
              }
            } catch {}
          } else {
            const next = resolveFieldVal(matchSylFieldRole(k), year, term, sbjtId, tObj);
            if (next != null) { params.set(k, next); touched = true; }
          }
        }
        if (touched) return params.toString();
      } catch {}
    }
    return new URLSearchParams({
      _AUTH_MENU_KEY: '1130308',
      '@d1#argLtYy': year,
      '@d1#argLtShtm': term,
      '@d1#argSbjtId': sbjtId,
      '@d#': '@d1#',
      '@d1#': 'dmParam'
    }).toString();
  }

  let lastMainDiag = '';
  let lastSubDiag = '';

  function buildHeaders(extraHeaders) {
    const out = {
      'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
      'X-Requested-With': 'XMLHttpRequest'
    };
    for (const [k, v] of Object.entries(extraHeaders || {})) {
      const low = k.toLowerCase();
      for (const exist of Object.keys(out)) {
        if (exist.toLowerCase() === low) delete out[exist];
      }
      out[k] = v;
    }
    return out;
  }

  function hasEvalDataset(datasets) {
    if (!datasets || typeof datasets !== 'object') return false;
    const hasColNum = (r) => ['MEXM_RATE', 'FLEXM_RATE', 'ATND_RATE', 'RPRT_RATE', 'PTCP_RATE', 'ETC1_RATE', 'MID_RATE', 'FIN_RATE']
      .some((k) => r[k] !== null && r[k] !== undefined && String(r[k]).trim() !== '');
    for (const [k, rows] of Object.entries(datasets)) {
      if (!Array.isArray(rows) || rows.length === 0) continue;
      if (/^DS_LECTUREOPEN$/i.test(k) && rows.some((r) => r && typeof r === 'object' && hasColNum(r))) return true;
      if (!/^DS_COURPLANABLT/i.test(k) && rows.some(isEvalLikeRow)) return true;
    }
    return false;
  }

  function buildDmParamSylBody(year, term, sbjtId, target) {
    const tObj = typeof target === 'object' && target ? target : {};
    const p = new URLSearchParams();
    p.set('dmParam', JSON.stringify({
      ltYy: year,
      ltShtm: term,
      sbjtId,
      haksuId: tObj.h || '',
      sprfNo: tObj.sprfNo ? String(tObj.sprfNo) : '',
      bunban: tObj.s ? String(tObj.s) : '',
      argLtYy: year,
      argLtShtm: term,
      argSbjtId: sbjtId
    }));
    return p.toString();
  }

  function deriveSubTemplateFromMain(tpl) {
    if (!tpl?.url) return null;
    try {
      const subUrl = tpl.url.replace(/\/find\.do(?=\?|$)/i, '/findSub.do');
      if (subUrl === tpl.url) return null;
      return { ...tpl, url: subUrl };
    } catch {
      return null;
    }
  }

  function discoverPlanSubmissionsFromMemory() {
    try {
      const apps = getAllAppInstances();
      const found = [];
      for (const app of apps) {
        if (!app) continue;
        const ctrls = typeof app.getAllDataControls === 'function' ? (app.getAllDataControls() || []) : [];
        for (const ctrl of ctrls) {
          const act = String(ctrl?.action || ctrl?._action || '');
          if (act && isSyllabusUrl(act) && /\.do(?:\?|$)/i.test(act) && !/load\.do|init\.do/i.test(act)) {
            found.push(act);
          }
        }
      }
      return Array.from(new Set(found));
    } catch {
      return [];
    }
  }

  let probedExtraEndpoints = false;
  let resolvedSubBodyMode = ''; // '' | 'ex' | 'dm'

  async function postWithCandidates(cachedUrl, candidates, headers, bodyStr) {
    const list = cachedUrl ? [cachedUrl, ...candidates.filter((u) => u !== cachedUrl)] : candidates;
    const diags = [];
    let lastErrMsg = '';
    let isAuthErr = false;
    const doFetch = window.__kkuRawFetch || window.fetch;
    for (const raw of list) {
      try {
        const targetUrl = new URL(raw, location.href).href;
        const reqOpts = {
          method: 'POST',
          credentials: 'same-origin',
          headers: buildHeaders(headers),
          body: bodyStr,
          __kkuInternal: true
        };
        if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
          reqOpts.signal = AbortSignal.timeout(12000);
        }
        const res = await doFetch(targetUrl, reqOpts);
        const text = await res.text();
        if (!res.ok) {
          diags.push(`${raw}:${res.status}`);
          continue;
        }
        const parsed = parseJsonSafe(text);
        if (parsed && looksLikeSyllabusJson(parsed, targetUrl)) {
          return { url: raw, parsed, errMsg: '', isAuthErr: false, diag: '' };
        }
        const errMsg = extractErrMsg(text);
        if (errMsg) {
          lastErrMsg = errMsg;
          if (/접근권한|로그인|세션|AUTH/i.test(errMsg)) isAuthErr = true;
        }
        const preview = parsed ? Object.keys(parsed).slice(0, 4).join(',') : text.replace(/\s+/g, ' ').slice(0, 45);
        diags.push(`${raw}=>[${preview}]`);
      } catch (err) {
        diags.push(`${raw}:ERR(${err?.message || err})`);
      }
    }
    return { url: null, parsed: null, errMsg: lastErrMsg, isAuthErr, diag: diags.join(' | ') };
  }

  async function fetchOneSyllabus(year, term, target, allowProbeExtra = false) {
    const sbjtId = typeof target === 'string' ? target : String(target?.id || target?.sbjtId || '');
    const mainBodyStr = buildSylBody(year, term, sbjtId, target, sylMainTemplate);
    const derivedSub = sylSubTemplate || deriveSubTemplateFromMain(sylMainTemplate);
    const subBodyEx = buildSylBody(year, term, sbjtId, target, derivedSub);
    const subBodyDm = buildDmParamSylBody(year, term, sbjtId, target);
    const subBodyStr = resolvedSubBodyMode === 'dm' ? subBodyDm : subBodyEx;

    const mainCandidates = [
      ...(sylMainTemplate ? [sylMainTemplate.url] : []),
      'CourLecturePlanInqNewGlocal/find.do',
      '/CourLecturePlanInqNewGlocal/find.do',
      '/kis/CourLecturePlanInqNewGlocal/find.do'
    ];
    const subCandidates = [
      ...(derivedSub ? [derivedSub.url] : []),
      'CourLecturePlanInqNewGlocal/findSub.do',
      '/CourLecturePlanInqNewGlocal/findSub.do',
      '/kis/CourLecturePlanInqNewGlocal/findSub.do'
    ];

    const extraTpls = Object.entries(sylExtraTemplates || {});
    const [rMain, rSub0, ...rExtras] = await Promise.all([
      postWithCandidates(resolvedMainUrl, mainCandidates, sylMainTemplate?.headers, mainBodyStr),
      postWithCandidates(resolvedSubUrl, subCandidates, derivedSub?.headers || sylMainTemplate?.headers, subBodyStr),
      ...extraTpls.map(([, tpl]) =>
        postWithCandidates(tpl.url, [tpl.url], tpl.headers || sylMainTemplate?.headers, buildSylBody(year, term, sbjtId, target, tpl))
      )
    ]);
    let rSub = rSub0;

    if (rMain?.url) resolvedMainUrl = rMain.url;
    else if (rMain?.diag) lastMainDiag = rMain.diag;

    let dsM = rMain?.parsed ? findSyllabusDatasets(rMain.parsed) : { datasets: {} };
    // findSub.do 가 기본 바디로 실패했고 아직 확정 모드가 없으면 dmParam 바디로 1회 추가 시도
    if (!rSub?.parsed && !resolvedSubBodyMode && !sylSubTemplate) {
      const targetEnriched = dsM.main
        ? { ...(typeof target === 'object' ? target : {}), sprfNo: dsM.main.SPRF_NO || dsM.main.RPST_SPRF_NO || target?.sprfNo, h: dsM.main.HAKSU_ID || target?.h }
        : target;
      const altBodyDm = buildDmParamSylBody(year, term, sbjtId, targetEnriched);
      const rSubDm = await postWithCandidates(resolvedSubUrl, subCandidates, derivedSub?.headers || sylMainTemplate?.headers, altBodyDm);
      if (rSubDm?.parsed) {
        rSub = rSubDm;
        resolvedSubBodyMode = 'dm';
      }
    }
    if (rSub?.url) {
      resolvedSubUrl = rSub.url;
      if (!resolvedSubBodyMode) resolvedSubBodyMode = 'ex';
    } else if (rSub?.diag) {
      lastSubDiag = rSub.diag;
    }

    const dsS = rSub?.parsed ? findSyllabusDatasets(rSub.parsed) : { datasets: {} };
    let datasets = { ...(dsM.datasets || {}), ...(dsS.datasets || {}) };
    for (const rEx of rExtras) {
      if (rEx?.parsed) {
        const dsE = findSyllabusDatasets(rEx.parsed);
        datasets = { ...datasets, ...(dsE.datasets || {}) };
      }
    }

    // 첫 과목 조회 시 아직 성적평가/역량 데이터셋이 없으면 메모리 Submission 및 후보 엔드포인트 1회 자동 탐색
    if (allowProbeExtra && !probedExtraEndpoints && !hasEvalDataset(datasets)) {
      probedExtraEndpoints = true;
      const baseDir = (() => {
        try {
          const refU = resolvedMainUrl || sylMainTemplate?.url || '/CourLecturePlanInqNewGlocal/find.do';
          return refU.replace(/\/[^/]+$/, '');
        } catch { return '/CourLecturePlanInqNewGlocal'; }
      })();
      const memUrls = discoverPlanSubmissionsFromMemory();
      const probeUrls = Array.from(new Set([
        ...memUrls,
        `${baseDir}/findEval.do`,
        `${baseDir}/findGrdEval.do`,
        `${baseDir}/findScore.do`,
        `${baseDir}/findRate.do`,
        `${baseDir}/findSub2.do`,
        `${baseDir}/findSubList.do`,
        `${baseDir}/findPlanSub.do`
      ])).filter((u) => !/\/find(?:Sub)?\.do(?:\?|$)/i.test(u) && !(u in sylExtraTemplates));
      const enrichedTarget = dsM.main
        ? { ...(typeof target === 'object' ? target : {}), sprfNo: dsM.main.SPRF_NO || dsM.main.RPST_SPRF_NO || target?.sprfNo, h: dsM.main.HAKSU_ID || target?.h }
        : target;
      const probeBodies = [
        buildSylBody(year, term, sbjtId, enrichedTarget, sylSubTemplate || sylMainTemplate),
        buildDmParamSylBody(year, term, sbjtId, enrichedTarget)
      ];
      for (const pUrl of probeUrls) {
        for (const pBody of probeBodies) {
          const rProbe = await postWithCandidates(pUrl, [pUrl], sylMainTemplate?.headers, pBody);
          if (rProbe?.parsed) {
            const dsP = findSyllabusDatasets(rProbe.parsed);
            if (Object.keys(dsP.datasets || {}).length > 0) {
              datasets = { ...datasets, ...dsP.datasets };
              recordSylTemplate(new URL(pUrl, location.href).href, sylMainTemplate?.headers, pBody, 'extra');
              break;
            }
          }
        }
      }
    }

    const main = dsM.main || dsS.main || null;
    const weeks = dsS.weeks || dsM.weeks || [];
    const timeCount = dsM.timeCount || dsS.timeCount || null;

    if (!main && (!Array.isArray(weeks) || weeks.length === 0) && Object.keys(datasets).length === 0) {
      // 메인 조회가 오류 없이 정상 구조로 응답했는데 비어 있을 때만 'KIS 미제공' 확정
      if (rMain?.parsed && !rMain.errMsg) {
        return { year, term, sbjtId, unavailable: true, main: null, weeks: [], datasets: {} };
      }
      return {
        year,
        term,
        sbjtId,
        transientError: true,
        isAuthErr: Boolean(rMain?.isAuthErr || rSub?.isAuthErr),
        errMsg: rMain?.errMsg || rSub?.errMsg || ''
      };
    }
    return { year, term, sbjtId, main, weeks, timeCount, datasets };
  }

  async function fetchSyllabus(year, term, sbjtId) {
    const bundle = await fetchOneSyllabus(year, term, sbjtId, true);
    if (bundle && !bundle.transientError) {
      post({ type: 'syllabus', ...bundle });
    }
  }

  let sylAbort = false;
  let sylRunning = false;

  async function fetchAllSyllabi(year, term, targets) {
    if (sylRunning) return;
    sylRunning = true;
    sylAbort = false;
    const total = Array.isArray(targets) ? targets.length : 0;
    const activeTerm = term;
    let done = 0;
    let okCount = 0;
    let failCount = 0;
    let errCount = 0;
    let evalOkCount = 0;
    let weeksOkCount = 0;
    let schemaSample = null;
    let consecutiveErrors = 0;
    const retryQueue = [];
    const CONCURRENCY = 8;
    const DELAY_MS = 35;
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    try {
      for (let i = 0; i < total; i += CONCURRENCY) {
        if (sylAbort) break;
        const slice = targets.slice(i, i + CONCURRENCY);
        const batchResults = await Promise.all(slice.map(async (t, idx) => {
          let bundle = null;
          const isFirstItem = (i === 0 && idx === 0);
          for (let attempt = 0; attempt < 2; attempt++) {
            bundle = await fetchOneSyllabus(year, activeTerm, t, isFirstItem && attempt === 0);
            if (bundle && !bundle.transientError) break;
            await sleep(250 * (attempt + 1));
          }
          return { target: t, bundle };
        }));

        if (i === 0 && batchResults.every((r) => !r.bundle || r.bundle.transientError)) {
          const authProblem = batchResults.some((r) => r.bundle?.isAuthErr);
          const tplInfo = sylMainTemplate
            ? `tpl[${location.pathname}<-${(sylMainTemplate.frameHref || '').replace(location.origin, '')}]`
            : `no-tpl@${location.pathname}`;
          post({
            type: 'lecturesError',
            message: authProblem
              ? 'KIS 강의계획서 메뉴 권한/세션 확인이 필요합니다. KIS 화면에서 [강의계획서조회] 메뉴를 한 번 열어 조회한 뒤 다시 눌러 주세요.'
              : `[hook-v3] 강의계획서 API 응답 없음 (main: ${lastMainDiag || 'none'} || sub: ${lastSubDiag || 'none'}). ${tplInfo}.`
          });
          return;
        }

        const validItems = [];
        for (const r of batchResults) {
          done += 1;
          if (r.bundle && !r.bundle.unavailable && !r.bundle.transientError) {
            okCount += 1;
            consecutiveErrors = 0;
            if (hasEvalDataset(r.bundle.datasets)) evalOkCount += 1;
            if (Array.isArray(r.bundle.weeks) && r.bundle.weeks.length > 0) weeksOkCount += 1;
            if (!schemaSample && r.bundle.datasets && Object.keys(r.bundle.datasets).length > 0) {
              schemaSample = Object.fromEntries(
                Object.entries(r.bundle.datasets).map(([dk, dv]) => [
                  dk,
                  Array.isArray(dv) ? { count: dv.length, keys: dv[0] ? Object.keys(dv[0]) : [] } : { keys: Object.keys(dv || {}) }
                ])
              );
            }
            validItems.push({ ...r.bundle, meta: r.target });
          } else if (r.bundle?.unavailable) {
            failCount += 1;
            consecutiveErrors = 0;
            validItems.push({ ...r.bundle, meta: r.target });
          } else {
            errCount += 1;
            consecutiveErrors += 1;
            retryQueue.push(r.target);
          }
        }
        const lastTarget = slice[slice.length - 1];
        const currentName = lastTarget?.n ? `${lastTarget.n}${lastTarget.p ? ' (' + lastTarget.p + ')' : ''}` : '';
        if (validItems.length > 0) {
          post({ type: 'syllabusBatch', year, term: activeTerm, items: validItems });
        }
        post({ type: 'syllabusProgress', year, term: activeTerm, done, total, okCount, failCount, errCount, evalOkCount, weeksOkCount, currentName });

        if (consecutiveErrors >= 10) {
          const authProblem = batchResults.some((r) => r.bundle?.isAuthErr);
          post({
            type: 'lecturesError',
            message: authProblem
              ? 'KIS 로그인 세션이 만료되었거나 권한 오류가 연속 발생했습니다. KIS에서 [강의계획서조회]를 한 번 연 뒤 다시 누르면 못 받은 과목만 이어서 받습니다.'
              : 'KIS 서버 연결 오류가 연속으로 발생해 안전하게 중단했습니다. 잠시 후 다시 누르면 못 받은 과목만 이어서 받습니다.'
          });
          return;
        }
        if (i + CONCURRENCY < total && !sylAbort) await sleep(DELAY_MS);
      }

      // 일시 오류 과목만 천천히 1회 자동 재시도
      if (!sylAbort && retryQueue.length > 0) {
        const recoverItems = [];
        for (const t of retryQueue) {
          if (sylAbort) break;
          await sleep(350);
          const b = await fetchOneSyllabus(year, activeTerm, t, false);
          if (b && !b.transientError) {
            errCount = Math.max(0, errCount - 1);
            if (b.unavailable) failCount += 1;
            else {
              okCount += 1;
              if (hasEvalDataset(b.datasets)) evalOkCount += 1;
              if (Array.isArray(b.weeks) && b.weeks.length > 0) weeksOkCount += 1;
            }
            recoverItems.push({ ...b, meta: t });
          }
        }
        if (recoverItems.length > 0) {
          post({ type: 'syllabusBatch', year, term: activeTerm, items: recoverItems });
        }
      }

      const wasAborted = sylAbort;
      sylRunning = false;
      sylAbort = false;
      post({ type: 'syllabusDone', year, term: activeTerm, stopped: wasAborted, done, total, okCount, failCount, errCount, evalOkCount, weeksOkCount, schemaSample, subDiag: lastSubDiag });
    } finally {
      sylRunning = false;
      sylAbort = false;
    }
  }

  window.addEventListener('message', async (ev) => {
    if ((ev.source !== window && ev.source !== window.top) || ev.data?.source !== 'kku-collector-cmd') return;
    try {
      if (ev.data.type === 'fetchLectures') {
        if (ev.data.catalogTemplate && !catalogTemplate) catalogTemplate = ev.data.catalogTemplate;
        await fetchLectures(String(ev.data.year), String(ev.data.term), !!ev.data.catalogOnly);
      } else if (ev.data.type === 'fetchSyllabus') {
        await fetchSyllabus(String(ev.data.year), String(ev.data.term), String(ev.data.sbjtId));
      } else if (ev.data.type === 'fetchAllSyllabi') {
        if (ev.data.catalogTemplate && !catalogTemplate) catalogTemplate = ev.data.catalogTemplate;
        if (ev.data.sylMainTemplate && (!sylMainTemplate || !/find\.do/i.test(sylMainTemplate.url || ''))) sylMainTemplate = ev.data.sylMainTemplate;
        if (ev.data.sylSubTemplate && (!sylSubTemplate || !/findSub\.do/i.test(sylSubTemplate.url || ''))) sylSubTemplate = ev.data.sylSubTemplate;
        if (ev.data.sylExtraTemplates && typeof ev.data.sylExtraTemplates === 'object') {
          sylExtraTemplates = { ...ev.data.sylExtraTemplates, ...sylExtraTemplates };
        }
        probedExtraEndpoints = false;
        resolvedSubBodyMode = '';
        await fetchAllSyllabi(String(ev.data.year), String(ev.data.term), ev.data.targets || []);
      } else if (ev.data.type === 'stopSyllabi') {
        sylAbort = true;
      } else if (ev.data.type === 'kisAutoLogin') {
        const doMainLogin = async () => {
          const pwEl = [...document.querySelectorAll('input[type="password"]')].find((el) => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && !el.disabled;
          });
          if (!pwEl) return false;
          const scope = pwEl.closest('form') || document;
          const idEl = [...scope.querySelectorAll('input[type="text"], input:not([type])')].find((el) => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && !el.disabled && el !== pwEl;
          });
          if (!idEl) return false;
          const setV = (el, val) => {
            try { el.focus(); } catch {}
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(el, val);
            else el.value = val;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            try { el.blur(); } catch {}
          };
          setV(idEl, String(ev.data.id || ''));
          await new Promise((r) => setTimeout(r, 80));
          setV(pwEl, String(ev.data.pw || ''));
          await new Promise((r) => setTimeout(r, 140));
          const clBtns = [...document.querySelectorAll('.cl-button, button[type="submit"], input[type="submit"]')].filter((el) => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          });
          const btn = clBtns.find((el) => /로그인|login/i.test((el.textContent || el.value || el.title || '').trim())) || clBtns[0];
          if (btn) {
            const r = btn.getBoundingClientRect();
            const opts = { bubbles: true, cancelable: true, view: window, clientX: Math.round(r.left + r.width / 2), clientY: Math.round(r.top + r.height / 2) };
            try { btn.focus?.(); } catch {}
            try { btn.dispatchEvent(new PointerEvent('pointerdown', opts)); } catch {}
            btn.dispatchEvent(new MouseEvent('mousedown', opts));
            try { btn.dispatchEvent(new PointerEvent('pointerup', opts)); } catch {}
            btn.dispatchEvent(new MouseEvent('mouseup', opts));
            btn.dispatchEvent(new MouseEvent('click', opts));
            if (typeof btn.click === 'function') btn.click();
          }
          return true;
        };
        await doMainLogin();
      }
    } catch (e) {
      post({ type: 'lecturesError', message: String(e?.message ?? e) });
    }
  });
})();
