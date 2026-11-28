const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../broker/static/touchscreen_lights.js"), "utf8");
const ADDRESS = "http://homeassistant.local:8123";

// The script on a page without the section (no list to edit): only lightsSection, the section's value from the page.
function lightsSection(address, rows) {
    const window = {};
    vm.runInNewContext(source, { window, document: { getElementById: () => null } });
    // Through JSON, so the value is compared as it's sent, whichever realm made it.
    return JSON.parse(JSON.stringify(window.lightsSection(address, rows)));
}

test("the address and the lights in their order, a name only where one was given", () => {
    const section = lightsSection(` ${ADDRESS} `, [
        { entityId: "light.kitchen_ceiling", name: "" },
        { entityId: " group.living_room_lamps ", name: " Living room " },
        { entityId: "switch.reading_lamp", name: "Reading lamp" },
    ]);

    assert.deepEqual(section, {
        home_assistant_url: ADDRESS,
        entities: [
            { entity_id: "light.kitchen_ceiling" },
            { entity_id: "group.living_room_lamps", name: "Living room" },
            { entity_id: "switch.reading_lamp", name: "Reading lamp" },
        ],
    });
});

test("no address and no light turns the section off", () => {
    assert.equal(lightsSection("", []), null);
    assert.equal(lightsSection("  ", [{ entityId: " ", name: "" }]), null);
});

test("the address alone is kept, and a row with nothing in it isn't a light yet", () => {
    assert.deepEqual(lightsSection(ADDRESS, [{ entityId: "", name: "" }]), {
        home_assistant_url: ADDRESS,
        entities: [],
    });
});

test("an entity ID is saved in lower case, as Home Assistant has it", () => {
    assert.deepEqual(lightsSection(ADDRESS, [{ entityId: "Light.Kitchen", name: "" }]).entities, [
        { entity_id: "light.kitchen" },
    ]);
});

test("what can't be saved says what to put right", () => {
    const light = { entityId: "light.kitchen", name: "" };
    for (const [address, rows, message] of [
        ["", [light], /Enter your Home Assistant address/],
        ["homeassistant.local:8123", [light], /starts http:\/\/ or https:\/\//],
        ["https://owner:secret@homeassistant.local", [light], /starts http:\/\/ or https:\/\//],
        [`${ADDRESS}/?token=secret`, [light], /starts http:\/\/ or https:\/\//],
        [ADDRESS, [{ entityId: "sensor.kitchen", name: "" }], /"sensor.kitchen" isn't a light's entity ID/],
        [ADDRESS, [{ entityId: "kitchen", name: "" }], /isn't a light's entity ID/],
        [ADDRESS, [{ entityId: "", name: "Kitchen" }], /Give "Kitchen" its entity ID/],
        [ADDRESS, [light, { entityId: "LIGHT.kitchen", name: "Again" }], /"light.kitchen" is in your lights twice/],
    ]) {
        assert.throws(() => lightsSection(address, rows), message);
    }
});
