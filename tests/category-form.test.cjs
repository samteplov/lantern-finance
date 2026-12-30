// ROADMAP C-13: investment-flow categories can't also count as income or spending.
const test = require('node:test');
const assert = require('node:assert/strict');
const {applyFlowType, onChange} = require('../app/static/js/category-form.js');

function fakeForm({flow = 'none', income = false, spending = true} = {}) {
    const inputs = {
        include_in_income: {checked: income, disabled: false, dataset: {}},
        include_in_spending: {checked: spending, disabled: false, dataset: {}},
    };
    const select = {
        value: flow,
        matches: sel => sel === 'select[name="investment_flow_type"]',
        closest: () => form,
    };
    const form = {
        inputs,
        select,
        querySelector(sel) {
            if (sel === 'select[name="investment_flow_type"]') return select;
            const m = sel.match(/input\[name="(\w+)"\]/);
            return m ? inputs[m[1]] : null;
        },
    };
    return form;
}

test('choosing a flow type clears and disables income and spending', () => {
    const form = fakeForm({flow: 'none', income: true, spending: true});
    form.select.value = 'withdrawal';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_income.checked, false);
    assert.equal(form.inputs.include_in_spending.checked, false);
    assert.equal(form.inputs.include_in_income.disabled, true);
    assert.equal(form.inputs.include_in_spending.disabled, true);
});

test('choosing None enables them again without ticking anything', () => {
    const form = fakeForm({flow: 'contribution', income: false, spending: false});
    applyFlowType(form, false);
    assert.equal(form.inputs.include_in_spending.disabled, true);
    form.select.value = 'none';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_spending.disabled, false);
    assert.equal(form.inputs.include_in_spending.checked, false);
});

test('opening a saved category with conflicting flags changes nothing', () => {
    const form = fakeForm({flow: 'withdrawal', income: false, spending: true});
    applyFlowType(form, false);
    assert.equal(form.inputs.include_in_spending.checked, true);
    assert.equal(form.inputs.include_in_spending.disabled, false, 'left enabled so it can be unticked');
});

test('a plain spending category is untouched', () => {
    const form = fakeForm({flow: 'none', income: false, spending: true});
    applyFlowType(form, false);
    assert.equal(form.inputs.include_in_spending.checked, true);
    assert.equal(form.inputs.include_in_spending.disabled, false);
});

test('changes to other fields are ignored', () => {
    const form = fakeForm({flow: 'none', income: true, spending: true});
    onChange({target: {matches: () => false}});
    onChange({target: null});
    assert.equal(form.inputs.include_in_income.checked, true);
});

test('going back to None restores the boxes that were ticked', () => {
    const form = fakeForm({flow: 'none', income: false, spending: true});
    form.select.value = 'contribution';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_spending.checked, false);
    form.select.value = 'none';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_spending.checked, true);
    assert.equal(form.inputs.include_in_income.checked, false);
    assert.equal(form.inputs.include_in_spending.disabled, false);
});

test('switching between flow types keeps the boxes clear', () => {
    const form = fakeForm({flow: 'none', income: false, spending: true});
    form.select.value = 'contribution';
    onChange({target: form.select});
    form.select.value = 'withdrawal';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_spending.checked, false);
    assert.equal(form.inputs.include_in_spending.disabled, true);
    form.select.value = 'none';
    onChange({target: form.select});
    assert.equal(form.inputs.include_in_spending.checked, true, 'still remembered');
});
