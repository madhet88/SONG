(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const csrf = ($('meta[name=csrf]') || {}).content || '';

  // الثيم والقائمة
  const themeBtn = $('#themeBtn');
  if (themeBtn) themeBtn.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('theme', next); } catch (e) {}
  });
  const menuBtn = $('#menuBtn');
  if (menuBtn) menuBtn.addEventListener('click', () => document.body.classList.toggle('nav-open'));

  // تأكيد الحذف
  $$('form[data-confirm]').forEach(f => f.addEventListener('submit', e => {
    if (!confirm(f.dataset.confirm)) e.preventDefault();
  }));

  // نسخ الرابط
  $$('[data-copy]').forEach(b => b.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(location.origin + b.dataset.copy);
      const old = b.textContent; b.textContent = b.dataset.done;
      setTimeout(() => { b.textContent = old; }, 1500);
    } catch (e) {}
  }));

  // الرسم البياني
  const ch = $('[data-chart]');
  if (ch) {
    const d = JSON.parse(ch.dataset.chart);
    const max = Math.max(1, ...d.views, ...d.unlocks);
    d.labels.forEach((lab, i) => {
      const col = document.createElement('div'); col.className = 'col';
      const bars = document.createElement('div'); bars.className = 'bars';
      [['v', d.views[i]], ['u', d.unlocks[i]]].forEach(([c, n]) => {
        const b = document.createElement('i'); b.className = c; b.title = n;
        b.style.height = (n / max * 100) + '%'; bars.appendChild(b);
      });
      const s = document.createElement('small'); s.textContent = lab;
      col.append(bars, s); ch.appendChild(col);
    });
  }

  // منشئ الخطوات: أزرار يوتيوب/تيك توك/ديسكورد + معاينة مباشرة
  const box = $('#acts');
  if (box) {
    const ui = JSON.parse(box.dataset.ui), S = ui.strings;
    const info = {};
    ui.groups.forEach(g => g.types.forEach(t => { info[t.type] = t; }));
    const icons = { yt: '▶', tt: '♪', dc: '◆', web: '↗', ad: '★' };
    const max = +box.dataset.max || 8;
    const list = $('#actList'), hidden = $('#actionsInput'), palette = $('#palette');
    const pv = $('#pv'), pvActs = $('#pvActs'), pvTitle = $('#pvTitle'), pvImg = $('#pvImg');
    const rows = () => $$('.arow', list);
    const render = () => {
      pvTitle.textContent = $('#title').value.trim() || pv.dataset.name;
      pvActs.textContent = '';
      let afterAd = 0;
      rows().forEach(r => {
        if (afterAd) { afterAd++; return; }
        const t = info[r.dataset.type];
        const li = document.createElement('li'), b = document.createElement('button');
        b.type = 'button'; b.className = 'act ' + t.cls; b.disabled = true;
        const ic = document.createElement('span'); ic.className = 'ico'; ic.textContent = icons[t.cls];
        const lb = document.createElement('span'); lb.textContent = t.label;
        b.append(ic, lb); li.appendChild(b); pvActs.appendChild(li);
        if (r.dataset.type === 'ad') afterAd = 1;
      });
      if (afterAd > 1) {
        const li = document.createElement('li'); li.className = 'locked-note';
        li.textContent = '🔒 ' + (afterAd - 1) + ' · ' + pv.dataset.after; pvActs.appendChild(li);
      }
      $('#pvCount').textContent = '0/' + rows().length;
      $('#pvUrl').textContent = location.origin + '/l/xxxxxxx';
    };
    const showImg = (src) => { if (src) { pvImg.src = src; pvImg.hidden = false; } else { pvImg.hidden = true; } };
    showImg(pv.dataset.bg);
    const fileIn = $('#bg');
    fileIn.addEventListener('change', () => {
      const f = fileIn.files[0];
      showImg(f ? URL.createObjectURL(f) : pv.dataset.bg);
    });
    const rmBg = $('#rmBg');
    if (rmBg) rmBg.addEventListener('change', () => { if (rmBg.checked && !fileIn.files[0]) showImg(''); else if (!fileIn.files[0]) showImg(pv.dataset.bg); });
    $('#title').addEventListener('input', render);
    const mkBtn = (txt, cls, fn) => { const b = document.createElement('button'); b.type = 'button'; b.className = cls; b.textContent = txt; b.addEventListener('click', fn); return b; };
    const add = (a) => {
      const t = info[a.type]; if (!t) return;
      const row = document.createElement('div'); row.className = 'arow'; row.dataset.type = a.type;
      const badge = document.createElement('span'); badge.className = 'abadge ' + t.cls; badge.textContent = icons[t.cls] + ' ' + t.label;
      let field;
      if (a.type === 'ad') {
        field = document.createElement('select'); field.dataset.role = 'ad';
        const o0 = document.createElement('option'); o0.value = '0'; o0.textContent = S.random_ad; field.appendChild(o0);
        ui.ads.forEach(([id, label]) => { const o = document.createElement('option'); o.value = id; o.textContent = label; if (+a.ad === +id) o.selected = true; field.appendChild(o); });
      } else {
        field = document.createElement('input'); field.type = 'url'; field.dir = 'ltr'; field.value = a.url || ''; field.placeholder = t.ph;
      }
      const ctl = document.createElement('div'); ctl.className = 'ctl';
      ctl.append(
        mkBtn(S.move_up, 'btn sm', () => { if (row.previousElementSibling) { list.insertBefore(row, row.previousElementSibling); render(); } }),
        mkBtn(S.move_down, 'btn sm', () => { if (row.nextElementSibling) { list.insertBefore(row.nextElementSibling, row); render(); } }),
        mkBtn(S.f_remove, 'btn sm danger', () => { row.remove(); render(); }));
      row.append(badge, field, ctl); list.appendChild(row); render();
    };
    ui.groups.forEach(g => {
      const wrap = document.createElement('div'); wrap.className = 'pgroup';
      const h = document.createElement('div'); h.className = 'pgroup-h'; h.textContent = g.label;
      const bs = document.createElement('div'); bs.className = 'pbtns';
      g.types.forEach(t => bs.appendChild(mkBtn(t.label, 'pbtn ' + t.cls, () => { if (rows().length < max) add({ type: t.type }); })));
      wrap.append(h, bs); palette.appendChild(wrap);
    });
    JSON.parse(box.dataset.initial).forEach(add);
    $('#linkForm').addEventListener('submit', () => {
      hidden.value = JSON.stringify(rows().map(r => {
        const f = $('input, select', r);
        return { type: r.dataset.type, url: f.tagName === 'INPUT' ? f.value.trim() : '', ad: f.tagName === 'SELECT' ? +f.value : 0 };
      }));
    });
    render();
  }

  // صفحة القفل
  const L = $('.locker');
  if (L) {
    const slug = L.dataset.slug, total = +L.dataset.total;
    const bar = $('.bar i', L), cnt = $('.count', L), ub = $('#unlockBtn');
    const post = async (u) => {
      try {
        const r = await fetch(u, { method: 'POST', headers: { 'X-CSRF': csrf }, credentials: 'same-origin' });
        return { ok: r.ok, d: await r.json().catch(() => ({})) };
      } catch (e) { return { ok: false, d: {} }; }
    };
    const update = () => {
      const n = $$('.act.is-done', L).length;
      cnt.textContent = n + '/' + total;
      bar.style.width = (n / total * 100) + '%';
      ub.disabled = n < total;
    };
    update();
    $$('.act', L).forEach(b => b.addEventListener('click', async () => {
      if (b.disabled) return;
      b.disabled = true;
      const w = window.open('about:blank', '_blank');   // فتح متزامن عشان البوب-أب ما يتحظرش
      const lbl = $('.lbl', b);
      const r = await post(`/l/${slug}/go/${b.dataset.idx}`);
      if (!r.ok) { if (w) w.close(); b.disabled = false; alert(L.dataset.err); return; }
      if (r.d.url) {
        if (w) { try { w.opener = null; } catch (e) {} w.location.href = r.d.url; }
        else window.open(r.d.url, '_blank', 'noopener');
      } else if (w) { w.close(); }
      let left = r.d.wait || 0;
      const finish = async () => {
        const x = await post(`/l/${slug}/done/${b.dataset.idx}`);
        if (x.ok) { b.classList.add('is-done'); $('.ico', b).textContent = '✓'; lbl.textContent = b.dataset.label; update(); if (x.d.reload) location.reload(); }
        else { b.disabled = false; lbl.textContent = b.dataset.label; }
      };
      const tick = () => {
        if (left > 0) { lbl.textContent = L.dataset.wait.replace('{n}', left--); setTimeout(tick, 1000); }
        else finish();
      };
      tick();
    }));
    // مشاهدة محتسبة: بعد ما الزائر يقعد ويتفاعل (التوكن موقّع من السيرفر)
    if (L.dataset.vt) {
      let seen = 0, touched = false, sent = false;
      ['pointerdown', 'keydown', 'scroll', 'touchstart', 'mousemove'].forEach(ev => addEventListener(ev, () => { touched = true; }, { passive: true, once: true }));
      const iv = setInterval(() => {
        if (document.visibilityState === 'visible') seen++;
        if (!sent && seen >= 6 && touched) {
          sent = true; clearInterval(iv);
          fetch(`/l/${slug}/view`, { method: 'POST', headers: { 'X-CSRF': csrf, 'X-VT': L.dataset.vt }, credentials: 'same-origin' }).catch(() => {});
        }
      }, 1000);
    }
    ub.addEventListener('click', async () => {
      ub.disabled = true; const old = ub.textContent; ub.textContent = L.dataset.unlocking;
      const r = await post(`/l/${slug}/unlock`);
      if (r.ok && /^https?:\/\//i.test(r.d.url || '')) { location.href = r.d.url; }
      else { ub.textContent = old; ub.disabled = false; alert(L.dataset.err); }
    });
  }
})();
