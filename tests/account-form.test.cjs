// Ticking Retirement pre-ticks "Contributions come out of my paycheck" (P0-2 follow-up).
const test = require('node:test');
const assert = require('node:assert/strict');
const {onChange} = require('../app/static/js/account-form.js');

function fakeForm({retirement = false, paycheck = false, marked = true} = {}) {
    const paycheckBox = {checked: paycheck};
    const form = {
        paycheckBox,
        querySelector: sel => (sel === 'input[name="contributions_from_paycheck"]' ? paycheckBox : null),
    };
    const retirementBox = {
        checked: retirement,
        matches: sel => sel === 'input[name="is_retirement"]',
        closest: sel => (marked && sel === 'form[data-account-form]' ? form : null),
    };
    return {form, retirementBox};
}

test('ticking Retirement ticks the paycheck box', () => {
    const {form, retirementBox} = fakeForm();
    retirementBox.checked = true;
    onChange({target: retirementBox});
    assert.equal(form.paycheckBox.checked, true);
});

test('unticking Retirement leaves the paycheck box as it was', () => {
    const {form, retirementBox} = fakeForm({retirement: true, paycheck: true});
    retirementBox.checked = false;
    onChange({target: retirementBox});
    assert.equal(form.paycheckBox.checked, true);
});

test('other inputs and other forms are ignored', () => {
    const {form, retirementBox} = fakeForm({marked: false});
    retirementBox.checked = true;
    onChange({target: retirementBox});
    assert.equal(form.paycheckBox.checked, false);
    onChange({target: {checked: true, matches: () => false}});
    onChange({target: null});
});
