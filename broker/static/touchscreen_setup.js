// A step of a touchscreen's setup on its owner's phone (touchscreen_step.html): asks the server which step the setup
// is at every couple of seconds (GET /api/devices/setup?device_id=, with the owner's login), and when that is no
// longer the step this page shows, goes back to the setup's address, which sends the phone wherever is next. So the
// phone and the touchscreen show the same step. A step that only waits for the touchscreen also asks again after a
// while whatever the answer, in case the touchscreen never caught up. Says so when the server can't be reached.
//
// On Spotify's sign-in (soloist_sign_in) the owner has gone to the Spotify app to pick the touchscreen: the page names
// it as soon as the touchscreen reports its name, and once it has signed in (the step is `location`), says it worked
// and waits for Continue rather than moving on by itself, so the owner, back from Spotify, sees that it did.
(() => {
    "use strict";

    const POLL_MS = 2000;
    // How many answers in a row may fail before the page says it is waiting for the touchscreen.
    const QUIET_FAILURES = 3;
    const SIGN_IN = "soloist_sign_in";
    const AFTER_SIGN_IN = "location";

    const shown = document.getElementById("setupStep");
    if (!shown) return;
    const { step, statusUrl, setupUrl, reloadAfterS } = shown.dataset;
    const offline = document.getElementById("setupOffline");
    let failures = 0;
    let named = shown.dataset.device || "";

    const next = () => location.replace(setupUrl);
    const failed = () => {
        failures += 1;
        if (offline && failures >= QUIET_FAILURES) offline.hidden = false;
    };
    // The touchscreen's name as Spotify lists it, in the instructions and in the drawing.
    const name = device => {
        named = device;
        const note = document.getElementById("setupPickNote");
        if (note) {
            const bold = document.createElement("b");
            bold.textContent = device;
            note.replaceChildren("In your Spotify app, select ", bold, " as the speaker. Then come back to this page.");
        }
        const drawn = document.querySelector(".spotify-pick-kiosk > span");
        if (drawn) drawn.textContent = device;
    };
    const signedIn = () => {
        const pick = document.getElementById("setupPick");
        const done = document.getElementById("setupSignedIn");
        if (!pick || !done) {
            next();
            return;
        }
        pick.hidden = true;
        done.hidden = false;
        if (offline) offline.hidden = true;
    };
    const ask = async () => {
        try {
            const response = await fetch(statusUrl, { headers: { Accept: "application/json" }, cache: "no-store" });
            if (response.ok) {
                failures = 0;
                if (offline) offline.hidden = true;
                const status = await response.json();
                if (step === SIGN_IN && status.soloist_device && status.soloist_device !== named) {
                    name(status.soloist_device);
                }
                if (status.step !== step) {
                    if (step === SIGN_IN && status.step === AFTER_SIGN_IN) signedIn();
                    else next();
                    return;
                }
            } else {
                failed();
            }
        } catch {
            failed();
        }
        setTimeout(ask, POLL_MS);
    };
    setTimeout(ask, POLL_MS);
    if (reloadAfterS) setTimeout(next, Number(reloadAfterS) * 1000);
})();
