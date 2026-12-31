/**
 * Filters of a page, and the results that they load.
 *
 * <select data-parent="phase">: list that depends on another one of the same form.
 * <form data-results="#id" data-url="...">: the results follow the filters. In the
 * results, a click on [data-set="name=value"] changes a filter too (sort, page...).
 */
$(function () {
    function Cascade(form) {
        const lists = {};
        form.querySelectorAll("select").forEach(function (select) {
            const options = Array.from(select.options);
            lists[select.name] = {
                select: select,
                parent: select.dataset.parent,
                empty: options[0],
                options: options.slice(1).map(option => ({
                    value: option.value,
                    text: option.text,
                    parent: option.dataset.parent,
                })),
            };
        });
        const cascade = Object.values(lists).filter(
            list => list.parent || Object.values(lists).some(other => lists[other.parent] === list)
        );

        function find(list, value) {
            return list.options.find(option => option.value === value);
        }

        // values of all the lists above an option
        function above(list, option) {
            const values = {};
            while (list.parent && option) {
                values[list.parent] = option.parent;
                list = lists[list.parent];
                option = find(list, option.parent);
            }
            return values;
        }

        function possible(list) {
            return list.options.filter(option =>
                Object.entries(above(list, option)).every(([name, value]) => {
                    const chosen = lists[name].select.value;
                    return !chosen || chosen === value;
                })
            );
        }

        function show(list) {
            const chosen = list.select.value;
            const options = possible(list);
            const count = {};
            options.forEach(option => count[option.text] = (count[option.text] || 0) + 1);
            list.select.replaceChildren(list.empty, ...options.map(function (option) {
                let text = option.text;
                if (count[text] > 1 && list.parent) {  // same name in two places
                    const parent = find(lists[list.parent], option.parent);
                    text += parent ? ` (${parent.text})` : "";
                }
                return new Option(text, option.value);
            }));
            list.select.value = options.some(option => option.value === chosen) ? chosen : "";
            $(list.select).trigger("change.select2");
        }

        function clearBelow(name) {
            cascade.filter(list => list.parent === name).forEach(function (list) {
                list.select.value = "";
                clearBelow(list.select.name);
            });
        }

        this.update = function (name) {
            const list = lists[name];
            if (list && cascade.includes(list) && list.select.value) {
                const candidates = possible(list).filter(o => o.value === list.select.value);
                const option = candidates[0] || find(list, list.select.value);
                Object.entries(above(list, option)).forEach(([parent, value]) => {
                    // the parent may not be in its own list
                    if (find(lists[parent], value)) lists[parent].select.value = value;
                });
            }
            if (list && !list.select.value) clearBelow(name);
            cascade.forEach(show);
        };

        // the most precise choice of the address fills the lists above it
        cascade.slice().reverse().forEach(list => list.select.value && this.update(list.select.name));
        cascade.forEach(show);
    }

    document.querySelectorAll("form[data-results]").forEach(function (form) {
        const results = document.querySelector(form.dataset.results);
        const waiting = document.createElement("div");
        let request = null;
        let patience = null;
        waiting.className = "loading";
        waiting.setAttribute("role", "status");
        waiting.append(document.createElement("i"), document.createElement("span"));
        results.before(waiting);
        const cascade = new Cascade(form);
        $(form).find("select").select2({width: "100%"});

        function getFilters() {
            const filters = new URLSearchParams(new FormData(form));
            Array.from(filters).forEach(([name, value]) => value || filters.delete(name));
            return filters;
        }

        function showWaiting(isWaiting) {
            clearTimeout(patience);
            waiting.classList.toggle("on", isWaiting);
            waiting.lastChild.textContent = isWaiting ? TEXTS.loading : "";
            if (!isWaiting) return results.removeAttribute("aria-busy");
            results.setAttribute("aria-busy", "true");
            patience = setTimeout(() => waiting.lastChild.textContent = TEXTS.stillLoading, 4000);
        }

        async function load() {
            if (request) request.abort();
            const current = request = new AbortController();
            const filters = getFilters();
            showWaiting(true);
            try {
                const response = await fetch(`${form.dataset.url}?${filters}`, {
                    headers: {"X-Requested-With": "XMLHttpRequest"},
                    signal: current.signal,
                });
                if (response.redirected) return window.location.reload();  // logged out
                if (!response.ok) throw new Error(response.status);
                results.innerHTML = await response.text();
            } catch (error) {
                if (error.name === "AbortError") return;
                results.innerHTML = `<div class="alert alert-danger">${TEXTS.loadError} (${error.message})</div>`;
            }
            if (current === request) showWaiting(false);
            if (form.hasAttribute("data-address")) {
                form.querySelectorAll("[data-private]").forEach(input => filters.delete(input.name));
                const query = String(filters);
                history.replaceState(null, "", query ? `?${query}` : window.location.pathname);
            }
        }

        function setFilter(name, value) {
            form.elements[name].value = value;
            if (name !== "page" && form.elements.page) form.elements.page.value = "";
            cascade.update(name);
        }

        $(form).on("change", "select, input[type=date]", function () {
            setFilter(this.name, this.value);
            load();
        });
        $(form).on("input", "input[type=search]", delay(function () {
            setFilter(this.name, this.value);
            load();
        }, 300));
        $(form).on("submit", function (event) {
            event.preventDefault();
            load();
        });
        $(form).on("click", "[data-clear]", function () {
            form.querySelectorAll("select, input:not([data-private])").forEach(input => input.value = "");
            $(form).find("select").trigger("change.select2");  // the text shown
            cascade.update();
            load();
        });
        $(results).on("click", "[data-set]", function () {
            const [name, value] = this.dataset.set.split("=");
            setFilter(name, value);
            load();
            if (name === "page") form.scrollIntoView({block: "start"});
        });
        load();
    });
});
