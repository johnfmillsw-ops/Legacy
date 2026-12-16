/*
 * Legacy Home workspace.
 *
 * Frontend presentation only.
 * Cognitive performance uses the existing displayed
 * assessment score without additional calculations.
 */

(() => {
    "use strict";

    const home = document.querySelector(".legacy-home");
    if (!home) return;

    const reducedMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches;

    const scrollBehavior = reducedMotion ? "auto" : "smooth";

    function normalizeTitle(value) {
        return value.trim().replace(/\s+/g, " ").toLowerCase();
    }

    function safeImageUrl(value) {
        if (!value) return null;

        try {
            const url = new URL(value);

            return url.protocol === "https:" &&
                !url.username &&
                !url.password
                    ? url.href
                    : null;
        } catch {
            return null;
        }
    }

    async function request(url, accept) {
        const controller = new AbortController();

        const timeout = window.setTimeout(
            () => controller.abort(),
            8000
        );

        try {
            const response = await fetch(url, {
                credentials: "same-origin",
                cache: "no-store",
                headers: {
                    Accept: accept
                },
                signal: controller.signal
            });

            if (!response.ok || response.redirected) {
                throw new Error("Content unavailable.");
            }

            return accept === "application/json"
                ? await response.json()
                : await response.text();

        } finally {
            window.clearTimeout(timeout);
        }
    }

    /*
     * Cognitive display.
     *
     * Check existing display permission, then use the
     * exact same result endpoint as the assessment page.
     *
     * No individual assessment retrieval.
     * No model access.
     * No score aggregation or recalculation.
     */

    async function loadCognitiveDisplay() {
        const card = document.getElementById("homeCognitive");

        if (!card) return;

        const scoreElement = card.querySelector(
            ".home-cognitive-score"
        );

        const caption = card.querySelector(
            ".home-cognitive-caption"
        );

        if (!scoreElement || !caption) return;

        scoreElement.hidden = true;
        scoreElement.textContent = "";
        caption.textContent = "View assessment →";

        try {
            const settings = await request(
                "/api/cognitive/preferences",
                "application/json"
            );

            if (
                settings.preferences?.display_on_home !== true
            ) {
                return;
            }

            const result = await request(
                "/api/cognitive/batch-progress",
                "application/json"
            );

            if (
                !result.success ||
                !result.batch_count ||
                typeof result.experimental_iq !== "number" ||
                !Number.isFinite(result.experimental_iq)
            ) {
                return;
            }

            // Identical display formatting to the IQ page.
            scoreElement.textContent = Math.round(
                result.experimental_iq
            );

            scoreElement.hidden = false;

            caption.textContent =
                "Based on " +
                result.batch_count +
                " assessment(s) · Not population-normed";

        } catch {
            // Keep the assessment link available.
            // Never substitute an alternate score.
        }
    }

    /* Existing Discover carousels */

    function initializeFeed(feed) {
        const url = feed.dataset.feedUrl;

        const track = feed.querySelector(
            "[data-carousel-track]"
        );

        const previous = feed.querySelector(
            "[data-carousel-prev]"
        );

        const next = feed.querySelector(
            "[data-carousel-next]"
        );

        if (!url || !track || !previous || !next) return;

        let pending = null;
        let loaded = false;

        function updateControls() {
            const position = track.scrollLeft;
            const end = track.scrollWidth - track.clientWidth;

            previous.disabled = position <= 4;

            next.disabled =
                loaded && position >= end - 4;
        }

        function createSlide(title, thumbnail) {
            const slide = document.createElement("a");

            slide.className = "home-discover-slide";
            slide.href = url;
            slide.dataset.title = title;

            const imageContainer = document.createElement("div");
            imageContainer.className = "home-discover-image";

            const imageUrl = safeImageUrl(thumbnail);

            if (imageUrl) {
                const image = document.createElement("img");

                image.alt = "";
                image.loading = "lazy";
                image.decoding = "async";
                image.referrerPolicy = "no-referrer";
                image.src = imageUrl;

                imageContainer.append(image);
            }

            if (url.endsWith("/videos")) {
                const play = document.createElement("span");

                play.className = "home-play-icon";
                play.setAttribute("aria-hidden", "true");
                play.textContent = "▶";

                imageContainer.append(play);
            }

            const copy = document.createElement("div");
            copy.className = "home-discover-copy";

            const heading = document.createElement("strong");
            heading.textContent = title;

            copy.append(heading);
            slide.append(imageContainer, copy);

            return slide;
        }

        function loadFeed() {
            if (pending) return pending;

            pending = (async () => {
                try {
                    const html = await request(
                        url,
                        "text/html"
                    );

                    const documentCopy = new DOMParser()
                        .parseFromString(html, "text/html");

                    const items = documentCopy.querySelectorAll(
                        ".discover-feed .discover-item"
                    );

                    const existing = new Set(
                        Array.from(
                            track.querySelectorAll("[data-title]"),
                            element => normalizeTitle(
                                element.dataset.title
                            )
                        )
                    );

                    const fragment = document.createDocumentFragment();

                    let count = existing.size;

                    for (const item of items) {
                        if (count >= 8) break;

                        const title = item.querySelector(
                            ".discover-item-copy h2"
                        )?.textContent.trim();

                        if (!title) continue;

                        const key = normalizeTitle(title);

                        if (existing.has(key)) continue;

                        const image = item.querySelector(
                            ".discover-image img"
                        )?.getAttribute("src");

                        fragment.append(
                            createSlide(title, image)
                        );

                        existing.add(key);
                        count += 1;
                    }

                    if (fragment.childElementCount) {
                        track.querySelector(
                            "[data-placeholder]"
                        )?.remove();

                        track.append(fragment);
                    }

                } catch {
                    // Existing Home preview remains usable.
                } finally {
                    loaded = true;
                    updateControls();
                }
            })();

            return pending;
        }

        function move(direction) {
            const slides = [...track.children];

            if (!slides.length) return;

            const currentIndex = slides.reduce(
                (nearest, slide, index) => {
                    const currentDistance = Math.abs(
                        slide.offsetLeft - track.scrollLeft
                    );

                    const nearestDistance = Math.abs(
                        slides[nearest].offsetLeft -
                        track.scrollLeft
                    );

                    return currentDistance < nearestDistance
                        ? index
                        : nearest;
                },
                0
            );

            const target = Math.max(
                0,
                Math.min(
                    slides.length - 1,
                    currentIndex + direction
                )
            );

            track.scrollTo({
                left: slides[target].offsetLeft,
                behavior: scrollBehavior
            });
        }

        previous.addEventListener(
            "click",
            () => move(-1)
        );

        next.addEventListener("click", async () => {
            await loadFeed();
            move(1);
        });

        track.addEventListener(
            "scroll",
            updateControls,
            { passive: true }
        );

        if ("ResizeObserver" in window) {
            new ResizeObserver(updateControls).observe(track);
        }

        if ("IntersectionObserver" in window) {
            const observer = new IntersectionObserver(entries => {
                if (!entries.some(entry => entry.isIntersecting)) {
                    return;
                }

                observer.disconnect();
                loadFeed();

            }, {
                rootMargin: "100px"
            });

            observer.observe(feed);

        } else {
            feed.addEventListener(
                "pointerenter",
                loadFeed,
                { once: true }
            );

            feed.addEventListener(
                "touchstart",
                loadFeed,
                { once: true, passive: true }
            );
        }

        updateControls();
    }

    home.querySelectorAll("[data-discover-feed]")
        .forEach(initializeFeed);

    loadCognitiveDisplay();

})();
