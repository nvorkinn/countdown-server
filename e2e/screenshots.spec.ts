// Every state of the setup's pages looks as it did: a screenshot of the whole page, compared with its baseline
// (screenshots/<phone size>/<state>.png).
//
// Only CI's browser draws and compares them, since another machine's fonts and browser draw the same page a little
// differently. A run with a changed or missing screenshot fails, and scripts/accept_screenshots.sh makes that run's
// screenshots the baselines once the change has been looked at. E2E_SCREENSHOTS=1 compares them anywhere.
import { openState, STATES } from "./states";
import { expect, test } from "./wizard";

test.skip(!process.env.CI && !process.env.E2E_SCREENSHOTS, "screenshots are compared on CI's browser only");

for (const state of STATES) {
    test(`${state.name} looks as it did`, async ({ page, context, request, touchscreen, baseURL }) => {
        await openState(state, { page, context, request, touchscreen, baseURL: baseURL ?? "" });

        // Motion is stopped at its start, and the caret hidden, so two screenshots of one state are the same.
        await expect(page).toHaveScreenshot(`${state.name}.png`, { fullPage: true });
    });
}
