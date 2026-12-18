(() => {
    "use strict";
    const root = document.getElementById("privateMessaging");
    if (!root) return;
    const $ = id => document.getElementById(id);
    const ui = {
        shell: $("pmShell"), inboxPanel: $("pmInboxPanel"), friendPanel: $("pmFriendPanel"),
        inboxList: $("pmInboxList"), inboxStatus: $("pmInboxStatus"), moreInbox: $("pmMoreInbox"),
        filter: $("pmFilter"), friendList: $("pmFriendList"), friendStatus: $("pmFriendStatus"),
        moreFriends: $("pmMoreFriends"), friendFilter: $("pmFriendFilter"),
        compose: $("pmCompose"), refreshInbox: $("pmRefreshInbox"),
        placeholder: $("pmPlaceholder"), threadHeading: $("pmThreadHeading"),
        avatar: $("pmThreadAvatar"), name: $("pmThreadName"), subtitle: $("pmThreadSubtitle"),
        threadStatus: $("pmThreadStatus"), scroll: $("pmScroll"), older: $("pmOlder"),
        empty: $("pmEmptyThread"), messages: $("pmMessageList"), jump: $("pmJump"),
        composer: $("pmComposer"), draft: $("pmDraft"), send: $("pmSend"),
        readonly: $("pmReadOnly"), refreshThread: $("pmRefreshThread"),
        menu: $("pmThreadMenu"), block: $("pmBlockUser")
    };
    const csrf = ui.composer.querySelector("[name='_csrf_token']").value;
    const ownId = root.dataset.userId;
    const pageSize = 30;
    const friendPageSize = 25;
    const threadDelay = 8000;
    const inboxDelay = 15000;
    let inbox = [], inboxOffset = 0, inboxMore = false, inboxBusy = false, inboxChecked = 0;
    let friends = [], friendOffset = 0, friendMore = false, friendBusy = false;
    let choosing = false, opening = false, sending = false, active = null, timer = null, paused = false;
    const drafts = new Map();

    function element(tag, className, value) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (value !== undefined) node.textContent = String(value);
        return node;
    }

    function status(node, message = "", error = false) {
        node.textContent = message;
        node.dataset.error = String(error);
        node.hidden = !message;
    }

    function endpoint(template, id, params = {}) {
        const url = new URL(id ? template.replace("THREAD_ID", encodeURIComponent(id)) : template, location.origin);
        for (const [key, value] of Object.entries(params)) url.searchParams.set(key, String(value));
        return url;
    }

    async function api(url, values) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 15000);
        try {
            const options = {credentials: "same-origin", cache: "no-store", signal: controller.signal,
                headers: {Accept: "application/json"}};
            if (values) {
                options.method = "POST";
                options.body = new URLSearchParams({...values, _csrf_token: csrf});
            }
            const response = await fetch(url, options);
            if (response.redirected || response.status === 401)
                throw new Error("Session expired. Reload Legacy.");
            if (!(response.headers.get("content-type") || "").includes("application/json"))
                throw new Error(response.status === 403 ? "Session verification failed. Reload Legacy." : "Messaging is temporarily unavailable.");
            const data = await response.json();
            if (!response.ok || !data.success)
                throw new Error(data.error || "Unable to complete the request.");
            return data;
        } catch (error) {
            if (error.name === "AbortError") throw new Error("Connection timed out. Try again.");
            if (error instanceof TypeError) throw new Error("Connection unavailable. Try again.");
            throw error;
        } finally {
            clearTimeout(timeout);
        }
    }

    function initials(name) {
        return String(name || "Legacy member").trim().split(/\s+/).slice(0, 2)
            .map(word => Array.from(word)[0] || "").join("").toUpperCase() || "L";
    }

    function timeLabel(value, withDate = false) {
        const date = new Date(value);
        if (!Number.isFinite(date.getTime())) return "";
        const sameDay = date.toDateString() === new Date().toDateString();
        if (!withDate && !sameDay) return date.toLocaleDateString(undefined, {month: "short", day: "numeric"});
        return date.toLocaleString(undefined, {...(!sameDay ? {month: "short", day: "numeric"} : {}), hour: "numeric", minute: "2-digit"});
    }

    function notifyHeader() {
        window.dispatchEvent(new Event("legacy:messages-changed"));
    }

    function preserveFocus(list, id) {
        if (!id) return;
        const node = [...list.querySelectorAll("[data-thread-id]")].find(b => b.dataset.threadId === id);
        if (node) node.focus({preventScroll: true});
    }

    function renderInbox() {
        const focusedId = ui.inboxList.contains(document.activeElement) ? document.activeElement.dataset.threadId : null;
        const filter = ui.filter.value.trim().toLocaleLowerCase();
        const matching = inbox.filter(item => String(item.display_name || "").toLocaleLowerCase().includes(filter));
        const fragment = document.createDocumentFragment();
        for (const item of matching) {
            const name = item.display_name || "Legacy member";
            const row = element("button", "pm-conversation" + (item.unread ? " pm-unread" : ""));
            row.type = "button";
            row.dataset.threadId = item.id;
            if (active && active.id === item.id) row.setAttribute("aria-current", "true");
            row.setAttribute("aria-label", name + (item.unread ? ", unread messages" : ""));
            const avatar = element("span", "pm-avatar", initials(name));
            avatar.setAttribute("aria-hidden", "true");
            const copy = element("span", "pm-conversation-copy");
            const top = element("span", "pm-conversation-top");
            top.append(element("span", "pm-conversation-name", name),
                element("span", "pm-conversation-time", timeLabel(item.last_message_utc)));
            const preview = element("span", "pm-conversation-preview");
            preview.append(element("span", "", (item.last_sender_id === ownId ? "You: " : "") + (item.preview || "")));
            if (item.unread) {
                const dot = element("span", "pm-unread-dot");
                dot.setAttribute("aria-hidden", "true");
                preview.append(dot);
            }
            copy.append(top, preview);
            row.append(avatar, copy);
            row.addEventListener("click", () => { if (!opening) openThread(item.id, name); });
            fragment.append(row);
        }
        ui.inboxList.replaceChildren(fragment);
        preserveFocus(ui.inboxList, focusedId);
        ui.moreInbox.hidden = !inboxMore;
        if (!matching.length && !inboxBusy) {
            status(ui.inboxStatus, filter ? "No matching conversations in this list." : "No conversations yet.");
        } else if (!inboxBusy) status(ui.inboxStatus);
    }

    async function loadInbox(reset = true, quiet = false) {
        if (inboxBusy || (quiet && inboxOffset > pageSize)) return;
        inboxBusy = true;
        const offset = reset ? 0 : inboxOffset;
        const oldUnread = inbox.some(item => item.unread);
        ui.refreshInbox.disabled = true;
        ui.moreInbox.disabled = true;
        if (!quiet && !inbox.length) status(ui.inboxStatus, "Loading conversations…");
        try {
            const data = await api(endpoint(root.dataset.inboxUrl, null, {limit: pageSize, offset}));
            const next = reset ? data.items : [...inbox, ...data.items];
            inbox = [...new Map(next.map(item => [item.id, item])).values()];
            if (active) {
                for (const item of inbox) {
                    if (item.id === active.id && item.last_seq <= active.readSeq) item.unread = false;
                }
            }
            inboxOffset = offset + data.items.length;
            inboxMore = data.has_more;
            inboxChecked = Date.now();
            inboxBusy = false;
            renderInbox();
            if (oldUnread !== inbox.some(item => item.unread)) notifyHeader();
        } catch (error) {
            if (!quiet || !inbox.length) status(ui.inboxStatus, error.message, true);
        } finally {
            inboxBusy = false;
            ui.refreshInbox.disabled = false;
            ui.moreInbox.disabled = false;
        }
    }

    function renderFriends() {
        const query = ui.friendFilter.value.trim().toLocaleLowerCase();
        const matching = friends.filter(item => String(item.display_name || "").toLocaleLowerCase().includes(query));
        const fragment = document.createDocumentFragment();
        for (const item of matching) {
            const name = item.display_name || "Legacy member";
            const button = element("button", "pm-conversation");
            button.type = "button";
            const avatar = element("span", "pm-avatar", initials(name));
            avatar.setAttribute("aria-hidden", "true");
            const label = element("span", "pm-conversation-copy");
            label.append(element("span", "pm-conversation-name", name));
            button.append(avatar, label);
            button.addEventListener("click", () => openFriend(item.user_id, name));
            fragment.append(button);
        }
        ui.friendList.replaceChildren(fragment);
        ui.moreFriends.hidden = !friendMore;
        status(ui.friendStatus, matching.length ? "" : query ? "No matching friends in this list." : "No accepted friends yet.");
    }

    async function loadFriends(reset = true) {
        if (friendBusy) return;
        friendBusy = true;
        const offset = reset ? 0 : friendOffset;
        ui.moreFriends.disabled = true;
        if (!friends.length) status(ui.friendStatus, "Loading friends…");
        try {
            const data = await api(endpoint(root.dataset.friendsUrl, null,
                {category: "friends", limit: friendPageSize, offset}));
            if (!choosing) return;
            friends = [...new Map((reset ? data.items : [...friends, ...data.items]).map(item => [item.user_id, item])).values()];
            friendOffset = offset + data.items.length;
            friendMore = data.has_more;
            renderFriends();
        } catch (error) {
            if (choosing) status(ui.friendStatus, error.message, true);
        } finally {
            friendBusy = false;
            ui.moreFriends.disabled = false;
        }
    }

    function closePicker() {
        choosing = false;
        ui.friendPanel.hidden = true;
        ui.inboxPanel.hidden = false;
    }

    function startCompose() {
        if (sending || opening) return;
        choosing = true;
        ui.shell.dataset.view = "inbox";
        ui.inboxPanel.hidden = true;
        ui.friendPanel.hidden = false;
        ui.friendFilter.value = "";
        friends = [];
        friendOffset = 0;
        friendMore = false;
        ui.friendList.replaceChildren();
        ui.moreFriends.hidden = true;
        loadFriends();
        ui.friendFilter.focus({preventScroll: true});
    }

    function saveDraft() {
        if (!active) return;
        const body = ui.draft.value;
        const previous = drafts.get(active.id);
        if (!body.trim()) drafts.delete(active.id);
        else drafts.set(active.id, {body, token: previous && previous.body === body ? previous.token : null});
        if (drafts.size > 20) drafts.delete(drafts.keys().next().value);
    }

    function writeUrl(id) {
        const next = endpoint(root.dataset.pageUrl);
        if (id) next.searchParams.set("thread", id);
        history.replaceState(null, "", next);
    }

    function setControls(state) {
        if (active !== state) return;
        const allowed = state.loaded && state.canSend && !state.blocking;
        ui.menu.hidden = !state.loaded;
        ui.block.disabled = !!state.blockedByMe || !!state.blocking || sending;
        ui.block.textContent = state.blockedByMe ? "User blocked" : "Block user";
        ui.composer.hidden = !allowed;
        ui.readonly.hidden = !state.loaded || allowed;
        ui.draft.disabled = sending || !allowed;
        ui.send.disabled = sending || !allowed || !ui.draft.value.trim();
        ui.subtitle.textContent = state.blockedByMe ? "Blocked user" : state.loaded && !state.canSend ? "History only" : "Private conversation";
    }

    function nearBottom() {
        return ui.scroll.scrollHeight - ui.scroll.scrollTop - ui.scroll.clientHeight <= 90;
    }

    function bottom() {
        ui.scroll.scrollTop = ui.scroll.scrollHeight;
        ui.jump.hidden = true;
    }

    function messageNode(message) {
        const own = message.sender_id === ownId;
        const article = element("article", "pm-message" + (own ? " pm-own" : ""));
        article.dataset.seq = String(message.seq);
        const body = element("div", "pm-message-body", message.body);
        const timestamp = element("time", "pm-message-time", timeLabel(message.created_utc, true));
        const date = new Date(message.created_utc);
        if (Number.isFinite(date.getTime())) timestamp.dateTime = date.toISOString();
        article.setAttribute("aria-label", own ? "Your message" : "Friend's message");
        article.append(body, timestamp);
        return article;
    }

    function addMessages(state, rows, where) {
        const fragment = document.createDocumentFragment();
        for (const message of rows) {
            if (!Number.isSafeInteger(message.seq) || state.seen.has(message.seq)) continue;
            state.seen.add(message.seq);
            fragment.append(messageNode(message));
            if (state.first === null || message.seq < state.first) state.first = message.seq;
            state.latest = Math.max(state.latest, message.seq);
        }
        if (where === "prepend") ui.messages.prepend(fragment);
        else ui.messages.append(fragment);
        ui.empty.hidden = state.seen.size !== 0;
    }

    function isThreadVisible(state) {
        return active === state && !document.hidden &&
            ui.scroll.getClientRects().length > 0;
    }

    async function acknowledge(state) {
        if (!state.loaded || !isThreadVisible(state) || !nearBottom() || state.acking ||
            state.latest <= state.readSeq) return;
        const through = state.latest;
        state.acking = true;
        try {
            const result = await api(endpoint(root.dataset.readUrl, state.id), {through});
            state.readSeq = Math.max(state.readSeq, result.last_read_seq);
            for (const item of inbox) {
                if (item.id === state.id && item.last_seq <= state.readSeq) item.unread = false;
            }
            renderInbox();
            notifyHeader();
        } catch (_) {
            // Retry on the next visible refresh/scroll. Do not fake a read receipt.
        } finally {
            state.acking = false;
        }
    }

    function runThread(state, task) {
        if (state.pending) return state.pending;
        state.pending = task().finally(() => { state.pending = null; });
        return state.pending;
    }

    function updateThreadMetadata(state, data) {
        state.canSend = data.can_send;
        state.peerId = data.peer_id;
        state.blockedByMe = data.blocked_by_me;
        state.readSeq = Math.max(state.readSeq, data.last_read_seq || 0);
        if (data.display_name) {
            state.name = data.display_name;
            ui.name.textContent = state.name;
            ui.avatar.textContent = initials(state.name);
        }
        setControls(state);
    }

    function initialHistory(state) {
        return runThread(state, async () => {
            try {
                const data = await api(endpoint(root.dataset.threadUrl, state.id));
                if (active !== state) return;
                state.loaded = true;
                state.older = data.has_more;
                addMessages(state, data.items, "append");
                updateThreadMetadata(state, data);
                ui.older.hidden = !state.older;
                status(ui.threadStatus);
                bottom();
                acknowledge(state);
            } catch (error) {
                if (active === state) status(ui.threadStatus, error.message, true);
            }
        });
    }

    function openThread(id, hint = "Legacy member") {
        if (sending || !id || typeof id !== "string" || !/^[0-9a-f]{32}$/.test(id)) return;
        saveDraft();
        closePicker();
        const state = {id, name: hint, loaded: false, canSend: false, readSeq: 0, seen: new Set(),
            first: null, latest: 0, older: false, pending: null, acking: false, sendError: ""};
        active = state;
        ui.shell.dataset.view = "thread";
        ui.placeholder.hidden = true;
        ui.threadHeading.hidden = false;
        ui.scroll.hidden = false;
        ui.messages.replaceChildren();
        ui.older.hidden = true;
        ui.empty.hidden = true;
        ui.jump.hidden = true;
        ui.name.textContent = hint;
        ui.avatar.textContent = initials(hint);
        ui.draft.value = drafts.get(id)?.body || "";
        setControls(state);
        renderInbox();
        writeUrl(id);
        status(ui.threadStatus, "Loading conversation…");
        ui.name.focus({preventScroll: true});
        return initialHistory(state);
    }

    async function openFriend(peerId, name = "Legacy member") {
        if (opening || sending || !peerId || typeof peerId !== "string" || peerId.length > 128) return;
        opening = true;
        const target = choosing ? ui.friendStatus : ui.inboxStatus;
        status(target, "Opening conversation…");
        try {
            const data = await api(endpoint(root.dataset.openUrl), {peer_id: peerId});
            await openThread(data.conversation.id, name);
        } catch (error) {
            status(target, error.message, true);
        } finally {
            opening = false;
        }
    }

    function backToInbox() {
        if (sending || opening) return;
        saveDraft();
        active = null;
        closePicker();
        ui.shell.dataset.view = "inbox";
        ui.placeholder.hidden = false;
        for (const node of [ui.threadHeading, ui.scroll, ui.composer, ui.readonly, ui.jump, ui.threadStatus])
            node.hidden = true;
        ui.messages.replaceChildren();
        ui.draft.value = "";
        writeUrl(null);
        renderInbox();
        ui.compose.focus({preventScroll: true});
        loadInbox(true, true);
    }

    function refreshThread(state, forceBottom = false) {
        if (!state || active !== state || document.hidden || state.blocking) return Promise.resolve();
        if (!state.loaded) return initialHistory(state);
        return runThread(state, async () => {
            const follow = forceBottom || nearBottom();
            let sawNew = false;
            try {
                // Fetch oldest unseen messages first; never skip a gap even if
                // the user's send completed while another friend was typing.
                for (let page = 0; page < 3; page++) {
                    const data = await api(endpoint(root.dataset.threadUrl, state.id, {after: state.latest}));
                    if (active !== state) return;
                    updateThreadMetadata(state, data);
                    if (data.items.length) {
                        addMessages(state, data.items, "append");
                        sawNew = true;
                    }
                    if (!data.has_more || !data.items.length) break;
                }
                if (!sending) status(ui.threadStatus, state.sendError, !!state.sendError);
                if (sawNew) {
                    if (follow) bottom();
                    else ui.jump.hidden = false;
                    if (!follow) notifyHeader();
                    loadInbox(true, true);
                } else if (forceBottom) bottom();
                acknowledge(state);
            } catch (error) {
                if (active === state) status(ui.threadStatus, error.message, true);
            }
        });
    }

    function loadOlder() {
        const state = active;
        if (!state || state.blocking || state.pending || !state.older || state.first === null) return;
        ui.older.disabled = true;
        runThread(state, async () => {
            try {
                const data = await api(endpoint(root.dataset.threadUrl, state.id, {before: state.first}));
                if (active !== state) return;
                const oldHeight = ui.scroll.scrollHeight;
                const oldTop = ui.scroll.scrollTop;
                addMessages(state, data.items, "prepend");
                state.older = data.has_more;
                ui.older.hidden = !state.older;
                ui.scroll.scrollTop = oldTop + ui.scroll.scrollHeight - oldHeight;
                if (!sending) status(ui.threadStatus, state.sendError, !!state.sendError);
            } catch (error) {
                if (active === state) status(ui.threadStatus, error.message, true);
            } finally {
                ui.older.disabled = false;
            }
        });
    }

    function token() {
        return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
    }

    ui.block.addEventListener("click", async () => {
        const state = active;
        if (!state || !state.loaded || !state.peerId || state.blockedByMe || state.blocking || sending) return;
        if (!window.confirm("Block this user? Messaging and friendship will stop in both directions. Shared access and photo tags will be revoked. Existing messages will be kept.")) return;
        state.blocking = true;
        setControls(state);
        try {
            // Wait for any older read to finish before applying the new state.
            if (state.pending) await state.pending;
            await api(endpoint(root.dataset.blockUrl), {peer_id: state.peerId});
            state.canSend = false;
            state.blockedByMe = true;
            if (active === state) {
                ui.menu.open = false;
                status(ui.threadStatus, "User blocked. Manage blocked users in Settings.");
            }
            loadInbox(true, true);
            notifyHeader();
        } catch (error) {
            if (active === state) status(ui.threadStatus, error.message, true);
        } finally {
            state.blocking = false;
            setControls(state);
            if (active === state) refreshThread(state);
        }
    });

    ui.composer.addEventListener("submit", async event => {
        event.preventDefault();
        const state = active;
        if (!state || !state.canSend || !state.loaded || sending || state.blocking) return;
        const raw = ui.draft.value;
        const body = raw.trim();
        if (!body || body.length > 4000) return;
        let draft = drafts.get(state.id);
        if (!draft || draft.body !== raw || !draft.token) draft = {body: raw, token: token()};
        drafts.set(state.id, draft);
        sending = true;
        state.sendError = "";
        setControls(state);
        status(ui.threadStatus, "Sending…");
        try {
            await api(endpoint(root.dataset.sendUrl, state.id), {body, client_token: draft.token});
            drafts.delete(state.id);
            ui.draft.value = "";
            status(ui.threadStatus, "");
            if (state.pending) await state.pending;
            await refreshThread(state, true);
            loadInbox(true);
        } catch (error) {
            // A timed-out write may have committed; keep the exact token for retry.
            state.sendError = error.message + " If delivery is uncertain, press Send to retry the same message.";
            status(ui.threadStatus, state.sendError, true);
        } finally {
            sending = false;
            setControls(state);
            if (active === state && state.canSend) ui.draft.focus({preventScroll: true});
        }
    });

    ui.draft.addEventListener("input", () => {
        saveDraft();
        if (active) setControls(active);
    });
    ui.draft.addEventListener("keydown", event => {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            if (!ui.send.disabled) ui.composer.requestSubmit();
        }
    });
    ui.scroll.addEventListener("scroll", () => {
        if (nearBottom()) {
            ui.jump.hidden = true;
            if (active) acknowledge(active);
        }
    }, {passive: true});
    ui.jump.addEventListener("click", () => { bottom(); if (active) acknowledge(active); });
    ui.older.addEventListener("click", loadOlder);
    ui.refreshThread.addEventListener("click", () => { if (active) refreshThread(active); });
    ui.refreshInbox.addEventListener("click", () => {
        if (choosing) loadFriends(true);
        else loadInbox(true);
    });
    ui.moreInbox.addEventListener("click", () => loadInbox(false));
    ui.moreFriends.addEventListener("click", () => loadFriends(false));
    ui.filter.addEventListener("input", renderInbox);
    ui.friendFilter.addEventListener("input", renderFriends);
    ui.compose.addEventListener("click", startCompose);
    $("pmStartMessage").addEventListener("click", startCompose);
    $("pmCancelCompose").addEventListener("click", () => { closePicker(); ui.compose.focus({preventScroll: true}); });
    $("pmBack").addEventListener("click", backToInbox);

    function schedule() {
        clearTimeout(timer);
        if (paused || document.hidden) return;
        timer = setTimeout(tick, active ? threadDelay : inboxDelay);
    }

    async function tick() {
        if (paused || document.hidden) return;
        if (active && isThreadVisible(active)) await refreshThread(active);
        if (!choosing && Date.now() - inboxChecked >= inboxDelay) await loadInbox(true, true);
        schedule();
    }
    document.addEventListener("visibilitychange", () => {
        clearTimeout(timer);
        if (!document.hidden && !paused) tick();
    });
    window.addEventListener("pagehide", event => {
        paused = true;
        clearTimeout(timer);
        if (event.persisted) root.hidden = true;
    });
    window.addEventListener("pageshow", event => {
        // Never revive private conversation content from an old browser session.
        if (event.persisted) window.location.reload();
    });

    async function boot() {
        const query = new URLSearchParams(location.search);
        await loadInbox(true);
        if (query.get("friend")) await openFriend(query.get("friend"));
        else if (query.get("thread")) {
            const id = query.get("thread");
            if (/^[0-9a-f]{32}$/.test(id)) await openThread(id);
            else status(ui.inboxStatus, "Conversation unavailable.", true);
        }
        schedule();
    }
    boot();
})();
