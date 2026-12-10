// The Soloist key's page (soloist.html) and its Paste button (static/soloist_paste.js), through a real clipboard and
// the server that saves the key. What the button does with a clipboard it can't read, or where there is none, is
// tests/browser/soloist_paste.test.cjs's.
import { CONTRACT, expect, test } from "./wizard";

const KEY = CONTRACT.soloist_key.api_key;

test("Paste takes the key from the clipboard and saves it in one tap", async ({ page, context, touchscreen }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await touchscreen.reach("soloist_key");
    await page.goto(touchscreen.keyPage);
    await page.evaluate(key => navigator.clipboard.writeText(`  ${key}\n`), KEY);
    // Save key steps back to being the quieter way.
    await expect(page.getByRole("button", { name: "Save key" })).toContainClass("is-quiet");

    await page.getByRole("button", { name: "Paste" }).click();

    // Saved, and back to the setup's own address: the touchscreen's Soloist is next.
    await expect(page).toHaveURL(touchscreen.setupUrl);
    expect((await touchscreen.status()).step).toBe("soloist_sign_in");
});
