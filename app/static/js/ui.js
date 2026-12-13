(function () {
    "use strict";

    const SIDEBAR_KEY = "farmacia_sidebar_collapsed";

    document.addEventListener("DOMContentLoaded", () => {
        const collapseBtn = document.querySelector("[data-sidebar-collapse]");
        const mobileBtn = document.querySelector("[data-sidebar-mobile-toggle]");
        const backdrop = document.querySelector("[data-sidebar-backdrop]");

        if (collapseBtn) {
            collapseBtn.addEventListener("click", () => {
                const collapsed = document.documentElement.classList.toggle("sidebar-collapsed");
                collapseBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
                try {
                    localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
                } catch (_err) {
                    // Storage deshabilitado
                }
            });
        }

        function setMobileOpen(open) {
            document.body.classList.toggle("sidebar-mobile-open", open);
            if (backdrop) {
                backdrop.classList.toggle("visible", open);
            }
            if (mobileBtn) {
                mobileBtn.setAttribute("aria-expanded", open ? "true" : "false");
            }
        }

        if (mobileBtn) {
            mobileBtn.addEventListener("click", () => {
                setMobileOpen(!document.body.classList.contains("sidebar-mobile-open"));
            });
        }

        if (backdrop) {
            backdrop.addEventListener("click", () => setMobileOpen(false));
        }

        document.addEventListener("keydown", (ev) => {
            if (ev.key === "Escape" && document.body.classList.contains("sidebar-mobile-open")) {
                setMobileOpen(false);
            }
        });
    });
})();
