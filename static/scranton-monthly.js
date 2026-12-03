// Monthly review (Lu, 12-03): per teammate and model, how often its work was sent back in review,
// how much of what Lu said about it was a correction, how often she had to chase it. Lives in the
// Report's full-page section; opened from the Report's "Monthly" tab.
(function () {
    'use strict';
    const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const ic = (n, s) => (window.scIcon ? window.scIcon(n, s || 18) : '');
    const api = (path) => fetch(path, { headers: { 'X-Session-Token': window.SESSION_TOKEN } }).then((r) => r.json());
    const ym = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
    const now = new Date();
    const THIS = ym(now), LAST = ym(new Date(now.getFullYear(), now.getMonth() - 1, 1));
    let month = LAST, seq = 0;
    const monthName = (m) => new Date(m + '-01T12:00:00').toLocaleDateString([], { month: 'long', year: 'numeric' });
    const pct = (n) => (n == null ? '–' : `${n}%`);
    const usd = (n) => (n == null ? '–' : '$' + (n >= 100 ? Math.round(n).toLocaleString('en-US') : n.toFixed(2)));

    const head = () => `<div class="sc-page-head sc-rp-head">
        <span class="sc-page-ic" aria-hidden="true">${ic('chart', 20)}</span><h1>Report</h1>
        <div class="sc-tabs sc-rp-range" role="tablist" aria-label="Period">
            <button type="button" class="sc-tab" role="tab" aria-selected="false" data-mo-report="7">This week</button>
            <button type="button" class="sc-tab" role="tab" aria-selected="false" data-mo-report="30">30 days</button>
            <button type="button" class="sc-tab active" role="tab" aria-selected="true">Monthly</button>
        </div>
        <button type="button" class="sc-page-x sc-inbox-x" data-close-report aria-label="Close report">${ic('close', 20)}</button></div>`;

    function table(rows, prev) {
        const was = Object.fromEntries((prev || []).map((r) => [r.name, r]));
        const model = (r) => (r.models || []).map((m) => esc(m.model) + (r.models.length > 1 ? ` ${m.share}%` : '')).join(', ') || '–';
        const delta = (r) => {
            const o = was[r.name];
            if (!o || o.return_pct == null || r.return_pct == null || !r.reviewed) return '';
            const d = r.return_pct - o.return_pct;
            return d ? `<small class="${d > 0 ? 'up' : 'down'}">${d > 0 ? '+' : ''}${d}</small>` : '';
        };
        return `<div class="sc-mo-table" role="table" aria-label="Teammates this month">
            <div class="sc-mo-row sc-mo-th" role="row"><span role="columnheader">Teammate</span><span role="columnheader">Model</span>
                <span role="columnheader" class="num">Reviewed</span><span role="columnheader" class="num">Sent back</span>
                <span role="columnheader" class="num">You on it</span><span role="columnheader" class="num">Corrections</span>
                <span role="columnheader" class="num">Chased</span><span role="columnheader" class="num">API price</span></div>
            ${rows.map((r) => `<div class="sc-mo-row" role="row">
                <span role="cell" class="who"><span class="sc-rp-av">${window.scAvatarHtml ? window.scAvatarHtml(r.name) : ''}</span><b>${esc(r.label)}</b></span>
                <span role="cell" class="model" title="${r.model_from === 'setting' ? 'From its settings: no session log to read' : 'From its session logs'}">${model(r)}${r.model_from === 'setting' && (r.models || []).length ? ' *' : ''}</span>
                <span role="cell" class="num">${r.reviewed || '–'}</span>
                <span role="cell" class="num${r.return_pct >= 30 && r.reviewed >= 10 ? ' hot' : ''}">${r.reviewed ? pct(r.return_pct) : '–'}${delta(r)}</span>
                <span role="cell" class="num">${r.lu_about || '–'}</span>
                <span role="cell" class="num">${r.lu_about ? pct(r.correction_pct) : '–'}</span>
                <span role="cell" class="num">${r.nudges || '–'}</span>
                <span role="cell" class="num">${usd(r.usd)}</span></div>`).join('')}
        </div>`;
    }

    function paint(s, d, note) {
        const tabs = `<div class="sc-tabs" role="tablist" aria-label="Month">${[[LAST, monthName(LAST)], [THIS, monthName(THIS) + ' so far']].map(([m, l]) =>
            `<button type="button" class="sc-tab${m === month ? ' active' : ''}" role="tab" aria-selected="${m === month}" data-mo-month="${m}">${esc(l)}</button>`).join('')}</div>`;
        let body = '';
        if (note) body = `<p class="sc-rp-muted">${note}</p>`;
        else {
            const y = (d.you || {}).decisions || {};
            body = `<h2>What to look at</h2>
                ${(d.lines || []).length ? `<ol class="sc-mo-lines">${d.lines.map((l) => `<li>${esc(l)}</li>`).join('')}</ol>`
                    : '<p class="sc-rp-sum">Nothing stands out: no teammate is sent back or corrected clearly more than the others.</p>'}
                <h2>By teammate</h2>
                ${table(d.teammates || [], (d.prev || {}).teammates)}
                <h2>Where you were needed</h2>
                <p class="sc-rp-sum">You picked an option <b>${y.choice || 0}</b> times, said 「合」 <b>${y.merge || 0}</b> times, asked for changes <b>${y.feedback || 0}</b> times and chased <b>${y.nudge || 0}</b> times.</p>
                <p class="sc-rp-note">Sent back: share of review verdicts (QA, visual, first review, legal; also picture checks without a commit) that said 要改. Corrections: share of what you said about its work that reads like a correction ("不对", "重做", "太…了"); found by words, so a hint only. Chased: your "进度？", "还没好？". * model from its settings: Cursor and Gemini keep no log Scranton can read. ${d.unattributed_verdicts ? `${d.unattributed_verdicts} verdicts could not be matched to a teammate.` : ''}</p>`;
        }
        s.innerHTML = `<div class="sc-rp sc-mo">${head()}<div class="sc-mo-bar">${tabs}</div>${body}</div>`;
    }

    async function load(s) {
        const mine = ++seq;
        paint(s, null, `Reading ${esc(monthName(month))}…`);
        for (let i = 0; i < 30; i++) {
            const d = await api(`/api/scranton/monthly?month=${month}`).catch(() => ({ error: 'failed' }));
            if (mine !== seq || s.dataset.page !== 'monthly' || s.classList.contains('hidden')) return;
            if (d.pending) { await new Promise((r) => setTimeout(r, 4000)); continue; }
            if (d.error) { paint(s, null, 'Could not read this month just now. Close this page and open it again.'); return; }
            paint(s, d);
            return;
        }
        paint(s, null, 'Still reading the session logs. Open it again in a minute.');
    }

    function open() {
        if (!window.scReportShow) return;
        const s = window.scReportShow('sc-report-row', 'monthly');
        if (!s.dataset.monthlyBound) {
            s.dataset.monthlyBound = '1';
            s.addEventListener('click', (e) => {
                if (s.dataset.page !== 'monthly') return;
                const m = e.target.closest('[data-mo-month]'), r = e.target.closest('[data-mo-report]');
                if (m && m.dataset.moMonth !== month) { month = m.dataset.moMonth; load(s); }
                if (r && window.scOpenReport) window.scOpenReport();
            });
        }
        load(s);
    }
    window.scOpenMonthly = open;
})();
