(() => {
    "use strict";

    const root = document.getElementById("friendsWorld");
    if (!root) return;

    const list = document.getElementById("friendsList");
    const form = document.getElementById("friendsAddForm");
    const notice = document.getElementById("friendsNotice");
    const more = document.getElementById("friendsLoadMore");
    const tabs = root.querySelectorAll("[data-category]");
    const csrf = form.querySelector('[name="_csrf_token"]').value;

    const pageSize = 25;

    let category = "friends";
    let offset = 0;
    let controller = null;
    let generation = 0;
    let mutationBusy = false;

    const emptyMessages = {
        friends: "Your shared story begins here. Add a friend to get started.",
        incoming: "You have no incoming friend requests.",
        outgoing: "You have no pending sent requests."
    };

    function showNotice(message, error = false) {
        notice.textContent = message;
        notice.dataset.error = String(error);
        notice.hidden = false;
    }

    function element(tag, className, content) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (content !== undefined) node.textContent = content;
        return node;
    }

    async function readResponse(response) {
        const type = response.headers.get("content-type") || "";

        if (!type.includes("application/json")) {
            if (response.redirected || response.status === 401) {
                throw new Error("Your session may have expired. Reload Legacy.");
            }

            throw new Error("Unexpected server response. Please try again.");
        }

        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(data.error || "Unable to complete this request.");
        }

        return data;
    }

    async function post(url, values) {
        const body = new URLSearchParams({
            ...values,
            _csrf_token: csrf
        });

        const response = await fetch(url, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Accept": "application/json"
            },
            body
        });

        return readResponse(response);
    }

    function actionButton(label, action, id, secondary = false) {
        const button = element(
            "button",
            "friends-button" + (secondary ? " friends-secondary" : ""),
            label
        );

        button.type = "button";
        button.dataset.action = action;
        button.dataset.friendshipId = id;

        return button;
    }

    function renderPerson(person) {
        const row = element("article", "friends-person");
        const name = person.display_name || "Legacy member";

        const initials = name.trim()
            .split(/\s+/)
            .slice(0, 2)
            .map(word => Array.from(word)[0] || "")
            .join("")
            .toUpperCase();

        const avatar = element(
            "div", "friends-avatar", initials || "L"
        );

        avatar.setAttribute("aria-hidden", "true");

        const info = element("div", "friends-person-info");

        info.append(
            element("div", "friends-person-name", name)
        );

        const descriptions = {
            friends: "Legacy connection",
            incoming: "Wants to connect with you",
            outgoing: "Awaiting response"
        };

        info.append(
            element(
                "div",
                "friends-person-status",
                descriptions[category]
            )
        );

        const actions = element("div", "friends-person-actions");
        const id = person.friendship_id;

        if (category === "incoming") {
            actions.append(
                actionButton("Accept", "accept", id),
                actionButton("Decline", "decline", id, true)
            );
        }

        if (category === "outgoing") {
            actions.append(
                actionButton("Cancel request", "cancel", id, true)
            );
        }

        if (category === "friends") {
            const view = element(
                "button",
                "friends-button",
                "View Legacy"
            );

            view.type = "button";
            view.addEventListener("click", () => {
                const url = root.dataset.profileUrl.replace(
                    "FRIEND_ID",
                    encodeURIComponent(person.user_id)
                );

                window.location.assign(url);
            });

            const message = element(
                "a", "friends-button friends-secondary", "Message"
            );
            const messageUrl = new URL(root.dataset.messageUrl, location.origin);
            messageUrl.searchParams.set("friend", person.user_id);
            message.href = messageUrl.href;

            actions.append(
                view,
                message,
                actionButton("Remove", "remove", id, true)
            );
        }

        const block = actionButton("Block", "block", id, true);
        block.dataset.peerId = person.user_id;
        actions.append(block);

        row.append(avatar, info, actions);

        return row;
    }

    async function loadFriends(reset = true) {
        if (controller) controller.abort();

        controller = new AbortController();

        const currentGeneration = ++generation;
        const requestedOffset = reset ? 0 : offset;

        more.hidden = true;
        more.textContent = "Load more";
        list.setAttribute("aria-busy", "true");

        if (reset) {
            offset = 0;

            list.replaceChildren(
                element("p", "friends-empty", "Loading connections...")
            );
        }

        try {
            const url = new URL(root.dataset.listUrl, location.origin);

            url.searchParams.set("category", category);
            url.searchParams.set("limit", String(pageSize));
            url.searchParams.set("offset", String(requestedOffset));

            const response = await fetch(url, {
                credentials: "same-origin",
                headers: {
                    "Accept": "application/json"
                },
                cache: "no-store",
                signal: controller.signal
            });

            const data = await readResponse(response);

            if (currentGeneration !== generation) return;

            if (reset) list.replaceChildren();

            const fragment = document.createDocumentFragment();

            for (const person of data.items) {
                fragment.append(renderPerson(person));
            }

            list.append(fragment);

            if (reset && data.items.length === 0) {
                list.append(
                    element("p", "friends-empty", emptyMessages[category])
                );
            }

            offset = requestedOffset + data.items.length;
            more.hidden = !data.has_more;

        } catch (error) {
            if (error.name === "AbortError") return;
            if (currentGeneration !== generation) return;

            if (reset) {
                list.replaceChildren(
                    element("p", "friends-empty", "Unable to load connections.")
                );
            }

            showNotice(error.message, true);
            more.textContent = "Retry";
            more.hidden = false;

        } finally {
            if (currentGeneration === generation) {
                list.removeAttribute("aria-busy");
            }
        }
    }

    function selectCategory(nextCategory) {
        category = nextCategory;

        for (const tab of tabs) {
            tab.setAttribute(
                "aria-pressed",
                String(tab.dataset.category === category)
            );
        }

        loadFriends(true);
    }

    for (const tab of tabs) {
        tab.addEventListener("click", () => {
            selectCategory(tab.dataset.category);
        });
    }

    more.addEventListener("click", () => {
        loadFriends(offset === 0);
    });

    form.addEventListener("submit", async event => {
        event.preventDefault();

        if (mutationBusy) return;

        const email = form.elements.email.value.trim();
        const button = form.querySelector('button[type="submit"]');

        mutationBusy = true;
        button.disabled = true;

        try {
            await post(root.dataset.requestUrl, { email });

            form.reset();
            showNotice("Friend request sent.");
            window.dispatchEvent(new Event("legacy:friends-changed"));
            selectCategory("outgoing");

        } catch (error) {
            showNotice(error.message, true);

        } finally {
            mutationBusy = false;
            button.disabled = false;
        }
    });

    list.addEventListener("click", async event => {
        const button = event.target.closest("[data-action]");

        if (!button || mutationBusy) return;

        const action = button.dataset.action;

        if (action === "remove") {
            if (!window.confirm("Remove this Legacy connection?")) return;
        }

        if (action === "block" && !window.confirm(
            "Block this user? Messaging and friendship will stop in both directions. Shared access and photo tags will be revoked. Existing messages will be kept."
        )) return;

        mutationBusy = true;
        button.disabled = true;

        const messages = {
            accept: "Friend request accepted.",
            decline: "Friend request declined.",
            cancel: "Friend request cancelled.",
            remove: "Friend removed.",
            block: "User blocked. Manage blocked users in Settings."
        };

        try {
            if (action === "block") {
                await post(root.dataset.blockUrl, { peer_id: button.dataset.peerId });
            } else {
                await post(root.dataset.respondUrl, {
                    friendship_id: button.dataset.friendshipId,
                    action
                });
            }

            showNotice(messages[action]);
            window.dispatchEvent(new Event("legacy:friends-changed"));

            await loadFriends(true);

        } catch (error) {
            showNotice(error.message, true);

        } finally {
            mutationBusy = false;
            button.disabled = false;
        }
    });

    const requestedCategory = new URLSearchParams(window.location.search).get("category");
    selectCategory(["friends", "incoming", "outgoing"].includes(requestedCategory)
        ? requestedCategory : "friends");

})();
