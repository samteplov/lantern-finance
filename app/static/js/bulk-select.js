// Transactions page bulk selection (ROADMAP UI-2).
//
// The old inline script captured the row checkboxes once. Any inline row action
// (Edit, Hide, Reset to Auto) swaps the row for new markup, so its new checkbox
// had no listener and the count, toolbar and "select all" ignored it. Everything
// here is read from the page at the moment it's needed, and listeners are
// delegated from the document, so swapped-in rows just work.
(function (root) {
    'use strict';

    const CONTAINER = '#transactions-content';
    const ROW_BOX = '.txn-select';
    const ALL_BOX = '#select-all-transactions';

    function rowBoxes(container) {
        return Array.from(container.querySelectorAll(ROW_BOX));
    }

    function refresh(container) {
        if (!container) return 0;
        const boxes = rowBoxes(container);
        const selected = boxes.filter(box => box.checked).length;
        const count = container.querySelector('#selected-count');
        const toolbar = container.querySelector('#bulk-toolbar');
        const all = container.querySelector(ALL_BOX);
        if (count) count.textContent = String(selected);
        if (toolbar) toolbar.classList.toggle('hidden', selected === 0);
        if (all) all.checked = selected > 0 && selected === boxes.length;
        return selected;
    }

    function handleChange(event) {
        const target = event.target;
        if (!target || typeof target.closest !== 'function') return;
        const container = target.closest(CONTAINER);
        if (!container) return;
        if (target.matches(ALL_BOX)) {
            rowBoxes(container).forEach(box => { box.checked = target.checked; });
        } else if (!target.matches(ROW_BOX)) {
            return;
        }
        refresh(container);
    }

    function handleSubmit(event) {
        const form = event.target;
        if (!form || form.id !== 'bulk-update-form') return;
        const container = form.closest(CONTAINER);
        if (refresh(container) === 0) {
            // Capture phase on the document: stopping here keeps the event from
            // reaching htmx's listener on the form, so nothing is posted.
            event.preventDefault();
            event.stopPropagation();
        }
    }

    function handleSwap(event) {
        // A swapped row may have arrived unchecked (or the list was replaced).
        const target = event.detail && event.detail.target;
        const container = target && typeof target.closest === 'function'
            ? (target.closest(CONTAINER) || (target.matches && target.matches(CONTAINER) ? target : null))
            : null;
        refresh(container || root.document.querySelector(CONTAINER));
    }

    const api = {refresh, handleChange, handleSubmit, handleSwap};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.BulkSelect = api;
        root.document.addEventListener('change', handleChange);
        root.document.addEventListener('submit', handleSubmit, true);
        root.document.addEventListener('htmx:afterSettle', handleSwap);
        const refreshPage = () => refresh(root.document.querySelector(CONTAINER));
        root.document.addEventListener('DOMContentLoaded', refreshPage);
        // Back restores a snapshot whose toolbar may say "2 selected" while
        // the checkboxes come back unticked.
        root.document.addEventListener('htmx:historyRestore', refreshPage);
        if (root.document.readyState !== 'loading') refreshPage();
    }
})(typeof window !== 'undefined' ? window : this);
