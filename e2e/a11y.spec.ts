// Every state of the setup's pages passes axe's checks of WCAG 2.1 A and AA: names and roles for what is on the
// page, contrast, and the like.
import { AxeBuilder } from "@axe-core/playwright";
import { openState, STATES } from "./states";
import { expect, test } from "./wizard";

for (const state of STATES) {
    test(`${state.name} is accessible`, async ({ page, context, request, touchscreen, baseURL }) => {
        await openState(state, { page, context, request, touchscreen, baseURL: baseURL ?? "" });

        const { violations } = await new AxeBuilder({ page })
            // The touchscreen's drawings of a phone are pictures, hidden from a screen reader, whose small print is
            // there to look like an app and not to be read; they are the-max-mix's (_phone_drawings.html).
            .exclude(".spotify-pick, .wifi-share")
            .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
            .analyze();

        // Each as its rule and where it is, so a failure reads as a list of what to fix.
        expect(violations.flatMap(({ id, nodes }) => nodes.map(node => `${id}: ${node.target.join(" ")}`))).toEqual([]);
    });
}
