// Row menus that open toward the free space (ROADMAP UI-26).
//
// The accounts table scrolls sideways on small screens, and a scrolling box
// clips anything that overflows it, so a menu that opens downward on the last
// rows, or upward on the first ones, gets cut off. When a menu's trigger gets
// focus (DaisyUI opens dropdowns on focus), open it upward only if there's more
// room above it than below, measured inside the scroll box. Rows swapped in
// after an edit work too: the listener is on the document.
(function (root) {
    'use strict';

    function chooseUp(triggerRect, boxRect, menuHeight) {
        const below = boxRect.bottom - triggerRect.bottom;
        const above = triggerRect.top - boxRect.top;
        return below < menuHeight && above > below;
    }

    function flip(trigger) {
        const dropdown = trigger.closest('[data-flip-dropdown]');
        if (!dropdown) return;
        const box = dropdown.closest('.overflow-x-auto') || root.document.documentElement;
        const menu = dropdown.querySelector('.dropdown-content');
        const menuHeight = menu ? menu.scrollHeight : 0;
        const viewport = {top: 0, bottom: root.innerHeight};
        const boxRect = box === root.document.documentElement ? viewport : box.getBoundingClientRect();
        const up = chooseUp(trigger.getBoundingClientRect(), boxRect, menuHeight);
        dropdown.classList.toggle('dropdown-top', up);
    }

    function handleFocus(event) {
        const target = event.target;
        if (target && typeof target.closest === 'function' && target.closest('[data-flip-dropdown] > label')) {
            flip(target.closest('[data-flip-dropdown] > label'));
        }
    }

    const api = {chooseUp, flip, handleFocus};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.DropdownFlip = api;
        root.document.addEventListener('focusin', handleFocus);
        root.document.addEventListener('pointerdown', handleFocus);
    }
})(typeof window !== 'undefined' ? window : this);
