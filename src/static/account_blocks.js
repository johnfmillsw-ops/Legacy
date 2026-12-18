(() => {
    "use strict";
    const root = document.getElementById("blockedUsers");
    if (!root) return;
    const list = document.getElementById("blocksList");
    const status = document.getElementById("blocksStatus");
    const more = document.getElementById("blocksMore");
    const csrf = root.querySelector("[name='_csrf_token']").value;
    let offset = 0, busy = false;
    function notice(message, error = false) {
        status.textContent = message;
        status.hidden = !message;
        status.dataset.error = String(error);
    }
    async function api(url, values) {
        const options = {credentials: "same-origin", cache: "no-store",
            headers: {Accept: "application/json"}};
        const controller = new AbortController();
        options.signal = controller.signal;
        const timeout = setTimeout(() => controller.abort(), 15000);
        if (values) {
            options.method = "POST";
            options.body = new URLSearchParams({...values, _csrf_token: csrf});
        }
        try {
            const response = await fetch(url, options);
            if (response.redirected || !(response.headers.get("content-type") || "").includes("application/json"))
                throw new Error("Session verification failed. Reload Legacy.");
            const data = await response.json();
            if (!response.ok || !data.success) throw new Error(data.error || "Request unavailable.");
            return data;
        } catch (error) {
            if (error.name === "AbortError") throw new Error("Request timed out. Try again.");
            throw error;
        } finally { clearTimeout(timeout); }
    }
    function rowFor(person) {
        const row = document.createElement("div");
        row.className = "blocks-person";
        const name = document.createElement("span");
        name.className = "blocks-name";
        name.textContent = person.display_name || "Legacy member";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "blocks-button";
        button.textContent = "Unblock";
        button.addEventListener("click", async () => {
            if (busy || !window.confirm("Unblock this user? You will need a new accepted friendship to reconnect.")) return;
            busy = true;
            button.disabled = true;
            try {
                await api(root.dataset.unblockUrl, {peer_id: person.user_id});
                busy = false;
                await load(true, "User unblocked.");
            } catch (error) {
                notice(error.message, true);
            } finally { busy = false; button.disabled = false; }
        });
        row.append(name, button);
        return row;
    }
    async function load(reset = false, success = "") {
        if (busy) return;
        busy = true;
        more.disabled = true;
        try {
            const url = new URL(root.dataset.listUrl, location.origin);
            url.searchParams.set("offset", String(reset ? 0 : offset));
            const data = await api(url);
            if (reset) { list.replaceChildren(); offset = 0; }
            for (const person of data.items) list.append(rowFor(person));
            offset += data.items.length;
            more.hidden = !data.has_more;
            notice(success || (!offset ? "You have no blocked users." : ""));
        } catch (error) {
            notice(error.message, true);
        } finally { busy = false; more.disabled = false; }
    }
    more.addEventListener("click", () => load());
    load(true);
})();
