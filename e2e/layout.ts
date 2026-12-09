// What a page's layout has to hold to, read from where the browser put things: the kinds of fault that have got
// past the tests of the pages' markup (a block off centre, two lines over each other, a page wider than the phone, a
// hidden part showing, a button pushed out of view).
import type { Page } from "@playwright/test";

/** Return what is wrong with the page's layout as it stands, one line a fault; [] for a sound page. */
export function layoutFaults(page: Page, { fits = false }: { fits?: boolean | number } = {}): Promise<string[]> {
    return page.evaluate(fitsFrom => {
        const buttonInView = fitsFrom === true || (typeof fitsFrom === "number" && window.innerHeight >= fitsFrom);
        const faults: string[] = [];
        const TOLERANCE = 1;
        const describe = (element: Element) => {
            const id = element.id ? `#${element.id}` : "";
            const classes = [...element.classList].map(name => `.${name}`).join("");
            const text = (element.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 30);
            return `<${element.tagName.toLowerCase()}${id}${classes}>${text ? ` "${text}"` : ""}`;
        };
        const shown = (element: Element) => {
            const box = element.getBoundingClientRect();
            return box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== "hidden";
        };
        // The drawings are pictures: what is inside one moves about and is clipped by it.
        const inDrawing = (element: Element) => element.parentElement?.closest("[aria-hidden='true']") != null;

        // Nothing is wider than the phone, so the page never scrolls sideways.
        const root = document.documentElement;
        if (root.scrollWidth > root.clientWidth) {
            faults.push(`the page is ${root.scrollWidth}px wide on a ${root.clientWidth}px phone`);
        }
        for (const element of document.querySelectorAll("main, main *")) {
            if (!shown(element) || inDrawing(element)) continue;
            const box = element.getBoundingClientRect();
            if (box.left < -TOLERANCE || box.right > root.clientWidth + TOLERANCE) {
                faults.push(`${describe(element)} reaches past the phone's edge`);
            }
        }

        // What is hidden takes no room, whatever its own layout rule says.
        for (const element of document.querySelectorAll("[hidden]")) {
            if (element.getClientRects().length > 0) faults.push(`${describe(element)} is hidden but shows`);
        }

        // Each line of a step sits in the middle of the page's one column. A part of a step (.step-part) has no box
        // of its own: its lines are the step's.
        const lines = (step: Element): Element[] =>
            [...step.children].flatMap(child => (child.classList.contains("step-part") ? lines(child) : [child]));
        const column = document.querySelector("main")?.getBoundingClientRect();
        for (const step of document.querySelectorAll(".step")) {
            for (const line of lines(step)) {
                if (!column || !shown(line)) continue;
                const box = line.getBoundingClientRect();
                const off = (box.left + box.right) / 2 - (column.left + column.right) / 2;
                if (Math.abs(off) > TOLERANCE) faults.push(`${describe(line)} is ${Math.round(off)}px off centre`);
            }
        }

        // No two blocks of text or controls lie over each other.
        const blocks = [
            ...document.querySelectorAll(
                "main :is(h1, h2, h3, p, li, a.button, button, input:not([type=hidden]), label, .mark, .spinner, " +
                    ".spotify-pick, .wifi-share, .chip, .stop-name, .stop-distance)",
            ),
        ].filter(element => shown(element) && !inDrawing(element));
        for (const [index, first] of blocks.entries()) {
            const a = first.getBoundingClientRect();
            for (const second of blocks.slice(index + 1)) {
                if (first.contains(second) || second.contains(first)) continue;
                const b = second.getBoundingClientRect();
                const across = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                const down = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                if (across > TOLERANCE && down > TOLERANCE) {
                    faults.push(`${describe(first)} and ${describe(second)} overlap by ${Math.round(down)}px`);
                }
            }
        }

        // On a short page the main button is in view without scrolling.
        if (buttonInView) {
            const button = [...document.querySelectorAll("main .button:not(.is-quiet)")].find(shown);
            const box = button?.getBoundingClientRect();
            if (button && box && (box.top < 0 || box.bottom > window.innerHeight + TOLERANCE)) {
                const below = Math.round(box.bottom - window.innerHeight);
                faults.push(`${describe(button)} ends ${below}px below the bottom of the phone`);
            }
        }
        return faults;
    }, fits);
}
