// 공지 줍줍 수집기 - 팝업
// 위쪽: 자동 수집 상태와 "지금 수집"(백그라운드로 전체 사이트) · 아래 접힌 칸: 사이트 선택, 이 탭에서 직접 수집, 학기 자료, 고급 설정
const $ = (id) => document.getElementById(id);
const send = (msg) => chrome.runtime.sendMessage(msg);
const fmtTime = (t) => new Date(t).toLocaleString('ko-KR', { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const KIND_NAME = { notices: '공지', lectures: '강의 시간표', syllabi: '강의계획서', reviews: '에타 강의평', reference: '학교 기본 정보' };
const siteName = (host) => globalThis.KKU_SITES.find((s) => s.host === host)?.name ?? host;

let tab = null;
let currentHost = '';
let boards = [];
let pageReady = false;
let clearArmed = false;

async function getAllStoredFast() {
  if (typeof chrome?.storage?.local?.getKeys === 'function') {
    const keys = await chrome.storage.local.getKeys();
    const out = {};
    for (let i = 0; i < keys.length; i += 800) {
      const part = await chrome.storage.local.get(keys.slice(i, i + 800));
      Object.assign(out, part);
    }
    return out;
  }
  return await chrome.storage.local.get(null);
}

// ---------- 저장된 자료 ----------
async function loadStored() {
  const all = await getAllStoredFast();
  const notices = [];
  let lectures = 0;
  let syllabi = 0;
  for (const [key, value] of Object.entries(all)) {
    if (key.startsWith('n:')) notices.push(value);
    else if (key.startsWith('lec:') && /^\d{4}$/.test(String(value?.year || ''))) lectures += value?.rows?.length ?? 0;
    else if (key.startsWith('syl:') && key !== 'syl:status' && value?.sbjtId && /^\d{4}$/.test(String(value?.year || ''))) syllabi += 1;
  }
  return { all, notices, lectures, syllabi, hasRef: !!(all['ref:kku'] || all['ref:rule']) };
}

const shortDate = (ymd) => { const [, m, d] = String(ymd).split('-').map(Number); return `${m}월 ${d}일`; };

async function renderCounts(preloaded = null) {
  const { notices, lectures, syllabi, hasRef } = preloaded || await loadStored();
  const s = await globalThis.kkuSettings();
  const since = globalThis.kkuSince(s.keepMonths);
  const inWindow = notices.filter((n) => !n?.date || String(n.date).slice(0, 10) >= since).length;
  $('keepInfo').textContent = `최근 ${s.keepMonths === 12 ? '1년' : s.keepMonths + '개월'} · ${shortDate(since)} 이후 글 ${inWindow.toLocaleString('ko-KR')}건`;
  const parts = [`공지 ${notices.length.toLocaleString('ko-KR')}건`];
  if (lectures) parts.push(`강의 ${lectures.toLocaleString('ko-KR')}과목`);
  if (syllabi) parts.push(`계획서 ${syllabi.toLocaleString('ko-KR')}건`);
  parts.push(hasRef ? '학교 기본 정보 있음' : '학교 기본 정보 없음');
  $('counts').textContent = '모아 둔 자료: ' + parts.join(' · ');
  $('export').disabled = notices.length === 0;
  $('lecExport').disabled = lectures === 0;
  if ($('sylExport')) $('sylExport').disabled = syllabi === 0;
  if ($('advSylExport')) $('advSylExport').disabled = syllabi === 0;
  $('sendNow').disabled = notices.length === 0 && lectures === 0 && syllabi === 0 && !hasRef;
}

// ---------- 위쪽 상태 ----------
async function renderHero() {
  const s = await globalThis.kkuSettings();
  const { job, lastRun, delivery, crawlState } = await chrome.storage.local.get(['job', 'lastRun', 'delivery', 'crawlState']);
  $('auto').checked = s.auto;
  $('autoHint').textContent = s.auto ? `${s.intervalHours}시간마다 새 글만 받아요` : '꺼져 있어요. 직접 눌러야 수집합니다';

  renderTitles(lastRun);
  if (lastRun) {
    const errs = (lastRun.results ?? []).filter((r) => r.error);
    $('lastRun').textContent = `${fmtTime(lastRun.at)} · 새 글 ${lastRun.added}건` + (errs.length ? ` · 실패 ${errs.length}곳` : '');
    $('lastRun').title = (lastRun.results ?? []).map((r) => `${siteName(r.host)}: ${r.error ?? (r.stopped ? '중지' : `새 글 ${r.added}건`)}`).join('\n');
  } else {
    $('lastRun').textContent = '아직 없음';
  }

  if (delivery?.items?.length) {
    const text = delivery.items.map((it) => {
      const how = it.via === 'server' ? '서버로 보냄' : it.via === 'download' ? '다운로드 폴더에 저장' : `실패(${it.error})`;
      return `${KIND_NAME[it.kind] ?? it.kind} ${how}`;
    }).join(', ');
    $('delivery').textContent = `${fmtTime(delivery.at)} · ${text}`;
  } else {
    $('delivery').textContent = '아직 없음';
  }

  const running = !!job;
  $('collectNow').hidden = running;
  $('cancel').hidden = !running;
  $('progress').hidden = !running;
  if (running) {
    const total = job.results.length + job.queue.length + (job.host ? 1 : 0);
    const done = job.results.length;
    const p = crawlState?.host === job.host && crawlState?.running ? crawlState : null;
    const detail = p?.current ? ` · ${p.current}${p.progress?.total ? ` ${p.progress.seen}/${p.progress.total}` : ''}` : '';
    $('progressText').textContent = job.host ? `${siteName(job.host)} 수집 중 (${done + 1}/${total})${detail}` : '다음 사이트를 여는 중';
    $('progressBar').style.width = `${Math.round(((done + (p ? 0.5 : 0.1)) / Math.max(1, total)) * 100)}%`;
  }
}

// 마지막 수집에서 새로 받은 글 제목 (최대 5개)
function renderTitles(lastRun) {
  const titles = lastRun?.titles ?? [];
  $('titlesBox').hidden = titles.length === 0;
  if (!titles.length) return;
  $('titlesHead').textContent = `새로 받은 공지 ${lastRun.added}건`;
  const ul = $('titles');
  ul.replaceChildren(...titles.slice(0, 5).map((t) => {
    const li = document.createElement('li');
    li.textContent = t;
    li.title = t;
    return li;
  }));
  if (lastRun.added > 5) {
    const li = document.createElement('li');
    li.className = 'more';
    li.textContent = `외 ${lastRun.added - Math.min(5, titles.length)}건`;
    ul.append(li);
  }
}

const shortTime = (s) => (s || '').replace(/^\d{4}-/, '').replace('-', '/');

// 서버 상태: 켜짐/꺼짐, 처리 중인 단계와 진행(12/40), 웹 앱 데이터 건수·기준 시각
let serverTimer = null;
async function renderServer() {
  const res = await send({ type: 'pingServer' }).catch(() => ({ ok: false }));
  const info = res?.info ?? {};
  const h = info.honey ?? {};
  const dot = document.querySelector('#server .dot');
  const busy = !!(res?.ok && (info.busy || info.waiting || h.busy || h.waiting));
  dot.className = 'dot ' + (res?.ok ? (busy ? 'busy' : 'on') : 'off');
  $('serverText').textContent = res?.ok ? '켜짐' : '꺼짐 (파일로 저장해요)';
  $('openApp').disabled = !res?.ok;
  if ($('openHoney')) $('openHoney').disabled = !res?.ok;

  let text = '서버가 켜지면 보여요';
  const pr = info.progress;
  $('appProgress').hidden = !(res?.ok && info.busy && pr?.total);
  if (res?.ok) {
    if (info.busy) {
      text = pr?.total ? `AI 정리 중 · ${pr.stage} ${pr.done}/${pr.total}` : `처리 중${pr?.stage ? ' · ' + pr.stage : ''}`;
      if (pr?.total) $('appBar').style.width = `${Math.round((pr.done / pr.total) * 100)}%`;
    } else if (info.waiting) {
      text = '곧 정리를 시작해요 (1분 안)';
    } else if (info.data) {
      text = `공지 ${info.data.count.toLocaleString('ko-KR')}건 · ${shortTime(info.data.generatedAt)} 기준`;
      if (info.last && info.last.code !== 0) text += ' · 마지막 처리 실패';
    } else {
      text = '아직 만든 데이터가 없어요';
    }
  }
  $('appInfo').textContent = text;
  $('appInfo').title = info.last ? `마지막 처리: ${info.last.at} (${info.last.code === 0 ? '성공' : '종료 코드 ' + info.last.code}) · 기록 logs/${info.last.log}` : '';

  const honeyEl = $('honeyInfo');
  if (honeyEl) {
    if (!res?.ok) {
      honeyEl.textContent = '💡 내 컴퓨터 서버(run_server.bat)가 켜져 있으면 수집 후 자동 AI 분석 & 꿀과목 사이트가 열립니다.';
    } else if (h.busy) {
      const hp = h.progress;
      honeyEl.textContent = hp?.total
        ? `🤖 로컬 AI 꿀과목 분석 중 (${hp.done}/${hp.total})… 지금 [🍯 꿀과목 사이트]를 열면 먼저 완료된 과목부터 볼 수 있어요.`
        : '🤖 로컬 AI 꿀과목 분석을 준비 중입니다…';
    } else if (h.waiting) {
      honeyEl.textContent = '🤖 곧 로컬 AI 꿀과목 분석을 시작합니다…';
    } else if (h.data?.count) {
      honeyEl.textContent = `🍯 꿀과목 리포트 준비 완료 · ${h.data.count.toLocaleString('ko-KR')}과목 (${h.data.model || 'AI'})`;
    } else {
      honeyEl.textContent = '';
    }
  }
  // 처리 중이면 팝업을 열어 둔 동안 2초마다 다시 확인
  clearTimeout(serverTimer);
  if (busy) serverTimer = setTimeout(renderServer, 2000);
}

function heroStatus(text, isError) {
  const el = $('heroStatus');
  el.className = 'status' + (isError ? ' error' : '');
  el.textContent = text ?? '';
}

// ---------- 수집할 사이트 ----------
async function renderSites() {
  const s = await globalThis.kkuSettings();
  const box = $('sites');
  box.replaceChildren();
  for (const site of globalThis.KKU_SITES) {
    const label = document.createElement('label');
    label.className = 'check';
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = !!s.sites[site.host];
    input.addEventListener('change', async () => {
      const cur = await globalThis.kkuSettings();
      await saveSettings({ sites: { ...cur.sites, [site.host]: input.checked } });
    });
    const name = document.createElement('span');
    name.textContent = site.name;
    const note = document.createElement('small');
    note.textContent = site.login ? '로그인 필요' : `게시판 ${(globalThis.KKU_BOARDS[site.host] ?? []).filter((b) => !b.off).length}개`;
    label.append(input, name, note);
    box.append(label);
  }
}

async function saveSettings(patch) {
  const cur = await globalThis.kkuSettings();
  await chrome.storage.local.set({ settings: { ...cur, ...patch } });
}

// ---------- 이 탭에서 직접 수집 ----------
async function renderBoards() {
  const { notices } = await loadStored();
  const counts = new Map();
  for (const n of notices) counts.set(`${n.host}:${n.menu}`, (counts.get(`${n.host}:${n.menu}`) ?? 0) + 1);
  const box = $('boards');
  box.replaceChildren();
  for (const b of boards) {
    const label = document.createElement('label');
    label.className = 'board';
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = String(b.menu);
    input.checked = !b.off;
    const name = document.createElement('span');
    name.textContent = b.name;
    if (b.note) name.title = b.note;
    const count = document.createElement('span');
    count.className = 'count';
    count.textContent = `${counts.get(`${currentHost}:${b.menu}`) ?? 0}건`;
    label.append(input, name, count);
    box.append(label);
  }
}

function renderTabState(state) {
  const status = $('status');
  status.className = 'status';
  const mine = state && state.host === currentHost ? state : null;
  const running = !!mine?.running;
  $('start').disabled = running || !pageReady;
  $('stop').hidden = !running;
  if (!mine) { status.textContent = pageReady ? '' : '이 탭을 새로고침(F5)한 뒤 다시 열어 주세요.'; return; }
  if (mine.error) { status.classList.add('error'); status.textContent = mine.error; return; }
  const lines = [];
  for (const r of mine.results ?? []) lines.push(r.skipped ? `${r.name}: ${r.skipped}` : `${r.name}: 새 글 ${r.added}건 (확인 ${r.seen}건)`);
  if (running && mine.current) {
    const p = mine.progress;
    lines.push(p?.total ? `수집 중: ${mine.current} ${p.seen}/${p.total}` : `수집 중: ${mine.current}`);
  }
  if (mine.finished) lines.push('완료했습니다.');
  if (mine.stopped) lines.push('중지했습니다.');
  status.textContent = lines.join('\n');
}

async function pingPage() {
  try {
    const res = await chrome.tabs.sendMessage(tab.id, { type: 'ping' });
    return !!res?.ok;
  } catch {
    return false;
  }
}

async function onStart() {
  const menus = [...document.querySelectorAll('#boards input:checked')].map((i) => Number(i.value));
  if (menus.length === 0) { $('status').textContent = '수집할 게시판을 선택하세요.'; return; }
  const s = await globalThis.kkuSettings();
  const opts = { full: $('full').checked, newsLimit: Number($('newsLimit').value) || 300, since: globalThis.kkuSince(s.keepMonths) };
  try {
    const res = await chrome.tabs.sendMessage(tab.id, { type: 'start', menus, opts });
    if (!res?.ok) $('status').textContent = res?.error ?? '시작하지 못했습니다.';
  } catch {
    $('status').textContent = '이 탭을 새로고침(F5)한 뒤 다시 열어 주세요.';
  }
}

async function onStop() {
  try { await chrome.tabs.sendMessage(tab.id, { type: 'stop' }); } catch { /* 탭이 닫힌 경우 무시 */ }
}

// ---------- 강의 시간표 ----------
async function renderLectures(cachedAll = null) {
  const all = cachedAll || await getAllStoredFast();
  const badKeys = Object.keys(all).filter((k) =>
    /^lec:(?:ALL|undefined|null)(?::|$)/i.test(k) ||
    /^syl:(?:ALL|undefined|null|https?:)(?::|$)/i.test(k) ||
    (k.startsWith('syl:') && k !== 'syl:status' && all[k]?.year && !/^\d{4}$/.test(String(all[k].year)))
  );
  if (badKeys.length) {
    await chrome.storage.local.remove(badKeys);
    for (const bk of badKeys) delete all[bk];
  }
  const terms = Object.entries(all)
    .filter(([k]) => k.startsWith('lec:') && /^\d{4}$/.test(String(all[k]?.year || '')))
    .map(([, v]) => v)
    .sort((a, b) => String(b.year).localeCompare(String(a.year)) || String(b.term).localeCompare(String(a.term)));
  const lines = [];

  if (terms.length) {
    terms.forEach((t) => {
      const profCount = (t.rows || []).filter((r) => r.p).length;
      const profText = profCount ? ` (교수 ${profCount}명)` : '';
      lines.push(`📚 KIS ${t.year}년 ${t.term === 'B01011' ? '1학기' : t.term === 'B01012' ? '2학기' : t.term} · ${t.rows.length}과목${profText}`);
    });
  }

  if (all['timetable:everytime']) {
    const et = all['timetable:everytime'];
    const pCount = (et.items || []).filter((i) => i.prof).length;
    lines.push(`⚡ 에브리타임 시간표 · ${et.count || 0}개 과목 (교수명 ${pCount}개 연동됨)`);
  }

  if (all['timetable:kis_mine']) {
    const km = all['timetable:kis_mine'];
    lines.push(`🎓 KIS 내 수강 시간표 · ${km.count || 0}개 과목 연동됨`);
  }

  $('lecSummary').textContent = lines.length
    ? lines.join('\n')
    : '아직 받은 강의 시간표가 없습니다.\n(KIS 로그인 후 과목조회 또는 에브리타임 시간표를 열면 자동 연동)';

  const st = all['kis:status'];
  const box = $('lecStatus');
  box.className = 'status' + (st?.state === 'error' ? ' error' : '');
  box.textContent = st ? st.message : '';

  const sylAll = Object.entries(all).filter(([k]) => k.startsWith('syl:') && k !== 'syl:status' && all[k]?.sbjtId);
  const sylItems = sylAll.filter(([, v]) => !v?.unavailable);
  const sylUnavail = sylAll.filter(([, v]) => v?.unavailable);
  const sylIds = new Set(sylItems.map(([, v]) => String(v.sbjtId)));
  const unavailIds = new Set(sylUnavail.map(([, v]) => String(v.sbjtId)).filter((id) => !sylIds.has(id)));
  const unavailUniqCount = (items, unavails) => {
    const okKeys = new Set(items.map(([k]) => k));
    return unavails.filter(([k]) => !okKeys.has(k)).length;
  };
  const revItems = Object.entries(all).filter(([k]) => k.startsWith('rev:') && all[k]?.name && !/^(내\s*강의|강의평가)$/.test(String(all[k].name).trim()));

  const prefTerm = String($('sylTerm')?.value || 'ALL:ALL');
  const [prefY, prefT] = prefTerm.split(':');
  const isAllMode = prefY === 'ALL';
  const expectedYears = prefT === '2022' ? ['2026', '2025', '2024', '2023', '2022']
    : (prefT === '2023' ? ['2026', '2025', '2024', '2023'] : ['2026', '2025', '2024']);
  const matchedTerm = (!isAllMode && prefTerm) ? terms.find((t) => `${t.year}:${t.term}` === prefTerm) : null;
  const scopeTerms = matchedTerm ? [matchedTerm] : terms;
  const uniqueIds = new Set();
  scopeTerms.forEach((t) => (t.rows || []).forEach((r) => {
    if (r.id) uniqueIds.add(isAllMode ? `${t.year}:${t.term}:${r.id}` : String(r.id));
  }));
  const totalTargets = uniqueIds.size;
  const sylSt = all['syl:status'];
  const unavailKnown = Math.max(unavailIds.size, sylSt?.state === 'ok' ? (sylSt.failCount || 0) : 0);
  const sylRunning = sylSt?.state === 'running' && (Date.now() - (sylSt.at || 0) <= 45000);
  if ($('sylFetchAll')) $('sylFetchAll').disabled = sylRunning;
  if ($('sylStop')) $('sylStop').hidden = !sylRunning;
  if ($('sylProgress')) $('sylProgress').hidden = !sylRunning;
  if (sylRunning && sylSt?.total) {
    const pct = Math.min(100, Math.round((sylSt.done / Math.max(1, sylSt.total)) * 100));
    $('sylBar').style.width = `${pct}%`;
    $('sylProgText').textContent = `${sylSt.done.toLocaleString('ko-KR')} / ${sylSt.total.toLocaleString('ko-KR')} (${pct}%) · ${sylSt.currentName || ''}`;
  } else if (sylRunning) {
    $('sylBar').style.width = '5%';
    $('sylProgText').textContent = sylSt?.currentName || '준비 중…';
  }
  const etCrawl = all.etCrawl;
  const etRunning = Boolean(etCrawl?.active && Array.isArray(etCrawl.queue) && etCrawl.queue.length > 0);
  if ($('etFetchAll')) $('etFetchAll').disabled = etRunning;
  if ($('etExamBoost')) $('etExamBoost').disabled = etRunning;
  if ($('etStop')) $('etStop').hidden = !etRunning;
  if ($('etProgress')) $('etProgress').hidden = !etRunning;
  if (etRunning) {
    const qTot = etCrawl.queue.length;
    const qIdx = Math.min(qTot, Number(etCrawl.idx || 0));
    const epct = Math.min(100, Math.round((qIdx / Math.max(1, qTot)) * 100));
    $('etBar').style.width = `${epct}%`;
    const tag = etCrawl.mode === 'exam' ? '📝 시험·후기 보강' : '⭐ 에타 강의평';
    $('etProgText').textContent = `${tag} ${qIdx.toLocaleString('ko-KR')} / ${qTot.toLocaleString('ko-KR')} (${epct}%)`;
  }
  const sylBox = $('sylStatus');
  if (sylBox) {
    sylBox.className = 'status' + (sylSt?.state === 'error' ? ' error' : '');
    const staleRunning = sylSt?.state === 'running' && !sylRunning;
    sylBox.textContent = staleRunning
      ? '이전 수집이 중단되었습니다 — 다시 누르면 못 받은 과목만 이어서 받습니다.'
      : (!sylRunning && sylSt?.message ? sylSt.message : '');
  }
  if ($('sylSummary')) {
    const parts = [];
    const termSylItems = matchedTerm
      ? sylItems.filter(([, v]) => `${v.year}:${v.term}` === prefTerm)
      : sylItems;
    const termUnavail = matchedTerm
      ? sylUnavail.filter(([, v]) => `${v.year}:${v.term}` === prefTerm)
      : sylUnavail;
    const shownCount = matchedTerm ? termSylItems.length : sylItems.length;
    const shownUnavail = matchedTerm ? termUnavail.length : unavailUniqCount(sylItems, sylUnavail);
    if (shownCount) {
      const hasAllExpectedYears = !isAllMode || expectedYears.every((y) => sylItems.some(([, v]) => String(v.year) === y));
      const scopeSylItems = matchedTerm ? termSylItems : sylItems;
      const evalCnt = scopeSylItems.filter(([, v]) => v?.rates?.rateSource === 'eval' && Number(v?.rates?.evalSchemaV || 0) >= 2).length;
      const weeksCnt = scopeSylItems.filter(([, v]) => Array.isArray(v?.weeks) && v.weeks.length > 0).length;
      const legacyCnt = scopeSylItems.filter(([, v]) => !(v?.rates && Number(v.rates.evalSchemaV || 0) >= 2)).length;
      const doneAll = hasAllExpectedYears && legacyCnt === 0 && ((totalTargets > 0 && shownCount + shownUnavail >= totalTargets) || (sylSt?.state === 'ok' && (isAllMode ? sylSt.year === 'ALL' : `${sylSt.year}:${sylSt.term}` === prefTerm)));
      parts.push(
        doneAll
          ? `📄 저장된 강의계획서: ${shownCount.toLocaleString('ko-KR')}건 (수집 완료 · 평가표 ${evalCnt.toLocaleString('ko-KR')}건 · 주차 ${weeksCnt.toLocaleString('ko-KR')}건${shownUnavail ? ` · 미제공 ${shownUnavail}건 제외` : ''})`
          : `📄 저장된 강의계획서: ${shownCount.toLocaleString('ko-KR')}${totalTargets ? ` / ${totalTargets.toLocaleString('ko-KR')}` : ''}건 · 평가표 ${evalCnt.toLocaleString('ko-KR')}건 · 주차 ${weeksCnt.toLocaleString('ko-KR')}건${shownUnavail ? ` (미제공 ${shownUnavail}건)` : ''}`
      );
      if (legacyCnt > 0) {
        parts.push(`⚠ 구버전 수집분 ${legacyCnt.toLocaleString('ko-KR')}건 포함 — [전체 강의계획서 일괄 수집]을 눌러 실제 성적평가비율·주차계획으로 갱신하세요`);
      }
      if (isAllMode) {
        const byYr = new Map();
        for (const [, v] of sylItems) {
          const y = String(v.year || '');
          if (y) byYr.set(y, (byYr.get(y) || 0) + 1);
        }
        const yrText = expectedYears.map((y) => `${y.slice(-2)}년 ${(byYr.get(y) || 0).toLocaleString('ko-KR')}건`).join(' · ');
        parts.push(`🗓 연도별 보유: ${yrText}`);
      }
    } else {
      parts.push('아직 모은 강의계획서가 없습니다.\n(KIS 로그인 후 [전체 강의계획서 일괄 수집]을 누르면 전 학기 과목을 자동으로 받습니다)');
    }
    if (revItems.length) {
      const revDetailCnt = revItems.filter(([, v]) => (v.reviews?.length || 0) > 0 || Object.keys(v.details || {}).length > 0).length;
      const revExamCnt = revItems.filter(([, v]) => Number(v.examMeta?.total || 0) > 0).length;
      parts.push(`⭐ 수집된 에타·강의평: 평점 ${revItems.length.toLocaleString('ko-KR')}건 · 상세평가 ${revDetailCnt.toLocaleString('ko-KR')}건${revExamCnt ? ` · 시험메타 ${revExamCnt.toLocaleString('ko-KR')}건` : ''}`);
    }
    $('sylSummary').textContent = parts.join('\n');
  }
}

// ---------- 지우기 ----------
async function onClear() {
  if (!clearArmed) {
    clearArmed = true;
    $('clear').textContent = '정말 지울까요? 한 번 더 누르세요';
    setTimeout(() => { clearArmed = false; $('clear').textContent = '모은 자료 지우기'; }, 4000);
    return;
  }
  clearArmed = false;
  $('clear').textContent = '모은 자료 지우기';
  // 설정은 남기고 모은 자료와 진행 기록만 지운다
  const all = await chrome.storage.local.get(null);
  const keys = Object.keys(all).filter((k) => /^(n:|s:|lec:|syl:|ref:|auto:|kis:)/.test(k) || ['crawlState', 'refState', 'lastRun', 'delivery', 'pending', 'badgeSeen'].includes(k));
  await chrome.storage.local.remove(keys);
  await refreshAll();
}

async function refreshAll() {
  const loaded = await loadStored();
  await Promise.all([renderHero(), renderCounts(loaded), renderLectures(loaded.all)]);
  if (boards.length) await renderBoards();
}

async function exportViaBlob(kind) {
  const payload = await globalThis.kkuPayload(kind);
  if (!payload) return null;
  const filename = globalThis.kkuExportFilename(kind, payload);
  const blob = new Blob([JSON.stringify(payload, null, 1)], { type: 'application/json;charset=utf-8' });
  const blobUrl = URL.createObjectURL(blob);
  try {
    if (chrome.downloads?.download) {
      await chrome.downloads.download({ url: blobUrl, filename, conflictAction: 'uniquify', saveAs: false });
    } else {
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = filename;
      document.body.append(a);
      a.click();
      a.remove();
    }
  } finally {
    setTimeout(() => URL.revokeObjectURL(blobUrl), 8000);
  }
  return filename;
}
globalThis.kkuExportFromPopup = exportViaBlob;

async function init() {
  $('ver').textContent = 'v' + globalThis.KKU_VERSION;
  const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
  tab = active ?? null;
  try { currentHost = new URL(tab?.url ?? '').host; } catch { currentHost = ''; }
  boards = globalThis.KKU_BOARDS[currentHost] ?? [];
  $('site').textContent = currentHost && (boards.length || ['rule.konkuk.ac.kr', 'kis.kku.ac.kr'].includes(currentHost)) ? currentHost : '학교 사이트를 열지 않아도 수집해요';

  const s = await globalThis.kkuSettings();
  $('interval').value = String(s.intervalHours);
  $('keepMonths').value = String(s.keepMonths === 12 ? 12 : 6);
  $('keepMonths').addEventListener('change', async () => {
    await saveSettings({ keepMonths: Number($('keepMonths').value) });
    // 다음 전달 때 새 보관 기간으로 다시 보내도록 표시 (서버가 그 기간만큼 웹 앱에 남긴다)
    const { pending = {} } = await chrome.storage.local.get('pending');
    await chrome.storage.local.set({ pending: { ...pending, notices: true } });
    await renderCounts();
  });
  $('serverUrl').value = s.server;
  $('notify').checked = s.notify !== false;
  $('notify').addEventListener('change', async () => { await saveSettings({ notify: $('notify').checked }); });
  $('openApp').addEventListener('click', async () => { await send({ type: 'openApp' }); window.close(); });
  $('openHoney')?.addEventListener('click', async () => { await send({ type: 'openHoney' }); window.close(); });

  $('auto').addEventListener('change', async () => { await saveSettings({ auto: $('auto').checked }); });
  $('interval').addEventListener('change', async () => { await saveSettings({ intervalHours: Number($('interval').value) }); });
  $('serverUrl').addEventListener('change', async () => { await saveSettings({ server: $('serverUrl').value.trim() }); await renderServer(); });
  $('collectNow').addEventListener('click', async () => {
    heroStatus('');
    const res = await send({ type: 'collectNow' });
    if (!res?.ok) heroStatus(res?.error ?? '시작하지 못했습니다.', true);
  });
  $('collectAll3')?.addEventListener('click', async () => {
    heroStatus('공지 · 강의계획서 · 에타 3종 동시 수집 시작 중…');
    const force = !!$('sylForce')?.checked;
    const [year, term] = String($('sylTerm')?.value || 'ALL:ALL').split(':');
    const scope = String($('sylScope')?.value || 'all');
    const [nRes, kMsg, eMsg] = await Promise.all([
      send({ type: 'collectNow' }),
      sendToKisTab({ type: 'kisFetchAllSyllabi', force, year, term, scope }, '강의계획서 수집 시작', 'KIS 미열림(열면 동시 시작 가능)'),
      sendToEtTab({ type: 'etStartCrawl', scope, force }, '에타 수집 시작', true)
    ]);
    const nMsg = nRes?.ok ? '공지 수집 시작' : (nRes?.error || '공지 이미 수집 중');
    heroStatus(`${nMsg} · ${kMsg} · ${eMsg}`);
  });
  $('cancel').addEventListener('click', () => send({ type: 'cancel' }));
  $('sendNow').addEventListener('click', async () => {
    heroStatus('보내는 중…');
    const res = await send({ type: 'deliverNow' });
    const items = res?.delivery?.items ?? [];
    heroStatus(items.length ? '' : '보낼 자료가 없습니다.');
    await renderServer();
  });
  $('export').addEventListener('click', async () => {
    const fn = await exportViaBlob('notices');
    heroStatus(fn ? `저장 완료: ${fn}` : '저장할 공지가 없습니다.', !fn);
  });
  $('lecExport').addEventListener('click', async () => {
    const fn = await exportViaBlob('lectures');
    $('lecStatus').textContent = fn ? `저장 완료: ${fn}` : '저장할 시간표가 없습니다.';
  });
  $('sylExport')?.addEventListener('click', async () => {
    const fn = await exportViaBlob('syllabi');
    $('sylStatus').textContent = fn ? `저장 완료: ${fn}` : '저장할 강의계획서가 없습니다.';
  });
  $('revExport')?.addEventListener('click', async () => {
    const fn = await exportViaBlob('reviews');
    $('sylStatus').textContent = fn ? `저장 완료: ${fn}` : '저장할 에타 강의평이 없습니다.';
  });
  $('advSylExport')?.addEventListener('click', async () => {
    const fn = await exportViaBlob('syllabi');
    heroStatus(fn ? `저장 완료: ${fn}` : '저장할 강의계획서가 없습니다.', !fn);
  });
  $('clear').addEventListener('click', onClear);

  const { sylPref } = await chrome.storage.local.get('sylPref');
  if (sylPref?.term && $('sylTerm')) $('sylTerm').value = sylPref.term;
  if (sylPref?.scope && $('sylScope')) $('sylScope').value = sylPref.scope;
  const saveSylPref = async () => {
    await chrome.storage.local.set({ sylPref: { term: $('sylTerm')?.value, scope: $('sylScope')?.value } });
    await renderLectures();
  };
  $('sylTerm')?.addEventListener('change', saveSylPref);
  $('sylScope')?.addEventListener('change', saveSylPref);

  await renderSites();
  await refreshAll();
  renderServer();
  send({ type: 'seen' }).catch(() => {});

  await initReference(tab, currentHost);      // 학교 기본 정보 (reference-popup.js)

  if (currentHost === 'kis.kku.ac.kr' || currentHost === 'everytime.kr') $('semBox').open = true;
  async function sendToKisTab(payload, waitText, missingText, openIfMissing = true) {
    let targetTab = (currentHost === 'kis.kku.ac.kr' && tab?.id)
      ? tab
      : (await chrome.tabs.query({ url: '*://kis.kku.ac.kr/*' }))[0];
    if (!targetTab?.id) {
      if (!openIfMissing) return missingText;
      targetTab = await chrome.tabs.create({ url: 'https://kis.kku.ac.kr/', active: false });
    }
    if (openIfMissing) {
      for (let i = 0; i < 45; i++) {
        try {
          const ping = await chrome.tabs.sendMessage(targetTab.id, { type: 'kisPing' });
          if (ping?.ok) {
            if (i > 0) await new Promise((r) => setTimeout(r, 1200));
            break;
          }
        } catch {}
        await new Promise((r) => setTimeout(r, 650));
      }
    }
    try {
      const res = await chrome.tabs.sendMessage(targetTab.id, payload);
      if (payload?.year === 'ALL' && !res?.supportsAllTerms) {
        return '⚠ KIS 탭에 구버전 스크립트가 남아 있습니다. chrome://extensions 새로고침(🔄) 후 KIS 탭을 F5 새로고침하고 다시 눌러 주세요!';
      }
      return waitText;
    } catch {
      return 'KIS 로그인(또는 credentials.json 입력) 후 다시 눌러 주세요.';
    }
  }

  async function sendToEtTab(payload, waitText, openIfMissing = true) {
    const allEt = await chrome.tabs.query({ url: '*://everytime.kr/*' });
    let targetTab = allEt.find((t) => /\/lecture/.test(t.url || '')) || allEt[0];
    if (!targetTab?.id) {
      if (!openIfMissing) return '열려 있는 에브리타임 탭이 없습니다.';
      targetTab = await chrome.tabs.create({ url: 'https://everytime.kr/lecture', active: false });
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, 500));
        try {
          const ping = await chrome.tabs.sendMessage(targetTab.id, { type: 'etPing' });
          if (ping?.ok) break;
        } catch {}
      }
    } else if (!/\/lecture/.test(targetTab.url || '') && openIfMissing) {
      await chrome.tabs.update(targetTab.id, { url: 'https://everytime.kr/lecture' });
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, 500));
        try {
          const ping = await chrome.tabs.sendMessage(targetTab.id, { type: 'etPing' });
          if (ping?.ok) break;
        } catch {}
      }
    }
    try {
      const res = await chrome.tabs.sendMessage(targetTab.id, payload);
      return res?.message || waitText;
    } catch {
      return '에브리타임 탭을 새로고침(F5)하거나 로그인한 뒤 다시 눌러 주세요.';
    }
  }

  $('lecFetch')?.addEventListener('click', async () => {
    $('lecStatus').textContent = await sendToKisTab(
      { type: 'kisFetch' },
      '강의 목록을 요청했습니다. 잠시만 기다려 주세요…',
      'KIS(학사정보시스템) 탭을 열고 로그인한 뒤 눌러 주세요.'
    );
  });

  $('sylFetchAll')?.addEventListener('click', async () => {
    const force = !!$('sylForce')?.checked;
    const [year, term] = String($('sylTerm')?.value || 'ALL:ALL').split(':');
    const scope = String($('sylScope')?.value || 'all');
    const scopeLabel = scope === 'mine' ? ' (교양+컴공)' : '';
    const termLabel = year === 'ALL'
      ? (term === '2022' ? '2022~2026 전체 학기' : (term === '2023' ? '2023~2026 전체 학기' : '2024~2026 전체 학기'))
      : `${year}년 ${term === 'B01011' ? '1학기' : '2학기'}`;
    $('sylStatus').textContent = await sendToKisTab(
      { type: 'kisFetchAllSyllabi', force, year, term, scope },
      `${termLabel}${scopeLabel} 강의계획서 일괄 수집을 시작합니다…`,
      'KIS(학사정보시스템) 탭을 열고 로그인한 뒤 눌러 주세요.'
    );
  });

  $('sylStop')?.addEventListener('click', async () => {
    $('sylStatus').textContent = await sendToKisTab(
      { type: 'kisStopSyllabi' },
      '수집 중지를 요청했습니다…',
      '열려 있는 KIS 탭이 없습니다.',
      false
    );
  });

  $('etFetchAll')?.addEventListener('click', async () => {
    const scope = String($('sylScope')?.value || 'all');
    const force = !!$('sylForce')?.checked;
    $('sylStatus').textContent = '에브리타임 탭 연결 중…';
    $('sylStatus').textContent = await sendToEtTab(
      { type: 'etStartCrawl', scope, force },
      `에브리타임 강의평(${scope === 'mine' ? '교양+컴공' : '전체과목'}) 동시 수집을 시작합니다…`,
      true
    );
  });

  $('etExamBoost')?.addEventListener('click', async () => {
    $('sylStatus').textContent = '에브리타임 시험·후기 보강 준비 중…';
    $('sylStatus').textContent = await sendToEtTab(
      { type: 'etStartExam' },
      '에브리타임 시험정보·전체 후기 보강을 시작합니다…',
      true
    );
  });

  $('etStop')?.addEventListener('click', async () => {
    $('sylStatus').textContent = await sendToEtTab(
      { type: 'etStopCrawl' },
      '에브리타임 수집 중지를 요청했습니다…',
      false
    );
  });
  if (currentHost === 'rule.konkuk.ac.kr') $('semBox').open = true;

  if (boards.length) {
    $('tabBox').hidden = false;
    $('start').addEventListener('click', onStart);
    $('stop').addEventListener('click', onStop);
    pageReady = await pingPage();
    const { crawlState } = await chrome.storage.local.get('crawlState');
    renderTabState(crawlState ?? null);
  }

  let lecRefreshTimer = null;
  let lecRefreshBusy = false;
  const scheduleFullRefresh = (delay = 700) => {
    clearTimeout(lecRefreshTimer);
    lecRefreshTimer = setTimeout(async () => {
      if (lecRefreshBusy) { scheduleFullRefresh(500); return; }
      lecRefreshBusy = true;
      try {
        const loaded = await loadStored();
        await Promise.all([renderLectures(loaded.all), renderCounts(loaded)]);
      } catch {} finally {
        lecRefreshBusy = false;
      }
    }, delay);
  };

  function renderFastProgress(changes) {
    const sylSt = changes['syl:status']?.newValue;
    if (sylSt) {
      const sylRunning = sylSt?.state === 'running' && (Date.now() - (sylSt.at || 0) <= 45000);
      if ($('sylFetchAll')) $('sylFetchAll').disabled = sylRunning;
      if ($('sylStop')) $('sylStop').hidden = !sylRunning;
      if ($('sylProgress')) $('sylProgress').hidden = !sylRunning;
      if (sylRunning && sylSt?.total && $('sylBar') && $('sylProgText')) {
        const pct = Math.min(100, Math.round((sylSt.done / Math.max(1, sylSt.total)) * 100));
        $('sylBar').style.width = `${pct}%`;
        $('sylProgText').textContent = `${sylSt.done.toLocaleString('ko-KR')} / ${sylSt.total.toLocaleString('ko-KR')} (${pct}%) · ${sylSt.currentName || ''}`;
      }
      if (!sylRunning && sylSt?.message && $('sylStatus')) {
        $('sylStatus').className = 'status' + (sylSt.state === 'error' ? ' error' : '');
        $('sylStatus').textContent = sylSt.message;
      }
    }
    const etCrawl = changes.etCrawl?.newValue;
    if (etCrawl) {
      const etRunning = Boolean(etCrawl?.active && Array.isArray(etCrawl.queue) && etCrawl.queue.length > 0);
      if ($('etFetchAll')) $('etFetchAll').disabled = etRunning;
      if ($('etExamBoost')) $('etExamBoost').disabled = etRunning;
      if ($('etStop')) $('etStop').hidden = !etRunning;
      if ($('etProgress')) $('etProgress').hidden = !etRunning;
      if (etRunning && $('etBar') && $('etProgText')) {
        const qTot = etCrawl.queue.length;
        const qIdx = Math.min(qTot, Number(etCrawl.idx || 0));
        const epct = Math.min(100, Math.round((qIdx / Math.max(1, qTot)) * 100));
        $('etBar').style.width = `${epct}%`;
        const tag = etCrawl.mode === 'exam' ? '📝 시험·후기 보강' : '⭐ 에타 강의평';
        $('etProgText').textContent = `${tag} ${qIdx.toLocaleString('ko-KR')} / ${qTot.toLocaleString('ko-KR')} (${epct}%)`;
      }
    }
  }

  chrome.storage.onChanged.addListener(async (changes, area) => {
    try {
      if (area !== 'local') return;
      if (changes.job || changes.lastRun || changes.delivery || changes.settings || changes.crawlState) await renderHero();
      if (changes.crawlState && boards.length) {
        renderTabState(changes.crawlState.newValue ?? null);
        if (changes.crawlState.newValue && !changes.crawlState.newValue.running) { await renderBoards(); scheduleFullRefresh(100); }
      }
      if (changes.lastRun || changes.delivery) scheduleFullRefresh(150);
      if (changes['syl:status'] || changes.etCrawl) renderFastProgress(changes);
      const keys = Object.keys(changes);
      if (keys.some((k) => k.startsWith('lec:') || k.startsWith('syl:') || k.startsWith('rev:') || k === 'kis:status' || k === 'etCrawl')) {
        const finishedNow = changes['syl:status']?.newValue?.state === 'ok' || (changes.etCrawl?.oldValue?.active && !changes.etCrawl?.newValue?.active);
        scheduleFullRefresh(finishedNow ? 120 : 850);
      }
      if (changes.settings) await renderSites();
    } catch {}
  });
}

init();
