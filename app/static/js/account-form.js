/*
 * Account edit form: ticking "Retirement account" also ticks "Contributions
 * come out of my paycheck", the usual case (TSP, 401k). Accounts marked
 * retirement before migration 030 got the same default. Untick it for an IRA
 * funded from checking. Only a user's tick does this; unticking Retirement
 * leaves the paycheck box alone, and nothing is saved until Save.
 * The form arrives over HTMX, so this listens on the document.
 */
(function (root) {
    'use strict';

    function onChange(event) {
        const target = event.target;
        if (!target || !target.matches || !target.matches('input[name="is_retirement"]')) return;
        if (!target.checked) return;
        const form = target.closest('form[data-account-form]');
        const paycheck = form && form.querySelector('input[name="contributions_from_paycheck"]');
        if (paycheck) paycheck.checked = true;
    }

    const api = {onChange};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.AccountForm = api;
        root.document.addEventListener('change', onChange);
    }
})(typeof window !== 'undefined' ? window : this);
