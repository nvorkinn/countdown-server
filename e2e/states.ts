// Every state of the pages a touchscreen's setup sends its owner's phone through, and how a test gets a page there.
// The layout, accessibility and screenshot tests each run over all of them, so a new state is one entry here.
import { randomUUID } from "node:crypto";
import type { APIRequestContext, BrowserContext, Page } from "@playwright/test";
import { CONTRACT, expect, type Stage, Touchscreen } from "./wizard";

/** Open a state in a test's page, and wait until the page is whole: its stylesheets in, its pictures drawn. */
export async function openState(state: State, opening: Opening): Promise<void> {
    await state.open(opening);
    await opening.page.waitForLoadState("load");
}

/** What a state's `open` has to work with: the test's page, and a touchscreen that has registered and no more. */
export type Opening = {
    page: Page;
    context: BrowserContext;
    request: APIRequestContext;
    touchscreen: Touchscreen;
    baseURL: string;
};

export type State = {
    name: string;
    /** Take the page to the state. */
    open: (opening: Opening) => Promise<unknown>;
    /**
     * The page is short enough that its main button should be in view without scrolling: on any phone (true), or on
     * one at least this many pixels high.
     */
    fits?: boolean | number;
};

// The name the contract's touchscreen reports for Spotify's device list, and one as long as a name gets.
export const SPEAKER = CONTRACT.setup_soloist_report.soloist_device;
export const LONG_SPEAKER = "Living room touchscreen by the big window";
// Where the server's stand-ins have postcodes, ZIP codes and stops (scripts/e2e_server.py).
export const WALWORTH = { latitude: 51.48471, longitude: -0.09192, accuracy: 35 };
export const POSTCODE = "SE17 2PU";
export const POSTCODE_WITHOUT_STOPS = "TR21 0PR";
export const FAILING_POSTCODE = "EC1A 1BB";
export const NEW_YORK_ZIP = "10036";
export const LOS_ANGELES_ZIP = "90017";

// The shortest phone the Spotify step, with its drawing, is sure to fit on. On a shorter one the stylesheet draws it
// a size smaller (touchscreen_setup.css: height < 760px), and whether Open Spotify is then wholly in view depends on
// the phone's own font: it is at 375x667 in Avenir Next, and ends 8 to 32px below the screen in CI's wider fallback.
const SHORT_PHONE = 760;

/** Open the touchscreen's setup once it has got as far as `stage`. */
const at =
    (stage: Stage, options?: { speaker?: string }) =>
    async ({ page, touchscreen }: Opening) => {
        await touchscreen.reach(stage, options);
        await page.goto(touchscreen.setupUrl);
    };

// Long enough for three of the page's questions about the setup, two seconds apart, to go unanswered.
const UNTIL_OFFLINE_MS = 7_000;

/**
 * Have the page's questions about the setup go unanswered until it says it is waiting for the touchscreen. The
 * page's clock is the test's (`page.clock.install()` before the page opened), so the wait takes no time.
 */
export async function goOffline(page: Page): Promise<void> {
    await page.route("**/api/devices/setup?*", route => route.abort());
    await page.clock.runFor(UNTIL_OFFLINE_MS);
    await expect(page.locator("#setupOffline")).toBeVisible();
}

/** Open the touchscreen's setup once it has got as far as `stage`, with the server no longer answering the page. */
const offlineAt = (stage: Stage, options?: { speaker?: string }) => async (opening: Opening) => {
    await opening.page.clock.install();
    await at(stage, options)(opening);
    await goOffline(opening.page);
};

/** Type a postcode or ZIP code at the location step and send it. */
export async function typePostcode(page: Page, touchscreen: Touchscreen, postcode: string): Promise<void> {
    await page.goto(`${touchscreen.locationUrl}/type`);
    await page.getByRole("textbox").fill(postcode);
    await page.getByRole("button", { name: "Use" }).click();
}

/** Open the location step's stops for a postcode or ZIP code. */
const stopsNear =
    (postcode: string) =>
    async ({ page, touchscreen }: Opening) => {
        await touchscreen.reach("location");
        await typePostcode(page, touchscreen, postcode);
        await expect(page.getByText("Tap the stops you use most.")).toBeVisible();
    };

