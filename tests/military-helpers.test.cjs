const test = require('node:test');
const assert = require('node:assert/strict');
const {baselineLabel, copyName} = require('../app/static/js/military-helpers.js');

test('baseline keys get readable labels', () => {
    assert.equal(baselineLabel('retirement'), 'Retirement accounts');
    assert.equal(baselineLabel('debt'), 'Other debt');
    assert.equal(baselineLabel('equity'), 'Property equity / other illiquid assets');
    assert.equal(baselineLabel('something_new'), 'something_new');
});

test('a copy gets a name the saved list can tell apart', () => {
    assert.equal(copyName('QA comparison', ['QA comparison']), 'QA comparison (copy)');
    assert.equal(copyName('QA comparison', ['QA comparison', 'QA comparison (copy)']), 'QA comparison (copy 2)');
    assert.equal(copyName('QA comparison (copy)', ['QA comparison', 'QA comparison (copy)']), 'QA comparison (copy 2)');
});
