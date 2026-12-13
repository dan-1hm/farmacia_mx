(function () {
    "use strict";

    const STORAGE_KEY = "farmacia_theme";
    const root = document.documentElement;

    function getTheme() {
        return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
    }

    function syncToggleButtons(theme) {
        document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
            const isDark = theme === "dark";
            btn.setAttribute("aria-pressed", isDark ? "true" : "false");
            btn.setAttribute(
                "title",
                isDark ? "Cambiar a modo claro" : "Cambiar a modo oscuro"
            );
            const labelEl = btn.querySelector("[data-theme-label]");
            if (labelEl) {
                labelEl.textContent = isDark ? "Modo claro" : "Modo oscuro";
            }
            const iconSun = btn.querySelector("[data-theme-icon='sun']");
            const iconMoon = btn.querySelector("[data-theme-icon='moon']");
            if (iconSun && iconMoon) {
                iconSun.classList.toggle("hidden", !isDark);
                iconMoon.classList.toggle("hidden", isDark);
            }
        });
    }

    function applyTheme(theme, persist) {
        const normalized = theme === "dark" ? "dark" : "light";
        root.setAttribute("data-theme", normalized);
        if (persist) {
            try {
                localStorage.setItem(STORAGE_KEY, normalized);
            } catch (_err) {
                // Storage deshabilitado
            }
        }
        syncToggleButtons(normalized);
        window.dispatchEvent(
            new CustomEvent("farmacia:themechange", { detail: { theme: normalized } })
        );
    }

    function toggleTheme() {
        applyTheme(getTheme() === "dark" ? "light" : "dark", true);
    }

    window.FarmaciaTheme = {
        get: getTheme,
        set: (t) => applyTheme(t, true),
        toggle: toggleTheme,
    };

    document.addEventListener("DOMContentLoaded", () => {
        syncToggleButtons(getTheme());
        document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
            btn.addEventListener("click", toggleTheme);
        });
        if (window.lucide && typeof window.lucide.createIcons === "function") {
            window.lucide.createIcons();
        }
    });
})();
