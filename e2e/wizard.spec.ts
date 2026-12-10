// The wait for a touchscreen's phone wizard (touchscreen_wizard.html), through the browser, its script
// (static/wizard_wait.js) and the server: a fetch that fails, and Try again's that gets it. What the script does with
// each answer to its questions is tests/browser/wizard_wait.test.cjs's.
import { WIZARD } from "./states";
import { expect, test } from "./wizard";

test("a wizard that couldn't be fetched says so, and Try again fetches it", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.secondTry);
    await page.goto(touchscreen.setupUrl);
    // The fetch fails at once; the page learns of it from its next question, if it didn't open on it.
    await expect(page.getByRole("alert")).toHaveText("We couldn't load the setup.");
    await expect(page.getByRole("status")).toBeHidden();

    await page.getByRole("button", { name: "Try again" }).click();

    await expect(page).toHaveURL(touchscreen.wizardUrl(WIZARD.secondTry));
});
