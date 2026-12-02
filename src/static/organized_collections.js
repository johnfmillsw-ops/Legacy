(function () {
    "use strict";

    function element(tag, className, text) {
        const node = document.createElement(tag);

        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;

        return node;
    }

    async function getJSON(url) {
        const response = await fetch(url, {
            credentials: "same-origin",
            headers: {
                "Accept": "application/json"
            }
        });

        if (!response.ok) {
            throw new Error("Unable to load collection.");
        }

        return response.json();
    }

    async function openCollection(collection, container) {

        container.replaceChildren(
            element("p", "", "Opening collection...")
        );

        try {
            const data = await getJSON(
                "/api/archive/organized/" +
                encodeURIComponent(collection.id)
            );

            const heading = element(
                "h3",
                "organized-collection-title",
                data.collection.title
            );

            container.replaceChildren(heading);

            container.appendChild(
                element(
                    "p",
                    "organized-collection-count",
                    data.item_count + " memory records"
                )
            );

            for (const item of data.items) {

                const article = element(
                    "article",
                    "organized-memory"
                );

                if (item.title) {
                    article.appendChild(
                        element("h4", "", item.title)
                    );
                }

                const date =
                    item.event_date || item.recorded_date;

                if (date) {
                    article.appendChild(
                        element(
                            "p",
                            "organized-memory-date",
                            date
                        )
                    );
                }

                article.appendChild(
                    element(
                        "div",
                        "organized-memory-text",
                        item.text
                    )
                );

                container.appendChild(article);
            }

            if (!data.items.length) {
                container.appendChild(
                    element(
                        "p",
                        "",
                        "No available memories."
                    )
                );
            }

        } catch (error) {
            container.replaceChildren(
                element("p", "", error.message)
            );
        }
    }

    async function mount(root, type) {

        try {
            const data = await getJSON(
                "/api/archive/organized"
            );

            const collections = type === "journal"
                ? data.journals
                : data.archives;

            root.replaceChildren();

            if (!collections.length) {
                root.hidden = true;
                return;
            }

            root.hidden = false;

            const heading = element(
                "h2",
                "organized-section-title",
                type === "journal"
                    ? "Organized Journals"
                    : "Organized Collections"
            );

            const list = element(
                "div",
                "organized-collection-grid"
            );

            const contents = element(
                "div",
                "organized-collection-contents"
            );

            for (const collection of collections) {

                const button = element(
                    "button",
                    "organized-collection-card"
                );

                button.type = "button";

                button.appendChild(
                    element(
                        "strong",
                        "",
                        collection.title
                    )
                );

                button.appendChild(
                    element(
                        "span",
                        "",
                        collection.item_count +
                        " memory records"
                    )
                );

                button.addEventListener(
                    "click",
                    function () {
                        openCollection(
                            collection,
                            contents
                        );
                    }
                );

                list.appendChild(button);
            }

            root.append(heading, list, contents);

        } catch (error) {
            root.replaceChildren(
                element("p", "", error.message)
            );
        }
    }

    function initialize() {
        document.querySelectorAll(
            "[data-organized-collections]"
        ).forEach(function (root) {
            mount(
                root,
                root.dataset.organizedCollections
            );
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener(
            "DOMContentLoaded",
            initialize
        );
    } else {
        initialize();
    }

})();
