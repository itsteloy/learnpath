(function () {
  const config = window.LDM_REALTIME || {};
  if (!config.stateUrl) return;
  if (document.getElementById('quiz-config')) return;
  if (document.getElementById('match-config')) return;
  if (document.getElementById('phaser-config')) return;

  const POLL_VISIBLE_MS = 3000;
  const POLL_HIDDEN_MS = 15000;
  let currentVersion = config.initialVersion || null;
  let inFlight = false;
  let formSnapshot = snapshotForms();

  function hasActiveEditingTarget() {
    const el = document.activeElement;
    if (!el) return false;
    const tag = (el.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
  }

  function snapshotForms() {
    return Array.from(document.querySelectorAll('form')).map(form => {
      try {
        return new URLSearchParams(new FormData(form)).toString();
      } catch (err) {
        return '';
      }
    }).join('|');
  }

  function hasDirtyForm() {
    return snapshotForms() !== formSnapshot;
  }

  function hasActiveMatching() {
    return Boolean(document.querySelector('[data-matching-widget][data-matching-active="1"]'));
  }

  function shouldPauseSync() {
    return hasActiveEditingTarget() || hasDirtyForm() || hasActiveMatching() || document.body.dataset.realtimePause === 'true';
  }

  function targetSelector() {
    if (document.querySelector('.main-content')) return '.main-content';
    if (document.querySelector('.admin-shell')) return '.admin-shell';
    if (document.querySelector('main')) return 'main';
    return null;
  }

  function runScripts(container) {
    container.querySelectorAll('script').forEach(oldScript => {
      const script = document.createElement('script');
      Array.from(oldScript.attributes).forEach(attr => script.setAttribute(attr.name, attr.value));
      script.textContent = oldScript.textContent;
      oldScript.replaceWith(script);
    });
  }

  async function refreshPageContent() {
    if (shouldPauseSync()) return;
    const selector = targetSelector();
    if (!selector) return;

    const response = await fetch(window.location.href, {
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
        'X-Realtime-Sync': '1'
      },
      cache: 'no-store'
    });
    if (!response.ok) return;

    const html = await response.text();
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const fresh = doc.querySelector(selector);
    const current = document.querySelector(selector);
    if (!fresh || !current) return;

    current.innerHTML = fresh.innerHTML;
    runScripts(current);
    formSnapshot = snapshotForms();
    document.dispatchEvent(new CustomEvent('ldm:realtime-updated', { detail: { selector } }));
  }

  async function poll() {
    if (inFlight) return;
    inFlight = true;
    try {
      const response = await fetch(config.stateUrl, { cache: 'no-store' });
      if (!response.ok) return;
      const data = await response.json();
      if (!currentVersion) {
        currentVersion = data.version;
        return;
      }
      if (data.version && data.version !== currentVersion) {
        currentVersion = data.version;
        await refreshPageContent();
      }
    } catch (err) {
      // Keep polling quietly; network hiccups should not interrupt the user.
    } finally {
      inFlight = false;
    }
  }

  function schedule() {
    poll();
    window.setTimeout(schedule, document.hidden ? POLL_HIDDEN_MS : POLL_VISIBLE_MS);
  }

  window.addEventListener('pageshow', function () {
    formSnapshot = snapshotForms();
  });
  document.addEventListener('submit', function () {
    document.body.dataset.realtimePause = 'true';
  }, true);

  schedule();
})();
