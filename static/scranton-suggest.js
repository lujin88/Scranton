// Lu, 12-04: "CodeX…直接给你出提示词，按 Tab 就可以了". When a message waits on you and the box is
// empty, a small model writes what you'd most likely send next; it shows as grey text in the box,
// and Tab puts it in for you to edit or send. One per message, made on the Mac mini.
(function () {
    const tried = new Map();        // key -> text ('' = nothing to suggest)
    const me = () => String(window.username || 'Lu').toLowerCase();
    function threadTarget() {
        const els = [...document.querySelectorAll('#sc-thread .sc-tmsg[data-mid]')];
        for (let i = els.length - 1; i >= 0; i--) {
            const m = window.scMsgs && window.scMsgs.get(Number(els[i].dataset.mid));
            if (!m) continue;
            if (String(m.sender).toLowerCase() === me()) return null;   // you spoke last
            return Number(m.id);
        }
        return null;
    }
    function show(input, text) {
        if (!input) return;
        if (input.dataset.scSuggest && input.dataset.scSuggest.startsWith('/continue')) return;   // the pause hint wins
        if (!('scAiBasePh' in input.dataset)) input.dataset.scAiBasePh = input.placeholder;
        if (text) {
            input.dataset.scSuggest = text;
            input.placeholder = `${text}   (Tab)`;
            input.classList.add('sc-has-suggest');
        } else if (input.dataset.scSuggest && !input.dataset.scSuggest.startsWith('/continue')) {
            input.dataset.scSuggest = '';
            input.placeholder = input.dataset.scAiBasePh;
            input.classList.remove('sc-has-suggest');
        }
    }
    async function ask(input) {
        if (!input || input.value) return;
        const inThread = input.id === 'sc-thread-input';
        const replyTo = inThread ? threadTarget() : null;
        const tm = replyTo != null && window.scMsgs ? window.scMsgs.get(replyTo) : null;
        const channel = (tm && tm.channel) || window.activeChannel || 'general';   // a thread can be from another channel
        if (inThread && replyTo == null) { show(input, ''); return; }
        const key = `${channel}|${replyTo ?? 'ch'}|${inThread ? '' : lastId(channel)}`;
        if (tried.has(key)) { show(input, tried.get(key)); return; }
        tried.set(key, '');
        try {
            const r = await fetch('/api/scranton/suggest', {
                method: 'POST',
                headers: { 'X-Session-Token': window.SESSION_TOKEN, 'Content-Type': 'application/json' },
                body: JSON.stringify({ channel, reply_to: replyTo }),
            }).then((x) => x.json());
            tried.set(key, (r && r.text) || '');
            if (document.activeElement === input && !input.value) show(input, tried.get(key));
        } catch (_) { /* no suggestion this time */ }
    }
    function lastId(channel) {
        let best = 0;
        if (window.scMsgs) for (const m of window.scMsgs.values()) if ((m.channel || 'general') === channel && Number(m.id) > best) best = Number(m.id);
        return best;
    }
    document.addEventListener('focusin', (e) => {
        if (e.target && (e.target.id === 'input' || e.target.id === 'sc-thread-input')) ask(e.target);
    });
    document.addEventListener('input', (e) => {
        if (e.target && (e.target.id === 'input' || e.target.id === 'sc-thread-input') && !e.target.value) ask(e.target);
    });
    // Tab takes the suggestion (the main box already handles Tab for its own hints; this covers the thread box)
    document.addEventListener('keydown', (e) => {
        const t = e.target;
        if (e.key !== 'Tab' || e.shiftKey || !t || t.id !== 'sc-thread-input') return;
        if (t.value || !t.dataset.scSuggest) return;
        e.preventDefault();
        t.value = t.dataset.scSuggest;
        t.dispatchEvent(new Event('input', { bubbles: true }));
    }, true);
    window.scSuggestAsk = ask;
    // the thread panel rewrites its placeholder when it redraws; put the suggestion back
    setInterval(() => {
        for (const id of ['input', 'sc-thread-input']) {
            const el = document.getElementById(id);
            if (el && !el.value && el.dataset.scSuggest && !el.dataset.scSuggest.startsWith('/continue')
                && !el.placeholder.startsWith(el.dataset.scSuggest)) el.placeholder = `${el.dataset.scSuggest}   (Tab)`;
        }
    }, 700);
})();
