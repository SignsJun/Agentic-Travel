(() => {
  const key = document.body.dataset.saveKey;
  const notice = document.querySelector('[role=status]');
  const save = document.querySelector('.save');
  const checkboxes = document.querySelectorAll('[data-check]');
  if (window !== window.top) document.body.classList.add('embedded');
  for (const photo of document.querySelectorAll('.place-photo')) {
    photo.onerror = () => photo.remove();
    if (photo.complete && !photo.naturalWidth) photo.remove();
  }
  function read(id) {
    try { return localStorage.getItem(id) === 'true'; } catch { return false; }
  }
  function write(id, value) {
    try { localStorage.setItem(id, String(value)); }
    catch { notice.textContent = '浏览器没有保存这次修改。'; }
  }
  function favorite(on) {
    save.setAttribute('aria-pressed', String(on));
    save.textContent = on ? '已收藏' : '收藏行程';
  }
  favorite(read(key));
  save.onclick = () => {
    const on = save.getAttribute('aria-pressed') !== 'true';
    write(key,on);
    favorite(read(key));
  };
  for (const box of checkboxes) {
    const id = key + ':check:' + box.dataset.check;
    box.checked = read(id);
    box.onchange = () => write(id,box.checked);
  }
  document.querySelectorAll('.print').forEach(button => button.onclick = () => window.print());
  document.querySelector('.text').onclick = () => {
    const a = document.createElement('a');
    const data = document.querySelector('textarea').value;
    a.href = URL.createObjectURL(new Blob(['\ufeff',data], {type:'text/plain;charset=utf-8'}));
    a.download = document.title + '.txt';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href),30000);
  };
})();
