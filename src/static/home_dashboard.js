/* Home Discover carousels: all cards are rendered by the server. */

(() => {
    "use strict";

    const home = document.querySelector(".legacy-home");

    if (!home) return;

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

        const slides = Array.from(track.children);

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
    }

    home.querySelectorAll("[data-discover-feed]")
        .forEach(initializeFeed);

})();
