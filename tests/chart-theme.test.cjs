// The theme handler writes plain values into a chart's own options (Chart.js 4's
// chart.options are resolved proxies; storing them back threw on every chart page).
const test = require('node:test');
const assert = require('node:assert/strict');
const {themeOptions} = require('../app/static/js/chart-theme.js');

const colors = {text: 'rgb(1, 2, 3)', grid: 'rgba(1, 2, 3, 0.18)', surface: 'rgb(9, 9, 9)'};

test('fills in missing sections with plain objects', () => {
    const options = {scales: {x: {}, y: {ticks: {callback: 'keep'}}}};
    themeOptions(options, colors);
    assert.equal(options.color, colors.text);
    assert.equal(options.plugins.legend.labels.color, colors.text);
    assert.equal(options.plugins.tooltip.backgroundColor, colors.surface);
    assert.equal(options.scales.x.ticks.color, colors.text);
    assert.equal(options.scales.y.grid.color, colors.grid);
    assert.equal(options.scales.y.ticks.callback, 'keep');
    assert.equal(Object.getPrototypeOf(options.plugins.legend.labels), Object.prototype);
});

test('keeps the chart\'s own settings', () => {
    const options = {plugins: {legend: {position: 'bottom', labels: {boxWidth: 12}}}};
    themeOptions(options, colors);
    assert.equal(options.plugins.legend.position, 'bottom');
    assert.equal(options.plugins.legend.labels.boxWidth, 12);
});

const {themeCharts} = require('../app/static/js/chart-theme.js');

function fakeChart(opts = {}) {
    const chart = {config: {options: {scales: {x: {}}}}, updates: 0,
        update() { if (opts.throws) throw new Error('boom'); this.updates += 1; }};
    // Chart.js 4's chart.options are resolved proxies: touching them is the bug.
    Object.defineProperty(chart, 'options', {get() { throw new Error('wrote into chart.options'); }});
    return chart;
}

test('live charts are recoloured through config.options, never chart.options', () => {
    const chart = fakeChart();
    const quiet = console.error; console.error = () => {};
    try { themeCharts([chart], colors); } finally { console.error = quiet; }
    assert.equal(chart.config.options.plugins.legend.labels.color, colors.text);
    assert.equal(chart.config.options.scales.x.grid.color, colors.grid);
    assert.equal(chart.updates, 1);
});

test('one failing chart does not stop the others', () => {
    const broken = fakeChart({throws: true}), fine = fakeChart();
    const quiet = console.error; console.error = () => {};
    try { themeCharts([broken, fine], colors); } finally { console.error = quiet; }
    assert.equal(fine.updates, 1);
    assert.equal(fine.config.options.color, colors.text);
});
