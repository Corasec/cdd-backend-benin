/**
 * Shows a photo (a[data-photo]) over the page instead of in a new tab.
 *
 * The photos of the same [data-photos] element follow each other; the value of this
 * attribute is the title. Ctrl + click and the middle button still open a tab.
 */
(function () {
    const viewer = document.getElementById("photo-viewer");
    if (!viewer || !viewer.showModal) return;  // old browser: the links open a tab
    const image = viewer.querySelector("img");
    const view = viewer.querySelector(".view");
    const wrong = viewer.querySelector(".wrong");
    const turns = viewer.querySelectorAll("[data-turn]");
    let photos = [];
    let index = 0;

    /** The photos beside this one, each once: the same photo can be shown twice. */
    function getPhotos(link) {
        const group = link.closest("[data-photos]");
        const links = group ? group.querySelectorAll("a[data-photo]") : [link];
        const names = new Map();
        links.forEach(a => names.set(a.href, a.querySelector("img").alt));
        return Array.from(names, ([url, name]) => ({url, name}));
    }

    function show(position) {
        index = (position + photos.length) % photos.length;
        const {url, name} = photos[index];
        view.classList.remove("zoomed");
        wrong.hidden = true;
        image.alt = name;
        // the thumbnail is already there: it stands in for the photo meanwhile
        image.src = `${url}?small=1`;
        viewer.classList.add("waiting");
        const photo = new Image();
        photo.onload = photo.onerror = function (event) {
            if (photos[index].url !== url) return;  // another photo was asked
            viewer.classList.remove("waiting");
            wrong.hidden = event.type === "load";
            if (event.type === "load") image.src = url;
        };
        photo.src = url;
        document.getElementById("photo-name").textContent = name;
        document.getElementById("photo-count").textContent = photos.length > 1 ? `${index + 1} / ${photos.length}` : "";
        viewer.querySelector("footer a").href = url;
    }

    document.addEventListener("click", function (event) {
        const link = event.target.closest("a[data-photo]");
        if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        photos = getPhotos(link);
        const group = link.closest("[data-photos]");
        document.getElementById("photo-context").textContent = group ? group.dataset.photos : "";
        turns.forEach(button => button.hidden = photos.length < 2);
        viewer.showModal();
        show(photos.findIndex(photo => photo.url === link.href));
    });

    turns.forEach(button => button.addEventListener("click", () => show(index + Number(button.dataset.turn))));
    image.addEventListener("click", () => view.classList.toggle("zoomed"));
    viewer.addEventListener("click", function (event) {
        if (event.target === view || event.target.closest("[data-close]")) viewer.close();
    });
    viewer.addEventListener("keydown", function (event) {
        const turn = {ArrowLeft: -1, ArrowRight: 1}[event.key];
        // the arrows move inside an enlarged photo
        if (!turn || photos.length < 2 || view.classList.contains("zoomed")) return;
        event.preventDefault();
        show(index + turn);
    });
})();
