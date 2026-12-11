(() => {
    "use strict";

    const dialog = document.getElementById("memoryTagsDialog");

    if (!dialog) return;

    const byId = id => document.getElementById(id);

    const title = byId("memoryTagsTitle");
    const notice = byId("memoryTagsNotice");
    const friendsList = byId("memoryTagsFriends");
    const existingList = byId("memoryTagsExisting");
    const moreFriends = byId("memoryTagsMoreFriends");
    const moreExisting = byId("memoryTagsMoreExisting");
    const submit = byId("memoryTagsSubmit");

    const pageSize = 25;

    let generation = 0;
    let controller = null;
    let endpoint = "";
    let friendOffset = 0;
    let existingOffset = 0;
    let busy = false;
    let loadingFriends = false;
    let loadingExisting = false;
    let ready = false;

    const selected = new Set();
    const existingAccounts = new Set();
    const renderedFriends = new Set();
    const renderedTags = new Set();

    function csrfToken() {
        return document.querySelector(
            'meta[name="guidance-csrf-token"]'
        )?.content || "";
    }

    function isCurrent(version) {
        return version === generation && dialog.open;
    }

    function showNotice(message, error = false) {
        notice.textContent = message;
        notice.dataset.error = String(error);
        notice.hidden = !message;
    }

    function syncControls() {
        submit.disabled = (
            busy || !ready || loadingFriends ||
            loadingExisting || selected.size === 0
        );

        submit.textContent = selected.size
            ? `Send tag requests (${selected.size})`
            : "Send tag requests";

        moreFriends.disabled = busy || loadingFriends;
        moreExisting.disabled = busy || loadingExisting;

        dialog.querySelectorAll(
            ".memory-tags-action"
        ).forEach(button => {
            button.disabled = busy || !ready ||
                loadingFriends || loadingExisting;
        });

        friendsList.querySelectorAll(
            'input[type="checkbox"]'
        ).forEach(input => {
            const tagged = existingAccounts.has(input.value);

            if (tagged) {
                selected.delete(input.value);
            }

            input.disabled = busy || !ready || tagged;
            input.checked = selected.has(input.value);
        });
    }

    function emptyMessage(container, message) {
        const element = document.createElement("div");

        element.className = "memory-tags-empty";
        element.textContent = message;

        container.appendChild(element);
    }

    async function requestData(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options,
        });

        const data = await response.json().catch(() => null);

        if (!response.ok || !data || data.success === false) {
            throw new Error(
                data?.error || "Unable to complete request."
            );
        }

        return data;
    }

    function postData(url, fields, signal) {
        const body = new URLSearchParams({
            ...fields,
            _csrf_token: csrfToken(),
        });

        return requestData(url, {
            method: "POST",
            body,
            signal,
        });
    }

    function renderFriend(friend) {
        const id = friend.user_id;

        if (!id || renderedFriends.has(id)) return;

        renderedFriends.add(id);

        const row = document.createElement("div");
        row.className = "memory-tags-row";

        const label = document.createElement("label");
        label.className = "memory-tags-person";

        const input = document.createElement("input");
        input.type = "checkbox";
        input.value = id;

        const name = document.createElement("span");
        name.textContent = friend.display_name || "Legacy member";

        input.addEventListener("change", () => {
            if (input.checked) {
                selected.add(id);
            } else {
                selected.delete(id);
            }

            syncControls();
        });

        label.append(input, name);
        row.appendChild(label);

        friendsList.appendChild(row);
    }

    function renderExisting(tag) {
        if (!tag.tag_id || renderedTags.has(tag.tag_id)) {
            return;
        }

        renderedTags.add(tag.tag_id);
        existingAccounts.add(tag.tagged_user_id);
        selected.delete(tag.tagged_user_id);

        const row = document.createElement("div");
        row.className = "memory-tags-row";

        const person = document.createElement("div");
        person.className = "memory-tags-person";

        const name = document.createElement("span");
        name.textContent = tag.display_name || "Legacy member";

        const status = document.createElement("span");
        status.className = "memory-tags-status";
        status.dataset.status = tag.status;

        status.textContent = tag.status === "accepted"
            ? "Accepted"
            : "Pending";

        person.append(name, status);

        const action = document.createElement("button");
        action.type = "button";
        action.className = "memory-tags-action";

        action.textContent = tag.status === "accepted"
            ? "Remove"
            : "Cancel";

        action.addEventListener("click", () => {
            manageTag(
                tag.tag_id,
                tag.status === "accepted"
                    ? "remove"
                    : "cancel"
            );
        });

        row.append(person, action);
        existingList.appendChild(row);
    }

    async function loadFriends() {
        if (loadingFriends || busy) return;

        const version = generation;
        const signal = controller.signal;

        loadingFriends = true;
        syncControls();

        try {
            const data = await requestData(
                `/api/friends/?category=friends&limit=${pageSize}&offset=${friendOffset}`,
                { signal }
            );

            if (!isCurrent(version)) return;

            const items = data.items || [];

            items.forEach(renderFriend);

            friendOffset += items.length;

            moreFriends.hidden = !data.has_more;

            if (renderedFriends.size === 0) {
                friendsList.replaceChildren();

                emptyMessage(
                    friendsList,
                    "Add friends to start tagging memories."
                );
            }

        } finally {
            if (isCurrent(version)) {
                loadingFriends = false;
                syncControls();
            }
        }
    }

    async function loadExisting() {
        if (loadingExisting || busy) return;

        const version = generation;
        const signal = controller.signal;

        loadingExisting = true;
        syncControls();

        try {
            const data = await requestData(
                `${endpoint}?limit=${pageSize}&offset=${existingOffset}`,
                { signal }
            );

            if (!isCurrent(version)) return;

            const items = data.items || [];

            items.forEach(renderExisting);

            existingOffset = data.next_offset ??
                (existingOffset + items.length);

            moreExisting.hidden = !data.has_more;

            if (renderedTags.size === 0) {
                existingList.replaceChildren();

                emptyMessage(
                    existingList,
                    "No pending or accepted tags."
                );
            }

        } finally {
            if (isCurrent(version)) {
                loadingExisting = false;
                syncControls();
            }
        }
    }

    async function refreshExisting() {
        existingOffset = 0;

        existingAccounts.clear();
        renderedTags.clear();

        existingList.replaceChildren();
        moreExisting.hidden = true;

        await loadExisting();
    }

    async function submitTags() {
        if (busy || !ready || selected.size === 0) return;

        const version = generation;
        const signal = controller.signal;
        const sourceEndpoint = endpoint;
        const recipients = Array.from(selected);

        let completed = 0;
        let failure = "";

        busy = true;
        syncControls();

        showNotice("Sending tag requests...");

        try {
            for (const recipient of recipients) {
                if (!isCurrent(version)) return;

                await postData(
                    sourceEndpoint,
                    { tagged_user_id: recipient },
                    signal
                );

                if (!isCurrent(version)) return;

                selected.delete(recipient);
                completed += 1;
            }

        } catch (error) {
            if (!isCurrent(version)) return;
            failure = error.message;

        } finally {
            if (isCurrent(version)) {
                busy = false;

                try {
                    await refreshExisting();

                    if (!isCurrent(version)) return;

                    if (failure) {
                        showNotice(
                            `${completed} request(s) processed. ${failure}`,
                            true
                        );
                    } else {
                        showNotice(
                            `${completed} tag request(s) processed.`
                        );
                    }

                } catch (error) {
                    if (isCurrent(version)) {
                        ready = false;
                        showNotice(
                            "Unable to refresh tags. Reopen this dialog.",
                            true
                        );
                    }
                }

                if (isCurrent(version)) {
                    syncControls();
                }
            }
        }
    }

    async function manageTag(tagId, action) {
        if (busy || !ready) return;

        const message = action === "remove"
            ? "Remove this historical tag?"
            : "Cancel this pending tag request?";

        if (!window.confirm(message)) return;

        const version = generation;
        const signal = controller.signal;

        busy = true;
        syncControls();

        try {
            await postData(
                `/api/memory-tags/${encodeURIComponent(tagId)}/respond`,
                { action },
                signal
            );

            if (!isCurrent(version)) return;

            busy = false;

            await refreshExisting();

            if (!isCurrent(version)) return;

            showNotice(
                action === "remove"
                    ? "Tag removed."
                    : "Tag request cancelled."
            );

        } catch (error) {
            if (isCurrent(version)) {
                showNotice(error.message, true);
            }

        } finally {
            if (isCurrent(version)) {
                busy = false;
                syncControls();
            }
        }
    }

    function resetDialog() {
        generation += 1;

        controller?.abort();
        controller = new AbortController();

        selected.clear();
        existingAccounts.clear();
        renderedFriends.clear();
        renderedTags.clear();

        friendOffset = 0;
        existingOffset = 0;

        busy = false;
        ready = false;
        loadingFriends = false;
        loadingExisting = false;

        friendsList.replaceChildren();
        existingList.replaceChildren();

        moreFriends.hidden = true;
        moreExisting.hidden = true;

        showNotice("");
        syncControls();
    }

    async function openMemoryTagging(
        sourceType,
        sourceId,
        sourceTitle
    ) {
        if (!sourceType || !sourceId) return;

        resetDialog();

        endpoint = (
            "/api/memory-tags/source/" +
            encodeURIComponent(sourceType) + "/" +
            encodeURIComponent(sourceId)
        );

        title.textContent = sourceTitle || "Historical record";

        if (!dialog.open) {
            dialog.showModal();
        }

        const version = generation;

        showNotice("Loading friends and tags...");

        try {
            await Promise.all([
                loadFriends(),
                loadExisting(),
            ]);

            if (!isCurrent(version)) return;

            ready = true;
            showNotice("");
            syncControls();

        } catch (error) {
            if (isCurrent(version)) {
                showNotice(error.message, true);
            }
        }
    }

    function runPageLoad(loader) {
        const version = generation;

        loader().catch(error => {
            if (isCurrent(version)) {
                showNotice(error.message, true);
            }
        });
    }

    moreFriends.addEventListener("click", () => {
        runPageLoad(loadFriends);
    });

    moreExisting.addEventListener("click", () => {
        runPageLoad(loadExisting);
    });

    submit.addEventListener("click", submitTags);

    byId("memoryTagsClose").addEventListener(
        "click",
        () => dialog.close()
    );

    dialog.addEventListener("close", () => {
        if (!dialog.open) {
            resetDialog();
        }
    });

    window.addEventListener("pagehide", () => {
        if (dialog.open) dialog.close();

        generation += 1;
        controller?.abort();
    });

    window.openMemoryTagging = openMemoryTagging;

    document.addEventListener("click", event => {
        const trigger = event.target.closest(
            "[data-tag-memory-type][data-tag-memory-id]"
        );

        if (!trigger) return;

        event.preventDefault();

        openMemoryTagging(
            trigger.dataset.tagMemoryType,
            trigger.dataset.tagMemoryId,
            trigger.dataset.tagMemoryTitle
        );
    });


    // Reuse existing memory action controls.
    // No network requests are made by this integration.

    const ownerMemorySelector =
        "[data-share-memory-type][data-share-memory-id]:not([data-share-memory-type=\"archive_asset\"])";

    function registerMemoryTagButtons(scope) {
        if (!(scope instanceof Element)) return;

        const controls = [];

        if (scope.matches(ownerMemorySelector)) {
            controls.push(scope);
        }

        controls.push(
            ...scope.querySelectorAll(ownerMemorySelector)
        );

        controls.forEach(shareButton => {

            if (!shareButton.parentElement) return;

            let actions = shareButton.parentElement;

            if (!actions.matches(
                ".journal-entry-actions, .memory-owner-actions"
            )) {
                const wrapper = document.createElement("div");

                wrapper.className = "memory-owner-actions";

                shareButton.before(wrapper);
                wrapper.appendChild(shareButton);

                actions = wrapper;
            }

            let tagButton = actions.querySelector(
                ".memory-owner-tag-button"
            );

            if (!tagButton) {

                tagButton = document.createElement("button");

                tagButton.type = "button";

                tagButton.className =
                    "legacy-button memory-owner-tag-button";

                tagButton.textContent = "Tag Friends";

                tagButton.addEventListener("click", event => {
                    event.preventDefault();

                    openMemoryTagging(
                        shareButton.dataset.shareMemoryType,
                        shareButton.dataset.shareMemoryId,
                        shareButton.dataset.shareMemoryTitle
                    );
                });

                actions.appendChild(tagButton);
            }

            const shouldHide = (
                shareButton.hidden ||
                !shareButton.dataset.shareMemoryType ||
                !shareButton.dataset.shareMemoryId
            );

            if (tagButton.hidden !== shouldHide) {
                tagButton.hidden = shouldHide;
            }
        });
    }

    registerMemoryTagButtons(document.body);

    const tagButtonObserver = new MutationObserver(records => {

        for (const record of records) {

            if (record.type === "attributes") {

                if (record.target.matches(ownerMemorySelector)) {
                    registerMemoryTagButtons(record.target);
                }

                continue;
            }

            for (const node of record.addedNodes) {

                if (node instanceof Element) {
                    registerMemoryTagButtons(node);
                }
            }
        }
    });

    tagButtonObserver.observe(document.body, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: [
            "hidden",
            "data-share-memory-type",
            "data-share-memory-id",
            "data-share-memory-title",
        ],
    });

})();
