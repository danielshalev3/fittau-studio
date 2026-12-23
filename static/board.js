document.querySelectorAll("[data-board]").forEach(function (board) {
    const links = Array.from(board.querySelectorAll("[data-day]"));
    const panels = Array.from(board.querySelectorAll("[data-panel]"));
    const strip = board.querySelector(".days");
    const memoryKey = "fittau-day-" + board.dataset.board;
    let kind = "";

    // The chosen day is remembered, so the page returns to it after a registration.
    function remember(day) {
        try { sessionStorage.setItem(memoryKey, day); } catch (error) { /* not available */ }
    }
    function remembered() {
        try { return sessionStorage.getItem(memoryKey); } catch (error) { return null; }
    }

    function show(day, scroll) {
        links.forEach(function (link) {
            const chosen = link.dataset.day === day;
            if (chosen) link.setAttribute("aria-current", "date"); else link.removeAttribute("aria-current");
            if (chosen && scroll) {
                // Every strip starts on Sunday, so the week of the chosen day starts at a multiple of 7.
                const place = Array.from(strip.children).indexOf(link);
                const sunday = strip.children[place - place % 7];
                strip.scrollLeft += sunday.getBoundingClientRect().right - strip.getBoundingClientRect().right;
            }
        });
        panels.forEach(function (panel) {
            panel.hidden = panel.dataset.panel !== day;
            const rows = Array.from(panel.querySelectorAll(".row"));
            rows.forEach(function (row) { row.hidden = kind !== "" && row.dataset.kind !== kind; });
            panel.querySelector(".no-rows").hidden = rows.some(function (row) { return !row.hidden; });
        });
        remember(day);
    }

    function current() {
        return board.querySelector("[data-day][aria-current]").dataset.day;
    }

    links.forEach(function (link) {
        link.addEventListener("click", function (event) {
            event.preventDefault();
            show(link.dataset.day, false);
        });
    });

    // Filter: all / regular / special workouts.
    const filter = board.querySelector("[data-filter]");
    if (filter) {
        filter.hidden = false;
        filter.querySelectorAll("button").forEach(function (button) {
            button.addEventListener("click", function () {
                kind = button.dataset.kind;
                filter.querySelectorAll("button").forEach(function (other) {
                    other.setAttribute("aria-pressed", String(other === button));
                });
                show(current(), false);
            });
        });
    }

    // Arrows move the strip by one week. In a right-to-left page the next days are on the left.
    board.querySelectorAll("[data-scroll]").forEach(function (arrow) {
        arrow.hidden = strip.scrollWidth <= strip.clientWidth + 4;
        arrow.addEventListener("click", function () {
            strip.scrollBy({ left: -Number(arrow.dataset.scroll) * strip.clientWidth, behavior: "smooth" });
        });
    });

    // First day to show: the one the server asked for, the remembered one, or the first with workouts.
    const options = [board.dataset.initial, remembered(), board.dataset.today];
    const known = options.find(function (day) {
        return links.some(function (link) { return link.dataset.day === day; });
    });
    const first = links.find(function (link) { return !link.classList.contains("off"); }) || links[0];
    show(known || first.dataset.day, true);
});
