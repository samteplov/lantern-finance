// Shared Chart.js formatting (ROADMAP UI-11, UI-27). Loaded right after
// Chart.js in base.html, so every chart on every page gets it.
//
// - Pie/doughnut tooltips show "$1,234.56 (12.3%)" instead of a raw number.
// - Pie/doughnut charts with more slices than colours (8 fixed colours, or
//   categories without one) get extra distinct colours instead of grey repeats.
// - Time axes show dates without the time of day in tooltips, and charts that
//   don't force a unit pick one that fits the range (so long ranges show years).
(function (root) {
    'use strict';

    const MONEY = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});

    function formatMoney(value) {
        const n = Number(value);
        return Number.isFinite(n) ? MONEY.format(n) : String(value);
    }

    // Golden-angle hues: each new colour is far from the ones before it.
    function palette(count, offset = 0) {
        const colors = [];
        for (let i = 0; i < count; i += 1) {
            const hue = Math.round(((i + offset) * 137.508) % 360);
            colors.push(`hsl(${hue}, 65%, 55%)`);
        }
        return colors;
    }

    // Keep the colours a chart set; fill in missing ones and any past the end.
    function extendColors(colors, count) {
        const given = Array.isArray(colors) ? colors.slice(0, count) : [];
        const extra = palette(count, given.length);
        const out = [];
        for (let i = 0; i < count; i += 1) {
            const c = given[i];
            out.push(c ? c : extra[i]);
        }
        // A repeated colour can't be told apart; replace later repeats.
        const seen = new Set();
        return out.map((c, i) => {
            const key = String(c).toLowerCase();
            if (seen.has(key)) return extra[i];
            seen.add(key);
            return c;
        });
    }

    function pieLabel(context) {
        const data = (context.dataset && context.dataset.data) || [];
        const total = data.reduce((sum, v) => sum + (Number(v) > 0 ? Number(v) : 0), 0);
        const value = Number(context.raw);
        const pct = total > 0 ? ` (${((value / total) * 100).toFixed(1)}%)` : '';
        return `${context.label ? context.label + ': ' : ''}${formatMoney(value)}${pct}`;
    }

    const pieColors = {
        id: 'pieColors',
        beforeUpdate(chart) {
            const type = chart.config.type;
            if (type !== 'pie' && type !== 'doughnut') return;
            (chart.data.datasets || []).forEach(ds => {
                const n = (ds.data || []).length;
                if (!Array.isArray(ds.backgroundColor) && ds.backgroundColor) return;
                ds.backgroundColor = extendColors(ds.backgroundColor, n);
            });
        },
    };

    const api = {formatMoney, palette, extendColors, pieLabel, pieColors};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
        return;
    }
    root.ChartFormat = api;
    const Chart = root.Chart;
    if (!Chart) return;
    Chart.register(pieColors);
    ['pie', 'doughnut'].forEach(type => {
        const overrides = Chart.overrides[type];
        if (overrides) {
            overrides.plugins = overrides.plugins || {};
            overrides.plugins.tooltip = overrides.plugins.tooltip || {};
            overrides.plugins.tooltip.callbacks = Object.assign(
                {}, overrides.plugins.tooltip.callbacks, {label: pieLabel});
        }
    });
    const time = Chart.defaults.scales && Chart.defaults.scales.time;
    if (time) {
        // minUnit: data here is daily at most, so a short range never gets
        // hour ticks ("12 AM / 12 PM") now that charts don't force a unit.
        time.time = Object.assign({}, time.time, {tooltipFormat: 'MMM d, yyyy', minUnit: 'day'});
    }
})(typeof window !== 'undefined' ? window : this);
