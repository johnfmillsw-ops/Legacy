(() => {
    "use strict";

    const root = document.getElementById("sharedMemoryWorld");

    if (!root) return;

    const friendId = root.dataset.friendId;

    if (!friendId) return;

    const baseUrl =
        "/api/memory-shares/shared/" +
        encodeURIComponent(friendId);

    const status = document.getElementById("sharedMemoryStatus");
    const library = document.getElementById("sharedMemoryLibrary");
    const list = document.getElementById("sharedMemoryList");
    const more = document.getElementById("sharedMemoryMore");
    const reader = document.getElementById("sharedMemoryReader");
    const back = document.getElementById("sharedMemoryBack");

    const readerType =
        document.getElementById("sharedMemoryType");

    const readerTitle =
        document.getElementById("sharedMemoryTitle");

    const readerAuthor =
        document.getElementById("sharedMemoryAuthor");

    const readerDate =
        document.getElementById("sharedMemoryDate");

    const readerContent =
        document.getElementById("sharedMemoryContent");

    const perspectivesButton =
        document.getElementById("sharedMemoryPerspectives");

    let activePerspectiveMemory = null;

    const pageSize = 25;

    let offset = 0;
    let generation = 0;
    let controller = null;
    let loading = false;
    let hasMore = false;
    let lastOpenedButton = null;

    const renderedIds = new Set();

    const sourceLabels = {
        structured_memory: "Personal memory",
        knowledge_entry: "Personal knowledge",
        knowledge_document: "Historical document",
        journal_entry: "Written journal",
        voice_journal: "Oral history",
        archive_asset: "Photographic memory"
    };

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

    function sourceLabel(type) {
        return sourceLabels[type] || "Shared memory";
    }

    function formatDate(value) {
        if (!value) return "";

        const text = String(value);

        if (/^\d{4}(-\d{2})?$/.test(text)) {
            return text;
        }

        const date = new Date(
            /^\d{4}-\d{2}-\d{2}$/.test(text)
                ? text + "T00:00:00"
                : text
        );

        if (Number.isNaN(date.getTime())) {
            return text;
        }

        return date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "long",
            day: "numeric"
        });
    }

    function memoryDate(memory) {
        if (memory.event_date) {
            return "Event: " + formatDate(memory.event_date);
        }

        if (memory.recorded_date) {
            return "Recorded: " +
                formatDate(memory.recorded_date);
        }

        return "Historical date unavailable";
    }

    function beginRequest() {
        if (controller) {
            controller.abort();
        }

        controller = new AbortController();

        return {
            version: ++generation,
            signal: controller.signal
        };
    }

    async function requestData(url, signal) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            signal
        });

        if (response.status === 404) {
            throw new Error(
                "This memory is no longer available."
            );
        }

        const result = await response.json();

        if (!response.ok || !result.success) {
            throw new Error(
                result.error ||
                "Unable to retrieve shared memories."
            );
        }

        return result;
    }

    function renderMemory(memory) {
        if (!memory.share_id) return;

        if (renderedIds.has(memory.share_id)) return;

        renderedIds.add(memory.share_id);

        const card = node(
            "article",
            null,
            "shared-memory-card"
        );

        const label = node(
            "span",
            sourceLabel(memory.source_type),
            "shared-memory-label"
        );

        const title = node(
            "h3",
            memory.title || "Untitled memory"
        );

        const author = node(
            "p",
            "Preserved by " +
                (memory.author || "Legacy member"),
            "shared-memory-meta"
        );

        const date = node(
            "p",
            memoryDate(memory),
            "shared-memory-meta"
        );

        const preview = node(
            "p",
            memory.preview || "",
            "shared-memory-preview"
        );

        const open = node(
            "button",
            "Read memory",
            "shared-memory-action"
        );

        open.type = "button";

        open.addEventListener("click", () => {
            lastOpenedButton = open;
            openMemory(memory.share_id);
        });

        card.append(
            label,
            title,
            author,
            date,
            preview,
            open
        );

        list.append(card);
    }

    async function loadLibrary(reset = false) {
        if (loading && !reset) return;

        const request = beginRequest();

        loading = true;
        library.hidden = false;
        reader.hidden = true;
        readerContent.textContent = "";

        if (reset) {
            offset = 0;
            hasMore = false;
            renderedIds.clear();
            list.replaceChildren();
        }

        more.disabled = true;
        more.hidden = true;

        status.textContent = "Loading shared memories...";

        try {
            const result = await requestData(
                baseUrl +
                "?limit=" + pageSize +
                "&offset=" + offset,
                request.signal
            );

            if (request.version !== generation) return;

            const items = Array.isArray(result.items)
                ? result.items
                : [];

            items.forEach(renderMemory);

            const nextOffset = Number(result.next_offset);

            hasMore = Boolean(result.has_more) &&
                Number.isInteger(nextOffset) &&
                nextOffset > offset;

            if (Number.isInteger(nextOffset) &&
                nextOffset >= offset) {
                offset = nextOffset;
            }

            more.textContent = "Load more memories";

            if (!renderedIds.size && !hasMore) {
                status.textContent =
                    "No memories have been shared with you yet.";
            } else if (!renderedIds.size && hasMore) {
                status.textContent =
                    "More shared records are available.";
            } else {
                status.textContent = "";
            }

        } catch (error) {
            if (request.version !== generation) return;
            if (error.name === "AbortError") return;

            status.textContent = error.message;
            more.textContent = "Retry";
            hasMore = true;

        } finally {
            if (request.version === generation) {
                loading = false;
                more.disabled = false;
                more.hidden = !hasMore;
            }
        }
    }

    async function openMemory(shareId) {
        const request = beginRequest();

        activePerspectiveMemory = null;
        perspectivesButton.hidden = true;

        loading = false;

        library.hidden = true;
        reader.hidden = false;

        readerType.textContent = "";
        readerTitle.textContent = "Loading memory...";
        readerAuthor.textContent = "";
        readerDate.textContent = "";
        readerContent.textContent = "";

        status.textContent = "";

        try {
            const result = await requestData(
                baseUrl + "/" +
                encodeURIComponent(shareId),
                request.signal
            );

            if (request.version !== generation) return;

            const memory = result.memory;

            if (!memory) {
                throw new Error("Memory unavailable.");
            }

            readerType.textContent =
                sourceLabel(memory.source_type);

            readerTitle.textContent =
                memory.title || "Untitled memory";

            readerAuthor.textContent =
                "Preserved by " +
                (memory.author || "Legacy member");

            readerDate.textContent = memoryDate(memory);

            readerContent.textContent =
                memory.content || "";

            activePerspectiveMemory = {
                mode: "shared",
                friendId: friendId,
                shareId: shareId,
                title: memory.title || "Untitled memory",
                author: memory.author || "Legacy member"
            };

            perspectivesButton.hidden = false;


            readerTitle.setAttribute("tabindex", "-1");
            readerTitle.focus();

        } catch (error) {
            if (request.version !== generation) return;
            if (error.name === "AbortError") return;

            readerTitle.textContent = "Memory unavailable";
            status.textContent = error.message;
        }
    }

    perspectivesButton.addEventListener("click", () => {
        if (
            activePerspectiveMemory &&
            typeof window.openMemoryPerspectives === "function"
        ) {
            window.openMemoryPerspectives(
                activePerspectiveMemory
            );
        }
    });

    more.addEventListener("click", () => {
        loadLibrary(false);
    });

    back.addEventListener("click", () => {

        activePerspectiveMemory = null;
        perspectivesButton.hidden = true;

        if (controller) controller.abort();

        generation++;
        loading = false;

        readerContent.textContent = "";
        readerTitle.textContent = "";
        readerAuthor.textContent = "";
        readerDate.textContent = "";
        readerType.textContent = "";

        reader.hidden = true;
        library.hidden = false;

        more.disabled = false;
        more.hidden = !hasMore;

        status.textContent = "";

        if (lastOpenedButton &&
            lastOpenedButton.isConnected) {
            lastOpenedButton.focus();
        }
    });

    window.addEventListener("pagehide", () => {

        activePerspectiveMemory = null;
        perspectivesButton.hidden = true;

        if (controller) controller.abort();
        generation++;
        loading = false;
        readerContent.textContent = "";
    });

    window.addEventListener("pageshow", event => {
        if (event.persisted) {
            loadLibrary(true);
        }
    });

    loadLibrary(true);

})();
