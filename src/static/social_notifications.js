(() => {
    "use strict";
    const roots = [...document.querySelectorAll("[data-social-alerts]")];
    if (!roots.length) return;

    // The three deferred scripts share one initial read in this document.
    // Keep foreground journal reads ahead of the background status check.
    // No storage, session-to-session cache or change to interactive requests.
    if (!document.hidden) {
        const guidance = location.pathname.replace(/\/+$/, "") !== "/guidance";
        const start = async () => {
            if (document.hidden) return null;
            const control = new AbortController();
            const timeout = setTimeout(() => control.abort(), 7000);
            try {
                const url = "/api/notifications/summary" + (guidance ? "?guidance=1" : "");
                const response = await fetch(url, {
                    credentials: "same-origin", cache: "no-store", priority: "low",
                    signal: control.signal, headers: {Accept: "application/json"}
                });
                if (response.redirected || response.status === 401 || response.status === 403)
                    return {denied: true};
                return response.ok ? await response.json() : null;
            } catch (_) {
                return null;
            } finally {
                clearTimeout(timeout);
            }
        };
        window.LegacyNavigationStart = new Promise(resolve => {
            if (document.readyState === "complete") resolve(start());
            else document.addEventListener("DOMContentLoaded", () => setTimeout(() => resolve(start()), 0), {once: true});
        });
        window.addEventListener("load", () => { delete window.LegacyNavigationStart; }, {once: true});
    }
    const entries = [...document.querySelectorAll("[data-message-entry]")];
    const panels = roots.map(root => ({
        root,
        trigger: root.querySelector("[data-alert-trigger]"),
        badge: root.querySelector("[data-alert-badge]"),
        panel: root.querySelector("[data-alert-panel]"),
        close: root.querySelector("[data-alert-close]"),
        status: root.querySelector("[data-alert-status]"),
        messageCount: root.querySelector("[data-alert-message-count]"),
        requestCount: root.querySelector("[data-alert-request-count]"),
        messages: root.querySelector("[data-alert-messages]"),
        requests: root.querySelector("[data-alert-requests]"),
        signature: null
    }));
    const interval = 30000, retryInterval = 60000;
    let open = null, timer = null, controller = null, queued = false;
    let lastCheck = 0, authorized = true, paused = false;

    const displayCount = value => value > 99 ? "99+" : String(value);
    const validCount = value => Number.isSafeInteger(value) && value >= 0;
    const noun = (count, singular, plural) => count === 1 ? singular : plural;

    function countBadge(node, count) {
        node.textContent = displayCount(count);
        node.hidden = count === 0;
    }

    function renderSummary(data) {
        const total = data.unread_threads + data.friend_requests;
        for (const item of panels) {
            countBadge(item.badge, total);
            countBadge(item.messageCount, data.unread_threads);
            countBadge(item.requestCount, data.friend_requests);
            const label = total ? `Notifications — ${data.unread_threads} unread ${noun(data.unread_threads, "conversation", "conversations")}, ${data.friend_requests} friend ${noun(data.friend_requests, "request", "requests")}` : "Notifications";
            item.trigger.setAttribute("aria-label", label);
            item.trigger.title = label;
        }
        for (const entry of entries) {
            const dot = entry.querySelector("[data-message-dot]");
            if (dot) dot.hidden = data.unread_threads === 0;
            const label = data.unread_threads ? "Messages — unread messages" : "Messages";
            entry.setAttribute("aria-label", label);
            entry.title = label;
        }
    }

    function row(link, person, caption, key) {
        const anchor = document.createElement("a");
        anchor.className = "legacy-alert-item";
        anchor.href = link;
        anchor.dataset.alertKey = key;
        const text = document.createElement("span");
        text.className = "legacy-alert-item-name";
        text.textContent = (person.display_name || "A Legacy member") + " " + caption;
        anchor.append(text);
        return anchor;
    }

    function renderDetails(item, data) {
        const messages = data.messages.filter(person => person && typeof person.thread_id === "string"
            && /^[a-f0-9]{32}$/.test(person.thread_id)).slice(0, 5);
        const requests = data.requests.filter(person => person && typeof person.friendship_id === "string"
            && /^[a-f0-9]{32}$/.test(person.friendship_id)).slice(0, 5);
        const signature = JSON.stringify([messages, requests]);
        if (item.signature !== signature) {
            const focusKey = item.panel.contains(document.activeElement)
                ? document.activeElement.dataset.alertKey : null;
            item.messages.replaceChildren(...messages.map(person => {
                const link = new URL(item.root.dataset.messagesUrl, window.location.origin);
                link.searchParams.set("thread", person.thread_id);
                return row(link.href, person, "sent you a message.", "message-" + person.thread_id);
            }));
            item.requests.replaceChildren(...requests.map(person =>
                row(item.root.dataset.requestsUrl, person, "sent you a friend request.", "request-" + person.friendship_id)));
            item.signature = signature;
            if (focusKey) {
                const target = [...item.panel.querySelectorAll("[data-alert-key]")]
                    .find(node => node.dataset.alertKey === focusKey);
                (target || item.trigger).focus({preventScroll: true});
            }
        }
        const empty = data.unread_threads === 0 && data.friend_requests === 0;
        item.status.hidden = !empty;
        item.status.textContent = empty ? "You're all caught up." : "";
    }

    function clearDetails(item) {
        item.messages.replaceChildren();
        item.requests.replaceChildren();
        item.signature = null;
    }

    function closePanel(restoreFocus = false) {
        if (!open) return;
        const item = open;
        item.panel.hidden = true;
        item.trigger.setAttribute("aria-expanded", "false");
        open = null;
        if (restoreFocus) item.trigger.focus({preventScroll: true});
    }

    function showPanel(item) {
        if (open === item) { closePanel(true); return; }
        closePanel();
        open = item;
        clearDetails(item);
        item.status.textContent = authorized ? "Loading notifications…" : "Sign in again to see notifications.";
        item.status.hidden = false;
        item.panel.hidden = false;
        item.trigger.setAttribute("aria-expanded", "true");
        refresh(true);
    }

    function stopTimer() {
        if (timer !== null) clearTimeout(timer);
        timer = null;
    }

    function schedule(delay = interval) {
        stopTimer();
        if (!document.hidden && !paused && authorized) timer = setTimeout(() => refresh(true), delay);
    }

    let starting = false;
    async function refresh(force = false, initial = false) {
        if (document.hidden || paused || !authorized || (starting && !force)) return;
        if (initial && window.LegacyNavigationStart) {
            starting = true;
            const summary = await window.LegacyNavigationStart;
            starting = false;
            // A bell click, a message change or a resumed tab takes precedence.
            if (lastCheck || paused || document.hidden || !authorized) return;
            if (summary?.denied) { authorized = false; return; }
            const counts = summary?.social;
            if (validCount(counts?.unread_threads) && validCount(counts?.friend_requests)) {
                lastCheck = Date.now();
                renderSummary(counts);
                schedule();
                return;
            }
        }
        if (controller) { queued ||= force; return; }
        if (!force && Date.now() - lastCheck < 3000) {
            if (timer === null) schedule();
            return;
        }
        stopTimer();
        lastCheck = Date.now();
        const details = !!open;
        const url = new URL(roots[0].dataset.statusUrl, window.location.origin);
        if (details) url.searchParams.set("details", "1");
        const requestController = new AbortController();
        controller = requestController;
        const timeout = setTimeout(() => requestController.abort(), 12000);
        let delay = interval;
        try {
            const response = await fetch(url, {credentials: "same-origin", cache: "no-store",
                signal: requestController.signal, headers: {Accept: "application/json"}});
            if (response.redirected || response.status === 401 || response.status === 403) {
                authorized = false;
                renderSummary({unread_threads: 0, friend_requests: 0});
                for (const item of panels) {
                    clearDetails(item);
                    item.status.textContent = "Sign in again to see notifications.";
                    item.status.hidden = false;
                }
                return;
            }
            if (!response.ok) throw new Error("Notifications unavailable");
            const data = await response.json();
            if (!data.success || !validCount(data.unread_threads) || !validCount(data.friend_requests)
                || (details && (!Array.isArray(data.messages) || !Array.isArray(data.requests))))
                throw new Error("Invalid notification response");
            if (document.hidden || paused || requestController.signal.aborted) return;
            renderSummary(data);
            if (details && open) renderDetails(open, data);
        } catch (_) {
            // Never log or expose alert data. Do not display stale names after a failure.
            delay = retryInterval;
            if (open && !document.hidden && !paused) {
                clearDetails(open);
                open.status.textContent = "Couldn't refresh notifications. Reopen to try again.";
                open.status.hidden = false;
            }
        } finally {
            clearTimeout(timeout);
            controller = null;
            if (queued && authorized && !document.hidden && !paused) {
                queued = false;
                refresh(true);
            } else {
                queued = false;
                schedule(delay);
            }
        }
    }

    for (const item of panels) {
        item.trigger.addEventListener("click", () => showPanel(item));
        item.close.addEventListener("click", () => closePanel(true));
    }
    document.addEventListener("click", event => {
        if (open && !open.root.contains(event.target)) closePanel();
    });
    document.addEventListener("keydown", event => {
        if (open && event.key === "Escape") { event.preventDefault(); closePanel(true); }
    });
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            stopTimer();
            if (controller) controller.abort();
        } else refresh(true);
    });
    window.addEventListener("focus", () => refresh());
    window.addEventListener("legacy:messages-changed", () => refresh(true));
    window.addEventListener("legacy:friends-changed", () => refresh(true));
    window.addEventListener("resize", () => {
        if (open && !open.trigger.getClientRects().length) closePanel();
    });
    window.addEventListener("pagehide", () => {
        paused = true;
        closePanel();
        stopTimer();
        if (controller) controller.abort();
        for (const item of panels) clearDetails(item);
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) { paused = false; refresh(true); }
    });
    refresh(true, true);
})();
