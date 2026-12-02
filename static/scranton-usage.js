// Usage (Lu, 12-01, after OpenBot's usage page): how full each plan is, what the team used per day,
// and who and which model used it, with what that would cost at API list prices. One page; it
// reads what the Report already reads (session logs on this Mac) plus Agent Monitor's plan numbers.
(function () {
    'use strict';
    const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const ic = (n, s) => (window.scIcon ? window.scIcon(n, s || 18) : '');
    const api = (path) => fetch(path, { headers: { 'X-Session-Token': window.SESSION_TOKEN } }).then((r) => r.json());
    const label = (h) => (window.scLabelOf ? window.scLabelOf(h) : h);
    const fmtTok = (n) => n >= 1e9 ? (n / 1e9).toFixed(2) + ' B' : n >= 1e6 ? (n / 1e6).toFixed(1) + ' M' : n >= 1e3 ? Math.round(n / 1e3) + ' K' : String(n);
    const usd = (n) => '$' + (n >= 100 ? Math.round(n).toLocaleString('en-US') : Number(n || 0).toFixed(2));
    const APPS = { claude: 'Claude', codex: 'ChatGPT' };
    let days = 7, metric = 'usd', tab = 'agents', seq = 0;

    function sideRow() {
        if (document.getElementById('sc-usage-row')) return true;
        const after = document.getElementById('sc-report-row');
        if (!after) return false;
        const row = document.createElement('button');
        row.id = 'sc-usage-row';
        row.type = 'button';
        row.className = 'sc-side-row';
        row.innerHTML = `${ic('dashboard', 18)}<span class="sc-side-label">Usage</span>`;
        row.onclick = () => open();
        after.after(row);
        return true;
    }

    // ---- plans: one ring per window -------------------------------------------------------
    function when(t) {
        const d = new Date(t * 1000), now = new Date();
        const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        if (d.toDateString() === now.toDateString()) return hm;
        return `${d.toLocaleDateString([], { weekday: 'short' })} ${hm}`;
    }
    function ring(p) {
        const r = 22, c = 2 * Math.PI * r, used = Math.round(p.pct);
        const tone = p.stale ? 'old' : used >= 95 ? 'full' : used >= 80 ? 'high' : 'ok';
        return `<div class="sc-us-plan${p.stale ? ' stale' : ''}">
            <svg class="sc-us-ring ${tone}" viewBox="0 0 56 56" width="56" height="56" role="img" aria-label="${used}% used">
                <circle cx="28" cy="28" r="${r}" class="track"/>
                <circle cx="28" cy="28" r="${r}" class="fill" stroke-dasharray="${(c * used / 100).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 28 28)"/>
                <text x="28" y="32" text-anchor="middle">${used}%</text></svg>
            <span class="sc-us-plan-t"><b>${esc(p.name)}</b><small>${esc(p.label || 'Plan')}</small>
            <small>${p.stale ? `Old reading (${p.age_min >= 120 ? Math.round(p.age_min / 60) + ' h' : p.age_min + ' min'} ago)` : p.resets ? `Resets ${when(p.resets)}` : 'No reset time given'}</small></span></div>`;
    }

    // ---- per day: stacked bars, Claude under ChatGPT ---------------------------------------
    function chart(series) {
        const val = (d, a) => ((d.apps || {})[a] || {})[metric] || 0;
        const tot = (d) => val(d, 'claude') + val(d, 'codex');
        const max = Math.max(...series.map(tot));
        if (!(max > 0)) return '<p class="sc-rp-muted">Nothing was used in this period.</p>';
        const fmt = metric === 'usd' ? (n) => (n >= 10 ? '$' + Math.round(n).toLocaleString('en-US') : usd(n)) : fmtTok;
        const every = series.length > 16 ? 5 : series.length > 9 ? 2 : 1;
        return `<div class="sc-us-chart" role="img" aria-label="Use per day">
            <div class="sc-us-yaxis"><span>${fmt(max)}</span><span>${fmt(max / 2)}</span><span>0</span></div>
            <div class="sc-us-bars">${series.map((d, i) => {
                const dt = new Date(d.day + 'T12:00:00');
                const tip = `${dt.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })}: ${fmt(tot(d))} (Claude ${fmt(val(d, 'claude'))}, ChatGPT ${fmt(val(d, 'codex'))})`;
                return `<div class="sc-us-col" title="${esc(tip)}">
                    <div class="sc-us-stack"><i class="codex" style="height:${(100 * val(d, 'codex') / max).toFixed(2)}%"></i><i class="claude" style="height:${(100 * val(d, 'claude') / max).toFixed(2)}%"></i></div>
                    <span>${(series.length - 1 - i) % every === 0 ? dt.toLocaleDateString([], { month: 'numeric', day: 'numeric' }) : ''}</span></div>`;
            }).join('')}</div></div>
            <div class="sc-us-legend"><span><i class="claude"></i>Claude</span><span><i class="codex"></i>ChatGPT</span></div>`;
    }

    function rows(t) {
        const list = tab === 'agents' ? (t.agents || []).filter((a) => a.tokens > 0) : (t.by_model || []).filter((m) => m.tokens > 1000 || m.priced);
        const key = (x) => (metric === 'usd' ? (x.usd || 0) : x.tokens);
        const sorted = list.slice().sort((a, b) => key(b) - key(a));
        const max = Math.max(1, ...sorted.map(key));
        if (!sorted.length) return '<p class="sc-rp-muted">Nothing to show for this period.</p>';
        return `<div class="sc-rp-list">${sorted.map((x) => {
            const name = tab === 'agents'
                ? `<span class="sc-rp-av">${window.scAvatarHtml ? window.scAvatarHtml(x.agent) : ''}</span><span class="sc-rp-t"><b>${esc(label(x.agent))}</b><small>${(x.models || []).map((m) => esc(m.model || 'model not named')).join(', ') || '&nbsp;'}</small></span>`
                : `<span class="sc-rp-t"><b>${esc(x.model || 'Model not named in the log')} <span class="sc-rp-app">${esc(APPS[x.app] || x.app)}</span></b><small>${x.priced ? 'Priced from the list' : 'No price on file'}</small></span>`;
            const has = tab === 'agents' ? x.usd != null : x.priced;
            return `<div class="sc-rp-row static">${name}
                <span class="sc-rp-bar"><i style="width:${Math.round((key(x) / max) * 100)}%"></i></span>
                <span class="sc-us-nums"><b>${has ? usd(x.usd || 0) : '–'}</b><small>${fmtTok(x.tokens)}</small></span></div>`;
        }).join('')}</div>`;
    }

    const tabs = (name, cur, items) => `<div class="sc-tabs" role="tablist">${items.map(([k, l]) => `<button type="button" class="sc-tab${cur === k ? ' active' : ''}" role="tab" data-${name}="${k}" aria-selected="${cur === k}">${l}</button>`).join('')}</div>`;
    const head = () => `<div class="sc-page-head sc-rp-head">
        <span class="sc-page-ic" aria-hidden="true">${ic('dashboard', 20)}</span><h1>Usage</h1>
        ${tabs('udays', days, [[7, '7 days'], [30, '30 days']])}
        <button type="button" class="sc-page-x sc-inbox-x" data-close-report aria-label="Close usage">${ic('close', 20)}</button></div>`;

    let last = null, plans = [];
    function paint(s, note) {
        const t = last;
        const plansHtml = plans.length
            ? `<div class="sc-us-plans">${plans.map(ring).join('')}</div>`
            : '<p class="sc-rp-muted">No plan numbers. They come from Agent Monitor on this Mac.</p>';
        let body;
        if (note) body = `<p class="sc-rp-muted">${note}</p>`;
        else {
            const noPrice = (t.by_model || []).filter((m) => !m.priced && m.tokens > 1000).map((m) => m.model || 'unnamed');
            const nc = (t.not_counted || []).map(label);
            body = `<div class="sc-us-total">
                    <div><b>${usd(t.usd || 0)}</b><span>at API list prices. You pay flat-rate plans, so this is a comparison, not a bill.</span></div>
                    <div><b>${fmtTok(t.total || 0)}</b><span>tokens, ${Math.round(100 * (t.cached || 0) / Math.max(1, t.total || 0))}% of them re-read from the session.</span></div></div>
                <div class="sc-us-bar-head"><h2>Per day</h2>${tabs('umetric', metric, [['usd', 'Cost'], ['tokens', 'Tokens']])}</div>
                ${chart(t.series || [])}
                <div class="sc-us-bar-head"><h2>Who used it</h2>${tabs('utab', tab, [['agents', 'Teammate'], ['models', 'Model']])}</div>
                ${rows(t)}
                <p class="sc-rp-note">List prices per million tokens, standard tier, read on ${esc((t.prices || {}).as_of || '')} from <a href="${esc(((t.prices || {}).sources || {}).claude || '#')}" target="_blank" rel="noopener">Claude's</a> and <a href="${esc(((t.prices || {}).sources || {}).codex || '#')}" target="_blank" rel="noopener">OpenAI's</a> pricing pages.${noPrice.length ? ` No price on file for ${esc(noPrice.join(', '))}, so those are left out of the dollars.` : ''}${nc.length ? ` Cursor and Gemini keep no token log Scranton can read: ${esc(nc.join(', '))} ${nc.length === 1 ? 'is' : 'are'} not counted.` : ''}</p>`;
        }
        s.innerHTML = `<div class="sc-rp sc-us${note === undefined && t && t.loading ? ' loading' : ''}">${head()}
            <h2>Plans</h2>${plansHtml}${body}</div>`;
    }

    async function load(s) {
        const mine = ++seq, want = days;
        if (last) { s.querySelector('.sc-us')?.classList.add('loading'); } else paint(s, 'Reading Claude Code and Codex logs on this Mac…');
        const [p, t] = await Promise.all([
            api('/api/scranton/usage/plans').catch(() => null),
            api(`/api/scranton/report/tokens?days=${want}`).catch(() => ({ failed: true })),
        ]);
        if (mine !== seq || s.dataset.page !== 'usage' || s.classList.contains('hidden')) return;
        plans = (p && p.plans) || [];
        if (t && t.pending) {
            paint(s, 'Reading Claude Code and Codex logs on this Mac… the first time takes a minute.');
            setTimeout(() => { if (mine === seq) load(s); }, 4000);
            return;
        }
        if (!t || t.failed) { last = null; paint(s, 'Could not read usage just now. Close this page and open it again.'); return; }
        if (!t.available) { last = null; paint(s, 'No token data found for this period.'); return; }
        last = t;
        paint(s);
    }

    function open() {
        if (!window.scReportShow) return;
        const s = window.scReportShow('sc-usage-row');
        if (!s.dataset.usageBound) {
            s.dataset.usageBound = '1';
            s.addEventListener('click', (e) => {
                if (s.dataset.page !== 'usage') return;
                const d = e.target.closest('[data-udays]'), m = e.target.closest('[data-umetric]'), b = e.target.closest('[data-utab]');
                if (d && Number(d.dataset.udays) !== days) { days = Number(d.dataset.udays); load(s); }
                if (m && last) { metric = m.dataset.umetric; paint(s); }
                if (b && last) { tab = b.dataset.utab; paint(s); }
            });
        }
        load(s);
    }
    window.scOpenUsage = open;
    const t = setInterval(() => { if (sideRow()) clearInterval(t); }, 500);
})();
