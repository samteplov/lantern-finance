// Small pure helpers for the Military Career page (military-career.js).
(function (root) {
    'use strict';

    // "Review latest balances" showed raw keys (retirement, equity, debt).
    const BASELINE_LABELS = {
        liquid: 'Cash + taxable total',
        brokerage: 'Brokerage (included in total)',
        retirement: 'Retirement accounts',
        equity: 'Property equity / other illiquid assets',
        debt: 'Other debt',
    };

    function baselineLabel(key) {
        return BASELINE_LABELS[key] || key;
    }

    // "Save as copy" kept the name, so the saved list showed two identical entries.
    function copyName(name, existing) {
        const taken = new Set(existing || []);
        const base = String(name || 'Comparison').replace(/ \(copy(?: \d+)?\)$/, '');
        let candidate = `${base} (copy)`;
        for (let n = 2; taken.has(candidate); n += 1) candidate = `${base} (copy ${n})`;
        return candidate;
    }

    const api = {baselineLabel, copyName};
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else root.MilitaryHelpers = api;
})(typeof window !== 'undefined' ? window : this);
