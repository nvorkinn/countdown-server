const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../broker/static/touchscreen_bikes.js"), "utf8");

// The script on a page without the section (nothing to fill in): only bikesSection, the section's value from the page.
function bikesSection(enabled, latitude, longitude) {
    const window = {};
    vm.runInNewContext(source, { window, document: { querySelector: () => null } });
    // Through JSON, so the value is compared as it's sent, whichever realm made it.
    return JSON.parse(JSON.stringify(window.bikesSection(enabled, latitude, longitude)));
}

function refused(latitude, longitude) {
    const window = {};
    vm.runInNewContext(source, { window, document: { querySelector: () => null } });
    try {
        window.bikesSection(true, latitude, longitude);
    } catch (error) {
        return error.message;
    }
    return null;
}

test("the switch and the position typed, as numbers", () => {
    assert.deepEqual(bikesSection(true, " 40.75803 ", "-73.98547"), {
        enabled: true,
        position: { latitude: 40.75803, longitude: -73.98547 },
    });
    // Off keeps the position for next time.
    assert.deepEqual(bikesSection(false, "59.9227", "10.7586"), {
        enabled: false,
        position: { latitude: 59.9227, longitude: 10.7586 },
    });
});

test("a decimal comma is taken as a point", () => {
    assert.deepEqual(bikesSection(true, "59,9227", "10,7586").position, { latitude: 59.9227, longitude: 10.7586 });
});

test("neither field is no position yet", () => {
    assert.deepEqual(bikesSection(true, "", " "), { enabled: true, position: null });
    assert.deepEqual(bikesSection(false, "", ""), { enabled: false, position: null });
});

test("one field without the other, or a number that isn't degrees, says what to put right", () => {
    assert.match(refused("51.4893", ""), /both the latitude and the longitude/);
    assert.match(refused("", "-0.0997"), /both the latitude and the longitude/);
    assert.match(refused("91", "0"), /latitude is in degrees/);
    assert.match(refused("north", "0"), /latitude is in degrees/);
    assert.match(refused("51.4893", "-180.5"), /longitude is in degrees/);
    assert.match(refused("51.4893", "1e2"), /longitude is in degrees/);
    assert.equal(refused("-90", "180"), null);
});
