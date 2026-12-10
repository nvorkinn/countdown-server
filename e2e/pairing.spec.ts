// The first of a touchscreen's pages on its owner's phone: the pairing page its QR code opens (touchscreen_pair.html),
// and what its script does with a token or a code (_pair_script.html, which the settings site's pair.html shares).
import { randomUUID } from "node:crypto";
import { WIZARD } from "./states";
import { expect, test } from "./wizard";

const connecting = "Connecting to your device…";
const codeForm = "Enter your pairing code";

test("scanning the touchscreen's code pairs it and goes on to the phone wizard of its version", async ({
    page,
    touchscreen,
}) => {
    await page.goto(touchscreen.pairingUrlAt(WIZARD.there));

    // Paired, through the wait for its wizard if the server hadn't that version's yet, and on to it.
    await expect(page).toHaveURL(touchscreen.wizardUrl(WIZARD.there));
    await expect(page.getByRole("heading", { name: "Phone wizard stand-in" })).toBeVisible();
    expect((await touchscreen.status()).step).toBe("spotify");
});

test("a touchscreen that says no version is paired, and is to be updated", async ({ page, touchscreen }) => {
    await page.goto(touchscreen.pairingUrl);

    await expect(page).toHaveURL(touchscreen.setupUrl);
    await expect(page.getByRole("alert")).toHaveText("Your touchscreen needs an update.");
    expect((await touchscreen.status()).step).toBe("spotify");
});

test("while it connects the page shows only that", async ({ page, touchscreen }) => {
    // The answer never comes.
    await page.route("**/pair/token", () => {});

    await page.goto(touchscreen.pairingUrl);

    await expect(page.getByText(connecting)).toBeVisible();
    await expect(page.getByText(codeForm)).toBeHidden();
});

test("a touchscreen that is someone else's says so and offers the code", async ({ page, touchscreen }) => {
    await touchscreen.pair(`someone-else-${randomUUID()}`);

    await page.goto(touchscreen.pairingUrl);

    await expect(page.getByRole("status")).toHaveText("This device already belongs to another account.");
    await expect(page.locator("#waiting")).toContainClass("stopped");
    await expect(page.getByText(codeForm)).toBeVisible();
});

test("it keeps trying a server it can't reach for a minute and a half, then offers the code", async ({
    page,
    touchscreen,
}) => {
    await page.clock.install();
    await page.route("**/pair/token", route => route.abort());
    await page.goto(touchscreen.pairingUrl);

    await page.clock.runFor(80_000);
    await expect(page.getByText(connecting)).toBeVisible();
    await expect(page.getByText(codeForm)).toBeHidden();

    await page.clock.runFor(15_000);
    await expect(page.getByRole("status")).toContainText("Couldn't reach the server.");
    await expect(page.getByText(codeForm)).toBeVisible();
});

test("once the server is reached again the phone goes on", async ({ page, touchscreen }) => {
    await page.clock.install();
    await page.route("**/pair/token", route => route.abort());
    await page.goto(touchscreen.pairingUrl);
    await page.clock.runFor(10_000);

    await page.unroute("**/pair/token");
    await page.clock.runFor(2_000);

    await expect(page).toHaveURL(touchscreen.setupUrl);
});

test("a screen that never comes online is given up on, and the code offered", async ({ page }) => {
    // A token no screen has registered with: the settings site's own pairing page, with the same script.
    await page.clock.install();
    await page.goto(`/pair/add?t=${"ab".repeat(32)}`);
    await expect(page.getByText(connecting)).toBeVisible();

    await page.clock.runFor(95_000);

    await expect(page.getByRole("status")).toContainText("Your device hasn't come online yet.");
    await expect(page.getByText(codeForm)).toBeVisible();
});

test("a link with a code sends it without a tap", async ({ page }) => {
    // An e-paper screen's link (a touchscreen shows no code): a code no screen is showing, sent as if typed.
    await page.goto("/pair/add?code=ABC234");

    await expect(page.getByText("That code is invalid or has expired.")).toBeVisible();
});

test("a wrong code is refused", async ({ page }) => {
    await page.goto("/pair/add");
    await page.getByRole("textbox").fill("WRONG1");
    await page.getByRole("button", { name: "Connect" }).click();

    await expect(page.getByText("That code is invalid or has expired.")).toBeVisible();
});
