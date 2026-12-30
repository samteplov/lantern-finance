// ROADMAP UI-32: drilldown dialogs open at once with a spinner.
const test = require('node:test');
const assert = require('node:assert/strict');
const {onBeforeRequest, onFailed, LOADING, FAILED} = require('../app/static/js/drilldown-modal.js');

function setup() {
    const dialog = {open: false, showModal() { this.open = true; }};
    const target = {innerHTML: 'old', getAttribute: n => (n === 'data-modal-content' ? 'dd-modal' : null)};
    const doc = {getElementById: id => (id === 'dd-modal' ? dialog : null)};
    return {dialog, target, doc};
}

test('the dialog opens with a spinner when the request starts', () => {
    const {dialog, target, doc} = setup();
    assert.equal(onBeforeRequest({detail: {target}}, doc), true);
    assert.equal(dialog.open, true);
    assert.equal(target.innerHTML, LOADING);
});

test('a failed request shows a message instead of a spinner forever', () => {
    const {target, doc} = setup();
    onBeforeRequest({detail: {target}}, doc);
    assert.equal(onFailed({detail: {target}}, doc), true);
    assert.equal(target.innerHTML, FAILED);
});

test('other requests are left alone', () => {
    const {doc} = setup();
    const other = {innerHTML: 'x', getAttribute: () => null};
    assert.equal(onBeforeRequest({detail: {target: other}}, doc), false);
    assert.equal(other.innerHTML, 'x');
    assert.equal(onFailed({detail: {}}, doc), false);
});

test('requests from inside the dialog (its own form) are left alone', () => {
    // The rules dialog's form and Edit/Delete buttons target its own container:
    // a spinner (or the failure message) would wipe the form being edited.
    const {dialog, target, doc} = setup();
    const form = {};
    dialog.open = true;
    dialog.contains = el => el === form;
    target.innerHTML = 'the rule form';
    assert.equal(onBeforeRequest({detail: {target, elt: form}}, doc), false);
    assert.equal(onFailed({detail: {target, elt: form}}, doc), false);
    assert.equal(target.innerHTML, 'the rule form');
    const opener = {};
    assert.equal(onBeforeRequest({detail: {target, elt: opener}}, doc), true);
    assert.equal(target.innerHTML, LOADING);
});
