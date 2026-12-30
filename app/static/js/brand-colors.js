// Lantern's chart colours (the "Harbor" palette), shared by every chart and
// sparkline. Loaded first in base.html. Mid-tone values, so lines and bars read
// on the dark navy theme and on the light theme alike; text colours come from
// the DaisyUI theme instead (chart-theme.js).
(function (root) {
    'use strict';

    const colors = {
        primary: '#5b8fd6',   // harbor blue: net worth, balances, the main series
        accent: '#f2b544',    // lantern amber: highlights, events
        good: '#38b26b',      // income, assets, rising when rising is good
        bad: '#e35d5d',       // spending, debts, losses
        neutral: '#8193ab',   // slate: "other", baselines
        violet: '#9b7fd1',
        teal: '#3fb6c6',
        orange: '#e08a4f',
        pink: '#d46fa0',
        lime: '#a3c25a',
        sky: '#8fb4e6',
        tan: '#b08968',
        // Distinct series colours, in order (pies, stacked bars, scenarios).
        // No green or red: in a pie of accounts or holdings those would read
        // as income and debt.
        series: ['#5b8fd6', '#f2b544', '#9b7fd1', '#3fb6c6', '#e08a4f',
                 '#8193ab', '#d46fa0', '#a3c25a', '#8fb4e6', '#b08968'],
    };

    // fill('#5b8fd6', 0.15) -> 'rgba(91, 143, 214, 0.15)' for area fills.
    function fill(hex, alpha) {
        const n = parseInt(hex.slice(1), 16);
        return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
    }

    const api = Object.freeze(Object.assign({fill: fill}, colors, {series: Object.freeze(colors.series.slice())}));
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else root.LanternColors = api;
})(typeof window !== 'undefined' ? window : this);
