(() => {
    "use strict";

    const dialog = document.getElementById(
        "memoryPerspectivesDialog"
    );

    if (!dialog) return;

    const byId = id => document.getElementById(id);

    const title = byId("memoryPerspectivesTitle");
    const author = byId("memoryPerspectivesAuthor");
    const notice = byId("memoryPerspectivesNotice");
    const list = byId("memoryPerspectivesList");
    const more = byId("memoryPerspectivesMore");
    const close = byId("memoryPerspectivesClose");

    const form = byId("memoryPerspectiveForm");
    const content = byId("memoryPerspectiveContent");
    const count = byId("memoryPerspectiveCount");
    const submit = byId("memoryPerspectiveSubmit");
    const cancelEdit = byId("memoryPerspectiveCancelEdit");

    const baseUrl = "/api/memory-perspectives";
    const pageSize = 25;

    let context = null;
    let offset = 0;
    let generation = 0;
    let controller = null;
    let loading = false;
    let busy = false;
    let authorized = false;
    let hasMore = false;
    let editingId = null;

    const renderedIds = new Set();

    function node(tag, value, className) {
        const element = document.createElement(tag);

        if (value != null) {
            element.textContent = value;
        }

        if (className) {
            element.className = className;
        }

        return element;
    }

    function button(label, callback) {
        const element = node(
            "button",
            label,
            "perspective-secondary"
        );

        element.type = "button";
        element.addEventListener("click", callback);

        return element;
    }

    function message(value = "") {
        notice.textContent = value;
    }

    function formatDate(value) {
        if (!value) return "";

        const date = new Date(value);

        if (Number.isNaN(date.getTime())) {
            return String(value);
        }

        return date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "long",
            day: "numeric"
        });
    }

    function updateCount() {
        count.textContent =
            content.value.length.toLocaleString() +
            " / 20,000";
    }

    function syncControls() {
        const locked = busy || loading;

        close.disabled = busy;
        more.disabled = locked;
        content.disabled = locked;
        cancelEdit.disabled = locked;

        submit.disabled =
            locked ||
            !authorized ||
            !content.value.trim();

        form.hidden =
            !authorized ||
            !(context?.mode === "shared" || editingId);

        more.hidden = !hasMore;

        list.querySelectorAll("button").forEach(element => {
            element.disabled = locked;
        });
    }

    function resetEditor() {
        editingId = null;
        content.value = "";

        submit.textContent = "Add perspective";
        cancelEdit.hidden = true;

        updateCount();
        syncControls();
    }

    function csrfToken() {
        return document.querySelector(
            'meta[name="guidance-csrf-token"]'
        )?.content || "";
    }

    async function requestData(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });

        let result;

        try {
            result = await response.json();
        } catch {
            throw new Error(
                "Unable to complete the perspective request."
            );
        }

        if (!response.ok || !result.success) {
            throw new Error(
                result.error ||
                "Perspective request failed."
            );
        }

        return result;
    }

    function postData(url, fields = {}) {
        const token = csrfToken();

        if (!token) {
            throw new Error(
                "Session verification unavailable. Refresh Legacy."
            );
        }

        return requestData(url, {
            method: "POST",
            body: new URLSearchParams({
                ...fields,
                _csrf_token: token
            })
        });
    }

    function retrievalUrl() {
        if (context.mode === "shared") {
            return baseUrl + "/shared/" +
                encodeURIComponent(context.friendId) +
                "/" +
                encodeURIComponent(context.shareId);
        }

        return baseUrl + "/source/" +
            encodeURIComponent(context.sourceType) +
            "/" +
            encodeURIComponent(context.sourceId);
    }

    function beginEdit(item) {
        if (busy || loading || !authorized) return;

        editingId = item.id;

        content.value = item.content || "";

        submit.textContent = "Save changes";
        cancelEdit.hidden = false;

        message("");
        updateCount();
        syncControls();

        content.focus();
        content.scrollIntoView({
            block: "nearest"
        });
    }

    function renderPerspective(item) {
        if (!item.id || renderedIds.has(item.id)) {
            return;
        }

        renderedIds.add(item.id);

        const card = node(
            "article",
            null,
            "perspective-card"
        );

        const name = node(
            "div",
            item.author || "Legacy member",
            "perspective-author"
        );

        let dateText =
            "Contributed " + formatDate(item.created_utc);

        if (
            item.updated_utc &&
            item.updated_utc !== item.created_utc
        ) {
            dateText +=
                " · Edited " + formatDate(item.updated_utc);
        }

        const date = node(
            "div",
            dateText,
            "perspective-meta"
        );

        const writing = node(
            "p",
            item.content || "",
            "perspective-content"
        );

        card.append(name, date, writing);

        const actions = node(
            "div",
            null,
            "perspective-actions"
        );

        if (item.can_edit) {
            actions.append(
                button("Edit", () => beginEdit(item))
            );
        }

        if (item.can_delete) {
            actions.append(
                button("Delete", () => removeItem(item))
            );
        }

        if (actions.childElementCount) {
            card.append(actions);
        }

        list.append(card);
    }

    async function loadPerspectives(reset = false) {
        if (!context || (loading && !reset)) return;

        if (controller) controller.abort();

        controller = new AbortController();

        const version = ++generation;

        loading = true;

        if (reset) {
            authorized = false;
            offset = 0;
            hasMore = false;
            renderedIds.clear();
            list.replaceChildren();
        }

        message("Loading perspectives...");
        syncControls();

        try {
            const result = await requestData(
                retrievalUrl() +
                "?limit=" + pageSize +
                "&offset=" + offset,
                {
                    signal: controller.signal
                }
            );

            if (version !== generation) return;

            authorized = true;

            const items = Array.isArray(result.items)
                ? result.items
                : [];

            items.forEach(renderPerspective);

            const nextOffset = Number(result.next_offset);

            hasMore =
                Boolean(result.has_more) &&
                Number.isInteger(nextOffset) &&
                nextOffset > offset;

            if (
                Number.isInteger(nextOffset) &&
                nextOffset >= offset
            ) {
                offset = nextOffset;
            }

            more.textContent = "Load more perspectives";

            message(
                renderedIds.size
                    ? ""
                    : "No perspectives have been contributed yet."
            );

        } catch (error) {
            if (version !== generation) return;
            if (error.name === "AbortError") return;

            authorized = false;
            list.replaceChildren();
            renderedIds.clear();
            offset = 0;

            message(error.message);

            hasMore = true;
            more.textContent = "Retry";

        } finally {
            if (version === generation) {
                loading = false;
                syncControls();
            }
        }
    }

    async function removeItem(item) {
        if (busy || loading || !authorized) return;

        if (!window.confirm(
            "Delete your perspective? This will not change the original memory."
        )) {
            return;
        }

        busy = true;
        syncControls();

        try {
            await postData(
                baseUrl + "/" +
                encodeURIComponent(item.id) +
                "/delete"
            );

            if (editingId === item.id) {
                resetEditor();
            }

            await loadPerspectives(true);

            if (authorized) {
                message("Your perspective was deleted.");
            }

        } catch (error) {
            message(error.message);

        } finally {
            busy = false;
            syncControls();
        }
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();

        if (
            busy ||
            loading ||
            !authorized ||
            !context
        ) {
            return;
        }

        const writing = content.value.trim();

        if (!writing) return;

        if (writing.length > 20000) {
            message("Perspective exceeds 20,000 characters.");
            return;
        }

        const wasEditing = Boolean(editingId);

        let url;

        if (wasEditing) {
            url = baseUrl + "/" +
                encodeURIComponent(editingId) +
                "/edit";
        } else if (context.mode === "shared") {
            url = baseUrl + "/shared/" +
                encodeURIComponent(context.shareId) +
                "/add";
        } else {
            return;
        }

        busy = true;
        syncControls();

        try {
            await postData(url, {
                content: writing
            });

            resetEditor();

            await loadPerspectives(true);

            if (authorized) {
                message(
                    wasEditing
                        ? "Your perspective was updated."
                        : "Your perspective was preserved."
                );
            }

        } catch (error) {
            message(error.message);

        } finally {
            busy = false;
            syncControls();
        }
    });

    content.addEventListener("input", () => {
        updateCount();
        syncControls();
    });

    cancelEdit.addEventListener("click", resetEditor);

    more.addEventListener("click", () => {
        loadPerspectives(false);
    });

    close.addEventListener("click", () => {
        if (!busy) dialog.close();
    });

    dialog.addEventListener("cancel", event => {
        if (busy) event.preventDefault();
    });

    dialog.addEventListener("close", () => {
        if (controller) controller.abort();

        generation++;

        context = null;
        loading = false;
        authorized = false;
        hasMore = false;
        offset = 0;

        renderedIds.clear();
        list.replaceChildren();

        title.textContent = "";
        author.textContent = "";

        resetEditor();
        message("");
    });

    window.openMemoryPerspectives = options => {
        if (busy || !options || dialog.open) return;

        const mode = options.mode;

        if (mode === "shared") {
            if (!options.friendId || !options.shareId) {
                return;
            }
        } else if (mode === "owner") {
            if (!options.sourceType || !options.sourceId) {
                return;
            }
        } else {
            return;
        }

        context = { ...options };

        authorized = false;
        hasMore = false;

        title.textContent =
            options.title || "Preserved memory";

        author.textContent = options.author
            ? "Originally preserved by " + options.author
            : "Original historical record";

        resetEditor();

        dialog.showModal();

        loadPerspectives(true);
    };

    document.addEventListener("click", event => {
        const trigger = event.target.closest(
            "[data-perspective-mode]"
        );

        if (!trigger) return;

        window.openMemoryPerspectives({
            mode: trigger.dataset.perspectiveMode,
            sourceType: trigger.dataset.perspectiveSourceType,
            sourceId: trigger.dataset.perspectiveSourceId,
            friendId: trigger.dataset.perspectiveFriendId,
            shareId: trigger.dataset.perspectiveShareId,
            title: trigger.dataset.perspectiveTitle,
            author: trigger.dataset.perspectiveAuthor
        });
    });


    // Reuse existing memory-sharing source references.

    const ownerShareSelector =
        "[data-share-memory-type][data-share-memory-id]";

    function registerOwnerPerspectiveButtons(scope) {
        if (!scope) return;

        const triggers = [];

        if (
            scope instanceof Element &&
            scope.matches(ownerShareSelector)
        ) {
            triggers.push(scope);
        }

        if (scope.querySelectorAll) {
            triggers.push(
                ...scope.querySelectorAll(ownerShareSelector)
            );
        }

        triggers.forEach(trigger => {
            if (!trigger.isConnected) return;

            let actions = trigger.parentElement;

            if (
                !actions.classList.contains("journal-entry-actions") &&
                !actions.classList.contains("memory-owner-actions")
            ) {
                const wrapper = node(
                    "div",
                    null,
                    "memory-owner-actions"
                );

                trigger.before(wrapper);
                wrapper.append(trigger);

                actions = wrapper;
            }

            let perspectiveButton = Array.from(
                actions.children
            ).find(element =>
                element.classList.contains(
                    "memory-owner-perspective-button"
                )
            );

            if (!perspectiveButton) {
                perspectiveButton = node(
                    "button",
                    "Perspectives",
                    "memory-owner-perspective-button"
                );

                perspectiveButton.type = "button";

                trigger.after(perspectiveButton);

                perspectiveButton.addEventListener(
                    "click",
                    () => {
                        if (
                            trigger.hidden ||
                            !trigger.dataset.shareMemoryType ||
                            !trigger.dataset.shareMemoryId
                        ) {
                            return;
                        }

                        window.openMemoryPerspectives({
                            mode: "owner",
                            sourceType:
                                trigger.dataset.shareMemoryType,
                            sourceId:
                                trigger.dataset.shareMemoryId,
                            title:
                                trigger.dataset.shareMemoryTitle ||
                                "Preserved memory"
                        });
                    }
                );
            }

            perspectiveButton.hidden = trigger.hidden;
        });
    }

    // Process existing controls once.

    registerOwnerPerspectiveButtons(document);

    // Support dynamically rendered memory readers.
    // This observes DOM changes only; it makes no API requests.

    const ownerPerspectiveObserver = new MutationObserver(
        mutations => {
            const scopes = new Set();

            mutations.forEach(mutation => {
                if (mutation.type === "attributes") {
                    if (
                        mutation.target.matches(ownerShareSelector)
                    ) {
                        scopes.add(mutation.target);
                    }

                    return;
                }

                mutation.addedNodes.forEach(added => {
                    if (!(added instanceof Element)) return;

                    if (
                        added.matches(ownerShareSelector) ||
                        added.querySelector(ownerShareSelector)
                    ) {
                        scopes.add(added);
                    }
                });
            });

            scopes.forEach(registerOwnerPerspectiveButtons);
        }
    );

    ownerPerspectiveObserver.observe(document.body, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: [
            "hidden",
            "data-share-memory-type",
            "data-share-memory-id",
            "data-share-memory-title"
        ]
    });

})();
