
document.addEventListener("DOMContentLoaded", () => {

    const dialog = document.getElementById(
        "journalDesigner"
    );

    if (!dialog) {
        return;
    }

    const form = document.getElementById(
        "journalDesignerForm"
    );

    const book = document.getElementById(
        "designerBook"
    );

    const paper = document.getElementById(
        "designerPaper"
    );

    const emblem = document.getElementById(
        "designerEmblem"
    );

    const saveButton = document.getElementById(
        "designerSave"
    );

    const errorMessage = document.getElementById(
        "designerError"
    );

    const apiUrl = dialog.dataset.apiUrl;

    let activeJournal = null;
    let saving = false;
    let generating = false;
    let artworkAvailable = false;
    let libraryEpoch = 0;
    let nextOffset = null;
    let imageStyle = "ink wash";
    let paid = false;
    let creditCost = 1;
    let balance = 0;
    let pendingRequest = null;
    let libraryBusy = false;
    let artworkCategory = "all";
    let searchTimer = null;
    const art = id => document.getElementById(id);
    const artworkField = form.elements.namedItem("artwork_id");
    const grid = art("designerArtworkGrid");
    const searchField = art("designerArtworkSearch");
    const categoryControls = art("designerArtworkCategories");
    const preview = art("designerArtworkPreview");
    const generateButton = art("designerGenerateArtwork");
    const status = art("designerArtworkStatus");
    const imageURL = id => "/api/journal-artwork/images/" + encodeURIComponent(id);
    const validArtwork = id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);

    function updateArtworkControls() {
        if (art("designerArtwork").hidden) return;
        for (const choice of grid.children) {
            choice.setAttribute("aria-pressed", String(choice.dataset.artworkId === artworkField.value));
        }
        art("designerArtworkBalance").textContent = balance + (balance === 1 ? " credit" : " credits");
        generateButton.textContent = generating ? "Generating…" :
            paid ? "Generate · " + creditCost + (creditCost === 1 ? " credit" : " credits") : "AI generation unavailable";
        generateButton.disabled = generating || saving || !artworkAvailable || !paid || (balance < creditCost && !pendingRequest) ||
            !art("designerShareArtwork").checked || art("designerArtworkPrompt").value.trim().length < 3;
        art("designerArtworkPrompt").disabled = generating || saving;
        art("designerShareArtwork").disabled = generating || saving;
        dialog.querySelectorAll("[data-artwork-style]").forEach(button => { button.disabled = generating || saving; });
        art("designerMoreArtwork").hidden = nextOffset === null;
        art("designerMoreArtwork").disabled = libraryBusy || generating;
        art("designerClearArtwork").disabled = !artworkAvailable || generating || !artworkField.value;
    }

    function chooseArtwork(id) {
        if (!artworkAvailable || saving || generating) return;
        artworkField.value = validArtwork(id) ? id : "";
        updatePreview();
    }

    function appendArtwork(item) {
        if (!validArtwork(item.id) || Array.from(grid.children).some(el => el.dataset.artworkId === item.id)) return;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "designer-artwork-choice";
        button.dataset.artworkId = item.id;
        button.setAttribute("aria-label", item.title || "Journal cover");
        button.addEventListener("click", () => chooseArtwork(item.id));
        const img = document.createElement("img");
        img.src = imageURL(item.id);
        img.alt = item.title || "Journal cover";
        img.loading = "lazy";
        img.decoding = "async";
        const title = document.createElement("span");
        title.className = "designer-artwork-name";
        title.textContent = item.title || "Journal cover";
        button.title = title.textContent;
        button.append(img, title);
        grid.append(button);
    }

    async function artworkRequest(url, options = {}) {
        const response = await fetch(url, {credentials: "same-origin", ...options});
        if (!(response.headers.get("content-type") || "").includes("application/json")) {
            throw new Error("Unable to connect to the artwork library. Check your session.");
        }
        const data = await response.json();
        if (!response.ok || !data.success) {
            const error = new Error(data.error || "Artwork request failed.");
            error.definite = response.status < 500;
            throw error;
        }
        return data;
    }

    function renderCategories(categories) {
        if (!Array.isArray(categories)) return;
        if (!categoryControls.children.length) {
            for (const category of [{id: "all", label: "All"}, ...categories]) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "legacy-button";
                button.dataset.artworkCategory = category.id;
                button.textContent = category.label;
                button.addEventListener("click", () => {
                    if (artworkCategory !== category.id) {
                        artworkCategory = category.id;
                        renderCategories(categories);
                        restartArtworkSearch();
                    }
                });
                categoryControls.append(button);
            }
        }
        for (const button of categoryControls.children) {
            const selected = button.dataset.artworkCategory === artworkCategory;
            button.classList.toggle("legacy-button-primary", selected);
            button.setAttribute("aria-pressed", String(selected));
        }
    }

    function restartArtworkSearch() {
        clearTimeout(searchTimer);
        libraryEpoch++;
        libraryBusy = false;
        nextOffset = null;
        grid.replaceChildren();
        return loadArtwork(0);
    }

    searchField.addEventListener("input", () => {
        clearTimeout(searchTimer);
        // Invalidate late results from a previous query immediately.
        libraryEpoch++;
        libraryBusy = false;
        nextOffset = null;
        updateArtworkControls();
        searchTimer = setTimeout(() => {
            if (dialog.open && !art("designerArtwork").hidden) restartArtworkSearch();
        }, 250);
    });
    searchField.addEventListener("keydown", event => {
        if (event.key === "Enter") {
            event.preventDefault();
            restartArtworkSearch();
        }
    });

    async function loadArtwork(offset = 0) {
        if (libraryBusy) return;
        const epoch = libraryEpoch;
        libraryBusy = true;
        updateArtworkControls();
        try {
            const params = new URLSearchParams({offset: String(offset), q: searchField.value.trim(), category: artworkCategory});
            const data = await artworkRequest("/api/journal-artwork/library?" + params.toString());
            if (epoch !== libraryEpoch) return;
            if (offset === 0) grid.replaceChildren();
            data.images.forEach(appendArtwork);
            renderCategories(data.categories);
            nextOffset = data.next_offset;
            balance = data.balance;
            creditCost = data.cost;
            paid = data.paid_enabled;
            artworkAvailable = true;
            if (!saving) artworkField.disabled = false;
            status.textContent = grid.children.length ? "" :
                (searchField.value.trim() || artworkCategory !== "all") ? "No matching covers. Try another search or category." :
                "No covers yet. Create the first one with AI.";
        } catch (error) {
            if (epoch === libraryEpoch) status.textContent = error.message;
        } finally {
            if (epoch === libraryEpoch) {
                libraryBusy = false;
                updateArtworkControls();
            }
        }
    }

    function showArtworkTab(ai) {
        art("designerLibraryPanel").hidden = ai;
        art("designerAIPanel").hidden = !ai;
        for (const [button, selected] of [[art("designerLibraryTab"), !ai], [art("designerAITab"), ai]]) {
            button.classList.toggle("legacy-button-primary", selected);
            button.setAttribute("aria-pressed", String(selected));
        }
        updateArtworkControls();
    }

    art("designerLibraryTab").addEventListener("click", () => showArtworkTab(false));
    art("designerAITab").addEventListener("click", () => showArtworkTab(true));
    art("designerMoreArtwork").addEventListener("click", () => {
        if (nextOffset !== null) loadArtwork(nextOffset);
    });
    art("designerClearArtwork").addEventListener("click", () => chooseArtwork(""));
    dialog.querySelectorAll("[data-artwork-style]").forEach(button => {
        button.addEventListener("click", () => {
            if (generating) return;
            imageStyle = button.dataset.artworkStyle;
            dialog.querySelectorAll("[data-artwork-style]").forEach(other => {
                const selected = other === button;
                other.classList.toggle("legacy-button-primary", selected);
                other.setAttribute("aria-pressed", String(selected));
            });
        });
    });
    preview.addEventListener("error", () => { preview.hidden = true; });

    generateButton.addEventListener("click", async () => {
        if (!activeJournal || generating || saving || generateButton.disabled || !artworkAvailable) return;
        const prompt = art("designerArtworkPrompt").value.trim();
        const key = JSON.stringify([activeJournal.id, prompt, imageStyle]);
        if (!pendingRequest || pendingRequest.key !== key) {
            const random = new Uint8Array(16);
            crypto.getRandomValues(random);
            pendingRequest = {key, id: Array.from(random, n => n.toString(16).padStart(2, "0")).join("")};
        }
        const body = new FormData();
        body.set("_csrf_token", form.elements.namedItem("_csrf_token").value);
        body.set("journal_id", activeJournal.id);
        body.set("request_id", pendingRequest.id);
        body.set("prompt", prompt);
        body.set("style", imageStyle);
        body.set("share_consent", "yes");
        body.set("expected_cost", String(creditCost));
        generating = true;
        saveButton.disabled = true;
        status.textContent = "Creating your cover. This may take a minute.";
        updateArtworkControls();
        try {
            const data = await artworkRequest("/api/journal-artwork/generate", {method: "POST", body});
            balance = data.balance;
            if (data.status === "completed" && validArtwork(data.artwork_id)) {
                artworkField.value = data.artwork_id;
                pendingRequest = null;
                updatePreview();
                searchField.value = "";
                artworkCategory = "all";
                await restartArtworkSearch();
                status.textContent = "Cover created and added to the shared library. Save design to use it.";
            } else if (data.status === "running") {
                status.textContent = "Your request is still running. Press Generate again to check the same request; no second charge.";
            } else {
                pendingRequest = null;
                status.textContent = "The cover could not be generated. Reserved credits were returned.";
            }
        } catch (error) {
            if (error.definite) {
                pendingRequest = null;
                await loadArtwork();
            }
            status.textContent = error.definite ? error.message :
                "Connection interrupted. Press Generate again with the same description to check your request.";
        } finally {
            generating = false;
            saveButton.disabled = false;
            updateArtworkControls();
        }
    });

    const defaults = {
        cover_style: "leather",
        cover_color: "#594536",
        accent_color: "#c5ab85",
        emblem: "none",
        typography: "classic",
        paper_style: "lined",
        page_layout: "single"
    };

    const options = {
        cover_style: [
            "leather", "linen", "minimal"
        ],
        emblem: [
            "none", "compass", "tree", "stars"
        ],
        typography: [
            "classic", "modern", "elegant"
        ],
        paper_style: [
            "lined", "blank", "dotted", "dark"
        ],
        page_layout: [
            "single", "spread"
        ]
    };

    const emblems = {

        none: "",

        compass: `
            <svg viewBox="0 0 48 48"
                 aria-hidden="true">
                <circle cx="24" cy="24" r="19"/>
                <circle cx="24" cy="24" r="15"/>
                <path d="M24 5V10"/>
                <path d="M24 38V43"/>
                <path d="M5 24H10"/>
                <path d="M38 24H43"/>
                <path d="M30 17L26 26L17 31L22 22Z"/>
                <path d="M24 11L27 21L37 24L27 27
                         L24 37L21 27L11 24L21 21Z"/>
            </svg>
        `,

        tree: `
            <svg viewBox="0 0 48 48"
                 aria-hidden="true">
                <path d="M24 43V22"/>
                <path d="M24 31L14 20"/>
                <path d="M24 27L34 17"/>
                <path d="M24 22V12"/>
                <path d="M17 35H31"/>
                <path d="M12 28
                         C2 25 4 13 12 12
                         C12 4 22 2 27 7
                         C35 2 44 10 40 17
                         C48 25 36 34 30 29"/>
                <path d="M15 43H33"/>
            </svg>
        `,

        stars: `
            <svg viewBox="0 0 48 48"
                 aria-hidden="true">
                <path d="M24 4L28 19L43 24
                         L28 28L24 44L20 28
                         L5 24L20 19Z"/>
                <path d="M9 5V15M4 10H14"/>
                <path d="M39 33V43M34 38H44"/>
            </svg>
        `
    };


    // ----------------------------------------------
    // Validate stored design
    // ----------------------------------------------

    function normalizeDesign(design = {}) {

        const result = { ...defaults };

        Object.keys(defaults).forEach(key => {

            const value = design[key];

            if (typeof value !== "string") {
                return;
            }

            if (options[key]) {

                if (options[key].includes(value)) {
                    result[key] = value;
                }

            } else if (
                /^#[0-9a-f]{6}$/i.test(value)
            ) {

                result[key] = value.toLowerCase();
            }
        });

        return result;
    }


    // ----------------------------------------------
    // Populate controls
    // ----------------------------------------------

    function applyDesign(design) {

        const values = normalizeDesign(design);

        Object.entries(values).forEach(
            ([key, value]) => {

                const control =
                    form.elements.namedItem(key);

                if (control) {
                    control.value = value;
                }
            }
        );

        artworkField.value = validArtwork(design.artwork_id) ? design.artwork_id : "";
        updatePreview();
    }


    // ----------------------------------------------
    // Read current selections
    // ----------------------------------------------

    function getDesign() {

        const data = new FormData(form);

        const design = {};

        Object.keys(defaults).forEach(key => {
            design[key] = data.get(key);
        });

        return normalizeDesign(design);
    }


    // ----------------------------------------------
    // Live preview
    // ----------------------------------------------

    function updatePreview() {

        const design = getDesign();

        book.className = [
            "designer-book",
            design.cover_style,
            design.typography
        ].join(" ");

        book.style.setProperty(
            "--cover-color",
            design.cover_color
        );

        book.style.setProperty(
            "--accent-color",
            design.accent_color
        );

        emblem.innerHTML = emblems[design.emblem];
        const philosopher = activeJournal && window.LegacyPhilosopherJournals?.getBook(activeJournal.id);
        const src = philosopher?.portrait_ready && philosopher.philosopher_id ?
            "/api/philosopher-journals/portraits/" + encodeURIComponent(philosopher.philosopher_id) :
            !art("designerArtwork").hidden && validArtwork(artworkField.value) ? imageURL(artworkField.value) : "";
        if (src) {
            if (preview.getAttribute("src") !== src) {
                preview.hidden = false;
                preview.src = src;
            }
        } else {
            preview.hidden = true;
            preview.removeAttribute("src");
        }
        updateArtworkControls();

        paper.className = [
            "designer-paper",
            design.paper_style,
            design.page_layout
        ].join(" ");

        dialog.querySelectorAll(
            ".designer-swatch"
        ).forEach(button => {

            const selected =
                button.dataset.color.toLowerCase() ===
                design.cover_color.toLowerCase();

            button.classList.toggle(
                "selected",
                selected
            );

            button.setAttribute(
                "aria-pressed",
                String(selected)
            );
        });
    }


    // ----------------------------------------------
    // Open design studio
    // ----------------------------------------------

    function openDesigner(journal) {

        if (
            !journal ||
            typeof journal.id !== "string" ||
            saving ||
            generating ||
            dialog.open
        ) {
            return;
        }

        activeJournal = journal;
        libraryEpoch++;
        clearTimeout(searchTimer);
        libraryBusy = false;
        searchField.value = "";
        artworkCategory = "all";
        categoryControls.replaceChildren();
        artworkAvailable = false;
        artworkField.disabled = true;
        nextOffset = null;
        balance = 0;
        paid = false;
        pendingRequest = null;
        grid.replaceChildren();
        status.textContent = "";
        art("designerArtworkPrompt").value = "";
        art("designerShareArtwork").checked = false;
        imageStyle = "ink wash";
        dialog.querySelectorAll("[data-artwork-style]").forEach(button => {
            const selected = button.dataset.artworkStyle === imageStyle;
            button.classList.toggle("legacy-button-primary", selected);
            button.setAttribute("aria-pressed", String(selected));
        });
        const showArtwork = !window.LegacyPhilosopherJournals?.getBook(journal.id);
        art("designerArtwork").hidden = !showArtwork;
        art("designerTraditional").open = !showArtwork;
        showArtworkTab(false);

        document.getElementById(
            "designerBookTitle"
        ).textContent =
            journal.title || "My Journal";

        document.getElementById(
            "designerBookSubtitle"
        ).textContent =
            journal.subtitle || "";

        errorMessage.hidden = true;

        applyDesign(journal.design || {});

        dialog.showModal();
        if (showArtwork) loadArtwork();
    }


    // ----------------------------------------------
    // Close design studio
    // ----------------------------------------------

    function closeDesigner() {

        if (saving || generating) {
            return;
        }

        libraryEpoch++;
        clearTimeout(searchTimer);
        dialog.close();
        activeJournal = null;
        errorMessage.hidden = true;
    }


    // ----------------------------------------------
    // Color swatches
    // ----------------------------------------------

    dialog.querySelectorAll(
        ".designer-swatch"
    ).forEach(button => {

        button.addEventListener("click", () => {

            document.getElementById(
                "designerCoverColor"
            ).value = button.dataset.color;

            updatePreview();
        });
    });


    form.addEventListener(
        "input",
        updatePreview
    );

    form.addEventListener(
        "change",
        updatePreview
    );


    // ----------------------------------------------
    // Reset and cancel
    // ----------------------------------------------

    document.getElementById(
        "designerReset"
    ).addEventListener("click", () => {

        if (!saving && !generating) {
            applyDesign(defaults);
        }
    });

    document.getElementById(
        "designerClose"
    ).addEventListener(
        "click",
        closeDesigner
    );

    document.getElementById(
        "designerCancel"
    ).addEventListener(
        "click",
        closeDesigner
    );

    dialog.addEventListener("cancel", event => {

        event.preventDefault();

        closeDesigner();
    });


    // ----------------------------------------------
    // Save design
    // ----------------------------------------------

    form.addEventListener("submit", async event => {

        event.preventDefault();

        if (!activeJournal || saving || generating) {
            return;
        }

        const journalId = activeJournal.id;

        const design = getDesign();

        const body = new FormData();

        body.set(
            "_csrf_token",
            form.elements.namedItem(
                "_csrf_token"
            ).value
        );

        Object.entries(design).forEach(
            ([key, value]) => {
                body.set(key, value);
            }
        );
        if (!artworkField.disabled) body.set("artwork_id", artworkField.value);

        saving = true;
        saveButton.textContent = "Saving...";
        errorMessage.hidden = true;

        const controls = Array.from(
            dialog.querySelectorAll(
                "button, input"
            )
        );

        const previousStates = controls.map(
            control => control.disabled
        );

        controls.forEach(control => {
            control.disabled = true;
        });

        let savedJournal = null;

        try {

            const response = await fetch(
                apiUrl + "/" +
                encodeURIComponent(journalId) +
                "/design",
                {
                    method: "POST",
                    credentials: "same-origin",
                    body: body
                }
            );

            const contentType =
                response.headers.get(
                    "content-type"
                ) || "";

            if (
                !contentType.includes(
                    "application/json"
                )
            ) {

                throw new Error(
                    "Unable to save. Please check your session."
                );
            }

            const data = await response.json();

            if (!response.ok || !data.success) {

                throw new Error(
                    data.error ||
                    "Unable to save journal design."
                );
            }

            savedJournal = data.journal;

        } catch (error) {

            errorMessage.textContent =
                error.message;

            errorMessage.hidden = false;

        } finally {

            saving = false;

            controls.forEach(
                (control, index) => {

                    control.disabled =
                        previousStates[index];
                }
            );

            saveButton.textContent =
                "Save design";
            if (artworkAvailable && !art("designerArtwork").hidden) artworkField.disabled = false;
            updateArtworkControls();
        }

        if (savedJournal) {

            closeDesigner();

            document.dispatchEvent(
                new CustomEvent(
                    "legacy:journal-design-saved",
                    {
                        detail: savedJournal
                    }
                )
            );
        }
    });


    // ----------------------------------------------
    // Public interface for journal library
    // ----------------------------------------------

    window.LegacyJournalDesigner = {
        open: openDesigner
    };

});
