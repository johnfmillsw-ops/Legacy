(() => {
    "use strict";
    const entries = [...document.querySelectorAll("[data-message-entry]")];
    if (!entries.length) return;
    let pending = false;
    let rerun = false;
    let lastCheck = 0;

    async function refresh(force = false) {
        if (document.hidden) return;
        if (pending) {
            rerun ||= force;
            return;
        }
        if (!force && Date.now() - lastCheck < 1500) return;
        pending = true;
        lastCheck = Date.now();
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 12000);
        try {
            const response = await fetch(entries[0].dataset.unreadUrl, {
                credentials: "same-origin", cache: "no-store", signal: controller.signal,
                headers: {Accept: "application/json"}
            });
            if (!response.ok || response.redirected) return;
            const data = await response.json();
            if (!data.success || typeof data.unread !== "boolean") return;
            for (const entry of entries) {
                entry.querySelector("[data-message-dot]").hidden = !data.unread;
                const label = data.unread ? "Messages — unread messages" : "Messages";
                entry.setAttribute("aria-label", label);
                entry.title = label;
            }
        } catch (_) {
            // Keep the last known indicator. Never log private message data.
        } finally {
            clearTimeout(timer);
            pending = false;
            if (rerun) {
                rerun = false;
                refresh(true);
            }
        }
    }
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
    window.addEventListener("pageshow", event => { if (event.persisted) refresh(true); });
    window.addEventListener("legacy:messages-changed", () => refresh(true));
    refresh();
})();
