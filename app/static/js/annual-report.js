(() => {
    const panel = document.getElementById('annual-detail-panel');
    const content = document.getElementById('annual-detail-content');
    if (!panel || !content) return;
    // Opens on click only (UI-45): opening on hover covered the table while
    // the pointer moved across it. Enter/Space on a focused amount clicks it.
    let timer;
    let controller;
    let activeButton;
    let activeUrl;

    function close() {
        clearTimeout(timer);
        controller?.abort();
        activeUrl = null;
        const restoreFocus = panel.contains(document.activeElement);
        panel.close();
        // Restore keyboard focus without immediately reopening the panel.
        const previous = activeButton;
        activeButton = null;
        if (previous && restoreFocus) previous.focus({preventScroll: true});
        clearTimeout(timer);
    }

    async function show(button) {
        clearTimeout(timer);
        const url = button.dataset.detailUrl;
        if (panel.open && activeUrl === url) return;
        controller?.abort();
        const request = new AbortController();
        controller = request;
        activeButton = button;
        activeUrl = url;
        content.textContent = 'Loading transactions…';
        if (!panel.open) panel.show();
        try {
            const response = await fetch(url, {signal: request.signal});
            if (!response.ok || response.redirected) throw new Error('Unable to load transactions');
            const html = await response.text();
            if (!request.signal.aborted) content.innerHTML = html;
        } catch (error) {
            if (error.name !== 'AbortError' && !request.signal.aborted) {
                content.textContent = 'Unable to load transactions. Close this panel and try again.';
                activeUrl = null;
            }
        }
    }

    document.querySelectorAll('.annual-detail').forEach(button => {
        button.addEventListener('click', () => show(button));
    });
    document.getElementById('annual-detail-close').addEventListener('click', close);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') close();
    });
})();
