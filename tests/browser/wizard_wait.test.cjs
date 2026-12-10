const { afterEach, beforeEach, mock, test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../broker/static/wizard_wait.js"), "utf8");
const STATUS_URL = "/device/touchscreen-1/setup/wizard";
const WIZARD_URL = "/wizard/v2.54.0/?device=touchscreen-1";
const READY = { state: "ready", url: WIZARD_URL };

// The script's clock: it asks again by setTimeout.
beforeEach(() => mock.timers.enable({ apis: ["setTimeout"] }));
afterEach(() => mock.timers.reset());

// What the server says of the wizard, a server that says it can't, and one that can't be reached.
const answer = body => Promise.resolve({ ok: true, json: async () => body });
const refused = () => Promise.resolve({ ok: false, json: async () => ({ error: "no" }) });
const unreachable = () => Promise.reject(new TypeError("Failed to fetch"));

// Everything the script has asked so far is answered, and the answers taken.
const settled = () => new Promise(resolve => setImmediate(resolve));

// Time passes, each question asked when it is due and its answer taken before the next.
async function pass(ms) {
    for (let passed = 0; passed < ms; passed += 500) {
        mock.timers.tick(500);
        await settled();
    }
}

// The page as the server made it for the state the wizard was in, what the server answers each time it is asked, and
// what the wizard's address takes to open at one step alone, if anything.
function page(state, server = () => answer({ state }), stepQuery = undefined) {
    const wait = { hidden: state !== "fetching" };
    const failed = { hidden: state !== "failed" };
    const none = { hidden: state !== "none" };
    const retry = { addEventListener: (type, callback) => (retry[type] = callback) };
    const elements = { wizardWait: wait, wizardFailed: failed, wizardNone: none, wizardRetry: retry };
    const location = { replaced: null, replace: url => (location.replaced = url) };
    const asked = [];
    vm.runInNewContext(source, {
        document: {
            currentScript: { dataset: { statusUrl: STATUS_URL, state, ...(stepQuery ? { stepQuery } : {}) } },
            getElementById: id => elements[id],
        },
        location,
        fetch: (url, options) => {
            asked.push({ url, ...options });
            return server(asked.length);
        },
        setTimeout,
    });
    // Which of the page's three panes shows.
    const shown = () =>
        Object.entries({ wait, failed, none })
            .filter(([, pane]) => !pane.hidden)
            .map(([name]) => name);
    const tryAgain = async () => {
        retry.click();
        await settled();
    };
    return { asked, location, shown, tryAgain, retry };
}

test("opened while the wizard is fetched, it asks how that stands after a second and a half", async () => {
    const { asked, shown } = page("fetching");

    await pass(1_000);
    assert.equal(asked.length, 0);
    await pass(500);

    assert.equal(asked.length, 1);
    assert.equal(asked[0].url, STATUS_URL);
    // A plain GET: only Try again posts.
    assert.equal(asked[0].method, undefined);
    assert.equal(asked[0].headers.Accept, "application/json");
    assert.deepEqual(shown(), ["wait"]);
});

test("opened on a fetch that failed, or on no wizard to wait for, it never asks", async () => {
    for (const state of ["failed", "none"]) {
        const { asked, shown } = page(state);

        await pass(10_000);

        assert.equal(asked.length, 0);
        assert.deepEqual(shown(), [state]);
    }
});

test("an answer that the wizard is ready goes to it", async () => {
    const { asked, location } = page("fetching", () => answer(READY));

    await pass(1_500);

    assert.equal(location.replaced, WIZARD_URL);
    // And that was the last question.
    await pass(10_000);
    assert.equal(asked.length, 1);
});

test("opened for one step alone, it goes to the wizard at that step", async () => {
    const { location } = page("fetching", () => answer(READY), "&step=soloist_key");

    await pass(1_500);

    assert.equal(location.replaced, `${WIZARD_URL}&step=soloist_key`);
});

test("while the wizard is still fetched it asks again every second and a half", async () => {
    const { asked, location, shown } = page("fetching", question =>
        answer(question < 3 ? { state: "fetching" } : READY),
    );

    await pass(1_500);
    assert.equal(asked.length, 1);
    await pass(1_500);
    assert.equal(asked.length, 2);
    assert.equal(location.replaced, null);
    assert.deepEqual(shown(), ["wait"]);
    await pass(1_500);

    assert.equal(asked.length, 3);
    assert.equal(location.replaced, WIZARD_URL);
});

test("a question that gets no answer is asked again", async () => {
    for (const noAnswer of [unreachable, refused]) {
        const { asked, location, shown } = page("fetching", question => (question < 3 ? noAnswer() : answer(READY)));

        await pass(3_000);
        assert.equal(asked.length, 2);
        assert.equal(location.replaced, null);
        // Still waiting: one question lost isn't a wizard that couldn't be fetched.
        assert.deepEqual(shown(), ["wait"]);
        await pass(1_500);

        assert.equal(location.replaced, WIZARD_URL);
    }
});

test("an answer that the fetch failed says so in place of the wait, and stops asking", async () => {
    const { asked, location, shown } = page("fetching", () => answer({ state: "failed" }));

    await pass(1_500);
    assert.deepEqual(shown(), ["failed"]);

    await pass(10_000);
    assert.equal(asked.length, 1);
    assert.equal(location.replaced, null);
});

test("an answer that there is no wizard to wait for says the touchscreen needs an update, and stops asking", async () => {
    const { asked, shown } = page("fetching", () => answer({ state: "none" }));

    await pass(1_500);
    assert.deepEqual(shown(), ["none"]);

    await pass(10_000);
    assert.equal(asked.length, 1);
});

test("Try again shows the wait and posts, for the server to fetch the wizard once more", async () => {
    // The answer to the post never comes.
    const { asked, shown, retry } = page("failed", () => new Promise(() => {}));

    retry.click();

    assert.deepEqual(shown(), ["wait"]);
    assert.equal(asked.length, 1);
    assert.equal(asked[0].url, STATUS_URL);
    assert.equal(asked[0].method, "POST");
    assert.equal(asked[0].headers["Content-Type"], "application/json");
    assert.equal(asked[0].body, "{}");
});

test("Try again goes to a wizard that is there this time", async () => {
    const { location, tryAgain } = page("failed", () => answer(READY));

    await tryAgain();

    assert.equal(location.replaced, WIZARD_URL);
});

test("Try again that started a fetch asks how it stands until the wizard is there", async () => {
    const { asked, location, shown, tryAgain } = page("failed", question =>
        answer(question < 3 ? { state: "fetching" } : READY),
    );

    await tryAgain();
    assert.deepEqual(shown(), ["wait"]);
    await pass(3_000);

    assert.deepEqual(
        asked.map(question => question.method ?? "GET"),
        ["POST", "GET", "GET"],
    );
    assert.equal(location.replaced, WIZARD_URL);
});

test("Try again that fails again says so again, and can be tapped again", async () => {
    const { asked, location, shown, tryAgain } = page("failed", question =>
        answer(question < 2 ? { state: "failed" } : READY),
    );

    await tryAgain();
    assert.deepEqual(shown(), ["failed"]);
    // A fetch that failed is asked about no more, until the button is tapped.
    await pass(10_000);
    assert.equal(asked.length, 1);

    await tryAgain();
    assert.equal(location.replaced, WIZARD_URL);
});

test("Try again that doesn't reach the server says the setup couldn't be loaded", async () => {
    for (const noAnswer of [unreachable, refused]) {
        const { asked, shown, tryAgain } = page("failed", noAnswer);

        await tryAgain();

        assert.deepEqual(shown(), ["failed"]);
        // The post isn't sent again by itself.
        await pass(10_000);
        assert.equal(asked.length, 1);
    }
});
