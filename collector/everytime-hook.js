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
  let etArticleTpl = null;
  let etExamTpl = null;

  function postReviews(items) {
    if (!Array.isArray(items) || items.length === 0) return;
    window.postMessage({ source: 'kku-everytime', type: 'reviews', items }, location.origin);
  }

  function postTplStatus() {
    window.postMessage({
      source: 'kku-everytime',
      type: 'tplStatus',
      hasSearch: Boolean(etSearchTpl),
      hasDetail: Boolean(etDetailTpl),
      hasArticle: Boolean(etArticleTpl),
      hasExam: Boolean(etExamTpl),
      templates: {
        search: etSearchTpl,
        detail: etDetailTpl,
        article: etArticleTpl,
        exam: etExamTpl
      }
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
      } else if (/(?:^|[?&])(?:id|lecture_?id|lectureId|subject_?id|subjectId)=\d+/i.test(low) || /"(?:id|lecture_?id|lectureId|subject_?id|subjectId)"\s*:\s*["']?\d+/i.test(bodyStr) || /\/lecture\/\d+/i.test(u.pathname)) {
        if (/exam/i.test(u.pathname + ' ' + u.search + ' ' + bodyStr)) {
          etExamTpl = { url: u.href, method: (method || 'GET').toUpperCase(), headers: cleanHdr, body: bodyStr };
          postTplStatus();
        } else if (/article|review/i.test(u.pathname + ' ' + u.search) || /(?:^|[?&])(?:offset|page)=\d+/i.test(low)) {
          const isPaged = /(?:^|[?&])(?:offset|page)=\d+/i.test(low) || /"(?:offset|page)"\s*:/i.test(bodyStr);
          if (!etArticleTpl || isPaged) {
            etArticleTpl = { url: u.href, method: (method || 'GET').toUpperCase(), headers: cleanHdr, body: bodyStr };
          }
          if (!etDetailTpl) etDetailTpl = etArticleTpl;
          postTplStatus();
        } else if (/info|lecture|eval|subject|view/i.test(u.pathname)) {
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

  function pickBalancedReviews(list, cap = 500) {
    const critRe = /최악|아깝|말릴|도망|거르|지뢰|헬강|비추|편파|불친절|성의|감점|눈치|빡|깐깐|어렵|어려웠|과제|팀플|조별|발표|퀴즈|지각|늦으|지루|단조|별로|후회|힘들|짜|⭐[12](?:\.\d+)?\b|⭐3\.[0-3]\b/;
    const unique = [...new Set(list)];
    const crit = unique.filter((t) => critRe.test(t));
    const rest = unique.filter((t) => !critRe.test(t));
    const picked = [...crit.slice(0, 50), ...rest.slice(0, 70)];
    for (const t of unique) {
      if (picked.length >= cap) break;
      if (!picked.includes(t)) picked.push(t);
    }
    return picked.slice(0, cap);
  }

  function mergeExamMeta(a, b) {
    const x = a || {};
    const y = b || {};
    const total = Math.max(Number(x.total || 0), Number(y.total || 0));
    const mid = Math.max(Number(x.mid || 0), Number(y.mid || 0));
    const fin = Math.max(Number(x.final || 0), Number(y.final || 0));
    const maxLikes = Math.max(Number(x.maxLikes || 0), Number(y.maxLikes || 0));
    const latestTerm = [String(x.latestTerm || ''), String(y.latestTerm || '')].sort().reverse()[0] || '';
    const tot = Math.max(total, mid + fin);
    const checked = Boolean(x.checked || y.checked || tot > 0);
    return checked ? { total: tot, mid, final: fin, latestTerm, maxLikes, checked: true } : null;
  }

  function extractExamMetaFromArray(arr, forceExamCtx = false) {
    if (!Array.isArray(arr) || !arr.length) return forceExamCtx ? { total: 0, mid: 0, final: 0, latestTerm: '', maxLikes: 0, checked: true } : null;
    let total = 0, mid = 0, fin = 0, maxLikes = 0, latestTerm = '';
    for (const item of arr) {
      if (!item || typeof item !== 'object') continue;
      const typeStr = String(item.exam || item.examType || item.type || item.title || item.kind || '').trim();
      const termStr = String(item.semester || item.term || item.year_semester || '').trim();
      const hasExamSignal = /중간|기말|수시|계절/.test(typeStr) || item.is_exam != null || item.exam_id != null;
      if (!forceExamCtx && !hasExamSignal && !(item.posvote != null && termStr)) continue;
      total += 1;
      if (/중간/.test(typeStr)) mid += 1;
      else if (/기말/.test(typeStr)) fin += 1;
      const lk = Number(item.posvote ?? item.likes ?? item.like ?? item.up ?? 0);
      if (Number.isFinite(lk) && lk > maxLikes) maxLikes = lk;
      if (termStr && termStr > latestTerm) latestTerm = termStr;
    }
    if (total > 0 || forceExamCtx) return { total, mid, final: fin, latestTerm, maxLikes, checked: true };
    return null;
  }

  function extractFromJson(parsed, reqUrl = '') {
    const isExamEndpoint = /exam/i.test(reqUrl);
    const out = [];
    const seen = new Set();
    const rootArticles = [];
    const rootDetails = {};
    let rootExamMeta = null;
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
        .map((a) => {
          const bodyTxt = String(a?.text || a?.comment || a?.content || a?.review || a?.body || '').replace(/\s+/g, ' ').trim();
          if (bodyTxt.length < 4 || /아직 등록된 강의평이 없습니다|등록된 강의평이 없|티켓\s*\d+장|이 정보를 열람하기/.test(bodyTxt)) return '';
          if (bodyTxt.startsWith('[')) return bodyTxt;
          const rVal = normalizeNum(a?.rate ?? a?.rating ?? a?.star);
          const sem = String(a?.semester || a?.term || a?.year_semester || '').trim();
          const metaParts = [];
          if (sem) metaParts.push(sem);
          if (rVal != null) metaParts.push(`⭐${rVal}`);
          return metaParts.length ? `[${metaParts.join(' · ')}] ${bodyTxt}` : bodyTxt;
        })
        .filter(Boolean);
      return pickBalancedReviews(texts, 500);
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
          let val = String(item?.value || item?.text || item?.labelValue || item?.most || '').trim();
          const subArr = Array.isArray(item?.values) ? item.values : (Array.isArray(item?.items) ? item.items : (Array.isArray(item?.options) ? item.options : null));
          if (!val && subArr && subArr.length) {
            const top = [...subArr].sort((a, b) => Number(b?.count ?? b?.ratio ?? b?.percent ?? 0) - Number(a?.count ?? a?.ratio ?? a?.percent ?? 0))[0];
            if (top) {
              const tName = String(top.label || top.name || top.text || top.value || '').trim();
              const pct = top.percent ?? top.ratio;
              val = tName + (pct != null && Number(pct) > 0 ? ` (${Math.round(Number(pct))}%)` : '');
            }
          }
          if (lb && val) target[lb] = val;
        }
      }
      if (node.assessment && !Array.isArray(node.assessment) && typeof node.assessment === 'object') {
        pickDetails(node.assessment, target);
      }
    };

    const badWalkNames = /^(?:교재(?:\s*정보)?|내\s*강의|강의평가?|최근\s*강의평|인기\s*강의|시험(?:\s*정보)?|책)$/;
    const walk = (node) => {
      if (!node || typeof node !== 'object') return;
      if (Array.isArray(node)) {
        for (const el of node) walk(el);
        return;
      }
      if (node.isbn || node.publisher || node.author) return;
      pickDetails(node, rootDetails);
      const rawExams = node.exams || node.exam_list || node.examList || node.examInfos || node.exam_infos || (isExamEndpoint ? (node.articles || node.list || node.items || node.result) : null);
      const nodeExamCount = Number(node.examCount ?? node.exam_count ?? node.examInfoCount ?? 0);
      let nodeExamMeta = Array.isArray(rawExams) ? extractExamMetaFromArray(rawExams, isExamEndpoint) : null;
      if (!nodeExamMeta && Number.isFinite(nodeExamCount) && nodeExamCount > 0) {
        nodeExamMeta = { total: nodeExamCount, mid: 0, final: 0, latestTerm: '', maxLikes: 0, checked: true };
      }
      if (nodeExamMeta) rootExamMeta = mergeExamMeta(rootExamMeta, nodeExamMeta);
      const name = String(node.name || node.subject_name || node.lecture_name || node.subjectName || '').trim();
      const prof = String(node.professor || node.professor_name || node.prof || node.professorName || '').trim();
      const rate = normalizeNum(node.rate ?? node.rating ?? node.avg_rate ?? node.score ?? node.star);
      const articles = isExamEndpoint ? [] : collectArticles(node.articles || node.reviews || node.comments || node.evaluations);
      if (articles.length) rootArticles.push(...articles);

      if (name && !badWalkNames.test(name) && (prof || rate != null || articles.length > 0)) {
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
            examMeta: nodeExamMeta,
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
    const dedupRoot = pickBalancedReviews(rootArticles, 500);
    if (out.length === 1) {
      if (out[0].reviews.length < dedupRoot.length) out[0].reviews = pickBalancedReviews([...out[0].reviews, ...dedupRoot], 500);
      if (Object.keys(out[0].details).length === 0 && Object.keys(rootDetails).length > 0) out[0].details = rootDetails;
      if (rootExamMeta) out[0].examMeta = mergeExamMeta(out[0].examMeta, rootExamMeta);
    } else if (out.length === 0 && (dedupRoot.length > 0 || Object.keys(rootDetails).length > 0 || rootExamMeta || isExamEndpoint)) {
      const m = location.pathname.match(/\/lecture\/view\/(\d+)/) || reqUrl.match(/(?:lecture_?id|subject_?id|id)=(\d+)/);
      const vid = m ? m[1] : '';
      if (vid || isExamEndpoint) {
        out.push({
          id: vid,
          name: '',
          prof: '',
          rating: null,
          details: rootDetails,
          examMeta: rootExamMeta || (isExamEndpoint ? { total: 0, mid: 0, final: 0, latestTerm: '', maxLikes: 0, checked: true } : null),
          reviews: dedupRoot,
          source: isExamEndpoint ? 'everytime_api_exam' : 'everytime_api_detail'
        });
      }
    }
    return out;
  }

  function extractFromXml(text, reqUrl = '') {
    const out = [];
    const isExamEndpoint = /exam/i.test(reqUrl);
    try {
      const doc = new DOMParser().parseFromString(text, 'text/xml');
      const nodes = doc.querySelectorAll('subject, lecture');
      const rootReviews = isExamEndpoint ? [] : [...doc.querySelectorAll('article, review')]
        .map((a) => String(a.getAttribute('text') || a.getAttribute('comment') || a.textContent || '').replace(/\s+/g, ' ').trim())
        .filter((t) => t.length >= 4)
        .slice(0, 500);
      const parseXmlExamMeta = (scopeEl) => {
        const exEls = [...scopeEl.querySelectorAll('exam, examInfo' + (isExamEndpoint ? ', article, item' : ''))];
        if (!exEls.length) return isExamEndpoint ? { total: 0, mid: 0, final: 0, latestTerm: '', maxLikes: 0, checked: true } : null;
        let mid = 0, fin = 0, maxLikes = 0, latestTerm = '';
        exEls.forEach((ex) => {
          const tp = String(ex.getAttribute('type') || ex.getAttribute('title') || ex.textContent || '');
          const tm = String(ex.getAttribute('semester') || ex.getAttribute('term') || '').trim();
          const lk = Number(ex.getAttribute('posvote') || ex.getAttribute('like') || 0);
          if (/중간/.test(tp)) mid += 1;
          else if (/기말/.test(tp)) fin += 1;
          if (Number.isFinite(lk) && lk > maxLikes) maxLikes = lk;
          if (tm && tm > latestTerm) latestTerm = tm;
        });
        return { total: exEls.length, mid, final: fin, latestTerm, maxLikes, checked: true };
      };
      const rootExamMeta = parseXmlExamMeta(doc);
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
          .slice(0, 500);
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
          examMeta: parseXmlExamMeta(el) || (nodes.length === 1 ? rootExamMeta : null),
          reviews: localReviews.length ? localReviews : (nodes.length === 1 ? rootReviews : []),
          source: 'everytime_xml'
        });
      });
      if (out.length === 0 && (rootReviews.length > 0 || Object.keys(rootDetails).length > 0 || rootExamMeta)) {
        const m = location.pathname.match(/\/lecture\/view\/(\d+)/);
        if (m) {
          out.push({ id: m[1], name: '', prof: '', rating: null, details: rootDetails, examMeta: rootExamMeta, reviews: rootReviews, source: 'everytime_xml_detail' });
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
    let validParsed = false;
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        items = extractFromJson(JSON.parse(trimmed), url);
        validParsed = true;
      } catch {}
    } else if (trimmed.startsWith('<')) {
      items = extractFromXml(trimmed, url);
      validParsed = trimmed.includes('<response') || trimmed.includes('<subject') || trimmed.includes('<lecture');
    }
    if (items.length > 0) postReviews(items);
    if (meta && (items.length > 0 || validParsed)) {
      recordTemplate(url, meta.method, meta.headers, meta.bodyStr);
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
          const items = extractFromJson(this.response, u);
          if (items.length > 0) postReviews(items);
          if (meta) recordTemplate(u, method, headers, bodyStr);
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
      if (t.startsWith('{') || t.startsWith('[')) items = extractFromJson(JSON.parse(t), patched.url);
      else if (t.startsWith('<')) items = extractFromXml(t, patched.url);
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
    if (type === 'etSetTemplates') {
      const t = ev.data.templates || {};
      if (t.search && !etSearchTpl) etSearchTpl = t.search;
      if (t.detail && !etDetailTpl) etDetailTpl = t.detail;
      if (t.article && !etArticleTpl) etArticleTpl = t.article;
      if (t.exam && !etExamTpl) etExamTpl = t.exam;
      postTplStatus();
      return;
    }
    if (type === 'etApiSearch') {
      const patched = etSearchTpl ? patchReqParams(etSearchTpl, /^keyword$/i, String(ev.data.keyword || '')) : null;
      const res = await replayTemplate(etSearchTpl, patched);
      window.postMessage({ source: 'kku-everytime', type: 'etApiResult', reqId, ...res }, location.origin);
    } else if (type === 'etApiDetail') {
      const idVal = String(ev.data.id || '');
      const meta = { id: idVal, name: ev.data.name, prof: ev.data.prof };
      const patched = etDetailTpl ? patchReqParams(etDetailTpl, /^(?:id|lecture_?id|lectureId|subject_?id|subjectId)$/i, idVal, /\/lecture\/\d+/i) : null;
      const res = await replayTemplate(etDetailTpl, patched, meta);
      let anyArticleOk = false;
      const seenPageSig = new Set();
      const artTpl = etArticleTpl || etDetailTpl;
      if (!res?.blocked && artTpl) {
        const aPatched = patchReqParams(artTpl, /^(?:id|lecture_?id|lectureId|subject_?id|subjectId)$/i, idVal, /\/lecture\/\d+/i);
        if (aPatched) {
          const bump = patchReqParams({ url: aPatched.url, body: aPatched.body }, /^(?:limit|limit_?num|num|size)$/i, '50');
          const baseTpl = bump || aPatched;
          const addOrSetParam = (tplObj, key, val) => {
            const p = patchReqParams(tplObj, new RegExp(`^${key}$`, 'i'), val);
            if (p) return p;
            if (artTpl.method === 'GET' || !tplObj.body) {
              const u = new URL(tplObj.url, location.href);
              u.searchParams.set(key, val);
              return { url: u.href, body: tplObj.body || '' };
            }
            if (tplObj.body.trim().startsWith('{')) {
              try {
                const obj = JSON.parse(tplObj.body);
                obj[key] = /^\d+$/.test(val) ? Number(val) : val;
                return { url: tplObj.url, body: JSON.stringify(obj) };
              } catch {}
            }
            const sp = new URLSearchParams(tplObj.body);
            sp.set(key, val);
            return { url: tplObj.url, body: sp.toString() };
          };
          const hasPageParam = /[?&]page=\d+|"page"\s*:/i.test(baseTpl.url + ' ' + baseTpl.body);
          if (hasPageParam) {
            for (let pg = 1; pg <= 30; pg++) {
              const paged = addOrSetParam(baseTpl, 'page', String(pg));
              const aRes = await replayTemplate(artTpl, paged, meta);
              if (aRes?.ok) anyArticleOk = true;
              const revs = aRes?.items?.[0]?.reviews || [];
              const sig = revs.slice(0, 3).join('|');
              if (aRes?.blocked || revs.length === 0 || (sig && seenPageSig.has(sig))) break;
              if (sig) seenPageSig.add(sig);
              if (revs.length < 15) break;
              await new Promise((r) => setTimeout(r, 30));
            }
          } else {
            let off = 0;
            for (let iter = 0; iter < 30 && off <= 1000; iter++) {
              const paged = off === 0
                ? baseTpl
                : addOrSetParam(baseTpl, /[?&]start=/i.test(baseTpl.url + baseTpl.body) ? 'start' : 'offset', String(off));
              const aRes = await replayTemplate(artTpl, paged, meta);
              if (aRes?.ok) anyArticleOk = true;
              const revs = aRes?.items?.[0]?.reviews || [];
              const sig = revs.slice(0, 3).join('|');
              if (aRes?.blocked || revs.length === 0 || (sig && seenPageSig.has(sig))) break;
              if (sig) seenPageSig.add(sig);
              if (revs.length < 15) break;
              off += revs.length;
              await new Promise((r) => setTimeout(r, 30));
            }
          }
        }
      }
      const allOk = Boolean(res?.ok || anyArticleOk);
      if (!res?.blocked && allOk && artTpl) {
        postReviews([{ id: idVal, name: meta.name || '', prof: meta.prof || '', fullRevChecked: true, reviews: [] }]);
      }
      window.postMessage({ source: 'kku-everytime', type: 'etApiResult', reqId, ...res, ok: allOk }, location.origin);
    } else if (type === 'etApiExam') {
      const patched = etExamTpl ? patchReqParams(etExamTpl, /^(?:id|lecture_?id|lectureId|subject_?id|subjectId)$/i, String(ev.data.id || ''), /\/lecture\/\d+/i) : null;
      const res = await replayTemplate(etExamTpl, patched, { id: ev.data.id, name: ev.data.name, prof: ev.data.prof });
      window.postMessage({ source: 'kku-everytime', type: 'etApiResult', reqId, ...res }, location.origin);
    }
  });
})();
