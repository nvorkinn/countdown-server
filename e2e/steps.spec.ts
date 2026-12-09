// The steps the phone shows beside the touchscreen (touchscreen_step.html), and how the page follows the touchscreen
// from one to the next (static/touchscreen_setup.js): the real script on the real page, with a touchscreen that moves
// on while the page is open.
import { goOffline, SPEAKER } from "./states";
import { CONTRACT, expect, test } from "./wizard";

test("the wait goes on to the Soloist key when the touchscreen asks for it", async ({ page, touchscreen }) => {
    await touchscreen.reach("spotify_wait");
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("status")).toHaveText("One moment…");

    await touchscreen.reach("soloist_key");

    await expect(page).toHaveURL(touchscreen.keyPage);
    await expect(page.getByRole("heading", { name: "Paste your key" })).toBeVisible();
});

test("a wait the touchscreen never ends asks again after a while", async ({ page, touchscreen }) => {
    await touchscreen.reach("spotify_wait");
    await page.clock.install();
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("status")).toHaveText("One moment…");

    // Just past the minute the server gives the touchscreen.
    const askedAgain = page.waitForRequest(request => request.isNavigationRequest());
    await page.clock.runFor(63_000);

    expect(new URL((await askedAgain).url()).pathname).toBe(touchscreen.setupUrl);
});

test("the Spotify step names the touchscreen once it reports its name", async ({ page, touchscreen }) => {
    await touchscreen.reach("soloist_sign_in");
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByText("pick the touchscreen in the device list")).toBeVisible();

    await touchscreen.report({ soloist_device: SPEAKER });

    await expect(page.getByText("In your Spotify app")).toHaveText(
        `In your Spotify app, select ${SPEAKER} as the speaker. Then come back to this page.`,
    );
    // In the drawing of Spotify's device list too.
    await expect(page.locator(".spotify-pick-kiosk > span")).toHaveText(SPEAKER);
});

test("once the touchscreen is signed in to Spotify the page says so and waits for Continue", async ({
    page,
    touchscreen,
}) => {
    await touchscreen.reach("soloist_sign_in", { speaker: SPEAKER });
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("link", { name: "Open Spotify" })).toBeVisible();

    await touchscreen.reach("location");

    // On the same page: its owner, back from the Spotify app, sees that it worked.
    await expect(page.getByText("Successful")).toBeVisible();
    await expect(page.getByText("The touchscreen is signed in to Spotify.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Open Spotify" })).toBeHidden();
    await expect(page).toHaveURL(touchscreen.setupUrl);

    await page.getByRole("link", { name: "Continue" }).click();
    await expect(page).toHaveURL(touchscreen.locationUrl);
    await expect(page.getByRole("heading", { name: "Where is your touchscreen?" })).toBeVisible();
});

test("the Bluetooth step goes on to the end when the touchscreen finishes", async ({ page, touchscreen }) => {
    await touchscreen.reach("presence");
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("heading", { name: "Bluetooth", exact: true })).toBeVisible();

    await touchscreen.reach("done");

    await expect(page).toHaveURL("/pair/done");
    await expect(page.getByText("Your screen is ready.")).toBeVisible();
});

test("the page says it is waiting for the touchscreen while the server can't be asked, and no longer", async ({
    page,
    touchscreen,
}) => {
    await touchscreen.reach("presence");
    await page.clock.install();
    await page.goto(touchscreen.setupUrl);
    const waiting = page.getByText("Waiting for the touchscreen. Check that it is switched on and online.");
    await expect(waiting).toBeHidden();

    await goOffline(page);
    await page.unroute("**/api/devices/setup?*");
    // Its next question, two seconds on, is answered.
    await page.clock.runFor(2_500);

    await expect(waiting).toBeHidden();
});

test("the whole setup, on the phone, from the touchscreen's code to the end", async ({ page, touchscreen }) => {
    // Scanned: paired, to Spotify and back, and a wait for the touchscreen.
    await page.goto(touchscreen.pairingUrl);
    await expect(page.getByRole("status")).toHaveText("One moment…");

    // The touchscreen asks for its person's key, which they paste.
    await touchscreen.reach("soloist_key");
    await page.getByLabel("API key").fill(CONTRACT.soloist_key.api_key);
    await page.getByRole("button", { name: "Save key" }).click();

    // Its Soloist waits to be picked in Spotify, and is.
    await expect(page.getByRole("link", { name: "Open Spotify" })).toBeVisible();
    await touchscreen.report(CONTRACT.setup_soloist_report);
    await page.getByRole("link", { name: "Continue" }).click();

    // Where it is, left for later; then Bluetooth, which the touchscreen does.
    await page.getByRole("button", { name: "Skip for now" }).click();
    await expect(page.getByRole("heading", { name: "Bluetooth", exact: true })).toBeVisible();
    await touchscreen.report(CONTRACT.setup_finish);

    await expect(page.getByText("Your screen is ready.")).toBeVisible();
    expect((await touchscreen.status()).step).toBe("done");
});
