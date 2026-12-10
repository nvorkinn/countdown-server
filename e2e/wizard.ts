// What every test of a touchscreen's setup on its owner's phone starts from: a signed-in user of the test's own, and
// a touchscreen of its own that the test plays over the device API, as a real one talks to the broker. The phone's
// own part of the setup is the phone wizard's, which isn't the broker's: here its calls are made without a page.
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

/** How far through its setup a touchscreen is, in the order it gets there (Touchscreen.reach). */
const STAGES = [
    // Paired with the test's user, who hasn't been to Spotify yet.
    "paired",
    // Back from Spotify: the phone waits while the touchscreen takes Spotify's code.
    "spotify_wait",
    // The touchscreen has asked for its person's Soloist key.
    "soloist_key",
    // The key is saved, and the touchscreen's Soloist is waiting to be picked in Spotify.
    "soloist_sign_in",
    // Its Soloist has signed in: where the touchscreen is comes next.
    "location",
    // The location is left for later: Bluetooth comes next.
    "presence",
    "done",
] as const;
export type Stage = (typeof STAGES)[number];

/** A touchscreen, played over the device API with a secret of its own, and its owner's requests beside it. */
export class Touchscreen {
    private stage = -1;

    private constructor(
        // The test's own requests, which carry its user's login: what the owner's phone asks without a page.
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

    /** Where its QR code sends its owner's phone: one that says no version, as no release's touchscreen does. */
    get pairingUrl(): string {
        return `/pair/add?t=${this.pairingToken}`;
    }

    /** Where its QR code sends its owner's phone when it runs the release `tag` (scripts/e2e_server.py: WIZARDS). */
    pairingUrlAt(tag: string): string {
        return `/pair/add?v=${encodeURIComponent(`${tag}+5e8c0aa`)}#${this.pairingToken}`;
    }

    /** Where its owner's phone goes for its setup: on to its phone wizard, or to the wait for it. */
    get setupUrl(): string {
        return `/device/${this.deviceId}/setup`;
    }

    /** Where the phone wizard of the release `tag` is served for it. */
    wizardUrl(tag: string): string {
        return `/wizard/${tag}/?device=${this.deviceId}`;
    }

    /** Call the phone wizard's API as its page does, with its owner's login. */
    async wizardApi(call: string, data: object = {}) {
        return this.request.post(`${this.setupUrl}/api/${call}`, { data });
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

    /** Pair it with someone: the test's user, or `user`; at the release `tag`, if it says which it runs. */
    async pair(user?: string, tag?: string): Promise<void> {
        const response = await this.request.post("/pair/token", {
            data: { token: this.pairingToken, ...(tag && { version: `${tag}+5e8c0aa` }) },
            ...(user && { headers: { "Remote-Sub": user } }),
        });
        expect(response.status()).toBe(200);
    }

    /** Ask for a Spotify sign-in for one of its people's phones to scan; return the page's address. */
    async spotifySignIn(): Promise<string> {
        const response = await this.request.post("/api/devices/spotify/sign-ins", {
            data: CONTRACT.spotify_sign_in_request,
            headers: this.auth,
        });
        expect(response.ok()).toBe(true);
        return `/spotify/sign-in?id=${(await response.json()).id}`;
    }

    /** Ask for a code for its person's Soloist key; return the address of the page the key is pasted at. */
    async soloistKeyPage(): Promise<string> {
        const response = await this.request.post("/api/devices/soloist/codes", {
            data: CONTRACT.soloist_code_request,
            headers: this.auth,
        });
        expect(response.status()).toBe(201);
        return `/soloist?code=${(await response.json()).code}`;
    }

    /**
     * Take its setup as far as `stage`, doing what the touchscreen and its owner's phone each do on the way, without
     * a page. `speaker` is the name its Soloist reports for Spotify's device list, if it has yet.
     */
    async reach(stage: Stage, { speaker }: { speaker?: string } = {}): Promise<void> {
        const steps: (() => Promise<unknown>)[] = [
            () => this.pair(),
            // The phone's wizard asks where to sign in, and the phone goes to Spotify (the server's stand-in for
            // it) and back.
            async () => {
                const { url } = await (await this.wizardApi("spotify")).json();
                expect((await this.request.get(url)).ok()).toBe(true);
            },
            async () => {
                // The touchscreen takes Spotify's code, then asks for its person's key.
                const signIn = (await this.status()).spotify_sign_in?.id;
                const taken = await this.request.get(`/api/devices/spotify/sign-ins/${signIn}`, {
                    headers: this.auth,
                });
                expect(taken.ok()).toBe(true);
                this.keyPage = await this.soloistKeyPage();
            },
            async () => {
                const code = new URL(this.keyPage, "http://broker").searchParams.get("code") ?? "";
                const saved = await this.request.post("/soloist", {
                    form: { code, api_key: CONTRACT.soloist_key.api_key },
                });
                expect(saved.ok()).toBe(true);
                if (speaker) await this.report({ soloist_device: speaker });
            },
            () => this.report({ soloist_signed_in: true }),
            async () => expect((await this.wizardApi("location/skip")).ok()).toBe(true),
            () => this.report(CONTRACT.setup_finish),
        ];
        const target = STAGES.indexOf(stage);
        while (this.stage < target) {
            this.stage += 1;
            await steps[this.stage]?.();
        }
    }

    /** The page its person's Soloist key is pasted at, once its setup has reached `soloist_key`. */
    keyPage = "";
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
