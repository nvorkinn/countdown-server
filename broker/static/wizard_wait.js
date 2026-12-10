// The wait for a touchscreen's phone wizard (templates/touchscreen_wizard.html, whose tag says where to ask, how the
// wizard stood when the page was made, and what to add to the wizard's address to open it at one step alone, if
// anything). Ask how the wizard stands every second and a half, and go to it once it is there. A question that gets
// no answer is asked again: the phone may be between networks. A fetch that failed isn't asked about again: its Try
// again button has the server fetch it once more, and takes the answer.
(() => {
    "use strict";

    const { statusUrl, state: openedOn, stepQuery = "" } = document.currentScript.dataset;
    const wait = document.getElementById("wizardWait");
    const failed = document.getElementById("wizardFailed");
    const none = document.getElementById("wizardNone");
    const POLL_MS = 1500;

    const show = state => {
        wait.hidden = state !== "fetching" && state !== "ready";
        failed.hidden = state !== "failed";
        none.hidden = state !== "none";
    };
    const take = answer => {
        show(answer.state);
        if (answer.state === "ready" && answer.url) {
            location.replace(answer.url + stepQuery);
        } else if (answer.state === "fetching") {
            setTimeout(ask, POLL_MS);
        }
    };
    const ask = () => {
        fetch(statusUrl, { headers: { Accept: "application/json" } })
            .then(response => (response.ok ? response.json() : Promise.reject(new Error("not ok"))))
            .then(take)
            .catch(() => setTimeout(ask, POLL_MS));
    };
    document.getElementById("wizardRetry").addEventListener("click", () => {
        show("fetching");
        fetch(statusUrl, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
            .then(response => (response.ok ? response.json() : Promise.reject(new Error("not ok"))))
            .then(take)
            .catch(() => show("failed"));
    });
    if (openedOn === "fetching") {
        setTimeout(ask, POLL_MS);
    }
})();
