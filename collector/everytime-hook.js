// 공지 줍줍 수집기 - 에브리타임 강의평가 수동/수동탐색 읽기 훅 (페이지 안에서 읽기 전용으로 동작)
// 사용자가 직접 로그인해 탐색한 강의평가·별점·수강후기를 공지 줍줍으로 안전하게 전달합니다.
(() => {
  if (window.__kkuEverytimeHook) return;
  window.__kkuEverytimeHook = true;

  const isReviewUrl = (url) => {
    const u = String(url || '');
    return /everytime\.kr/i.test(u) || /^\/(find|lecture|api|v\d)/i.test(u);
  };

  let etSearchTpl = null;
  let etDetailTpl = null;

  function postReviews(items) {
    if (!Array.isArray(items) || items.length === 0) return;
    window.postMessage({ source: 'kku-everytime', type: 'reviews', items }, location.origin);
  }

  function postTplStatus() {
    window.postMessage({
      source: 'kku-everytime',
      type: 'tplStatus',
      hasSearch: Boolean(etSearchTpl),
      hasDetail: Boolean(etDetailTpl)
    }, location.origin);
  }

  function bodyToText(b) {
    if (!b) return '';
    if (typeof b === 'string') return b;
    if (b instanceof URLSearchParams) return b.toString();
    try {
      if (typeof FormData !== 'undefined' && b instanceof FormData) {
        const p = new URLSearchParams();
        for (const [k, v] of b.entries()) {
          if (typeof v === 'string') p.append(k, v);
        }
        return p.toString();
      }
    } catch {}
    return '';
  }

  function recordTemplate(url, method, headers, bodyStr) {
    try {
      const u = new URL(url, location.href);
      const low = u.href + ' ' + bodyStr;
      const cleanHdr = {};
      for (const [k, v] of Object.entries(headers || {})) {
        if (!/^(host|content-length|origin|referer|cookie)$/i.test(k)) cleanHdr[k] = v;
      }
      if (/(?:^|[?&])keyword=/.test(low) || /"keyword"\s*:/.test(bodyStr)) {
        etSearchTpl = { url: u.href, method: (method || 'GET').toUpperCase(), headers: cleanHdr, body: bodyStr };
        postTplStatus();
      } else if (/(?:^|[?&])(?:id|lecture_?id|subject_?id)=\d+/i.test(low) || /"(?:id|lecture_?id|lectureId|subject_?id)"\s*:\s*\d+/i.test(bodyStr) || /\/lecture\/\d+/i.test(u.pathname)) {
        if (/article|review|info|lecture|eval|subject/i.test(u.pathname)) {
          etDetailTpl = { url: u.href, method: (method || 'GET').toUpperCase(), headers: cleanHdr, body: bodyStr };
          postTplStatus();
        }
      }
    } catch {}
  }

  function normalizeNum(v) {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 && n <= 5 ? Math.round(n * 100) / 100 : null;
  }

  function pickBalancedReviews(list, cap = 10) {
    const critRe = /최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|어려웠|과제|팀플|조별|발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜/;
    const unique = [...new Set(list)];
    const crit = unique.filter((t) => critRe.test(t));
    const rest = unique.filter((t) => !critRe.test(t));
    const picked = [...crit.slice(0, 4), ...rest.slice(0, 6)];
    for (const t of unique) {
      if (picked.length >= cap) break;
      if (!picked.includes(t)) picked.push(t);
    }
    return picked.slice(0, cap);
  }

  function extractFromJson(parsed) {
    const out = [];
    const seen = new Set();
    const rootArticles = [];
    const rootDetails = {};
    const detailKeyMap = {
      homework: '과제', assignment: '과제',
      team: '조모임', teamplay: '조모임', group: '조모임',
      grade: '성적', grading: '성적',
      attendance: '출결', attend: '출결',
      exam: '시험', test: '시험'
    };

    const collectArticles = (arr) => {
      if (!Array.isArray(arr)) return [];
      const texts = arr
        .map((a) => String(a?.text || a?.comment || a?.content || a?.review || a?.body || '').replace(/\s+/g, ' ').trim())
        .filter((t) => t.length >= 4 && !/아직 등록된 강의평이 없습니다|등록된 강의평이 없/.test(t));
      return pickBalancedReviews(texts, 10);
    };

    const pickDetails = (node, target) => {
      if (!node || typeof node !== 'object') return;
      for (const [rawK, kLabel] of Object.entries(detailKeyMap)) {
        if (node[rawK] != null && node[rawK] !== '' && typeof node[rawK] !== 'object') {
          target[kLabel] = String(node[rawK]).trim();
        }
      }
      const arr = Array.isArray(node.assessment) ? node.assessment : (Array.isArray(node.details) ? node.details : null);
      if (arr) {
        for (const item of arr) {
          const lb = String(item?.label || item?.title || item?.name || item?.key || '').trim();
          const val = String(item?.value || item?.text || item?.labelValue || item?.most || '').trim();
          if (lb && val) target[lb] = val;
        }
      }
      if (node.assessment && !Array.isArray(node.assessment) && typeof node.assessment === 'object') {
        pickDetails(node.assessment, target);
      }
    };

    const walk = (node) => {
      if (!node || typeof node !== 'object') return;
      if (Array.isArray(node)) {
        for (const el of node) walk(el);
        return;
      }
      pickDetails(node, rootDetails);
      const name = String(node.name || node.subject_name || node.lecture_name || node.subjectName || '').trim();
      const prof = String(node.professor || node.professor_name || node.prof || node.professorName || '').trim();
      const rate = normalizeNum(node.rate ?? node.rating ?? node.avg_rate ?? node.score ?? node.star);
      const articles = collectArticles(node.articles || node.reviews || node.comments || node.evaluations);
      if (articles.length) rootArticles.push(...articles);

      if (name && (prof || rate != null || articles.length > 0)) {
        const key = `${name}|${prof}`;
        if (!seen.has(key)) {
          seen.add(key);
          const details = {};
          pickDetails(node, details);
          out.push({
            id: String(node.id || node.subject_id || node.lecture_id || ''),
            name,
            prof,
            rating: rate,
            details,
            reviews: articles,
            source: 'everytime_api'
          });
        }
      }
      for (const v of Object.values(node)) {
        if (v && typeof v === 'object') walk(v);
      }
    };

    walk(parsed);
    const dedupRoot = [...new Set(rootArticles)].slice(0, 8);
    if (out.length === 1) {
      if (out[0].reviews.length === 0 && dedupRoot.length > 0) out[0].reviews = dedupRoot;
      if (Object.keys(out[0].details).length === 0 && Object.keys(rootDetails).length > 0) out[0].details = rootDetails;
    } else if (out.length === 0 && (dedupRoot.length > 0 || Object.keys(rootDetails).length > 0)) {
      const m = location.pathname.match(/\/lecture\/view\/(\d+)/);
      if (m) {
        out.push({
          id: m[1],
          name: '',
          prof: '',
          rating: null,
          details: rootDetails,
          reviews: dedupRoot,
          source: 'everytime_api_detail'
        });
      }
    }
    return out;
  }

  function extractFromXml(text) {
    const out = [];
    try {
      const doc = new DOMParser().parseFromString(text, 'text/xml');
      const nodes = doc.querySelectorAll('subject, lecture');
      const rootReviews = [...doc.querySelectorAll('article, review')]
        .map((a) => String(a.getAttribute('text') || a.getAttribute('comment') || a.textContent || '').replace(/\s+/g, ' ').trim())
        .filter((t) => t.length >= 4)
        .slice(0, 8);
      const rootDetails = {};
      doc.querySelectorAll('assessment, detail, item').forEach((d) => {
        const k = String(d.getAttribute('title') || d.getAttribute('name') || d.getAttribute('type') || '').trim();
        const v = String(d.getAttribute('value') || d.getAttribute('text') || d.textContent || '').trim();
        if (k && v) rootDetails[k] = v;
      });
      nodes.forEach((el) => {
        const name = String(el.getAttribute('name') || el.getAttribute('subject') || '').trim();
        const prof = String(el.getAttribute('professor') || el.getAttribute('prof') || '').trim();
        const rate = normalizeNum(el.getAttribute('rate') ?? el.getAttribute('rating'));
        if (!name || (!prof && rate == null)) return;
        const localReviews = [...el.querySelectorAll('article, review')]
          .map((a) => String(a.getAttribute('text') || a.getAttribute('comment') || a.textContent || '').replace(/\s+/g, ' ').trim())
          .filter((t) => t.length >= 4)
          .slice(0, 8);
        const details = {};
        for (const attr of ['homework', 'team', 'grade', 'attendance', 'exam']) {
          const val = el.getAttribute(attr);
          if (val) details[attr] = val;
        }
        out.push({
          id: String(el.getAttribute('id') || ''),
          name,
          prof,
          rating: rate,
          details: Object.keys(details).length ? details : (nodes.length === 1 ? rootDetails : {}),
          reviews: localReviews.length ? localReviews : (nodes.length === 1 ? rootReviews : []),
          source: 'everytime_xml'
        });
      });
      if (out.length === 0 && (rootReviews.length > 0 || Object.keys(rootDetails).length > 0)) {
        const m = location.pathname.match(/\/lecture\/view\/(\d+)/);
        if (m) {
          out.push({ id: m[1], name: '', prof: '', rating: null, details: rootDetails, reviews: rootReviews, source: 'everytime_xml_detail' });
        }
      }
    } catch {}
    return out;
  }

  function inspectBody(url, text, meta = null) {
    if (!text || !isReviewUrl(url)) return [];
    const trimmed = String(text).trim();
    if (!trimmed) return [];
    let items = [];
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        items = extractFromJson(JSON.parse(trimmed));
      } catch {}
    } else if (trimmed.startsWith('<')) {
      items = extractFromXml(trimmed);
    }
    if (items.length > 0) {
      postReviews(items);
      if (meta) recordTemplate(url, meta.method, meta.headers, meta.bodyStr);
    }
    return items;
  }

  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.open = function (m, url) {
    this.__kkuEtUrl = String(url || '');
    this.__kkuEtMethod = String(m || 'GET').toUpperCase();
    this.__kkuEtHeaders = {};
    return origOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.setRequestHeader = function (k, v) {
    if (this.__kkuEtHeaders) this.__kkuEtHeaders[k] = v;
    return origSetHeader.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    const u = this.__kkuEtUrl || '';
    const method = this.__kkuEtMethod || 'GET';
    const headers = this.__kkuEtHeaders || {};
    const bodyStr = bodyToText(body);
    this.addEventListener('load', () => {
      try {
        if (this.status < 200 || this.status >= 300) return;
        const meta = this.__kkuInternal ? null : { method, headers, bodyStr };
        if (!this.responseType || this.responseType === 'text') inspectBody(u, this.responseText, meta);
        else if (this.responseType === 'json' && this.response) {
          const items = extractFromJson(this.response);
          if (items.length > 0) {
            postReviews(items);
            if (meta) recordTemplate(u, method, headers, bodyStr);
          }
        }
      } catch {}
    });
    return origSend.apply(this, arguments);
  };

  const rawFetch = typeof window.fetch === 'function' ? window.fetch.bind(window) : null;
  if (rawFetch) {
    window.fetch = async function (input, init) {
      const res = await rawFetch.apply(this, arguments);
      try {
        const u = typeof input === 'string' ? input : (input?.url || '');
        if (!init?.__kkuInternal && isReviewUrl(u) && res.ok) {
          const txt = await res.clone().text().catch(() => '');
          const hdrs = {};
          if (init?.headers && typeof init.headers === 'object') {
            if (typeof init.headers.forEach === 'function') init.headers.forEach((v, k) => { hdrs[k] = v; });
            else Object.assign(hdrs, init.headers);
          }
          inspectBody(u, txt, { method: init?.method || 'GET', headers: hdrs, bodyStr: bodyToText(init?.body) });
        }
      } catch {}
      return res;
    };
  }

  function patchReqParams(tpl, keyPattern, newVal, pathNumRegex) {
    const u = new URL(tpl.url, location.href);
    let body = tpl.body || '';
    let changed = false;
    for (const k of Array.from(u.searchParams.keys())) {
      if (keyPattern.test(k)) { u.searchParams.set(k, newVal); changed = true; }
    }
    if (body) {
      if (body.trim().startsWith('{')) {
        try {
          const obj = JSON.parse(body);
          const patchObj = (o) => {
            if (!o || typeof o !== 'object') return;
            for (const [k, v] of Object.entries(o)) {
              if (keyPattern.test(k)) { o[k] = /^\d+$/.test(newVal) && typeof v === 'number' ? Number(newVal) : newVal; changed = true; }
              else if (v && typeof v === 'object') patchObj(v);
            }
          };
          patchObj(obj);
          body = JSON.stringify(obj);
        } catch {}
      } else {
        const p = new URLSearchParams(body);
        for (const k of Array.from(p.keys())) {
          if (keyPattern.test(k)) { p.set(k, newVal); changed = true; }
        }
        body = p.toString();
      }
    }
    if (!changed && pathNumRegex && pathNumRegex.test(u.pathname)) {
      u.pathname = u.pathname.replace(pathNumRegex, `/lecture/${newVal}`);
      changed = true;
    }
    return changed ? { url: u.href, body } : null;
  }

  async function replayTemplate(tpl, patched, fallbackMeta = null) {
    if (!rawFetch || !patched) return { ok: false, unsupported: true };
    try {
      const opts = {
        method: tpl.method,
        credentials: 'include',
        headers: tpl.headers || {},
        __kkuInternal: true
      };
      if (tpl.method !== 'GET' && tpl.method !== 'HEAD' && patched.body) opts.body = patched.body;
      if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opts.signal = AbortSignal.timeout(10000);
      const res = await rawFetch(patched.url, opts);
      if (res.status === 401 || res.status === 403 || res.status === 429) {
        return { ok: false, blocked: true, status: res.status };
      }
      if (!res.ok) return { ok: false, status: res.status };
      const text = await res.text();
      if (/<html/i.test(text) && /captcha|로봇|로그인|비정상/i.test(text)) {
        return { ok: false, blocked: true, status: 403 };
      }
      let items = [];
      const t = text.trim();
      if (t.startsWith('{') || t.startsWith('[')) items = extractFromJson(JSON.parse(t));
      else if (t.startsWith('<')) items = extractFromXml(t);
      if (fallbackMeta) {
        items = items.map((it) => ({
          ...it,
          id: it.id || fallbackMeta.id || '',
          name: it.name || fallbackMeta.name || '',
          prof: it.prof || fallbackMeta.prof || ''
        }));
      }
      if (items.length > 0) postReviews(items);
      return { ok: true, items };
    } catch (e) {
      return { ok: false, error: String(e?.message || e) };
    }
  }

  window.addEventListener('message', async (ev) => {
    if (ev.source !== window || ev.data?.source !== 'kku-et-cmd') return;
    const { type, reqId } = ev.data;
    if (type === 'etApiSearch') {
      const patched = etSearchTpl ? patchReqParams(etSearchTpl, /^keyword$/i, String(ev.data.keyword || '')) : null;
      const res = await replayTemplate(etSearchTpl, patched);
      window.postMessage({ source: 'kku-everytime', type: 'etApiResult', reqId, ...res }, location.origin);
    } else if (type === 'etApiDetail') {
      const patched = etDetailTpl ? patchReqParams(etDetailTpl, /^(?:id|lecture_?id|lectureId|subject_?id)$/i, String(ev.data.id || ''), /\/lecture\/\d+/i) : null;
      const res = await replayTemplate(etDetailTpl, patched, { id: ev.data.id, name: ev.data.name, prof: ev.data.prof });
      window.postMessage({ source: 'kku-everytime', type: 'etApiResult', reqId, ...res }, location.origin);
    }
  });
})();
