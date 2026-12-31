// Error toast for failed HTMX requests (moved out of base.html).
//
// htmx doesn't swap 4xx/5xx responses, so server-side validation messages
// ("Invalid regex", "Balance must be a valid number", ...) were silently
// discarded; this shows them in a toast. A <dialog> opened with showModal()
// sits in the browser's top layer, above any z-index, and makes the page
// behind it inert: a toast left in <body> appeared dimmed behind the open
// dialog and couldn't be dismissed. The toast now moves into the open dialog.
(function (root) {
    'use strict';

    function responseText(xhr, doc) {
        const type = xhr.getResponseHeader('Content-Type') || '';
        const body = (xhr.responseText || '').trim();
        if (type.indexOf('application/json') !== -1) {
            try {
                const data = JSON.parse(body);
                if (typeof data.detail === 'string') return data.detail;
                if (Array.isArray(data.detail)) return 'Please check the form: some fields are missing or invalid.';
            } catch (e) { /* fall through */ }
        }
        // Plain-text/short HTML error bodies from the routers. Parsed in an
        // inert document: an element from doc.createElement still loads an
        // <img src> and runs its onerror, even off the page, so an error that
        // echoed user text could run script.
        if (body && body.length <= 300 && body.indexOf('<html') === -1) {
            const tmp = doc.implementation.createHTMLDocument('').createElement('div');
            tmp.innerHTML = body;
            const text = (tmp.textContent || '').trim();
            if (text) return text;
        }
        return xhr.status >= 500 ? 'Something went wrong on the server. Check the app logs.' : 'Request failed (' + xhr.status + ').';
    }

    // The open modal dialog (top layer), or <body> when none is open. Non-modal
    // dialogs, such as the Annual Report's detail panel, aren't in the top layer.
    let lastModal = null;
    function toastHost(doc) {
        let open;
        try { open = Array.from(doc.querySelectorAll('dialog:modal')); } catch (e) { open = Array.from(doc.querySelectorAll('dialog[open]')); }
        if (lastModal && open.indexOf(lastModal) !== -1) return lastModal;
        return open.length ? open[open.length - 1] : doc.body;
    }

    let hideTimer = null;
    function showError(message, doc) {
        const toast = doc.getElementById('htmx-error-toast');
        if (!toast) return;
        const host = toastHost(doc);
        if (toast.parentNode !== host) host.appendChild(toast);
        // In a dialog, the bottom corner is where its Save/Add buttons are.
        const inDialog = host !== doc.body;
        toast.style.top = inDialog ? '1rem' : '';
        toast.style.bottom = inDialog ? 'auto' : '1rem';
        toast.querySelector('[data-toast-message]').textContent = message;
        toast.style.display = 'block';
        clearTimeout(hideTimer);
        hideTimer = setTimeout(function () { toast.style.display = 'none'; }, 8000);
    }

    // A dialog form with its own error box (dialog-forms.js) shows the message
    // there; a toast as well showed it twice.
    function handledInline(elt) {
        return !!(elt && typeof elt.matches === 'function' && elt.matches('form[data-dialog-form]')
            && elt.querySelector('[data-dialog-form-error]'));
    }

    const api = {responseText, toastHost, showError, handledInline};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        const doc = root.document;
        doc.body.addEventListener('htmx:responseError', function (evt) {
            const xhr = evt.detail.xhr;
            if (xhr.status === 401) return; // AuthRequiredMiddleware sends HX-Redirect
            if (handledInline(evt.detail.elt)) return;
            showError(responseText(xhr, doc), doc);
        });
        doc.body.addEventListener('htmx:sendError', function (evt) {
            if (handledInline(evt.detail && evt.detail.elt)) return;
            showError("Couldn't reach the server. Check your connection.", doc);
        });
        // The newest modal: a dialog opened from inside another is on top.
        const showModal = root.HTMLDialogElement && root.HTMLDialogElement.prototype.showModal;
        if (showModal) {
            root.HTMLDialogElement.prototype.showModal = function () {
                lastModal = this;
                return showModal.apply(this, arguments);
            };
        }
    }
})(typeof window !== 'undefined' ? window : this);
