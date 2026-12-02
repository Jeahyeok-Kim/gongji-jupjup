// 공지 줍줍 수집기 - 에브리타임 강의평가 수동/수동탐색 읽기 훅 (페이지 안에서 읽기 전용으로 동작)
// 사용자가 직접 로그인해 탐색한 강의평가·별점·수강후기를 공지 줍줍으로 안전하게 전달합니다.
(() => {
  if (window.__kkuEverytimeHook) return;
  window.__kkuEverytimeHook = true;

  const isReviewUrl = (url) => {
    const u = String(url || '');
    return /everytime\.kr/i.test(u) || /^\/(find|lecture|api|v\d)/i.test(u);
  };

  function postReviews(items) {
    if (!Array.isArray(items) || items.length === 0) return;
    window.postMessage({ source: 'kku-everytime', type: 'reviews', items }, location.origin);
  }

  function normalizeNum(v) {
    const n = Number(v);
    return Number.isFinite(n) && n >= 0 && n <= 5 ? Math.round(n * 100) / 100 : null;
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
      return arr
        .map((a) => String(a?.text || a?.comment || a?.content || a?.review || a?.body || '').replace(/\s+/g, ' ').trim())
        .filter((t) => t.length >= 4)
        .slice(0, 8);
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

  function inspectBody(url, text) {
    if (!text || !isReviewUrl(url)) return;
    const trimmed = String(text).trim();
    if (!trimmed) return;
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        const parsed = JSON.parse(trimmed);
        postReviews(extractFromJson(parsed));
      } catch {}
    } else if (trimmed.startsWith('<')) {
      postReviews(extractFromXml(trimmed));
    }
  }

  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (_m, url) {
    this.__kkuEtUrl = String(url || '');
    return origOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    const u = this.__kkuEtUrl || '';
    this.addEventListener('load', () => {
      try {
        if (!this.responseType || this.responseType === 'text') inspectBody(u, this.responseText);
        else if (this.responseType === 'json' && this.response) postReviews(extractFromJson(this.response));
      } catch {}
    });
    return origSend.apply(this, arguments);
  };

  if (typeof window.fetch === 'function') {
    const origFetch = window.fetch;
    window.fetch = async function (input) {
      const res = await origFetch.apply(this, arguments);
      try {
        const u = typeof input === 'string' ? input : (input?.url || '');
        if (isReviewUrl(u) && res.ok) {
          const txt = await res.clone().text().catch(() => '');
          inspectBody(u, txt);
        }
      } catch {}
      return res;
    };
  }
})();
