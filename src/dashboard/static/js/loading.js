/**
 * Tells the user that the page is waiting: a bar at the top of the window, during the
 * change of page, the preparation of a file ([data-download]) and the jQuery requests.
 * It only appears after a short wait, so that a fast page does not flicker.
 */
const Loading = (function () {
    const bar = document.createElement("div");
    bar.className = "loading-bar";
    bar.hidden = true;
    bar.setAttribute("role", "status");
    bar.append(Object.assign(document.createElement("span"), {className: "sr-only", textContent: TEXTS.loading}));
    document.body.append(bar);
    let count = 0;
    let timer = null;

    function start() {
        if (!count++) timer = setTimeout(() => bar.hidden = false, 150);
    }

    function stop() {
        count = Math.max(count - 1, 0);
        if (count) return;
        clearTimeout(timer);
        bar.hidden = true;
    }

    window.addEventListener("beforeunload", start);
    // back to a page kept by the browser: it is not waiting any more
    window.addEventListener("pageshow", function (event) {
        if (!event.persisted) return;
        count = 0;
        stop();
    });
    return {start: start, stop: stop};
})();

$(document).ajaxStart(Loading.start).ajaxStop(Loading.stop);

// a file prepared by the server: the browser gives no sign before the end
$(document).on("click", "a[data-download]", async function (event) {
    event.preventDefault();
    const link = this;
    if (link.classList.contains("disabled")) return;
    link.classList.add("disabled");
    Loading.start();
    try {
        const response = await fetch(link.href);
        if (response.redirected) return window.location.reload();  // logged out
        if (!response.ok) throw new Error(response.status);
        const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "");
        const url = URL.createObjectURL(await response.blob());
        Object.assign(document.createElement("a"), {href: url, download: name ? name[1] : ""}).click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
        const message = document.createElement("div");
        message.className = "alert alert-danger";
        message.textContent = `${TEXTS.loadError} (${error.message})`;
        showPopupMessage(message.outerHTML);
    } finally {
        link.classList.remove("disabled");
        Loading.stop();
    }
});
