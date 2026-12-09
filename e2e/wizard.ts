// What every test of a touchscreen's setup on its owner's phone starts from: a signed-in user of the test's own, and
// a touchscreen of its own that the test plays over the device API, as a real one talks to the broker.
import { createHash, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { type APIRequestContext, test as base, expect } from "@playwright/test";

// The store contract's canonical example of a touchscreen and what it sends (vendor/countdown-api), which the
// broker's own tests use too.
export const CONTRACT = JSON.parse(
    readFileSync(join(__dirname, "../vendor/countdown-api/src/countdown_api/fixtures/touchscreen.json"), "utf-8"),
);

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");

/** A touchscreen, played over the device API with a secret of its own. */
export class Touchscreen {
    private constructor(
        private readonly request: APIRequestContext,
        private readonly secret: string,
        readonly deviceId: string,
    ) {}

    /** Register a new touchscreen and have it report on its setup, as one does as soon as it has registered. */
    static async register(request: APIRequestContext): Promise<Touchscreen> {
        const secret = `e2e-${randomUUID()}`;
        const response = await request.post("/api/devices/register", {
            data: { ...CONTRACT.registration, secret },
        });
        expect(response.status()).toBe(201);
        const touchscreen = new Touchscreen(request, secret, (await response.json()).device_id);
        await touchscreen.report(CONTRACT.setup_start);
        return touchscreen;
    }

    /** The token its QR code sends its owner's phone to the pairing page with (services/pairing.py: token_for). */
    get pairingToken(): string {
        return sha256(`pairing:${sha256(this.secret)}`);
    }

    /** Where its QR code sends its owner's phone. */
    get pairingUrl(): string {
        return `/pair/add?t=${this.pairingToken}`;
    }

    /** Where its owner's phone follows its setup. */
    get setupUrl(): string {
        return `/device/${this.deviceId}/setup`;
    }

    private get auth() {
        return { Authorization: `Bearer ${this.secret}` };
    }

    /** Report on its setup (PUT /api/devices/setup, a SetupReport); return where the setup then stands. */
    async report(body: object): Promise<{ step: string }> {
        const response = await this.request.put("/api/devices/setup", { data: body, headers: this.auth });
        expect(response.status()).toBe(200);
        return response.json();
    }

    /** Where its setup stands (GET /api/devices/setup). */
    async status(): Promise<{ step: string; spotify_sign_in?: { id: string } }> {
        const response = await this.request.get("/api/devices/setup", { headers: this.auth });
        expect(response.status()).toBe(200);
        return response.json();
    }
}

export const test = base.extend<{ touchscreen: Touchscreen }>({
    // The login proxy's headers, for a user no other test has: the browser and the test's own requests send them.
    // biome-ignore lint/correctness/noEmptyPattern: Playwright reads a fixture's dependencies from this pattern
    extraHTTPHeaders: async ({}, use) => {
        await use({ "Remote-Sub": `e2e-${randomUUID()}`, "Remote-Name": "tester" });
    },
    // A touchscreen that has registered and is showing its QR code: not yet anyone's.
    touchscreen: async ({ request }, use) => {
        await use(await Touchscreen.register(request));
    },
});

export { expect };
