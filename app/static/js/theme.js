(function () {
    const storageKey = "finance-tracker-theme";

    function getStoredTheme() {
        try {
            return window.localStorage.getItem(storageKey);
        } catch (error) {
            return null;
        }
    }

    function getPreferredTheme() {
        const stored = getStoredTheme();
        if (stored === "light" || stored === "dark") return stored;
        // Lantern opens in its dark "Harbor" theme until someone picks light.
        return "dark";
    }

    function setTheme(theme, persist) {
        const normalized = theme === "dark" ? "dark" : "light";
        document.documentElement.dataset.theme = normalized;
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            const dark = normalized === "dark";
            // data-theme-toggle="icon": the navbar's icon-only button keeps no label.
            const iconOnly = button.dataset.themeToggle === "icon";
            button.textContent = iconOnly ? (dark ? "☀" : "☾") : (dark ? "☀ Light mode" : "☾ Dark mode");
            button.setAttribute("aria-pressed", String(dark));
            button.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
        });
        if (persist) {
            try {
                window.localStorage.setItem(storageKey, normalized);
            } catch (error) {
                // Theme preference remains active for this page even if storage is unavailable.
            }
        }
        window.dispatchEvent(new CustomEvent("finance-theme-change", { detail: normalized }));
    }

    setTheme(getPreferredTheme(), false);
    window.financeSetTheme = setTheme;

    document.addEventListener("DOMContentLoaded", function () {
        setTheme(document.documentElement.dataset.theme, false);
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            button.addEventListener("click", function () {
                const current = document.documentElement.dataset.theme;
                setTheme(current === "dark" ? "light" : "dark", true);
            });
        });
    });
})();
