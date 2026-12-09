import { defineConfig } from "@playwright/test";

const port = 5100;

// The sizes the pages are tested at: a small old phone (the shortest and narrowest still about) and a common current
// one. Each is a project. How a page is laid out and how it looks depend on the size, so those tests run at both;
// what its scripts do and what axe finds in it don't, so the rest run at the common size only.
const phones = [
    { width: 320, height: 568, testMatch: ["layout.spec.ts", "screenshots.spec.ts"] },
    { width: 390, height: 844, testMatch: "*.spec.ts" },
];

export default defineConfig({
    testDir: ".",
    testMatch: "*.spec.ts",
    // Each test has a user and a touchscreen of its own (wizard.ts), so tests share no state and run side by side.
    fullyParallel: true,
    // Each test runs once: no retries, so a flaky test fails the job rather than passing on a second try.
    forbidOnly: !!process.env.CI,
    // The HTML report holds a failed test's screenshots and trace: CI uploads it (.github/workflows/tests.yml).
    reporter: [["list"], ["html", { outputFolder: "playwright-report", open: "never" }]],
    outputDir: "test-results",
    // One baseline for each state at each phone size, and none per OS: they are only compared on CI's browser
    // (screenshots.spec.ts).
    snapshotPathTemplate: "{testDir}/screenshots/{projectName}/{arg}{ext}",
    use: {
        baseURL: `http://127.0.0.1:${port}`,
        // The drawings' and spinners' motion says nothing a test reads, and the pages honour this.
        contextOptions: { reducedMotion: "reduce" },
        // CI uses the Chrome preinstalled on ubuntu-latest; locally Playwright's own Chromium is used
        // (`npx playwright install chromium`).
        ...(process.env.CI && { channel: "chrome" }),
        // Nothing but the server under test resolves, so no test reaches another site whatever a page links to.
        launchOptions: { args: ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"] },
        trace: "retain-on-failure",
    },
    projects: phones.map(({ width, height, testMatch }) => ({
        name: `${width}x${height}`,
        testMatch,
        use: { viewport: { width, height }, isMobile: true, hasTouch: true },
    })),
    webServer: {
        // The broker on a fresh database with nothing outside reached (scripts/e2e_server.py).
        command: `uv run --no-sync python scripts/e2e_server.py --port ${port}`,
        cwd: "..",
        url: `http://127.0.0.1:${port}/api/status/health`,
        reuseExistingServer: false,
        timeout: 60_000,
    },
});
