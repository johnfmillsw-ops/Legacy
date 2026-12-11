(() => {
    "use strict";

    const root = document.getElementById("friendsTagsWorld");

    if (!root) return;

    const byId = id => document.getElementById(id);

    const toggle = byId("friendsTagsToggle");
    const content = byId("friendsTagsContent");
    const notice = byId("friendsTagsNotice");
    const list = byId("friendsTagsList");
    const more = byId("friendsTagsMore");

    const tabs = Array.from(
        root.querySelectorAll("[data-tag-category]")
    );

    const pageSize = 25;

    let category = "incoming";
    let offset = 0;
    let generation = 0;
    let controller = null;
    let loading = false;
    let busy = false;
    let hasMore = false;

    const rendered = new Set();

    const sourceLabels = {
        journal: "Journal",
        journal_entry: "Journal entry",
        structured_memory: "Memory",
        knowledge_entry: "Personal knowledge",
        knowledge_document: "Historical document",
        voice_journal: "Voice journal",
        archive_asset: "Photograph",
    };

    const emptyMessages = {
        incoming: "No incoming tag requests.",
        outgoing: "No pending tag requests sent.",
        accepted: "You have no accepted historical tags.",
        owned: "No accepted tags on your historical records.",
    };

    function csrfToken() {
        return document.querySelector(
            'meta[name="guidance-csrf-token"]'
        )?.content || "";
    }

    function isCurrent(version) {
        return generation === version && !content.hidden;
    }

    function showNotice(message, error = false) {
        notice.textContent = message;
        notice.dataset.error = String(error);
        notice.hidden = !message;
    }

    function syncControls() {
        more.hidden = !hasMore;
        more.disabled = loading || busy;

        tabs.forEach(tab => {
            tab.disabled = busy;

            tab.setAttribute(
                "aria-pressed",
                String(tab.dataset.tagCategory === category)
            );
        });

        list.querySelectorAll("button").forEach(button => {
            button.disabled = loading || busy;
        });
    }

    function element(tag, className, value) {
        const node = document.createElement(tag);

        node.className = className;

        if (value !== undefined) {
            node.textContent = value;
        }

        return node;
    }

    function formatDate(value) {
        if (!value) return "";

        const text = String(value);

        if (/^\d{4}$/.test(text)) return text;

        if (/^\d{4}-\d{2}$/.test(text)) {
            const date = new Date(text + "-01T12:00:00");

            if (!Number.isNaN(date.getTime())) {
                return date.toLocaleDateString(undefined, {
                    year: "numeric",
                    month: "long",
                });
            }

            return text;
        }

        const date = new Date(
            /^\d{4}-\d{2}-\d{2}$/.test(text)
                ? text + "T12:00:00"
                : text
        );

        if (Number.isNaN(date.getTime())) {
            return text;
        }

        return date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "long",
            day: "numeric",
        });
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

    function actionButton(tagId, action, label, secondary) {
        const button = element(
            "button",
            "friends-button" +
                (secondary ? " friends-secondary" : ""),
            label
        );

        button.type = "button";

        button.addEventListener("click", () => {
            respondToTag(tagId, action);
        });

        return button;
    }

    function renderTag(tag) {
        if (!tag.tag_id || rendered.has(tag.tag_id)) return;

        rendered.add(tag.tag_id);

        const card = element("article", "friends-tag-card");
        const details = element("div", "friends-tag-details");
        const actions = element("div", "friends-tag-actions");

        const type = element(
            "span",
            "friends-tag-type",
            sourceLabels[tag.source_type] || "Historical record"
        );

        const title = element(
            "h3",
            "friends-tag-title",
            tag.title || "Untitled record"
        );

        const received = (
            category === "incoming" ||
            category === "accepted"
        );

        const personName = received
            ? tag.owner_name
            : tag.tagged_name;

        const person = element(
            "span",
            "friends-tag-person",
            (received ? "Tagged by " : "Tagged person: ") +
                (personName || "Legacy member")
        );

        details.append(type, title, person);

        const historicalDate = formatDate(
            tag.event_date || tag.recorded_date
        );

        if (historicalDate) {
            details.appendChild(
                element(
                    "span",
                    "friends-tag-date",
                    (tag.event_date
                        ? "Historical date: "
                        : "Recorded: ") + historicalDate
                )
            );
        }

        const requestDate = formatDate(tag.created_utc);

        if (requestDate) {
            details.appendChild(
                element(
                    "span",
                    "friends-tag-date",
                    "Tag requested: " + requestDate
                )
            );
        }

        const status = element(
            "span",
            "friends-tag-status",
            tag.status === "accepted"
                ? "Accepted"
                : "Pending acceptance"
        );

        status.dataset.status = tag.status;

        details.appendChild(status);

        if (category === "incoming") {
            actions.append(
                actionButton(
                    tag.tag_id, "accept", "Accept", false
                ),
                actionButton(
                    tag.tag_id, "decline", "Decline", true
                )
            );

        } else if (category === "outgoing") {
            actions.appendChild(
                actionButton(
                    tag.tag_id, "cancel", "Cancel", true
                )
            );

        } else {
            actions.appendChild(
                actionButton(
                    tag.tag_id, "remove", "Remove tag", true
                )
            );
        }

        if (
            tag.source_type === "archive_asset" &&
            (
                category === "incoming" ||
                category === "accepted"
            )
        ) {
            const preview = element(
                "div",
                "friends-tag-photo-preview"
            );

            const image = element(
                "img",
                "friends-tag-photo"
            );

            image.alt = tag.title || "Tagged photograph";
            image.loading = "lazy";
            image.decoding = "async";

            const assetId = encodeURIComponent(
                tag.source_id
            );

            if (category === "incoming") {
                image.src =
                    "/archive/tagged-photos/pending/" +
                    encodeURIComponent(tag.tag_id) +
                    "/thumbnail";

                preview.appendChild(image);

            } else {
                const link = element(
                    "a",
                    "friends-tag-photo-link"
                );

                link.href =
                    "/archive/tagged-photos/" + assetId;

                link.setAttribute(
                    "aria-label",
                    "Open tagged photograph"
                );

                image.src =
                    "/archive/tagged-photos/" +
                    assetId + "/thumbnail";

                link.appendChild(image);
                preview.appendChild(link);

                const openPhoto = element(
                    "a",
                    "friends-button friends-secondary",
                    "View photograph"
                );

                openPhoto.href = link.href;

                actions.prepend(openPhoto);
            }

            image.addEventListener(
                "error",
                () => {
                    preview.replaceChildren(
                        element(
                            "span",
                            "friends-tag-photo-unavailable",
                            "Photograph unavailable"
                        )
                    );
                },
                { once: true }
            );

            card.classList.add(
                "friends-tag-card-with-photo"
            );

            card.appendChild(preview);
        }

        card.append(details, actions);

        list.appendChild(card);
    }

    function resetRequests() {
        generation += 1;

        controller?.abort();
        controller = new AbortController();

        offset = 0;
        loading = false;
        busy = false;
        hasMore = false;

        rendered.clear();
        list.replaceChildren();

        showNotice("");
        syncControls();
    }

    async function loadTags(reset = false) {
        if (content.hidden || busy) return;

        if (reset) {
            resetRequests();
        }

        if (loading) return;

        const version = generation;
        const signal = controller.signal;

        loading = true;
        syncControls();

        showNotice("Loading historical tags...");

        try {
            const data = await requestData(
                "/api/memory-tags/?" +
                new URLSearchParams({
                    category,
                    limit: String(pageSize),
                    offset: String(offset),
                }),
                { signal }
            );

            if (!isCurrent(version)) return;

            const items = data.items || [];

            list.querySelectorAll(
                ".friends-tags-empty"
            ).forEach(node => node.remove());

            items.forEach(renderTag);

            offset = data.next_offset ??
                (offset + items.length);

            hasMore = Boolean(data.has_more);

            if (rendered.size === 0) {
                list.appendChild(
                    element(
                        "div",
                        "friends-tags-empty",
                        hasMore
                            ? "Load more to see available tags."
                            : emptyMessages[category]
                    )
                );
            }

            showNotice("");

        } catch (error) {
            if (isCurrent(version)) {
                showNotice(error.message, true);
            }

        } finally {
            if (isCurrent(version)) {
                loading = false;
                syncControls();
            }
        }
    }

    async function respondToTag(tagId, action) {
        if (busy || loading || content.hidden) return;

        const confirmations = {
            decline: "Decline this historical tag?",
            cancel: "Cancel this tag request?",
            remove: "Remove this historical association?",
        };

        if (
            confirmations[action] &&
            !window.confirm(confirmations[action])
        ) {
            return;
        }

        const version = generation;
        const signal = controller.signal;

        busy = true;
        syncControls();

        showNotice("Updating historical tag...");

        try {
            await requestData(
                "/api/memory-tags/" +
                encodeURIComponent(tagId) +
                "/respond",
                {
                    method: "POST",
                    signal,
                    body: new URLSearchParams({
                        action,
                        _csrf_token: csrfToken(),
                    }),
                }
            );

            if (!isCurrent(version)) return;

            busy = false;

            window.dispatchEvent(
                new Event("legacy:tags-changed")
            );

            await loadTags(true);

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

    toggle.addEventListener("click", () => {
        if (busy) return;

        const opening = content.hidden;

        content.hidden = !opening;

        toggle.setAttribute(
            "aria-expanded",
            String(opening)
        );

        toggle.textContent = opening
            ? "Hide historical tags"
            : "Manage historical tags";

        if (opening) {
            loadTags(true);
        } else {
            resetRequests();
        }
    });

    tabs.forEach(tab => {
        tab.addEventListener("click", () => {
            if (busy) return;

            category = tab.dataset.tagCategory;

            loadTags(true);
        });
    });

    more.addEventListener("click", () => {
        if (hasMore) loadTags();
    });

    window.addEventListener("pagehide", () => {
        generation += 1;
        controller?.abort();
    });

    window.addEventListener("pageshow", event => {
        if (event.persisted && !content.hidden) {
            busy = false;
            loadTags(true);
        }
    });

    syncControls();

    const requestedCategory = new URLSearchParams(
        window.location.search
    ).get("tags");

    if (requestedCategory === "incoming") {
        category = "incoming";

        if (content.hidden) {
            toggle.click();
        }

        root.scrollIntoView({
            behavior: "smooth",
            block: "start",
        });
    }

})();
