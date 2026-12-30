/*
 * Forms inside a <dialog> that save over HTMX (ROADMAP P0-7).
 *
 * The Save buttons used to close the dialog in their onclick, before the request
 * ran, so a validation error threw away what the user typed. Mark the form with
 * `data-dialog-form` and give it an element with `data-dialog-form-error`:
 * the dialog now closes only after a successful save, and an error is shown in
 * the dialog with the input left as it was.
 */
(function (root) {
    'use strict';

    const GENERIC_ERROR = 'Could not save. Check the form and try again.';
    const NETWORK_ERROR = 'Could not reach the server. Your changes are still here; try again.';

    // The routes answer validation errors with a short plain-text message.
    // Anything else (FastAPI's JSON 422, an HTML error page) gets the generic text.
    function errorMessage(xhr) {
        if (!xhr || !xhr.status) return NETWORK_ERROR;
        const type = (xhr.getResponseHeader && xhr.getResponseHeader('Content-Type')) || '';
        const text = String(xhr.responseText || '').trim();
        if (!text || type.includes('json') || text.startsWith('<') || text.length > 300) {
            return GENERIC_ERROR;
        }
        return text;
    }

    function handleAfterRequest(event) {
        const detail = event && event.detail;
        const form = detail && detail.elt;
        if (!form || typeof form.matches !== 'function' || !form.matches('form[data-dialog-form]')) return;
        const errorBox = form.querySelector('[data-dialog-form-error]');
        if (detail.successful) {
            if (errorBox) {
                errorBox.textContent = '';
                errorBox.classList.add('hidden');
            }
            const dialog = form.closest('dialog');
            if (dialog && dialog.open) dialog.close();
            return;
        }
        if (errorBox) {
            errorBox.textContent = errorMessage(detail.xhr);
            errorBox.classList.remove('hidden');
        }
    }

    const api = {errorMessage, handleAfterRequest, GENERIC_ERROR, NETWORK_ERROR};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.DialogForms = api;
        root.document.addEventListener('htmx:afterRequest', handleAfterRequest);
    }
})(typeof window !== 'undefined' ? window : this);
