// A touchscreen's Lights section (device/sections/lights.html): the Home Assistant lights it may control. Its list of
// lights is edited here (add, remove, move up and down), and lightsSection() makes the section's value from what the
// page has, which config_sections.js saves like any other section (PUT /api/devices/config/lights).
(() => {
    "use strict";

    // The config's `lights` (TouchscreenLights) from the address typed and each row's { entityId, name }, or null (no
    // light controls) when there's neither an address nor a light. A row with nothing in it isn't a light yet. Throws
    // an Error whose message says what to put right, which the section shows.
    window.lightsSection = (address, rows) => {
        const url = address.trim();
        const entities = [];
        for (const row of rows) {
            const entityId = row.entityId.trim().toLowerCase();
            const name = row.name.trim();
            if (!entityId && !name) continue;
            if (!entityId) throw new Error(`Give "${name}" its entity ID, like light.kitchen_ceiling.`);
            if (!/^(light|group|switch)\.[a-z0-9_]+$/.test(entityId)) {
                throw new Error(
                    `"${entityId}" isn't a light's entity ID: it starts light., group. or switch., like light.kitchen_ceiling.`,
                );
            }
            if (entities.some(light => light.entity_id === entityId)) {
                throw new Error(`"${entityId}" is in your lights twice.`);
            }
            entities.push(name ? { entity_id: entityId, name } : { entity_id: entityId });
        }
        if (!url && !entities.length) return null;
        if (!url) throw new Error("Enter your Home Assistant address, like http://homeassistant.local:8123.");
        if (!/^https?:\/\/[^\s/?#@]+(\/[^\s?#]*)?$/i.test(url)) {
            throw new Error(
                "The Home Assistant address starts http:// or https://, like http://homeassistant.local:8123.",
            );
        }
        return { home_assistant_url: url, entities };
    };

    const list = document.getElementById("lightsList");
    if (!list) return;
    const add = document.getElementById("lightsAdd");
    const template = document.getElementById("lightRow");
    const address = document.getElementById("lights_home_assistant_url");
    const max = Number(list.dataset.max);

    const cards = () => [...list.querySelectorAll(".light-card")];

    // Number the lights, say so when there are none, and stop adding at the most a touchscreen takes.
    function tidy() {
        const all = cards();
        all.forEach((card, index) => {
            card.querySelector(".order-badge").textContent = index + 1;
        });
        const empty = list.querySelector(".empty-stops");
        if (!all.length && !empty) {
            const notice = document.createElement("div");
            notice.className = "empty-stops";
            notice.textContent = "No lights yet. Add one by its Home Assistant entity ID.";
            list.append(notice);
        } else if (all.length && empty) {
            empty.remove();
        }
        add.disabled = all.length >= max;
    }

    // A light moved or removed is a change to the section, saved like one typed.
    function changed() {
        tidy();
        address.dispatchEvent(new Event("change", { bubbles: true }));
    }

    add.addEventListener("click", () => {
        if (cards().length >= max) return;
        list.append(template.content.cloneNode(true));
        tidy();
        // Nothing to save until it has its entity ID.
        list.querySelector(".light-card:last-child input").focus();
    });

    list.addEventListener("click", e => {
        const card = e.target.closest(".light-card");
        if (!card) return;
        if (e.target.closest(".btn-delete")) {
            card.remove();
        } else if (e.target.closest(".btn-move-up") && card.previousElementSibling?.matches(".light-card")) {
            card.previousElementSibling.before(card);
        } else if (e.target.closest(".btn-move-down") && card.nextElementSibling?.matches(".light-card")) {
            card.nextElementSibling.after(card);
        } else {
            return;
        }
        changed();
    });

    // An entity ID is lower-case in Home Assistant: show it as it's saved.
    list.addEventListener("change", e => {
        if (e.target.name === "lights_entity_id") e.target.value = e.target.value.trim().toLowerCase();
    });

    tidy();
})();
