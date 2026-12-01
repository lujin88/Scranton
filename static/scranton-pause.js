// Pause the whole team (Lu, 12-01): one switch in the sidebar. While it is on nobody is woken, so
// the plans are left for her own work; what teammates are sent meanwhile is kept and handed over
// when she resumes. The server holds the state; this file only shows it.
(function () {
    'use strict';
    const ic = (n, s) => (window.scIcon ? window.scIcon(n, s) : '');
    let state = null;      // {since, held} while paused

    async function set(paused) {
        try {
            await fetch('/api/scranton/team/pause', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.SESSION_TOKEN },
                body: JSON.stringify({ paused }),
            });
        } catch (_) { /* the next status event shows what is true */ }
    }

    function sideRow() {
        let row = document.getElementById('sc-teampause-row');
        if (!row) {
            const after = document.getElementById('sc-report-row') || document.getElementById('sc-inbox-row');
            if (!after) return;
            row = document.createElement('button');
            row.id = 'sc-teampause-row';
            row.type = 'button';
            row.className = 'sc-side-row';
            row.onclick = () => set(!state);
            after.after(row);
        }
        row.classList.toggle('sc-teampause-on', !!state);
        row.setAttribute('aria-pressed', String(!!state));
        row.innerHTML = `${ic(state ? 'play-circle' : 'pause-circle', 18)}<span class="sc-side-label">${state ? 'Resume team' : 'Pause team'}</span>`;
    }

    function dock() {
        let d = document.getElementById('sc-team-pause');
        if (!state) { d?.remove(); return; }
        if (!d) {
            const row = document.getElementById('input-row');
            if (!row || !row.parentElement) return;
            d = document.createElement('div');
            d.id = 'sc-team-pause';
            d.setAttribute('role', 'status');
            row.parentElement.insertBefore(d, row);
            d.addEventListener('click', (e) => { if (e.target.closest('[data-tp="go"]')) set(false); });
        }
        const at = new Date(state.since * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        const kept = state.held ? `${state.held} message${state.held === 1 ? '' : 's'} kept for teammates so far.` : 'Nothing is waiting for teammates yet.';
        d.innerHTML = `<span class="sc-pd-ic">${ic('pause-circle', 18)}</span>
            <span class="sc-pd-body"><b>The whole team is paused since ${at}</b>
            <small>Nobody starts new work, so your plans are left for you. ${kept} A teammate you @ yourself still answers.</small>
            <span class="sc-pd-actions"><button type="button" class="sc-btn sm primary" data-tp="go">Resume team</button></span></span>`;
    }

    window.scSetTeamPaused = (p) => {
        state = p && p.since ? p : null;
        sideRow();
        dock();
    };
    const t = setInterval(() => { sideRow(); if (document.getElementById('sc-teampause-row')) clearInterval(t); }, 500);
})();
