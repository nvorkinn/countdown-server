// Where the touchscreen is (touchscreen_location.html), with the phone's own location (static/touchscreen_location.js)
// and without. The postcodes and stops are the server's stand-ins (scripts/e2e_server.py).
import { FAILING_POSTCODE, POSTCODE, typePostcode, WALWORTH } from "./states";
import { expect, test } from "./wizard";

test.beforeEach(async ({ touchscreen }) => {
    await touchscreen.reach("location");
});

test("the phone's location finds its postcode, whose stops are ticked and saved", async ({
    page,
    context,
    touchscreen,
}) => {
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation(WALWORTH);
    await page.goto(touchscreen.setupUrl);

    await page.getByRole("button", { name: "Use my location" }).click();
    await expect(page.getByText("Is this your postcode?")).toBeVisible();
    // The nearest as the best guess, the others beside it.
    await expect(page.getByRole("button", { name: `Our best guess ${POSTCODE}` })).toBeVisible();
    await expect(page.locator(".postcode-grid .postcode")).toHaveCount(4);

    await page.getByRole("button", { name: `Our best guess ${POSTCODE}` }).click();
    await expect(page.getByRole("heading", { name: "The touchscreen can show live bus and Tube times" })).toBeVisible();
    const kennington = page.getByRole("checkbox", { name: /Kennington/ });
    await expect(kennington).not.toBeChecked();
    await page.getByText("Kennington").click();
    await expect(kennington).toBeChecked();

    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByText("You're all set!")).toBeVisible();
    await expect(page.getByRole("listitem")).toHaveText([POSTCODE, "London", "1 stop"]);

    // On with the setup: Bluetooth is next.
    await page.getByRole("link", { name: "Continue" }).click();
    await expect(page.getByRole("heading", { name: "Bluetooth", exact: true })).toBeVisible();
    expect((await touchscreen.status()).step).toBe("presence");
});

test("a phone that won't say where it is has its owner type the postcode", async ({ page, touchscreen }) => {
    // No permission: the browser refuses.
    await page.goto(touchscreen.setupUrl);

    await page.getByRole("button", { name: "Use my location" }).click();

    await expect(page.getByText("We couldn't get this phone's location. Type your postcode instead.")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Postcode" })).toBeFocused();
});

test("with no postcode near the phone its owner types theirs", async ({ page, context, touchscreen }) => {
    await context.grantPermissions(["geolocation"]);
    await context.setGeolocation({ latitude: 57.7, longitude: 11.9 });
    await page.goto(touchscreen.setupUrl);

    await page.getByRole("button", { name: "Use my location" }).click();

    await expect(page.getByText("We couldn't find a postcode near you. Type it in instead.")).toBeVisible();
});

test("a browser with no location to give offers only typing and skipping", async ({ page, touchscreen }) => {
    await page.addInitScript(() => Object.defineProperty(navigator, "geolocation", { value: undefined }));

    await page.goto(touchscreen.setupUrl);

    await expect(page.getByRole("link", { name: "Type my postcode" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Use my location" })).toBeHidden();
});

test("a postcode that can't be looked up just now is kept to try again", async ({ page, touchscreen }) => {
    await typePostcode(page, touchscreen, FAILING_POSTCODE);

    await expect(page.getByRole("alert")).toHaveText("Something went wrong there. Try again?");
    await expect(page.getByRole("textbox", { name: "Postcode" })).toHaveValue(FAILING_POSTCODE);
});

test("what isn't a postcode is asked for again", async ({ page, touchscreen }) => {
    await typePostcode(page, touchscreen, "nowhere");

    await expect(page.getByRole("alert")).toContainText("That doesn't look like a UK or Norwegian postcode");
});

test("typing can be backed out of, and the step skipped", async ({ page, touchscreen }) => {
    await page.goto(touchscreen.setupUrl);
    await page.getByRole("link", { name: "Type my postcode" }).click();
    await expect(page.getByRole("heading", { name: "What's your postcode?" })).toBeVisible();

    await page.getByRole("link", { name: "Back" }).click();
    await expect(page.getByRole("heading", { name: "Where is your touchscreen?" })).toBeVisible();

    await page.getByRole("button", { name: "Skip for now" }).click();
    await expect(page.getByRole("heading", { name: "Bluetooth", exact: true })).toBeVisible();
});
