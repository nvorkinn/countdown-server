// Every state of the setup's pages is laid out soundly at every phone size (layout.ts says what that means).
import { layoutFaults } from "./layout";
import { openState, STATES } from "./states";
import { expect, test } from "./wizard";

for (const state of STATES) {
    test(`${state.name} is laid out soundly`, async ({ page, context, request, touchscreen, baseURL }) => {
        await openState(state, { page, context, request, touchscreen, baseURL: baseURL ?? "" });
        // Scrolled to the top, as the page opens.
        await page.evaluate(() => window.scrollTo(0, 0));

        expect(await layoutFaults(page, { fits: state.fits })).toEqual([]);
    });
}
