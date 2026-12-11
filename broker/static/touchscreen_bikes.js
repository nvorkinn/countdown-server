// A touchscreen's Bike share section (device/sections/bikes.html): whether its bikes card and Bikes tab show, and the
// position they're around. bikesSection() makes the section's value from what the page has, which config_sections.js
// saves like any other section (PUT /api/devices/config/bikes). With no position saved, the fields start at the centre
// of the notice board's postcode (GET /api/postcodes/lookup): only filled in, and saved once the switch or a field
// changes. A position says where someone lives: nothing here logs one.
(() => {
    "use strict";

    // How many decimal places a position from the postcode's centre is filled in with: about a metre.
    const PLACES = 5;
    const DEGREES = /^-?[0-9]+(\.[0-9]+)?$/;

    // The config's `bikes` (TouchscreenBikes) from the switch and the two fields: a position with both, none with
    // neither. A decimal comma is taken as a point. Throws an Error whose message says what to put right, which the
    // section shows.
    window.bikesSection = (enabled, latitudeText, longitudeText) => {
        const latitude = latitudeText.trim().replace(",", ".");
        const longitude = longitudeText.trim().replace(",", ".");
        if (!latitude && !longitude) return { enabled, position: null };
        if (!latitude || !longitude) throw new Error("Give both the latitude and the longitude, or neither.");
        if (!DEGREES.test(latitude) || Math.abs(Number(latitude)) > 90) {
            throw new Error("The latitude is in degrees, from -90 to 90, like 51.4893.");
        }
        if (!DEGREES.test(longitude) || Math.abs(Number(longitude)) > 180) {
            throw new Error("The longitude is in degrees, from -180 to 180, like -0.0997.");
        }
        return { enabled, position: { latitude: Number(latitude), longitude: Number(longitude) } };
    };

    const section = document.querySelector('[data-section="bikes"]');
    if (!section) return;
    const latitude = section.querySelector('[name="bikes_latitude"]');
    const longitude = section.querySelector('[name="bikes_longitude"]');
    const postcode = section.dataset.postcode;
    if (!postcode || latitude.value || longitude.value) return;

    fetch(`${section.dataset.lookupUrl}?postcode=${encodeURIComponent(postcode)}`, {
        headers: { Accept: "application/json" },
    })
        .then(response => (response.ok ? response.json() : null))
        .then(found => {
            // Not over what's been typed in the meantime.
            if (!found || latitude.value || longitude.value) return;
            latitude.value = found.latitude.toFixed(PLACES);
            longitude.value = found.longitude.toFixed(PLACES);
            section.querySelector("#bikes_prefilled").hidden = false;
        })
        // Without it the fields stay empty, to fill in by hand.
        .catch(() => {});
})();