/** Have Spotify (the server's stand-in for it) refuse the sign-in. */
export async function spotifyDeclines({ context, baseURL }: Pick<Opening, "context" | "baseURL">): Promise<void> {
    await context.addCookies([{ name: "e2e_spotify", value: "declines", url: baseURL }]);
}

export const STATES: State[] = [
    // --- the pairing page its QR code opens (touchscreen_pair.html) ---
    {
        name: "pair-connecting",
        fits: true,
        open: async ({ page, touchscreen }) => {
            // The answer never comes.
            await page.route("**/pair/token", () => {});
            await page.goto(touchscreen.pairingUrl);
            await expect(page.getByText("Connecting to your device…")).toBeVisible();
        },
    },
    {
        name: "pair-someone-elses",
        open: async ({ page, touchscreen }) => {
            await touchscreen.pair(`someone-else-${randomUUID()}`);
            await page.goto(touchscreen.pairingUrl);
            await expect(page.getByText("already belongs to another account")).toBeVisible();
            // The code's box asks for the focus as the page loads, and gets it only if the server's answer has shown
            // it by then: here it always has it.
            await page.getByRole("textbox").focus();
        },
    },
    {
        name: "pair-unreachable",
        open: async ({ page, touchscreen }) => {
            await page.clock.install();
            await page.route("**/pair/token", route => route.abort());
            await page.goto(touchscreen.pairingUrl);
            // It keeps trying for a minute and a half.
            await page.clock.runFor(95_000);
            await expect(page.getByText("Couldn't reach the server.")).toBeVisible();
        },
    },

    // --- the steps the phone shows beside the touchscreen (touchscreen_step.html) ---
    { name: "wait", fits: true, open: at("spotify_wait") },
    {
        name: "wait-offline",
        fits: true,
        open: offlineAt("spotify_wait"),
    },
    // On the shortest phone (320x568) Open Spotify is a scroll away whatever the font.
    { name: "pick-in-spotify", fits: SHORT_PHONE, open: at("soloist_sign_in", { speaker: SPEAKER }) },
    { name: "pick-in-spotify-unnamed", fits: SHORT_PHONE, open: at("soloist_sign_in") },
    { name: "pick-in-spotify-long-name", fits: SHORT_PHONE, open: at("soloist_sign_in", { speaker: LONG_SPEAKER }) },
    {
        name: "pick-in-spotify-offline",
        open: offlineAt("soloist_sign_in", { speaker: SPEAKER }),
    },
    {
        name: "signed-in-to-spotify",
        fits: true,
        open: async opening => {
            await at("soloist_sign_in", { speaker: SPEAKER })(opening);
            await opening.touchscreen.reach("location");
            await expect(opening.page.getByText("Successful")).toBeVisible();
        },
    },
    { name: "bluetooth", open: at("presence") },
    {
        name: "bluetooth-offline",
        open: offlineAt("presence"),
    },

    // --- Spotify's answer (spotify_sign_in.html) ---
    { name: "spotify-code-expired", fits: true, open: ({ page }) => page.goto("/spotify/sign-in?id=not-a-sign-in") },
    {
        name: "spotify-declined-during-setup",
        fits: true,
        open: async opening => {
            await spotifyDeclines(opening);
            await opening.touchscreen.pair();
            await opening.page.goto(opening.touchscreen.setupUrl);
            await expect(opening.page.getByRole("link", { name: "Try again" })).toBeVisible();
        },
    },
    {
        name: "spotify-declined",
        fits: true,
        open: async opening => {
            await spotifyDeclines(opening);
            await opening.touchscreen.reach("done");
            await opening.page.goto(await opening.touchscreen.spotifySignIn());
            await expect(opening.page.getByText("Spotify didn't sign you in.")).toBeVisible();
        },
    },
    {
        name: "spotify-signed-in",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("done");
            await page.goto(await touchscreen.spotifySignIn());
            await expect(page.getByText("You're signed in on the touchscreen.")).toBeVisible();
        },
    },

    // --- the Soloist key (soloist.html) ---
    {
        name: "soloist-key",
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("soloist_key");
            await page.goto(touchscreen.setupUrl);
            await expect(page.getByRole("button", { name: "Paste" })).toBeVisible();
        },
    },
    {
        name: "soloist-key-no-paste",
        open: async ({ page, touchscreen }) => {
            // A browser that lets no page read the clipboard.
            await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
            await touchscreen.reach("soloist_key");
            await page.goto(touchscreen.setupUrl);
            await expect(page.getByRole("button", { name: "Save key" })).toBeVisible();
        },
    },
    {
        name: "soloist-key-not-one",
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("soloist_key");
            await page.goto(touchscreen.setupUrl);
            await page.getByLabel("API key").fill("   ");
            await page.getByRole("button", { name: "Save key" }).click();
            await expect(page.getByRole("alert")).toHaveText("Paste the key from your dashboard.");
        },
    },
    { name: "soloist-key-link-expired", fits: true, open: ({ page }) => page.goto("/soloist?code=not-a-code") },
    {
        name: "soloist-key-saved",
        fits: true,
        open: async ({ page, touchscreen }) => {
            // After its setup, for another key: the page says it is saved rather than going on with the setup.
            await touchscreen.reach("done");
            await page.goto(await touchscreen.soloistKeyPage());
            await page.getByLabel("API key").fill(CONTRACT.soloist_key.api_key);
            await page.getByRole("button", { name: "Save key" }).click();
            await expect(page.getByText("Your key is saved")).toBeVisible();
        },
    },

    // --- where the touchscreen is (touchscreen_location.html) ---
    { name: "location", fits: true, open: at("location") },
    {
        name: "location-postcodes-near",
        open: async ({ page, context, touchscreen }) => {
            await context.grantPermissions(["geolocation"]);
            await context.setGeolocation(WALWORTH);
            await touchscreen.reach("location");
            await page.goto(touchscreen.setupUrl);
            await page.getByRole("button", { name: "Use my location" }).click();
            await expect(page.getByText("Is this your postcode?")).toBeVisible();
        },
    },
    {
        name: "location-type",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("location");
            await page.goto(`${touchscreen.locationUrl}/type`);
        },
    },
    {
        name: "location-type-not-located",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("location");
            await page.goto(`${touchscreen.locationUrl}/type?located=no`);
        },
    },
    {
        name: "location-type-unknown-postcode",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("location");
            await typePostcode(page, touchscreen, "ZZ9 9ZZ");
            await expect(page.getByRole("alert")).toHaveText("Hmm, we couldn't find that postcode.");
        },
    },
    {
        name: "location-type-unknown-zip-code",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("location");
            await typePostcode(page, touchscreen, "99999");
            await expect(page.getByRole("alert")).toHaveText("Hmm, we couldn't find that ZIP code.");
        },
    },
    { name: "location-stops-london", open: stopsNear(POSTCODE) },
    {
        name: "location-stops-ticked",
        open: async opening => {
            await stopsNear(POSTCODE)(opening);
            await opening.page.getByText("Kennington").click();
            await opening.page.getByText("Westmoreland Road").click();
        },
    },
    { name: "location-stops-new-york", open: stopsNear(NEW_YORK_ZIP) },
    { name: "location-stops-los-angeles", open: stopsNear(LOS_ANGELES_ZIP) },
    {
        name: "location-saved",
        fits: true,
        open: async opening => {
            await stopsNear(POSTCODE)(opening);
            await opening.page.getByText("Kennington").click();
            await opening.page.getByRole("button", { name: "Continue" }).click();
            await expect(opening.page.getByText("You're all set!")).toBeVisible();
        },
    },
    {
        name: "location-saved-without-stops",
        fits: true,
        open: async ({ page, touchscreen }) => {
            await touchscreen.reach("location");
            await typePostcode(page, touchscreen, POSTCODE_WITHOUT_STOPS);
            await expect(page.getByText("No stops yet")).toBeVisible();
        },
    },

    // --- the end, and the wait of a touchscreen that doesn't report on its setup ---
    { name: "ready", fits: true, open: ({ page }) => page.goto("/pair/done") },
    {
        name: "wait-not-reporting",
        fits: true,
        open: async ({ page, request }) => {
            const silent = await Touchscreen.register(request, { reports: false });
            await silent.pair();
            // This page asks again every two seconds by loading itself afresh: time stands still, so it stays put.
            await page.clock.install();
            await page.goto(silent.setupUrl);
            await expect(page.getByRole("status")).toHaveText("One moment…");
        },
    },
];
