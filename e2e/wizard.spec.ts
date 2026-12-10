// The wait for a touchscreen's phone wizard (touchscreen_wizard.html): the page the setup's address shows while the
// server fetches the wizard of the touchscreen's version, and what its script does once that is there or has failed.
import { WIZARD } from "./states";
import { expect, test } from "./wizard";

test("the phone goes to the wizard once the server has it", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.there);

    await page.goto(touchscreen.setupUrl);

    await expect(page).toHaveURL(touchscreen.wizardUrl(WIZARD.there));
    await expect(page.getByRole("heading", { name: "Phone wizard stand-in" })).toBeVisible();
});

test("while the wizard is fetched the page waits, and asks how it stands", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.never);
    const asked = page.waitForRequest(request => request.url().endsWith("/setup/wizard"));

    await page.goto(touchscreen.setupUrl);

    await expect(page.getByRole("status")).toHaveText("One moment…");
    await expect(page.getByRole("button", { name: "Try again" })).toBeHidden();
    expect((await asked).method()).toBe("GET");
});

test("the page goes on when a question's answer says the wizard is ready", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.never);
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("status")).toHaveText("One moment…");

    // A question that fails is asked again, and the next is answered as the server would once it had the wizard.
    let questions = 0;
    await page.route("**/setup/wizard", route => {
        questions += 1;
        return questions === 1
            ? route.abort()
            : route.fulfill({ json: { state: "ready", url: touchscreen.wizardUrl(WIZARD.there) } });
    });

    await expect(page).toHaveURL(touchscreen.wizardUrl(WIZARD.there));
});

test("a wizard that couldn't be fetched says so, and Try again fetches it", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.secondTry);
    await page.goto(touchscreen.setupUrl);
    // The fetch fails at once; the page learns of it from its next question, if it didn't open on it.
    await expect(page.getByRole("alert")).toHaveText("We couldn't load the setup.");
    await expect(page.getByRole("status")).toBeHidden();

    await page.getByRole("button", { name: "Try again" }).click();

    await expect(page).toHaveURL(touchscreen.wizardUrl(WIZARD.secondTry));
});

test("a release with no wizard fails again when tried again", async ({ page, touchscreen }) => {
    await touchscreen.pair(undefined, WIZARD.noSuchRelease);
    await page.goto(touchscreen.setupUrl);
    await expect(page.getByRole("alert")).toHaveText("We couldn't load the setup.");
    const tried = page.waitForResponse(response => response.request().method() === "POST");

    await page.getByRole("button", { name: "Try again" }).click();

    // Fetched again, which the page waits for, and failed again.
    expect((await tried).ok()).toBe(true);
    await expect(page.getByRole("alert")).toHaveText("We couldn't load the setup.");
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});
