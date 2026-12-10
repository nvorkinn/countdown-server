// The first of a touchscreen's pages on its owner's phone: the pairing page its QR code opens (touchscreen_pair.html),
// through the browser, its script (static/pair.js) and the server, to where the phone goes on to. What the script does
// with each answer, with a code, and when the screen or the server stays away is tests/browser/pair.test.cjs's.
import { WIZARD } from "./states";
import { expect, test } from "./wizard";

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
