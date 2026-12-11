(() => {
    "use strict";

    const root = document.getElementById("sharedJournalWorld");

    if (!root) return;

    const get = id => document.getElementById(id);

    const library = get("sharedJournalLibrary");
    const list = get("sharedJournalList");
    const detail = get("sharedJournalDetail");
    const reader = get("sharedEntryDetail");
    const entries = get("sharedJournalEntries");
    const status = get("sharedJournalStatus");
    const moreJournals = get("sharedJournalMore");
    const moreEntries = get("sharedJournalMoreEntries");

    const friendId = root.dataset.friendId;

    const baseUrl = "/api/journals/shared/" +
        encodeURIComponent(friendId);

    const pageSize = 25;

    const collectedSection = get("sharedCollectedSection");
    const collectedList = get("sharedCollectedList");
    const collectedStatus = get("sharedCollectedStatus");
    const collectedMore = get("sharedCollectedMore");

    let collectedOffset = 0;
    let collectedTotal = 0;

    let journalOffset = 0;
    let entryOffset = 0;
    let activeJournal = null;
    let generation = 0;
    let controller = null;

    function element(tag, className, text) {
        const node = document.createElement(tag);

        if (className) node.className = className;

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }

    function message(text) {
        status.textContent = text;
    }

    function beginRequest() {
        if (controller) controller.abort();

        controller = new AbortController();

        return {
            token: ++generation,
            signal: controller.signal
        };
    }

    function show(view) {
        library.hidden = view !== "library";
        detail.hidden = view !== "journal";
        reader.hidden = view !== "entry";
    }

    function clearEntry() {
        get("sharedEntryTitle").textContent = "";
        get("sharedEntryMeta").textContent = "";
        get("sharedEntryContent").textContent = "";

        const photo = get("sharedEntryPhoto");

        photo.replaceChildren();
        photo.hidden = true;
    }

    async function requestData(url, signal) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            signal
        });

        const type = response.headers.get("content-type") || "";

        if (!type.includes("application/json")) {
            throw new Error("Please sign in again.");
        }

        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(
                data.error || "Unable to access shared journal."
            );
        }

        return data;
    }

    function formatDate(value) {
        if (!value) return "";

        if (/^\d{4}(-\d{2})?$/.test(String(value))) {
            return String(value);
        }

        const raw = String(value).slice(0, 10);

        const date = new Date(raw + "T12:00:00");

        if (Number.isNaN(date.getTime())) return raw;

        return date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "long",
            day: "numeric"
        });
    }


    function applyJournalDesign(design = {}) {

        const validColor = (value, fallback) =>
            /^#[0-9a-f]{6}$/i.test(value)
                ? value
                : fallback;

        root.style.setProperty(
            "--shared-cover",
            validColor(design.cover_color, "#594536")
        );

        root.style.setProperty(
            "--shared-accent",
            validColor(design.accent_color, "#c5ab85")
        );

        const emblems = {
            compass: "✧",
            tree: "♧",
            stars: "✦"
        };

        get("sharedJournalEmblem").textContent =
            emblems[design.emblem] || "";
    }

    function renderJournal(journal) {
        const item = element("article", "shared-journal-item");

        const cover = element(
            "button",
            "shared-journal-cover"
        );

        cover.type = "button";

        const design = journal.design || {};

        if (/^#[0-9a-f]{6}$/i.test(design.cover_color)) {
            cover.style.backgroundColor = design.cover_color;
        }

        if (/^#[0-9a-f]{6}$/i.test(design.accent_color)) {
            cover.style.color = design.accent_color;
        }

        const emblems = {
            compass: "✧",
            tree: "♧",
            stars: "✦"
        };

        if (emblems[design.emblem]) {
            cover.append(
                element("span", "", emblems[design.emblem])
            );
        }

        cover.append(
            element("span", "", journal.title || "Journal")
        );

        if (journal.subtitle) {
            cover.append(
                element(
                    "small",
                    "shared-journal-meta",
                    journal.subtitle
                )
            );
        }

        cover.addEventListener("click", () => {
            openJournal(journal.id);
        });

        item.append(
            cover,
            element(
                "p",
                "shared-journal-meta",
                "By " + (journal.author || "Legacy member")
            )
        );

        list.append(item);
    }

    function renderEntry(entry) {
        const button = element(
            "button",
            "shared-journal-entry"
        );

        button.type = "button";

        button.append(
            element("h3", "", entry.title || "Untitled entry"),
            element(
                "p",
                "legacy-muted",
                formatDate(entry.entry_date)
            )
        );

        if (entry.preview) {
            button.append(
                element("p", "", entry.preview)
            );
        }

        button.addEventListener("click", () => {
            openEntry(entry.id);
        });

        entries.append(button);
    }

    async function loadLibrary(reset = false) {
        const { token, signal } = beginRequest();

        activeJournal = null;
        clearEntry();
        show("library");

        if (reset) {
            journalOffset = 0;
            list.replaceChildren();
        }

        moreJournals.disabled = true;
        moreJournals.hidden = true;

        message("Loading shared journals...");

        try {
            const data = await requestData(
                baseUrl +
                `?limit=${pageSize}&offset=${journalOffset}`,
                signal
            );

            if (token !== generation) return;

            for (const journal of data.items) {
                renderJournal(journal);
            }

            journalOffset += data.items.length;
            moreJournals.hidden = !data.has_more;

            message(
                journalOffset
                    ? ""
                    : "No journals have been shared with you yet."
            );

        } catch (error) {
            if (token !== generation) return;

            if (error.name !== "AbortError") {
                message(error.message);
                moreJournals.hidden = false;
                moreJournals.textContent = "Try again";
            }

        } finally {
            if (token === generation) {
                moreJournals.disabled = false;
            }
        }
    }

    async function openJournal(journalId, reset = true) {
        const { token, signal } = beginRequest();

        activeJournal = journalId;

        if (reset) {
            applyJournalDesign();
        }

        clearEntry();
        show("journal");

        if (reset) {
            entryOffset = 0;
            entries.replaceChildren();

            collectedOffset = 0;
            collectedTotal = 0;
            collectedList.replaceChildren();
            collectedSection.hidden = true;
            collectedMore.hidden = true;
            collectedStatus.textContent = "";

            get("sharedJournalTitle").textContent = "";
            get("sharedJournalAuthor").textContent = "";
            get("sharedJournalSubtitle").textContent = "";
        }

        moreEntries.disabled = true;
        moreEntries.hidden = true;

        message("Loading journal...");

        try {
            const data = await requestData(
                baseUrl + "/" +
                encodeURIComponent(journalId) +
                `?limit=${pageSize}&offset=${entryOffset}`,
                signal
            );

            if (token !== generation) return;

            applyJournalDesign(
                data.journal.design || {}
            );

            get("sharedJournalTitle").textContent =
                data.journal.title;

            get("sharedJournalAuthor").textContent =
                "By " + data.journal.author;

            get("sharedJournalSubtitle").textContent =
                data.journal.subtitle || "";

            for (const entry of data.items) {
                renderEntry(entry);
            }

            entryOffset += data.items.length;
            moreEntries.hidden = !data.has_more;
            moreEntries.textContent = "Load more entries";

            if (reset) {
                await loadCollected(journalId, token, signal);
            }

            if (token !== generation) return;

            message(
                entryOffset || collectedTotal
                    ? ""
                    : "No published entries in this journal yet."
            );

        } catch (error) {
            if (token !== generation) return;

            if (error.name !== "AbortError") {
                entries.replaceChildren();

                get("sharedJournalTitle").textContent = "";
                get("sharedJournalAuthor").textContent = "";
                get("sharedJournalSubtitle").textContent = "";

                entryOffset = 0;
                message(error.message);
            }

        } finally {
            if (token === generation) {
                moreEntries.disabled = false;
            }
        }
    }


    const sourceLabels = {
        journal_entry: "Written journal",
        voice_journal: "Voice journal",
        knowledge_document: "Original document",
        knowledge_entry: "Preserved memory",
        structured_memory: "Historical memory",
        archive_asset: "Photograph record"
    };

    function collectedDate(item) {
        if (item.event_date) {
            return formatDate(item.event_date);
        }

        return item.recorded_date
            ? "Preserved " + formatDate(item.recorded_date)
            : "";
    }


    function collectedPhotoUrl(memoryId, representation) {

        return baseUrl + "/" +
            encodeURIComponent(activeJournal) +
            "/collected/" +
            encodeURIComponent(memoryId) +
            "/" + representation;
    }

    function renderCollectedPhoto(memory) {

        const container = get("sharedEntryPhoto");

        container.replaceChildren();
        container.hidden = false;

        const image = element("img");

        image.alt = memory.title || "Historical photograph";
        image.decoding = "async";

        const button = element(
            "button",
            "legacy-button",
            "View larger photograph"
        );

        button.type = "button";

        const photoStatus = element(
            "p", "legacy-muted", ""
        );

        let loadingLarge = false;

        image.addEventListener("error", () => {

            image.hidden = true;
            button.disabled = false;

            photoStatus.textContent = loadingLarge
                ? "Larger photograph unavailable."
                : "Photograph preview unavailable.";
        });

        image.addEventListener("load", () => {

            image.hidden = false;
            photoStatus.textContent = "";

            if (loadingLarge) {
                button.hidden = true;
            }
        });

        const thumbnailUrl = collectedPhotoUrl(
            memory.id, "thumbnail"
        );

        const displayUrl = collectedPhotoUrl(
            memory.id, "image"
        );

        button.addEventListener("click", () => {

            loadingLarge = true;
            button.disabled = true;

            photoStatus.textContent =
                "Loading larger photograph...";

            image.src = displayUrl;
        });

        container.append(image, button, photoStatus);

        image.src = thumbnailUrl;
    }

    function renderCollected(item) {

        const button = element(
            "button", "shared-journal-entry"
        );

        button.type = "button";

        button.append(
            element(
                "h3", "",
                item.title || "Untitled memory"
            ),
            element(
                "p", "legacy-muted",
                [
                    sourceLabels[item.source_type],
                    collectedDate(item),
                    item.author
                ].filter(Boolean).join(" · ")
            )
        );

        if (item.source_type === "archive_asset") {

            const image = element(
                "img", "shared-collected-thumbnail"
            );

            image.alt = item.title || "Historical photograph";
            image.loading = "lazy";
            image.decoding = "async";

            image.addEventListener("error", () => {
                image.remove();
            });

            image.src = collectedPhotoUrl(
                item.id, "thumbnail"
            );

            button.prepend(image);
        }

        if (item.preview) {
            button.append(
                element("p", "", item.preview)
            );
        }

        button.addEventListener("click", () => {
            openCollected(item.id);
        });

        collectedList.append(button);
    }

    async function loadCollected(journalId, token, signal) {

        collectedSection.hidden = false;
        collectedMore.disabled = true;
        collectedMore.hidden = true;

        collectedStatus.textContent =
            "Loading collected memories...";

        try {

            const data = await requestData(
                baseUrl + "/" +
                encodeURIComponent(journalId) +
                "/collected" +
                `?limit=${pageSize}&offset=${collectedOffset}`,
                signal
            );

            if (token !== generation) return;

            for (const item of data.items) {
                renderCollected(item);
            }

            collectedOffset = data.next_offset;
            collectedTotal = data.total;

            collectedSection.hidden =
                !data.total && !data.unavailable_count;

            collectedMore.hidden = !data.has_more;

            collectedMore.textContent =
                "Load more memories";

            collectedStatus.textContent =
                `${data.total} original records` +
                (
                    data.unavailable_count
                        ? ` · ${data.unavailable_count} unavailable references`
                        : ""
                );

        } catch (error) {

            if (token !== generation) return;

            if (error.name !== "AbortError") {

                collectedStatus.textContent = error.message;

                collectedMore.hidden = false;
                collectedMore.textContent = "Try again";
            }

        } finally {

            if (token === generation) {
                collectedMore.disabled = false;
            }
        }
    }

    async function openCollected(memoryId) {

        if (!activeJournal) return;

        const journalId = activeJournal;
        const { token, signal } = beginRequest();

        clearEntry();
        show("entry");

        message("Loading original memory...");

        try {

            const data = await requestData(
                baseUrl + "/" +
                encodeURIComponent(journalId) +
                "/collected/" +
                encodeURIComponent(memoryId),
                signal
            );

            if (token !== generation) return;

            const memory = data.memory;

            get("sharedEntryTitle").textContent =
                memory.title || "Untitled memory";

            get("sharedEntryMeta").textContent =
                [
                    memory.author,
                    sourceLabels[memory.source_type],
                    collectedDate(memory)
                ].filter(Boolean).join(" · ");

            get("sharedEntryContent").textContent =
                memory.content || "";

            if (memory.source_type === "archive_asset") {
                renderCollectedPhoto(memory);
            }

            message("");

        } catch (error) {

            if (token !== generation) return;

            if (error.name !== "AbortError") {
                clearEntry();
                message(error.message);
            }
        }
    }

    collectedMore.addEventListener("click", () => {

        if (!activeJournal) return;

        const { token, signal } = beginRequest();

        loadCollected(activeJournal, token, signal);
    });

    async function openEntry(entryId) {
        if (!activeJournal) return;

        const journalId = activeJournal;
        const { token, signal } = beginRequest();

        clearEntry();
        show("entry");

        message("Loading entry...");

        try {
            const data = await requestData(
                baseUrl + "/" +
                encodeURIComponent(journalId) +
                "/entries/" +
                encodeURIComponent(entryId),
                signal
            );

            if (token !== generation) return;

            const entry = data.entry;

            get("sharedEntryTitle").textContent =
                entry.title || "Untitled entry";

            get("sharedEntryMeta").textContent =
                [
                    entry.author,
                    formatDate(entry.entry_date)
                ].filter(Boolean).join(" · ");

            get("sharedEntryContent").textContent =
                entry.content || "";

            message("");

        } catch (error) {
            if (token !== generation) return;

            if (error.name !== "AbortError") {
                clearEntry();
                message(error.message);
            }
        }
    }

    moreJournals.addEventListener("click", () => {
        moreJournals.textContent = "Load more journals";
        loadLibrary();
    });

    moreEntries.addEventListener("click", () => {
        if (activeJournal) {
            openJournal(activeJournal, false);
        }
    });

    get("sharedJournalBack").addEventListener("click", () => {
        loadLibrary(true);
    });

    get("sharedEntryBack").addEventListener("click", () => {
        if (activeJournal) {
            openJournal(activeJournal, true);
        } else {
            loadLibrary(true);
        }
    });

    loadLibrary(true);

})();
