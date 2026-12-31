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

    function initializeShorts(feed) {
        const track = feed.querySelector("[data-short-track]");
        const template = feed.querySelector("[data-short-template]");
        if (!track || !template?.content?.firstElementChild) return null;

        const empty = track.firstElementChild.cloneNode(true);
        const view = feed.querySelector("[data-short-view]");
        const bounds = feed.querySelector("[data-short-bounds]");
        const info = feed.querySelector("[data-short-info]");
        const title = info.querySelector("[data-short-title]");
        const source = info.querySelector("[data-short-source]");
        const heading = feed.querySelector(".home-discover-heading");
        const previous = feed.querySelectorAll("[data-carousel-prev]");
        const next = feed.querySelectorAll("[data-carousel-next]");
        const count = info.querySelector("[data-short-count]");
        const close = info.querySelector("[data-short-close]");
        let clips = [], current = 0, playing = null;
        let frameRequest = 0, settling = 0, lastId = "";
        let expanded = false, nativeView = false;
        const outside = [];
        let startAutomatically = scrollBehavior !== "auto" && !navigator.connection?.saveData;

        function stop() {
            if (!playing) return;
            playing.stage.replaceChildren(playing.poster);
            playing = null;
        }

        function visible(stage) {
            const box = stage.getBoundingClientRect();
            if (box.width < 200 || box.height < 200) return false;
            const limits = track.getBoundingClientRect();
            const nav = expanded ? null : document.querySelector(".legacy-mobile-nav")?.getBoundingClientRect();
            const top = Math.max(limits.top, 0,
                expanded ? 0 : document.querySelector(".legacy-sidebar")?.getBoundingClientRect().bottom || 0,
                expanded ? 0 : document.querySelector(".legacy-mobile-header")?.getBoundingClientRect().bottom || 0);
            const bottom = Math.min(limits.bottom, innerHeight, nav?.height ? nav.top : innerHeight);
            const h = Math.max(0, Math.min(bottom, box.bottom) - Math.max(top, box.top));
            const w = Math.max(0, Math.min(limits.right, innerWidth, box.right)
                - Math.max(limits.left, 0, box.left));
            return h * w > box.width * box.height / 2;
        }

        function details(clip) {
            previous.forEach(button => { button.disabled = current === 0; });
            next.forEach(button => { button.disabled = current === clips.length - 1; });
            if (!expanded) return;
            if (title.textContent !== clip.title) title.textContent = clip.title;
            const url = "https://www.youtube.com/shorts/" + clip.id;
            if (source.href !== url) source.href = url;
            const position = (current + 1) + " / " + clips.length;
            if (count.textContent !== position) count.textContent = position;
        }

        function update() {
            frameRequest = 0;
            if (!clips.length || document.hidden) { stop(); return; }
            if (document.fullscreenElement && document.fullscreenElement !== view) return;
            const width = track.clientWidth;
            current = width ? Math.max(0, Math.min(clips.length - 1,
                Math.round(track.scrollLeft / width))) : 0;
            const clip = clips[current];
            lastId = clip.id;
            details(clip);
            if (playing && playing !== clip) stop();
            if (!visible(clip.stage)) { stop(); return; }
            if (playing || settling || !startAutomatically) return;

            // One native player. No elements or gesture interceptors over it.
            const frame = document.createElement("iframe");
            frame.title = clip.title;
            frame.referrerPolicy = "origin";
            frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
            frame.allowFullscreen = true;
            frame.src = "https://www.youtube-nocookie.com/embed/" + clip.id
                + "?autoplay=1&mute=1&playsinline=1&rel=0&fs=1";
            frame.addEventListener("error", () => {
                if (playing === clip && clip.stage.firstElementChild === frame) stop();
            }, {once:true});
            playing = clip;
            clip.stage.replaceChildren(frame);
        }

        function schedule() {
            if (!frameRequest) frameRequest = requestAnimationFrame(update);
        }

        function align() {
            if (clips[current]) track.scrollLeft = clips[current].el.offsetLeft;
            schedule();
        }

        function settle() {
            clearTimeout(settling);
            settling = setTimeout(() => { settling = 0; schedule(); }, 100);
            schedule();
        }

        function move(direction) {
            const target = Math.min(clips.length - 1, Math.max(0, current + direction));
            if (target < 0 || target === current) return;
            startAutomatically = true;
            stop();
            settle();
            track.scrollTo({left: clips[target].el.offsetLeft, behavior: scrollBehavior});
        }

        // Expand in place so the live iframe never has to move or restart.
        // A fixed viewer also works where element fullscreen is unavailable.
        function openViewer() {
            if (expanded || !clips[current]) return;
            expanded = true;
            startAutomatically = true;
            view.setAttribute("data-expanded", "");
            view.setAttribute("role", "dialog");
            view.setAttribute("aria-modal", "true");
            view.setAttribute("aria-label", "Short video");
            info.hidden = false;
            details(clips[current]);
            for (let node = view; node.parentElement && node !== document.body; node = node.parentElement) {
                for (const other of node.parentElement.children) {
                    if (other !== node && !other.inert) {
                        other.inert = true;
                        outside.push(other);
                    }
                }
            }
            align();
            close.focus({preventScroll:true});
            if (document.fullscreenEnabled && view.requestFullscreen) {
                view.requestFullscreen().catch(() => { /* Keep the full-window view. */ });
            }
        }

        function closeViewer() {
            if (!expanded) return;
            expanded = nativeView = false;
            if (document.fullscreenElement === view) document.exitFullscreen().catch(() => {});
            info.hidden = true;
            title.textContent = count.textContent = "";
            source.removeAttribute("href");
            for (const name of ["data-expanded", "role", "aria-modal", "aria-label"]) {
                view.removeAttribute(name);
            }
            for (const el of outside.splice(0)) el.inert = false;
            align();
            if (!document.hidden) track.focus({preventScroll:true});
        }

        function slide(item, index) {
            const el = template.content.firstElementChild.cloneNode(true);
            const stage = el.querySelector(".home-short-stage");
            const poster = stage.querySelector(".home-short-poster");
            poster.setAttribute("aria-label", "Open and play " + item.title);
            if (item.thumbnail_url) {
                const image = new Image();
                image.alt = "";
                image.referrerPolicy = "no-referrer";
                image.loading = "lazy";
                image.decoding = "async";
                image.addEventListener("error", () => image.remove(), {once:true});
                image.src = item.thumbnail_url;
                poster.prepend(image);
            }
            poster.addEventListener("click", () => {
                current = index;
                startAutomatically = true;
                if (expanded) align();
                else openViewer();
            });
            return {id:item.youtube_id, title:item.title, el, stage, poster};
        }

        // A scroll-snap track extends into the page margins. Taps there open
        // details. Inside the player YouTube retains its fullscreen controls.
        bounds.addEventListener("click", e => {
            if (e.target === track || e.target === bounds || e.target.classList.contains("home-short-slide")) {
                if (expanded) closeViewer();
                else openViewer();
            }
        });
        // A deliberate sideways swipe on the header or expanded caption
        // changes one clip. Vertical touches stay with page scrolling.
        for (const bar of [heading, info]) {
            let start = null;
            bar.addEventListener("touchstart", e => {
                start = e.touches.length === 1 ? e.touches[0] : null;
            }, {passive:true});
            bar.addEventListener("touchcancel", () => { start = null; }, {passive:true});
            bar.addEventListener("touchend", e => {
                const first = start;
                start = null;
                if (!first || !e.changedTouches.length) return;
                const dx = e.changedTouches[0].clientX - first.clientX;
                const dy = e.changedTouches[0].clientY - first.clientY;
                if (Math.abs(dx) < Math.max(36, Math.abs(dy) * 1.5)) return;
                if (e.cancelable) e.preventDefault();
                move(dx < 0 ? 1 : -1);
            }, {passive:false});
        }
        previous.forEach(button => button.addEventListener("click", () => move(-1)));
        next.forEach(button => button.addEventListener("click", () => move(1)));
        close.addEventListener("click", closeViewer);
        feed.addEventListener("keydown", e => {
            if (e.key === "Escape" && expanded) closeViewer();
            else if (e.key === "Enter" && e.target === track && !expanded) openViewer();
            else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                move(e.key === "ArrowRight" ? 1 : -1);
            } else return;
            e.preventDefault();
        });
        track.addEventListener("scroll", settle, {passive:true});
        window.addEventListener("scroll", schedule, {passive:true});
        window.addEventListener("resize", schedule, {passive:true});
        document.addEventListener("fullscreenchange", () => {
            if (document.fullscreenElement === view) nativeView = true;
            else if (!document.fullscreenElement && nativeView) closeViewer();
            align();
        });
        if ("IntersectionObserver" in window) {
            new IntersectionObserver(schedule, {threshold:[0, .25, .5, .75, 1]}).observe(track);
        }
        if ("ResizeObserver" in window) new ResizeObserver(align).observe(track);

        return feeds => {
            closeViewer();
            stop();
            clearTimeout(settling);
            settling = 0;
            const rows = Array.isArray(feeds?.videos) ? feeds.videos.filter(
                v => /^[A-Za-z0-9_-]{11}$/.test(v?.youtube_id || "")
            ) : [];
            clips = rows.map(slide);
            if (!clips.length) {
                previous.forEach(button => { button.disabled = true; });
                next.forEach(button => { button.disabled = true; });
                const link = empty.cloneNode(true);
                if (feeds) link.textContent = "No Shorts available. Browse videos →";
                track.replaceChildren(link);
                return;
            }
            track.replaceChildren(...clips.map(c => c.el));
            current = Math.max(0, clips.findIndex(c => c.id === lastId));
            align();
        };
    }

    function initializeFeed(feed) {
        if (feed.dataset.discoverFeed === "videos") return initializeShorts(feed);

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
