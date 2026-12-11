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

        const raw = String(value).slice(0, 10);

        const date = new Date(raw + "T12:00:00");

        if (Number.isNaN(date.getTime())) return raw;

        return date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "long",
            day: "numeric"
        });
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

        clearEntry();
        show("journal");

        if (reset) {
            entryOffset = 0;
            entries.replaceChildren();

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

            message(
                entryOffset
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
