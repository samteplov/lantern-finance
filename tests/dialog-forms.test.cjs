// ROADMAP P0-7: edit dialogs closed before the save ran, losing input on errors.
const test = require('node:test');
const assert = require('node:assert/strict');
const {errorMessage, handleAfterRequest, GENERIC_ERROR, NETWORK_ERROR} = require('../app/static/js/dialog-forms.js');

function fakeClassList(initial) {
    const set = new Set(initial);
    return {add: c => set.add(c), remove: c => set.delete(c), contains: c => set.has(c)};
}

function fakeForm({marked = true} = {}) {
    const dialog = {open: true, close() { this.open = false; }};
    const errorBox = {textContent: '', classList: fakeClassList(['hidden'])};
    return {
        dialog,
        errorBox,
        matches: selector => marked && selector === 'form[data-dialog-form]',
        querySelector: selector => (selector === '[data-dialog-form-error]' ? errorBox : null),
        closest: selector => (selector === 'dialog' ? dialog : null),
    };
}

function xhr(status, body, type = 'text/html; charset=utf-8') {
    return {status, responseText: body, getResponseHeader: name => (name === 'Content-Type' ? type : null)};
}

test('a failed save keeps the dialog open and shows the server message', () => {
    const form = fakeForm();
    handleAfterRequest({detail: {elt: form, successful: false, xhr: xhr(400, 'Balance must be a valid number.')}});
    assert.equal(form.dialog.open, true);
    assert.equal(form.errorBox.textContent, 'Balance must be a valid number.');
    assert.equal(form.errorBox.classList.contains('hidden'), false);
});

test('a successful save closes the dialog and clears an earlier error', () => {
    const form = fakeForm();
    handleAfterRequest({detail: {elt: form, successful: false, xhr: xhr(400, 'Bad')}});
    handleAfterRequest({detail: {elt: form, successful: true, xhr: xhr(200, '<tr></tr>')}});
    assert.equal(form.dialog.open, false);
    assert.equal(form.errorBox.textContent, '');
    assert.equal(form.errorBox.classList.contains('hidden'), true);
});

test('requests from unmarked elements are ignored', () => {
    const form = fakeForm({marked: false});
    handleAfterRequest({detail: {elt: form, successful: true, xhr: xhr(200, '')}});
    assert.equal(form.dialog.open, true);
    handleAfterRequest({detail: {elt: null}});
    handleAfterRequest({});
});

test('error text: plain messages pass through, everything else is generic', () => {
    assert.equal(errorMessage(xhr(400, '  Category not found ')), 'Category not found');
    assert.equal(errorMessage(xhr(422, '{"detail":[]}', 'application/json')), GENERIC_ERROR);
    assert.equal(errorMessage(xhr(500, '<!DOCTYPE html><html>')), GENERIC_ERROR);
    assert.equal(errorMessage(xhr(400, '')), GENERIC_ERROR);
    assert.equal(errorMessage(xhr(400, 'x'.repeat(301))), GENERIC_ERROR);
    assert.equal(errorMessage(xhr(0, '')), NETWORK_ERROR);
    assert.equal(errorMessage(undefined), NETWORK_ERROR);
});
