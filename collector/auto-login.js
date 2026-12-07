// 공지 줍줍 수집기 - 로컬 credentials.json 기반 KIS / 이음 자동 로그인 (비밀번호는 사용자 PC 파일에만 저장)
(() => {
  if (window.__kkuAutoLogin) return;
  window.__kkuAutoLogin = true;

  const TRY_CNT_KEY = `kku_autologin_cnt_${location.host}`;
  const TRY_AT_KEY = `kku_autologin_at_${location.host}`;
  const COOLDOWN_MS = 120 * 1000;

  function detectSite() {
    const h = location.host.toLowerCase();
    const full = (location.href + ' ' + document.referrer).toLowerCase();
    if (h === 'im.kku.ac.kr' || /im\.kku\.ac\.kr/.test(full)) return 'im';
    if (h === 'kis.kku.ac.kr' || /kis\.kku\.ac\.kr/.test(full)) return 'kis';
    return /community|notice|coursemos|lms/i.test(full) ? 'im' : 'kis';
  }

  function isVisible(el) {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden';
  }

  function setNativeValue(el, val) {
    try { el.focus(); } catch {}
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
    if (setter) setter.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'a', bubbles: true })); } catch {}
    try { el.blur(); } catch {}
  }

  function fullClick(el) {
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const cx = Math.round(rect.left + rect.width / 2);
    const cy = Math.round(rect.top + rect.height / 2);
    const opts = { bubbles: true, cancelable: true, view: window, clientX: cx, clientY: cy };
    try { el.focus?.(); } catch {}
    try { el.dispatchEvent(new PointerEvent('pointerdown', opts)); } catch {}
    el.dispatchEvent(new MouseEvent('mousedown', opts));
    try { el.dispatchEvent(new PointerEvent('pointerup', opts)); } catch {}
    el.dispatchEvent(new MouseEvent('mouseup', opts));
    el.dispatchEvent(new MouseEvent('click', opts));
    if (typeof el.click === 'function') el.click();
  }

  function findLoginElements() {
    const pwInputs = [...document.querySelectorAll('input[type="password"]')].filter((el) => isVisible(el) && !el.disabled);
    const pwEl = pwInputs[0];
    if (!pwEl) return null;
    const scope = pwEl.closest('form') || document;
    const textInputs = [...scope.querySelectorAll('input[type="text"], input[type="email"], input:not([type])')]
      .filter((el) => isVisible(el) && !el.disabled && !el.readOnly && el !== pwEl);
    const idEl = textInputs.find((el) => /id|user|login|emp|sno|hak|email/i.test(`${el.name} ${el.id} ${el.placeholder}`)) || textInputs[0];
    if (!idEl) return null;
    const allBtns = [...scope.querySelectorAll('button[type="submit"], input[type="submit"], button, a.btn, a[class*="login" i], input[type="button"]')]
      .filter((el) => isVisible(el));
    const btnText = (el) => (el.textContent || el.value || el.title || '').replace(/\s+/g, ' ').trim();
    const standardBtn =
      allBtns.find((el) => /^(로그인|login)$/i.test(btnText(el))) ||
      allBtns.find((el) => /submit/i.test(el.type || '')) ||
      allBtns.find((el) => !/(통합|외부인|간편|찾기|신청|등록)/.test(btnText(el)) && /로그인|login|확인|enter/i.test(btnText(el) + ' ' + (el.className || '')));
    // KIS(eXBuilder6)의 LOGIN 버튼은 텍스트가 없는 이미지형 div.cl-button 이므로 함께 탐색
    const clBtns = [...scope.querySelectorAll('.cl-button, [role="button"]')].filter((el) => isVisible(el));
    const clBtn = clBtns.find((el) => /로그인|login/i.test((el.textContent || el.title || el.getAttribute('aria-label') || '').trim()))
      || (clBtns.length > 0 && clBtns.length <= 3 ? clBtns[0] : null);
    return { idEl, pwEl, form: pwEl.closest('form'), submitBtn: standardBtn || clBtn };
  }

  async function tryAutoLogin() {
    try {
      const lastAt = Number(sessionStorage.getItem(TRY_AT_KEY) || 0);
      let cnt = Number(sessionStorage.getItem(TRY_CNT_KEY) || 0);
      if (lastAt && Date.now() - lastAt > COOLDOWN_MS) cnt = 0;
      if (cnt >= 3) return;
      const bodyTxt = String(document.body?.innerText || '');
      if (/비밀번호가?\s*일치하지|로그인에?\s*실패|잠금|오류\s*횟수/i.test(bodyTxt)) return;

      const els = findLoginElements();
      if (!els) return;

      const site = detectSite();
      const creds = await chrome.runtime.sendMessage({ type: 'getLocalCredentials', site });
      if (!creds?.ok || !creds.id || !creds.pw) return;

      sessionStorage.setItem(TRY_AT_KEY, String(Date.now()));
      sessionStorage.setItem(TRY_CNT_KEY, String(cnt + 1));

      // KIS(eXBuilder6)는 MAIN world(kis-hook.js)에서 직접 입력·포인터 클릭해야 프레임워크 핸들러가 동작함
      if (location.host.toLowerCase() === 'kis.kku.ac.kr') {
        window.postMessage({ source: 'kku-collector-cmd', type: 'kisAutoLogin', id: creds.id, pw: creds.pw }, location.origin);
        setTimeout(() => {
          try {
            if (findLoginElements()) {
              window.postMessage({ source: 'kku-collector-cmd', type: 'kisAutoLogin', id: creds.id, pw: creds.pw }, location.origin);
            }
          } catch {}
        }, 1200);
        return;
      }

      setNativeValue(els.idEl, creds.id);
      await new Promise((r) => setTimeout(r, 80));
      setNativeValue(els.pwEl, creds.pw);
      await new Promise((r) => setTimeout(r, 180));

      if (els.submitBtn) {
        fullClick(els.submitBtn);
      } else if (els.form) {
        if (typeof els.form.requestSubmit === 'function') els.form.requestSubmit();
        else els.form.submit();
      }
      setTimeout(() => {
        try {
          if (findLoginElements()) {
            els.pwEl.focus();
            for (const evType of ['keydown', 'keypress', 'keyup']) {
              els.pwEl.dispatchEvent(new KeyboardEvent(evType, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }));
            }
          }
        } catch {}
      }, 400);
    } catch {}
  }

  // SPA/eXBuilder6 로그인 화면이 늦게 그려지는 경우도 최대 6초 감시
  let done = false;
  const runOnce = () => {
    if (done) return;
    if (findLoginElements()) {
      done = true;
      tryAutoLogin();
    }
  };
  setTimeout(runOnce, 500);
  const obs = new MutationObserver(runOnce);
  if (document.documentElement) obs.observe(document.documentElement, { childList: true, subtree: true });
  setTimeout(() => obs.disconnect(), 6000);
})();
