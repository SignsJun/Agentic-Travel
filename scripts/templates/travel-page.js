(() => {
  'use strict';
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const panels = [...document.querySelectorAll('[role="tabpanel"]')];
  const saveKey = document.body.dataset.saveKey;
  const toast = document.getElementById('toast');
  let toastTimer;
  function notify(message) {
    toast.textContent = message;
    toast.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('visible'), 2600);
  }
  function selectDay(tab, focus = false) {
    for (const item of tabs) {
      const active = item === tab;
      item.setAttribute('aria-selected', String(active));
      item.tabIndex = active ? 0 : -1;
    }
    for (const panel of panels) panel.hidden = panel.id !== tab.getAttribute('aria-controls');
    if (focus) tab.focus();
  }
  for (const [index, tab] of tabs.entries()) {
    tab.addEventListener('click', () => selectDay(tab));
    tab.addEventListener('keydown', (event) => {
      let next;
      if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = tabs.length - 1;
      if (next !== undefined) { event.preventDefault(); selectDay(tabs[next], true); }
    });
  }
  for (const button of document.querySelectorAll('[data-open-day]')) {
    button.addEventListener('click', () => {
      const tab = document.getElementById('tab-' + button.dataset.openDay);
      if (!tab) return;
      selectDay(tab, true);
      document.getElementById('dated-plan').scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'start'});
    });
  }
  const saveButton = document.querySelector('.save-button');
  function renderFavorite(saved) {
    saveButton.setAttribute('aria-pressed', String(saved));
    saveButton.querySelector('span').textContent = saved ? '已收藏' : '收藏行程';
  }
  try { renderFavorite(localStorage.getItem(saveKey) === 'true'); } catch (_) { /* The page still works without storage. */ }
  saveButton.addEventListener('click', () => {
    const saved = saveButton.getAttribute('aria-pressed') !== 'true';
    try {
      if (saved) localStorage.setItem(saveKey, 'true'); else localStorage.removeItem(saveKey);
      renderFavorite(saved);
      notify(saved ? '已收藏在此浏览器，下次打开还在。' : '已取消收藏。');
    } catch (_) { notify('浏览器未允许本地保存，可下载行程单留存。'); }
  });
  for (const checkbox of document.querySelectorAll('[data-check]')) {
    const key = saveKey + ':check:' + checkbox.dataset.check;
    try { checkbox.checked = localStorage.getItem(key) === 'true'; } catch (_) { /* Optional persistence. */ }
    checkbox.addEventListener('change', () => {
      try { localStorage.setItem(key, String(checkbox.checked)); }
      catch (_) { notify('这次勾选未能保存，关闭页面后不会保留。'); }
    });
  }
  document.querySelector('.export-button').addEventListener('click', () => {
    const text = document.getElementById('itinerary-text').value;
    const url = URL.createObjectURL(new Blob(['\ufeff', text], {type: 'text/plain;charset=utf-8'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = document.title.replace(/\s*·\s*寻游$/, '') + '-行程单.txt';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    notify('已准备好完整行程单，请查看浏览器下载。');
  });
  document.querySelector('.print-button').addEventListener('click', () => window.print());
})();
