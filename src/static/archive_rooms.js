document.addEventListener("DOMContentLoaded", () => {

    const world = document.querySelector(".archive-world");

    if (!world) return;

    const params = new URLSearchParams(window.location.search);

    const room = params.get("room") || "";

    const sections = {
        library: "archive-library",
        oral: "archive-oral",
        gallery: "archive-gallery",
        documents: "archive-documents",
        memories: "archive-memories",
        timeline: "archive-timeline"
    };

    const names = {
        library: "The Library",
        oral: "Oral Histories",
        gallery: "The Gallery",
        documents: "Special Collections",
        memories: "The Memory Collection",
        timeline: "A Life in Time"
    };


    const roomLinks = world.querySelectorAll(".archive-room");

    for (const link of roomLinks) {
        const original = link.getAttribute("href") || "";

        const key = Object.keys(sections).find(
            item => original === "#" + sections[item]
        );

        if (!key) continue;

        link.href = "/archive?room=" + key;
        link.dataset.collection = key;
    }

    const selected = sections[room] || null;

    for (const section of world.querySelectorAll(".archive-section")) {
        section.hidden = section.id !== selected;
    }

    if (selected) {

        world.classList.add("archive-room-page");

        for (const selector of [
            ".archive-entrance",
            ".archive-introduction",
            ".archive-rooms"
        ]) {

            const element = world.querySelector(selector);

            if (element) element.hidden = true;
        }

        const breadcrumbs = document.createElement("nav");

        breadcrumbs.className = "archive-breadcrumbs";
        breadcrumbs.setAttribute("aria-label", "Breadcrumb");

        const home = document.createElement("a");

        home.href = "/archive";
        home.textContent = "The Archive";

        const separator = document.createElement("span");
        separator.textContent = "›";

        const current = document.createElement("span");
        current.textContent = names[room];
        current.setAttribute("aria-current", "page");

        breadcrumbs.append(home, separator, current);

        world.prepend(breadcrumbs);
    }

    const documentTools = world.querySelector(
        "#archive-documents .archive-tools"
    );

    if (documentTools) {

        const details = document.createElement("details");

        details.className = "archive-document-tools";

        const summary = document.createElement("summary");

        summary.textContent = "Manage and preserve documents";

        documentTools.before(details);

        details.append(summary, documentTools);
    }

});
