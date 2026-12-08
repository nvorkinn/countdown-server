const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../broker/static/touchscreen_setup.js"), "utf8");

// The page at one step, with a server that gives `answers` in turn (a step's name, a whole status, a status code, or an
// Error to throw), and timers the test runs by hand. The Spotify step's page has its note, its drawing's name and the
// part shown once the touchscreen has signed in.
function page(step, answers, reloadAfterS, device) {
    const timers = [];
    const asked = [];
    const replaced = [];
    const offline = { hidden: true };
    const dataset = { step, statusUrl: "/api/devices/setup?device_id=abc", setupUrl: "/device/abc/setup" };
    if (reloadAfterS !== undefined) dataset.reloadAfterS = String(reloadAfterS);
    if (device !== undefined) dataset.device = device;
    const note = { children: [], replaceChildren: (...children) => (note.children = children) };
    const drawn = { textContent: device ?? "the touchscreen" };
    const pick = { hidden: false };
    const signedIn = { hidden: true };
    const elements = { setupStep: { dataset }, setupOffline: offline };
    if (step === "soloist_sign_in") {
        Object.assign(elements, { setupPickNote: note, setupPick: pick, setupSignedIn: signedIn });
    }
    vm.runInNewContext(source, {
        document: {
            getElementById: id => elements[id],
            querySelector: selector =>
                step === "soloist_sign_in" && selector === ".spotify-pick-kiosk > span" ? drawn : null,
            createElement: tag => ({ tag, textContent: "" }),
        },
        location: { replace: url => replaced.push(url) },
        setTimeout: (callback, ms) => timers.push({ callback, ms }),
        fetch: async (url, options) => {
            asked.push({ url, options });
            const answer = answers.shift();
            if (answer instanceof Error) throw answer;
            if (typeof answer === "number") return { ok: false, status: answer };
            return { ok: true, json: async () => (typeof answer === "string" ? { step: answer } : answer) };
        },
    });
    // Run the next poll (never the reload timer, which a test fires itself).
    const poll = async () => {
        const index = timers.findIndex(timer => timer.ms === 2000);
        await timers.splice(index, 1)[0].callback();
    };
    // The note's words, with the name in bold as **name**.
    const said = () =>
        note.children.map(child => (typeof child === "string" ? child : `**${child.textContent}**`)).join("");
    return { timers, asked, replaced, offline, poll, drawn, pick, signedIn, said };
}

test("the page asks which step the setup is at, and stays while it is still this one", async () => {
    const { asked, replaced, poll, timers } = page("presence", ["presence", "presence"]);

    await poll();
    await poll();

    assert.equal(asked.length, 2);
    assert.equal(asked[0].url, "/api/devices/setup?device_id=abc");
    assert.equal(asked[0].options.cache, "no-store");
    assert.deepEqual(replaced, []);
    // And asks again.
    assert.equal(timers.filter(timer => timer.ms === 2000).length, 1);
});

test("when the step has moved on, the phone goes back to the setup, which sends it wherever is next", async () => {
    const { replaced, poll, timers } = page("presence", ["presence", "done"]);

    await poll();
    await poll();

    assert.deepEqual(replaced, ["/device/abc/setup"]);
    // It has left: nothing more is asked.
    assert.equal(timers.length, 0);
});

test("once the touchscreen has signed in to Spotify, the phone says it worked and waits for Continue", async () => {
    const { replaced, poll, timers, pick, signedIn, offline } = page("soloist_sign_in", [
        "soloist_sign_in",
        "location",
    ]);

    await poll();
    assert.equal(signedIn.hidden, true);
    await poll();

    assert.deepEqual(replaced, []);
    assert.equal(pick.hidden, true);
    assert.equal(signedIn.hidden, false);
    assert.equal(offline.hidden, true);
    // Nothing more is asked: Continue goes on.
    assert.equal(timers.length, 0);
});

test("the Spotify step moving anywhere but on to where the touchscreen is goes back to the setup", async () => {
    const { replaced, poll, signedIn } = page("soloist_sign_in", ["done"]);

    await poll();

    assert.deepEqual(replaced, ["/device/abc/setup"]);
    assert.equal(signedIn.hidden, true);
});

test("the Spotify step names the touchscreen as soon as it reports its name", async () => {
    const name = "The Max Mix 4";
    const { poll, drawn, said, replaced } = page("soloist_sign_in", [
        { step: "soloist_sign_in" },
        { step: "soloist_sign_in", soloist_device: name },
    ]);

    await poll();
    assert.equal(drawn.textContent, "the touchscreen");
    await poll();

    assert.equal(said(), "In your Spotify app, select **The Max Mix 4** as the speaker. Then come back to this page.");
    assert.equal(drawn.textContent, name);
    assert.deepEqual(replaced, []);
});

test("a name the page already shows is left as it is", async () => {
    const { poll, said } = page(
        "soloist_sign_in",
        [{ step: "soloist_sign_in", soloist_device: "Kitchen" }],
        undefined,
        "Kitchen",
    );

    await poll();

    assert.equal(said(), "");
});

test("a server it can't reach is said so after a few tries, and unsaid once it answers", async () => {
    const { offline, replaced, poll } = page("presence", [new Error("offline"), 502, 401, "presence"]);

    await poll();
    await poll();
    assert.equal(offline.hidden, true);
    await poll();
    assert.equal(offline.hidden, false);
    await poll();
    assert.equal(offline.hidden, true);
    assert.deepEqual(replaced, []);
});

test("a step that only waits for the touchscreen asks where to go after a while, whatever the answer", () => {
    const { timers, replaced } = page("spotify", [], 62);

    const reload = timers.find(timer => timer.ms === 62000);
    assert.ok(reload);
    reload.callback();

    assert.deepEqual(replaced, ["/device/abc/setup"]);
});

test("a step the person acts on is never left on a timer", () => {
    const { timers } = page("location", []);

    assert.deepEqual(
        timers.map(timer => timer.ms),
        [2000],
    );
});

test("a page that isn't a setup step does nothing", () => {
    const timers = [];
    vm.runInNewContext(source, {
        document: { getElementById: () => null },
        setTimeout: (callback, ms) => timers.push(ms),
    });

    assert.deepEqual(timers, []);
});
