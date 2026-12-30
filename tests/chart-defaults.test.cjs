// ROADMAP UI-11: pie tooltips showed raw numbers and colours ran out after 8.
const test = require('node:test');
const assert = require('node:assert/strict');
const {formatMoney, palette, extendColors, pieLabel} = require('../app/static/js/chart-defaults.js');

test('money is formatted with a dollar sign and cents', () => {
    assert.equal(formatMoney(1234.5), '$1,234.50');
    assert.equal(formatMoney(-20), '-$20.00');
    assert.equal(formatMoney('abc'), 'abc');
});

test('pie tooltip shows the amount and its share', () => {
    const label = pieLabel({label: 'Groceries', raw: 250, dataset: {data: [250, 750]}});
    assert.equal(label, 'Groceries: $250.00 (25.0%)');
    assert.equal(pieLabel({label: '', raw: 0, dataset: {data: [0]}}), '$0.00');
});

test('colours past the given ones are distinct, and given ones are kept', () => {
    const given = ['#111', '#222', '#333', '#444', '#555', '#666', '#777', '#888'];
    const colors = extendColors(given, 12);
    assert.equal(colors.length, 12);
    assert.deepEqual(colors.slice(0, 8), given);
    assert.equal(new Set(colors).size, 12);
});

test('missing and repeated colours are filled in', () => {
    const colors = extendColors(['#6B7280', null, '#6B7280'], 3);
    assert.equal(colors[0], '#6B7280');
    assert.equal(new Set(colors).size, 3);
    assert.equal(palette(5).length, 5);
});

test('registers with the vendored Chart.js: pie tooltips, colours, time axis', () => {
    const fs = require('node:fs');
    const vm = require('node:vm');
    const window = {document: {}, navigator: {}, addEventListener() {}, devicePixelRatio: 1};
    window.window = window;
    const context = vm.createContext({window, self: window, globalThis: window, console, Intl});
    vm.runInContext(fs.readFileSync('app/static/vendor/chart.umd.min.js', 'utf8'), context);
    window.Chart = window.Chart || context.Chart;
    assert.ok(window.Chart, 'Chart.js loaded');
    vm.runInContext(fs.readFileSync('app/static/js/chart-defaults.js', 'utf8'), context);
    const Chart = window.Chart;
    for (const type of ['pie', 'doughnut']) {
        const label = Chart.overrides[type].plugins.tooltip.callbacks.label;
        assert.equal(label({label: 'A', raw: 1, dataset: {data: [1, 3]}}), 'A: $1.00 (25.0%)');
    }
    assert.ok(Chart.registry.plugins.get('pieColors'));
    assert.equal(Chart.defaults.scales.time.time.tooltipFormat, 'MMM d, yyyy');
    assert.equal(Chart.defaults.scales.time.time.minUnit, 'day');
    const chart = {config: {type: 'doughnut'}, data: {datasets: [{data: [1, 2, 3], backgroundColor: ['#111']}]}};
    window.ChartFormat.pieColors.beforeUpdate(chart);
    assert.equal(chart.data.datasets[0].backgroundColor.length, 3);
});
