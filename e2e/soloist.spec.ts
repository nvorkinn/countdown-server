// The Soloist key's page (soloist.html) and its Paste button (static/soloist_paste.js), and the Close buttons the
// last pages end on.
import { CONTRACT, expect, test } from "./wizard";

const KEY = CONTRACT.soloist_key.api_key;

test("Paste takes the key from the clipboard and saves it in one tap", async ({ page, context, touchscreen }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await touchscreen.reach("soloist_key");
    await page.goto(touchscreen.setupUrl);
    await page.evaluate(key => navigator.clipboard.writeText(`  ${key}\n`), KEY);
    // Save key steps back to being the quieter way.
    await expect(page.getByRole("button", { name: "Save key" })).toContainClass("is-quiet");

    await page.getByRole("button", { name: "Paste" }).click();

    // Saved, and on with the setup: the touchscreen's Soloist is next.
    await expect(page).toHaveURL(touchscreen.setupUrl);
    await expect(page.getByRole("link", { name: "Open Spotify" })).toBeVisible();
    expect((await touchscreen.status()).step).toBe("soloist_sign_in");
});

test("a clipboard the browser won't let the page read says to paste by hand", async ({ page, touchscreen }) => {
    await touchscreen.reach("soloist_key");
    await page.goto(touchscreen.setupUrl);
    await page.evaluate(() => {
        navigator.clipboard.readText = () => Promise.reject(new DOMException("refused", "NotAllowedError"));
    });

    await page.getByRole("button", { name: "Paste" }).click();

    await expect(page.getByText("Couldn't read the clipboard. Paste into the box instead.")).toBeVisible();
    await expect(page.getByLabel("API key")).toBeFocused();
});

test("where no page may read the clipboard there is only Save key", async ({ page, touchscreen }) => {
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
    await touchscreen.reach("soloist_key");

    await page.goto(touchscreen.setupUrl);

    await expect(page.getByRole("button", { name: "Save key" })).not.toContainClass("is-quiet");
    await expect(page.getByRole("button", { name: "Paste" })).toBeHidden();
});

test("a key pasted by hand is saved", async ({ page, touchscreen }) => {
    await touchscreen.reach("soloist_key");
    await page.goto(touchscreen.setupUrl);

    await page.getByLabel("API key").fill(KEY);
    await page.getByRole("button", { name: "Save key" }).click();

    await expect(page.getByRole("link", { name: "Open Spotify" })).toBeVisible();
});

for (const [name, open] of [
    ["the end of the setup", () => "/pair/done"],
    ["Spotify's sign-in", (touchscreen: { spotifySignIn: () => Promise<string> }) => touchscreen.spotifySignIn()],
] as const) {
    test(`Close on ${name} goes when the browser won't close the page`, async ({ page, touchscreen }) => {
        await touchscreen.reach("done");
        await page.goto(await open(touchscreen));
        const close = page.getByRole("button", { name: "Close" });
        await expect(close).toBeVisible();

        await close.click();

        // A page a QR scan opened is one the browser won't close, so the button can't either.
        await expect(close).toBeHidden();
    });
}
