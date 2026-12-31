(() => {
    "use strict";

    const dialog = document.getElementById("journalShareDialog");

    if (!dialog) return;

    const title = document.getElementById("journalShareTitle");
    const status = document.getElementById("journalShareStatus");
    const friends = document.getElementById("journalShareFriends");
    const recipients = document.getElementById("journalShareRecipients");
    const moreFriends = document.getElementById("journalShareMoreFriends");
    const moreRecipients = document.getElementById("journalShareMoreRecipients");
    const submit = document.getElementById("journalShareSubmit");
    const close = document.getElementById("journalShareClose");
    const csrf = document.getElementById("journalShareCsrf");

    const pageSize = 25;

    let journalId = null;
    let generation = 0;
    let friendsOffset = 0;
    let recipientsOffset = 0;
    let busy = false;

    const selected = new Set();
    const shared = new Set();

    function endpoint() {
        return "/api/journals/" +
            encodeURIComponent(journalId) + "/shares";
    }

    function message(text) {
        status.textContent = text;
    }

    function element(tag, text) {
        const node = document.createElement(tag);

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }

    async function requestData(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });

        const type = response.headers.get("content-type") || "";

        if (!type.includes("application/json")) {
            throw new Error("Please sign in again.");
        }

        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(data.error || "Sharing request failed.");
        }

        return data;
    }

    function updateSubmit() {
        submit.disabled = busy || selected.size === 0;

        submit.textContent = selected.size
            ? `Share with ${selected.size} selected`
            : "Share with selected";
    }

    function updateFriendControls() {
        for (const input of friends.querySelectorAll("input")) {
            const id = input.value;

            input.disabled = busy || shared.has(id);
            input.checked = shared.has(id) || selected.has(id);

            const note = input.parentElement.querySelector("small");

            if (note) {
                note.textContent = shared.has(id)
                    ? " — Already shared"
                    : "";
            }
        }

        updateSubmit();
    }

    function renderFriend(person) {
        const id = person.user_id;

        if (!id) return;

        const row = element("label");

        row.style.display = "flex";
        row.style.alignItems = "center";
        row.style.gap = "10px";
        row.style.padding = "12px 0";
        row.style.borderBottom = "1px solid var(--border)";

        const checkbox = element("input");

        checkbox.type = "checkbox";
        checkbox.value = id;

        checkbox.addEventListener("change", () => {
            if (checkbox.checked) {
                selected.add(id);
            } else {
                selected.delete(id);
            }

            updateSubmit();
        });

        row.append(
            checkbox,
            element("span", person.display_name || "Legacy member"),
            element("small")
        );

        friends.append(row);
    }

    function renderRecipient(person) {
        const row = element("div");

        row.style.display = "flex";
        row.style.alignItems = "center";
        row.style.justifyContent = "space-between";
        row.style.gap = "12px";
        row.style.padding = "12px 0";
        row.style.borderBottom = "1px solid var(--border)";

        const name = element(
            "span",
            person.display_name || "Legacy member"
        );

        const button = element("button", "Stop sharing");

        button.type = "button";
        button.className = "legacy-button";

        button.addEventListener("click", () => {
            revoke(person.recipient_id, name.textContent);
        });

        row.append(name, button);
        recipients.append(row);
    }

    async function loadFriends(reset = false) {
        const token = generation;

        if (reset) {
            friendsOffset = 0;
            friends.replaceChildren();
        }

        moreFriends.disabled = true;

        try {
            const data = await requestData(
                "/api/friends/?category=friends" +
                `&limit=${pageSize}&offset=${friendsOffset}`
            );

            if (token !== generation) return;

            for (const person of data.items) {
                renderFriend(person);
            }

            friendsOffset += data.items.length;
            moreFriends.hidden = !data.has_more;

            if (!friendsOffset) {
                friends.append(element("p", "No accepted friends yet."));
            }

            updateFriendControls();

        } finally {
            if (token === generation) {
                moreFriends.disabled = false;
            }
        }
    }

    async function loadRecipients(reset = false) {
        const token = generation;

        if (reset) {
            recipientsOffset = 0;
            recipients.replaceChildren();
            shared.clear();
        }

        moreRecipients.disabled = true;

        try {
            const data = await requestData(
                endpoint() +
                `?limit=${pageSize}&offset=${recipientsOffset}`
            );

            if (token !== generation) return;

            for (const person of data.items) {
                shared.add(person.recipient_id);
                selected.delete(person.recipient_id);
                renderRecipient(person);
            }

            recipientsOffset += data.items.length;
            moreRecipients.hidden = !data.has_more;

            if (!recipientsOffset) {
                recipients.append(
                    element("p", "Not shared with anyone yet.")
                );
            }

            updateFriendControls();

        } finally {
            if (token === generation) {
                moreRecipients.disabled = false;
            }
        }
    }

    function setBusy(value) {
        busy = value;

        close.disabled = value;
        moreFriends.disabled = value;
        moreRecipients.disabled = value;

        for (const button of recipients.querySelectorAll("button")) {
            button.disabled = value;
        }

        updateFriendControls();
    }

    async function changeShare(recipientId, action) {
        const body = new URLSearchParams();

        body.set("_csrf_token", csrf.value);
        body.set("recipient_id", recipientId);
        body.set("action", action);

        return requestData(endpoint(), {
            method: "POST",
            body
        });
    }

    submit.addEventListener("click", async () => {
        if (busy || !selected.size) return;

        setBusy(true);
        message("Sharing journal...");

        let completed = 0;
        let failed = 0;

        try {
            for (const id of [...selected]) {
                try {
                    await changeShare(id, "share");

                    shared.add(id);
                    selected.delete(id);
                    completed++;

                } catch (error) {
                    failed++;
                }
            }

            await loadRecipients(true);

            message(
                `Shared with ${completed} friend(s).` +
                (failed ? ` ${failed} could not be shared. Try again.` : "")
            );

        } catch (error) {
            message(error.message);

        } finally {
            setBusy(false);
        }
    });

    async function revoke(id, name) {
        if (busy) return;

        if (!window.confirm(
            `Stop sharing this journal with ${name}?`
        )) return;

        setBusy(true);

        try {
            await changeShare(id, "revoke");

            shared.delete(id);
            selected.delete(id);

            await loadRecipients(true);

            message(`Stopped sharing with ${name}.`);

        } catch (error) {
            message(error.message);

        } finally {
            setBusy(false);
        }
    }

    moreFriends.addEventListener("click", () => {
        if (!busy) {
            loadFriends().catch(error => message(error.message));
        }
    });

    moreRecipients.addEventListener("click", () => {
        if (!busy) {
            loadRecipients().catch(error => message(error.message));
        }
    });

    close.addEventListener("click", () => {
        if (!busy) dialog.close();
    });

    dialog.addEventListener("cancel", event => {
        if (busy) event.preventDefault();
    });

    dialog.addEventListener("close", () => {
        generation++;
        selected.clear();
        shared.clear();
        journalId = null;
    });

    window.openJournalSharing = async journal => {
        if (!journal?.id || busy || dialog.open) return;

        const token = ++generation;

        journalId = journal.id;

        selected.clear();
        shared.clear();

        title.textContent = journal.title;
        friends.replaceChildren();
        recipients.replaceChildren();

        moreFriends.hidden = true;
        moreRecipients.hidden = true;

        message("Loading friends...");
        updateSubmit();

        dialog.showModal();
        setBusy(true);

        try {
            await Promise.all([
                loadFriends(true),
                loadRecipients(true)
            ]);

            if (token === generation) {
                message("");
            }

        } catch (error) {
            if (token === generation) {
                message(error.message);
            }

        } finally {
            if (token === generation) {
                setBusy(false);
            }
        }
    };

})();
