(() => {
    "use strict";

    const dialog = document.getElementById("memoryShareDialog");

    if (!dialog) return;

    const title = document.getElementById("memoryShareTitle");
    const notice = document.getElementById("memoryShareNotice");
    const friends = document.getElementById("memoryShareFriends");
    const recipients = document.getElementById("memoryShareRecipients");
    const moreFriends = document.getElementById("memoryShareMoreFriends");
    const moreRecipients = document.getElementById("memoryShareMoreRecipients");
    const submit = document.getElementById("memoryShareSubmit");
    const close = document.getElementById("memoryShareClose");

    const pageSize = 25;

    let source = null;
    let generation = 0;
    let friendsOffset = 0;
    let recipientsOffset = 0;
    let busy = false;
    let loading = false;
    let controller = null;

    const selected = new Set();
    const shared = new Set();

    function endpoint() {
        return "/api/memory-shares/source/"
            + encodeURIComponent(source.type)
            + "/"
            + encodeURIComponent(source.id);
    }

    function csrfToken() {
        return document.querySelector(
            'meta[name="guidance-csrf-token"]'
        )?.content || "";
    }

    function message(text, error = false) {
        notice.textContent = text;
        notice.dataset.error = String(error);
    }

    function updateControls() {
        submit.disabled =
            busy || loading || selected.size === 0;

        close.disabled = busy;

        dialog.querySelectorAll(
            ".memory-share-person input, "
            + ".memory-share-person button"
        ).forEach(control => {
            control.disabled =
                busy || loading
                || control.dataset.shared === "true";
        });
    }

    function empty(container, text) {
        const element = document.createElement("div");
        element.className = "memory-share-empty";
        element.textContent = text;
        container.appendChild(element);
    }

    async function requestData(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });

        const data = await response.json();

        if (!response.ok || data.success === false) {
            throw new Error(
                data.error || "Unable to complete request."
            );
        }

        return data;
    }

    function syncFriends() {
        friends.querySelectorAll(
            "input[data-user-id]"
        ).forEach(input => {
            const id = input.dataset.userId;
            const alreadyShared = shared.has(id);

            if (alreadyShared) selected.delete(id);

            input.dataset.shared = String(alreadyShared);
            input.checked =
                alreadyShared || selected.has(id);

            input.title = alreadyShared
                ? "Already shared"
                : "";
        });

        updateControls();
    }

    function renderFriend(person) {
        const row = document.createElement("label");
        row.className = "memory-share-person";

        const name = document.createElement("span");
        name.textContent =
            person.display_name || "Legacy member";

        const input = document.createElement("input");
        input.type = "checkbox";
        input.dataset.userId = person.user_id;

        input.addEventListener("change", () => {
            if (input.checked) {
                selected.add(person.user_id);
            } else {
                selected.delete(person.user_id);
            }

            updateControls();
        });

        row.append(name, input);
        friends.appendChild(row);
    }

    function renderRecipient(person) {
        shared.add(person.recipient_id);

        const row = document.createElement("div");
        row.className = "memory-share-person";

        const name = document.createElement("span");
        name.textContent =
            person.display_name || "Legacy member";

        const button = document.createElement("button");
        button.type = "button";
        button.className = "memory-share-secondary";
        button.textContent = "Stop sharing";

        button.addEventListener("click", () => {
            revoke(person);
        });

        row.append(name, button);
        recipients.appendChild(row);
    }

    async function loadFriends(reset, token) {
        if (reset) {
            friendsOffset = 0;
            friends.replaceChildren();
        }

        moreFriends.hidden = true;

        const data = await requestData(
            "/api/friends/?category=friends"
            + "&limit=" + pageSize
            + "&offset=" + friendsOffset,
            { signal: controller.signal }
        );

        if (token !== generation) return;

        data.items.forEach(renderFriend);

        friendsOffset += data.items.length;
        moreFriends.hidden = !data.has_more;

        if (reset && !data.items.length) {
            empty(friends, "No accepted friends yet.");
        }

        syncFriends();
    }

    async function loadRecipients(reset, token) {
        if (reset) {
            recipientsOffset = 0;
            recipients.replaceChildren();
            shared.clear();
        }

        moreRecipients.hidden = true;

        const data = await requestData(
            endpoint()
            + "?limit=" + pageSize
            + "&offset=" + recipientsOffset,
            { signal: controller.signal }
        );

        if (token !== generation) return;

        data.items.forEach(renderRecipient);

        recipientsOffset += data.items.length;
        moreRecipients.hidden = !data.has_more;

        if (reset && !data.items.length) {
            empty(
                recipients,
                "This memory has not been shared."
            );
        }

        syncFriends();
    }

    async function paginate(loader, button) {
        if (busy || loading) return;

        const token = generation;

        loading = true;
        updateControls();

        try {
            await loader(false, token);
        } catch (error) {
            if (token === generation) {
                message(error.message, true);
                button.hidden = false;
            }
        } finally {
            if (token === generation) {
                loading = false;
                updateControls();
            }
        }
    }

    async function revoke(person) {
        if (busy || loading) return;

        if (!window.confirm(
            "Stop sharing this memory with "
            + person.display_name + "?"
        )) return;

        const token = generation;

        busy = true;
        updateControls();

        try {
            await requestData(
                "/api/memory-shares/"
                + encodeURIComponent(person.share_id)
                + "/revoke",
                {
                    method: "POST",
                    body: new URLSearchParams({
                        _csrf_token: csrfToken()
                    })
                }
            );

            if (token !== generation) return;

            selected.delete(person.recipient_id);

            message("Memory sharing revoked.");

            await loadRecipients(true, token);

        } catch (error) {
            if (token === generation) {
                message(error.message, true);
            }
        } finally {
            if (token === generation) {
                busy = false;
                updateControls();
            }
        }
    }

    submit.addEventListener("click", async () => {
        if (busy || loading || !selected.size) return;

        const token = generation;
        const targets = Array.from(selected);
        const url = endpoint();

        busy = true;
        updateControls();

        let successful = 0;
        let failed = 0;

        for (const recipientId of targets) {
            try {
                await requestData(url, {
                    method: "POST",
                    body: new URLSearchParams({
                        _csrf_token: csrfToken(),
                        recipient_id: recipientId
                    })
                });

                successful++;
                selected.delete(recipientId);

            } catch (error) {
                failed++;
            }
        }

        if (token !== generation) return;

        message(
            "Shared with " + successful
            + (successful === 1 ? " friend." : " friends.")
            + (failed ? " Failed: " + failed + "." : ""),
            failed > 0
        );

        try {
            await loadRecipients(true, token);
        } catch (error) {
            message(
                "Sharing finished, but the recipient "
                + "list could not be refreshed.",
                true
            );
        } finally {
            if (token === generation) {
                busy = false;
                updateControls();
            }
        }
    });

    moreFriends.addEventListener("click", () => {
        paginate(loadFriends, moreFriends);
    });

    moreRecipients.addEventListener("click", () => {
        paginate(loadRecipients, moreRecipients);
    });

    close.addEventListener("click", () => {
        if (!busy) dialog.close();
    });

    dialog.addEventListener("cancel", event => {
        if (busy) event.preventDefault();
    });

    dialog.addEventListener("close", () => {
        generation++;

        if (controller) controller.abort();

        source = null;
        selected.clear();
        shared.clear();
        busy = false;
        loading = false;
    });

    window.openMemorySharing = async function (
        sourceType,
        sourceId,
        sourceTitle
    ) {
        if (busy || dialog.open) return;

        if (!sourceType || !sourceId) return;

        generation++;
        const token = generation;

        if (controller) controller.abort();

        controller = new AbortController();

        source = {
            type: String(sourceType),
            id: String(sourceId)
        };

        selected.clear();
        shared.clear();

        friends.replaceChildren();
        recipients.replaceChildren();

        moreFriends.hidden = true;
        moreRecipients.hidden = true;

        title.textContent =
            sourceTitle || "Selected memory";

        loading = true;
        message("Loading friends...");
        updateControls();

        dialog.showModal();

        const results = await Promise.allSettled([
            loadFriends(true, token),
            loadRecipients(true, token)
        ]);

        if (token !== generation) return;

        const failed = results.find(
            result => result.status === "rejected"
        );

        loading = false;

        if (failed) {
            message(
                "Unable to load sharing information. "
                + "Close and reopen to retry.",
                true
            );
            selected.clear();
        } else {
            message("");
        }

        updateControls();
    };

    document.addEventListener("click", event => {
        const button = event.target.closest(
            "[data-share-memory-type][data-share-memory-id]"
        );

        if (!button) return;

        event.preventDefault();

        window.openMemorySharing(
            button.dataset.shareMemoryType,
            button.dataset.shareMemoryId,
            button.dataset.shareMemoryTitle
        );
    });

})();
