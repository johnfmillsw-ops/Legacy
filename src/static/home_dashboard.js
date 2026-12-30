/* Home is usable before the separate Discover preview request finishes. */

(() => {
    "use strict";

    const home = document.querySelector(".legacy-home");

    const section = home?.querySelector("[data-preview-url]");
    const fullPage = document.querySelector(".discover-page");

    function onRecallChange() {
        if (fullPage) {
            fullPage.hidden = true;
            location.reload();
        } else if (section) {
            load();
        }
    }
    if ("BroadcastChannel" in window) {
        try {
            const channel = new BroadcastChannel("legacy-discover-refresh");
            channel.onmessage = event => {
                if (event.data === "recall") onRecallChange();
            };
        } catch (_) { /* Browsers can restrict cross-tab messaging. */ }
    }
    if (!section) {
        if (fullPage) window.addEventListener("pageshow", event => {
            if (event.persisted) onRecallChange();
        });
        return;
    }

    const scrollBehavior = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches ? "auto" : "smooth";

    function initializeFeed(feed) {

        const track = feed.querySelector(
            "[data-carousel-track]"
        );

        const previous = feed.querySelector(
            "[data-carousel-prev]"
        );

        const next = feed.querySelector(
            "[data-carousel-next]"
        );

        if (!track || !previous || !next) return;

        const placeholder = track.firstElementChild.cloneNode(true);
        const category = feed.dataset.discoverFeed;
        let slides = Array.from(track.children);

        function card(item) {
            const node = placeholder.cloneNode(true);
            node.removeAttribute("data-placeholder");
            node.dataset.title = item.title;
            node.querySelector("strong").textContent = item.title;
            if (item.thumbnail_url) {
                const image = document.createElement("img");
                image.alt = "";
                image.loading = "lazy";
                image.decoding = "async";
                image.referrerPolicy = "no-referrer";
                image.src = item.thumbnail_url;
                const box = node.querySelector(".home-discover-image");
                const icon = box.querySelector("svg");
                if (icon) {
                    image.addEventListener("error", () => image.replaceWith(icon), {once: true});
                    icon.replaceWith(image);
                } else {
                    box.prepend(image);
                }
            }
            return node;
        }

        function updateControls() {

            const end = Math.max(
                0,
                track.scrollWidth - track.clientWidth
            );

            previous.disabled = track.scrollLeft <= 4;
            next.disabled = track.scrollLeft >= end - 4;
        }

        function move(direction) {

            if (!slides.length) return;

            const current = slides.reduce(
                (nearest, slide, i) =>
                    Math.abs(
                        slide.offsetLeft - track.scrollLeft
                    ) <
                    Math.abs(
                        slides[nearest].offsetLeft -
                        track.scrollLeft
                    )
                        ? i
                        : nearest,
                0
            );

            const target = Math.max(
                0,
                Math.min(
                    slides.length - 1,
                    current + direction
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

        next.addEventListener(
            "click",
            () => move(1)
        );

        track.addEventListener(
            "scroll",
            updateControls,
            { passive: true }
        );

        if ("ResizeObserver" in window) {
            new ResizeObserver(
                updateControls
            ).observe(track);
        } else {
            window.addEventListener(
                "resize",
                updateControls,
                { passive: true }
            );
        }

        updateControls();
        return feeds => {
            const rows = feeds?.[category];
            slides = Array.isArray(rows) && rows.length
                ? rows.map(card) : [placeholder.cloneNode(true)];
            track.replaceChildren(...slides);
            track.scrollLeft = 0;
            updateControls();
        };
    }

    const renderers = Array.from(section.querySelectorAll("[data-discover-feed]"),
                                 initializeFeed).filter(Boolean);
    let loading = null;
    function clear() {
        if (loading) loading.abort();
        loading = null;
        section.removeAttribute("aria-busy");
        renderers.forEach(render => render(null));
    }

    async function load() {
        clear();
        if (document.hidden) return;
        const current = new AbortController();
        loading = current;
        section.setAttribute("aria-busy", "true");
        const timeout = setTimeout(() => current.abort(), 10000);
        try {
            const response = await fetch(section.dataset.previewUrl, {
                credentials: "same-origin", cache: "no-store", redirect: "error",
                signal: current.signal
            });
            if (!response.ok) return;
            const data = await response.json();
            if (loading !== current || current.signal.aborted || !data.available ||
                data.profile !== section.dataset.profile) return;
            renderers.forEach(render => render(data.feeds));
        } catch (_) {
            // The original category links work even without a feed or network.
        } finally {
            clearTimeout(timeout);
            if (loading === current) {
                section.removeAttribute("aria-busy");
                loading = null;
            }
        }
    }

    document.addEventListener("visibilitychange", () => document.hidden ? clear() : load());
    window.addEventListener("pagehide", clear);
    window.addEventListener("pageshow", event => {
        if (event.persisted && !loading) load();
    });
    // Start after initial layout. No catalog or AI work gates dashboard HTML.
    requestAnimationFrame(() => { if (!loading) load(); });
})();
