// The error toast moves into an open <dialog> (top layer) so it isn't hidden behind it.
const test = require('node:test');
const assert = require('node:assert/strict');
const {responseText, toastHost, showError} = require('../app/static/js/error-toast.js');

function fakeDoc(openDialogs) {
    const body = {name: 'body', appendChild(el) { el.parentNode = this; }};
    openDialogs.forEach(d => { d.appendChild = function (el) { el.parentNode = this; }; });
    const message = {textContent: ''};
    const toast = {parentNode: body, style: {display: 'none'}, querySelector: () => message};
    return {
        body, toast, message,
        querySelectorAll: sel => (sel === 'dialog:modal' ? openDialogs : []),
        getElementById: id => (id === 'htmx-error-toast' ? toast : null),
        // Bodies must be parsed in an inert document (createHTMLDocument), never
        // with this document's createElement: off-page <img onerror> still runs.
        createElement: () => { throw new Error('error text parsed with the live document'); },
        implementation: {createHTMLDocument: () => ({createElement: fakeElement})},
    };
}

function fakeElement() {
    const el = {};
    Object.defineProperty(el, 'innerHTML', {set(v) { el.textContent = v.split(/<[^>]*>/).join(''); }});
    return el;
}

test('with no dialog open the toast stays in the body', () => {
    const doc = fakeDoc([]);
    assert.equal(toastHost(doc), doc.body);
});

test('the toast moves into the newest open dialog, and back out after', () => {
    const rules = {name: 'rules'};
    const doc = fakeDoc([rules]);
    showError('Invalid regex pattern', doc);
    assert.equal(doc.toast.parentNode, rules);
    assert.equal(doc.toast.style.display, 'block');
    assert.equal(doc.message.textContent, 'Invalid regex pattern');
    assert.equal(doc.toast.style.top, '1rem');   // clear of the dialog's buttons
    doc.querySelectorAll = () => [];
    showError('Later error', doc);
    assert.equal(doc.toast.parentNode, doc.body);
    assert.equal(doc.toast.style.bottom, '1rem');
});

test('responseText reads plain text, JSON detail, and falls back by status', () => {
    const doc = fakeDoc([]);
    const xhr = (status, body, type = 'text/plain') => ({status, responseText: body, getResponseHeader: () => type});
    assert.equal(responseText(xhr(400, 'Pattern is required'), doc), 'Pattern is required');
    assert.equal(responseText(xhr(400, '{"detail":"Nope"}', 'application/json'), doc), 'Nope');
    assert.equal(responseText(xhr(400, 'x'.repeat(400)), doc), 'Request failed (400).');
    assert.equal(responseText(xhr(500, ''), doc), 'Something went wrong on the server. Check the app logs.');
});

test('a dialog form with its own error box gets no toast as well', () => {
    const {handledInline} = require('../app/static/js/error-toast.js');
    const form = box => ({matches: s => s === 'form[data-dialog-form]', querySelector: () => box});
    assert.equal(handledInline(form({})), true);
    assert.equal(handledInline(form(null)), false);
    assert.equal(handledInline({matches: () => false, querySelector: () => ({})}), false);
    assert.equal(handledInline(undefined), false);
});

test('an HTML error body is read as text from an inert document', () => {
    const doc = fakeDoc([]);
    const xhr = {status: 400, responseText: 'A category named <img src=x onerror=alert(1)> exists', getResponseHeader: () => 'text/html'};
    // fakeDoc's createElement throws: the old code (doc.createElement) fails here.
    assert.equal(responseText(xhr, doc), 'A category named  exists');
});
