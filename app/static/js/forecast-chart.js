// Forecast chart (ROADMAP UI-43): the projected line, a $0 line, a marker on
// each day with scheduled events (tooltip lists them), and the lowest point.
(function (root) {
    'use strict';
    const C = (typeof module !== 'undefined' && module.exports) ? require('./brand-colors.js') : root.LanternColors;

    function buildDatasets(points, events, lowest) {
        const datasets = [{
            label: 'Projected cash', data: points, parsing: {xAxisKey: 'x', yAxisKey: 'y'},
            borderColor: C.primary, backgroundColor: C.fill(C.primary, .15), fill: true, tension: .25,
            pointRadius: 0, order: 3,
        }];
        if (points.length) {
            datasets.push({
                label: '$0', data: [{x: points[0].x, y: 0}, {x: points[points.length - 1].x, y: 0}],
                parsing: {xAxisKey: 'x', yAxisKey: 'y'}, borderColor: C.fill(C.bad, .6), borderDash: [6, 4],
                borderWidth: 1, pointRadius: 0, fill: false, order: 4, kind: 'zero',
            });
        }
        if (events.length) {
            datasets.push({
                type: 'scatter', label: 'Scheduled events', data: events, parsing: {xAxisKey: 'x', yAxisKey: 'y'},
                pointStyle: 'triangle', pointRadius: 6, backgroundColor: C.accent, borderColor: C.accent,
                order: 2, kind: 'events',
            });
        }
        if (lowest) {
            datasets.push({
                type: 'scatter', label: 'Lowest balance', data: [lowest], parsing: {xAxisKey: 'x', yAxisKey: 'y'},
                pointRadius: 7, backgroundColor: lowest.y < 0 ? C.bad : C.good, order: 1, kind: 'lowest',
            });
        }
        return datasets;
    }

    function tooltipLabel(ctx, formatMoney) {
        const kind = ctx.dataset.kind;
        const money = formatMoney(ctx.parsed.y);
        if (kind === 'events') return (ctx.raw.labels || []).concat(['Balance after: ' + money]);
        if (kind === 'lowest') return 'Lowest: ' + money;
        if (kind === 'zero') return null;
        return money;
    }

    function render(canvas, data) {
        const format = root.ChartFormat ? root.ChartFormat.formatMoney : v => '$' + Number(v).toFixed(2);
        return new root.Chart(canvas, {
            type: 'line',
            data: {datasets: buildDatasets(data.points || [], data.events || [], data.lowest || null)},
            options: {
                responsive: true, maintainAspectRatio: false,
                scales: {x: {type: 'time', time: {tooltipFormat: 'MMM d, yyyy'}},
                    y: {ticks: {callback: value => format(value)}}},
                plugins: {
                    legend: {display: true, labels: {filter: item => item.text !== '$0'}},
                    tooltip: {filter: item => item.dataset.kind !== 'zero',
                        callbacks: {label: ctx => tooltipLabel(ctx, format)}},
                },
            },
        });
    }

    const api = {buildDatasets, tooltipLabel, render};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.ForecastChart = api;
    }
})(typeof window !== 'undefined' ? window : this);
