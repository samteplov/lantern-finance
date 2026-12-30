/*
 * Category form: contribution, match and withdrawal categories can't also
 * count as income or spending (ROADMAP C-13; the server refuses it too).
 *
 * Choosing an Investment Flow Type clears and disables the two checkboxes;
 * choosing "None" enables them again and restores what was ticked. A category loaded with conflicting flags
 * is left as it is, so the user sees the server's message and fixes it.
 * The form arrives over HTMX, so this listens on the document.
 */
(function (root) {
    'use strict';

    const FORM = 'form[data-category-form]';
    const FLAG_NAMES = ['include_in_income', 'include_in_spending'];

    function flagInputs(form) {
        return FLAG_NAMES.map(name => form.querySelector(`input[name="${name}"]`)).filter(Boolean);
    }

    function flowSelect(form) {
        return form.querySelector('select[name="investment_flow_type"]');
    }

    // fromUserChange: clear the boxes only when the user picks a flow type,
    // never just because a saved category was opened.
    function applyFlowType(form, fromUserChange) {
        const select = flowSelect(form);
        if (!select) return;
        const hasFlow = select.value !== 'none';
        const inputs = flagInputs(form);
        if (fromUserChange && hasFlow) {
            // Remember what was ticked, so going back to "None" restores it.
            inputs.forEach(input => {
                if (input.checked) input.dataset.wasChecked = 'true';
                input.checked = false;
            });
        } else if (fromUserChange) {
            inputs.forEach(input => {
                if (input.dataset.wasChecked === 'true') input.checked = true;
                delete input.dataset.wasChecked;
            });
        }
        const conflicting = inputs.some(input => input.checked);
        inputs.forEach(input => { input.disabled = hasFlow && !conflicting; });
    }

    function onChange(event) {
        const target = event.target;
        if (!target || !target.matches || !target.matches('select[name="investment_flow_type"]')) return;
        const form = target.closest(FORM);
        if (form) applyFlowType(form, true);
    }

    function initAll(scope) {
        if (!scope || !scope.querySelectorAll) return;
        scope.querySelectorAll(FORM).forEach(form => applyFlowType(form, false));
    }

    const api = {applyFlowType, onChange, initAll};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.CategoryForm = api;
        root.document.addEventListener('change', onChange);
        root.document.addEventListener('htmx:afterSwap', event => initAll(event.target));
        initAll(root.document);
    }
})(typeof window !== 'undefined' ? window : this);
