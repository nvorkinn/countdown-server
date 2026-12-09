// The first of a touchscreen's pages on its owner's phone: the pairing page its QR code opens (touchscreen_pair.html).
import { expect, test } from "./wizard";

test("scanning the touchscreen's code pairs it and goes on to Spotify and back", async ({ page, touchscreen }) => {
    await page.goto(touchscreen.pairingUrl);

    // Paired, sent to Spotify (the server's stand-in for it, which signs in at once), and back from it the phone waits while the touchscreen takes Spotify's code.
    await expect(page).toHaveURL(touchscreen.setupUrl);
    await expect(page.getByRole("heading", { name: "Setting up" })).toBeVisible();
    await expect(page.getByRole("status")).toHaveText("One moment…");
    expect((await touchscreen.status()).step).toBe("spotify");
});
