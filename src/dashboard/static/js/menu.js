/**
 * The side menu can be hidden, and stays hidden on the next pages.
 *
 * Loaded at the top of the page: a hidden menu must not show first. The button and the
 * small screens (menu over the page, closed by default) are managed by AdminLTE.
 */
(function () {
    const KEY = "menu-hidden";
    const isLarge = () => window.innerWidth > 992;
    const isHidden = () => document.body.classList.contains("sidebar-collapse");

    // the browser may refuse to keep anything: the button still works on the page
    function read() {
        try { return localStorage.getItem(KEY) === "1"; } catch (error) { return false; }
    }
    function save(hidden) {
        try { localStorage.setItem(KEY, hidden ? "1" : "0"); } catch (error) { /* not kept */ }
    }

    if (isLarge() && read()) document.body.classList.add("sidebar-collapse");

    document.addEventListener("DOMContentLoaded", function () {
        const button = document.getElementById("menu-button");
        function describe() {
            const text = isHidden() ? button.dataset.show : button.dataset.hide;
            button.setAttribute("aria-expanded", String(!isHidden()));
            button.title = text;
            button.lastElementChild.textContent = text;
        }
        new MutationObserver(describe).observe(document.body, {attributeFilter: ["class"]});
        describe();
        $(button).on("collapsed.lte.pushmenu shown.lte.pushmenu", function () {
            if (isLarge()) save(isHidden());
        });
    });
})();
