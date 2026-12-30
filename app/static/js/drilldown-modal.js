// Drilldown dialogs open at once with a spinner (ROADMAP UI-32).
//
// Each drilldown loads its transactions over HTMX into a container inside a
// <dialog>, and the dialog only opened after the response arrived, so a slow
// drilldown looked like a dead click. A container marked
// data-modal-content="<dialog id>" now opens its dialog with a spinner when the
// request starts, and shows a message if it fails.
//
// Form dialogs (category, rules, account edit, manual transaction) use it too:
// they used to open showing the previous item's form until the new one
// arrived, so a slow load could delete or save the wrong item. Requests sent
// from inside the dialog (saving its form, editing a rule) are left alone.
(function (root) {
    'use strict';

    const LOADING = '<div class="py-10 flex justify-center" role="status" aria-live="polite">'
        + '<span class="loading loading-spinner loading-md"></span><span class="sr-only">Loading…</span></div>';
    const FAILED = '<div class="alert alert-error" role="alert">Couldn\u2019t load this. Close it and try again.</div>';

    function dialogFor(event, doc) {
        const detail = event.detail || {};
        const target = detail.target;
        if (!target || typeof target.getAttribute !== 'function') return null;
        const id = target.getAttribute('data-modal-content');
        const dialog = id ? doc.getElementById(id) : null;
        // A request from inside the dialog (its own form) isn't a load.
        if (dialog && detail.elt && typeof dialog.contains === 'function' && dialog.contains(detail.elt)) return null;
        return dialog;
    }

    function onBeforeRequest(event, doc) {
        const dialog = dialogFor(event, doc);
        if (!dialog) return false;
        event.detail.target.innerHTML = LOADING;
        if (!dialog.open) dialog.showModal();
        return true;
    }

    function onFailed(event, doc) {
        if (!dialogFor(event, doc)) return false;
        event.detail.target.innerHTML = FAILED;
        return true;
    }

    const api = {onBeforeRequest, onFailed, LOADING, FAILED};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        const doc = root.document;
        doc.addEventListener('htmx:beforeRequest', e => onBeforeRequest(e, doc));
        doc.addEventListener('htmx:responseError', e => onFailed(e, doc));
        doc.addEventListener('htmx:sendError', e => onFailed(e, doc));
        doc.addEventListener('htmx:timeout', e => onFailed(e, doc));
        doc.addEventListener('htmx:sendAbort', e => onFailed(e, doc));
    }
})(typeof window !== 'undefined' ? window : this);
