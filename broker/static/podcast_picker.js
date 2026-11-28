// A touchscreen's pinned NRK shows (its config's podcasts.pinned): searched with NRK's search through the settings
// site (GET /podcasts/search?q=), added, ordered and removed as the stops are. Every change sets the hidden
// podcasts_pinned field, comma-separated ids in order, and fires its change, which config_sections.js saves.
(() => {
    "use strict";

    const MAX_PINNED = 20;
    const searchUrl = document.currentScript.dataset.searchUrl;
    const input = document.getElementById("podcastSearchInput");
    const spinner = document.getElementById("podcastSearchSpinner");
    const results = document.getElementById("podcastSearchResults");
    const list = document.getElementById("podcastsList");
    const pinned = document.getElementById("podcastsPinnedInput");
    if (!input || !list || !pinned) return;

    let found = [];
    let debounce = null;

    const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    const escapeHtml = text => String(text).replace(/[&<>"']/g, c => ESCAPES[c]);

    function art(show) {
        if (!show.image_url) return "";
        return `<img class="mode-icon podcast-art" src="${escapeHtml(show.image_url)}" alt="">`;
    }

    function hide() {
        results.style.display = "none";
        results.innerHTML = "";
    }

    input.addEventListener("keydown", e => {
        if (e.key === "Enter") e.preventDefault();
    });

    input.addEventListener("input", () => {
        clearTimeout(debounce);
        const query = input.value.trim();
        if (query.length < 2) {
            hide();
            return;
        }
        spinner.style.display = "block";
        debounce = setTimeout(async () => {
            try {
                const response = await fetch(`${searchUrl}?q=${encodeURIComponent(query)}`);
                render(response.ok ? await response.json() : []);
            } catch {
                render([]);
            } finally {
                spinner.style.display = "none";
            }
        }, 300);
    });

    function render(shows) {
        found = shows;
        const items = shows.map(
            (show, index) => `
            <div class="search-item">
                <div class="item-info">${art(show)}<div class="item-text"><h4>${escapeHtml(show.title)}</h4></div></div>
                <button type="button" class="btn-add" data-index="${index}">+ Pin</button>
            </div>`,
        );
        results.innerHTML = items.length ? items.join("") : '<div class="search-item">No podcasts found.</div>';
        results.style.display = "block";
    }

    results.addEventListener("click", e => {
        const button = e.target.closest(".btn-add");
        if (button) add(found[Number(button.dataset.index)]);
    });

    function ids() {
        return [...list.querySelectorAll(".stop-card")].map(card => card.dataset.id);
    }

    function changed() {
        const cards = list.querySelectorAll(".stop-card");
        cards.forEach((card, index) => {
            card.querySelector(".order-badge").textContent = index + 1;
        });
        const empty = list.querySelector(".empty-stops");
        if (!cards.length && !empty) list.innerHTML = '<div class="empty-stops">None pinned.</div>';
        else if (cards.length && empty) empty.remove();
        pinned.value = ids().join(",");
        pinned.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function add(show) {
        input.value = "";
        hide();
        if (ids().includes(show.id) || ids().length >= MAX_PINNED) return;
        const card = document.createElement("div");
        card.className = "stop-card";
        card.dataset.id = show.id;
        card.innerHTML = `
            <div class="stop-order">
                <span class="order-badge"></span>${art(show)}
                <div class="item-text"><h4>${escapeHtml(show.title)}</h4></div>
            </div>
            <div class="stop-actions">
                <button type="button" class="btn-action btn-move-up" title="Move Up">▲</button>
                <button type="button" class="btn-action btn-move-down" title="Move Down">▼</button>
                <button type="button" class="btn-action btn-delete" title="Remove">✕</button>
            </div>`;
        list.append(card);
        changed();
    }

    list.addEventListener("click", e => {
        const card = e.target.closest(".stop-card");
        if (!card) return;
        if (e.target.closest(".btn-move-up") && card.previousElementSibling) {
            list.insertBefore(card, card.previousElementSibling);
        } else if (e.target.closest(".btn-move-down") && card.nextElementSibling) {
            list.insertBefore(card.nextElementSibling, card);
        } else if (e.target.closest(".btn-delete")) {
            card.remove();
        } else {
            return;
        }
        changed();
    });
})();
