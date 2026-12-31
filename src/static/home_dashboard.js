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
        let rows = [], clips = [], current = 0, playing = null;
        let frameRequest = 0, settling = 0, lastId = "";
        let destination = null;
        let expanded = false, nativeView = false;
        const outside = [];
        let startAutomatically = scrollBehavior !== "auto" && !navigator.connection?.saveData;

        // Keep the player in its own origin. A single iframe travels along the
        // track so a swipe doesn't throw away the user's sound activation.
        const playerOrigin = "https://www.youtube-nocookie.com";
        const soundButtons = feed.querySelectorAll("[data-short-sound]");
        const soundKey = "legacy.shorts.muted." + section.dataset.profile;
        let muted = false, player = null, serial = 0;
        try { muted = window.localStorage.getItem(soundKey) === "1"; }
        catch (_) { /* Still remember changes for this visit. */ }

        function remember(value) {
            muted = value;
            try { window.localStorage.setItem(soundKey, muted ? "1" : "0"); }
            catch (_) { /* Private browsing can disable storage. */ }
        }

        function showSound() {
            const quiet = player?.quiet ?? muted;
            const label = quiet ? "Unmute videos" : "Mute videos";
            soundButtons.forEach(button => {
                button.disabled = !clips.length;
                button.dataset.muted = String(quiet);
                button.dataset.blocked = String(quiet && !muted);
                button.setAttribute("aria-label", label);
                button.title = label;
            });
        }

        function send(message) {
            if (!player) return;
            player.frame.contentWindow?.postMessage(JSON.stringify({
                ...message, channel:"widget", id:player.id
            }), playerOrigin);
        }

        function command(func, ...args) {
            send({event:"command", func, args});
        }

        function setPlayerSound(quiet) {
            player.quiet = quiet;
            player.pendingUntil = Date.now() + 600;
            if (player.ready) command(quiet ? "mute" : "unMute");
            showSound();
        }

        soundButtons.forEach(button => button.addEventListener("click", () => {
            const quiet = !(player?.quiet ?? muted);
            remember(quiet);
            if (!player) { showSound(); return; }
            player.attempts = 0;
            setPlayerSound(quiet);
            if (playing && player.ready && !player.started && !player.finished &&
                !player.buffering && !document.hidden && visible(playing.stage)) {
                command("playVideo");
                startCheck();
            }
        }));

        window.addEventListener("storage", event => {
            if (event.key !== soundKey || !["0", "1"].includes(event.newValue)) return;
            muted = event.newValue === "1";
            if (player) setPlayerSound(muted);
            else showSound();
        });

        function cancelCheck() {
            clearTimeout(player.timer);
            player.timer = 0;
        }

        function retryStart(blocked) {
            if (!playing || document.hidden || player.finished || player.attempts >= 2 ||
                !visible(playing.stage)) return;
            if (player.started) {
                // If a browser rejects an unmute, never restart a paused video.
                if (blocked && !player.quiet && player.state !== 2) setPlayerSound(true);
                return;
            }
            if (player.buffering && !blocked) return;
            cancelCheck();
            if (blocked || player.quiet || player.attempts === 1) {
                // Retry even when muted. A browser fallback is never saved.
                player.attempts = 2;
                setPlayerSound(true);
            } else {
                player.attempts = 1;
            }
            command("playVideo");
            startCheck();
        }

        function startCheck() {
            if (player.timer || player.started || player.buffering ||
                player.finished || player.attempts >= 2) return;
            const clip = playing, active = player;
            player.timer = setTimeout(() => {
                if (player !== active || playing !== clip) return;
                player.timer = 0;
                retryStart(false);
            }, 750);
        }

        function observeSound(quiet) {
            if (quiet === player.quiet) { player.pendingUntil = 0; return; }
            // Don't mistake a late acknowledgment or a muted startup for a user action.
            if (Date.now() < player.pendingUntil) return;
            if (!player.started && player.quiet) { setPlayerSound(true); return; }
            player.quiet = quiet;
            if (player.started) remember(quiet);
            showSound();
        }

        window.addEventListener("message", event => {
            if (!playing || event.origin !== playerOrigin ||
                event.source !== player.frame.contentWindow) return;
            let data;
            try { data = typeof event.data === "string" ? JSON.parse(event.data) : event.data; }
            catch (_) { return; }
            if (!data || typeof data !== "object") return;
            const info = data.info;
            const state = data.event === "onStateChange" ? info : info?.playerState;
            const reported = info?.videoData?.video_id;
            if (reported && reported !== playing.id) return;
            if (!player.ready && (data.event === "initialDelivery" || data.event === "onReady")) {
                clearInterval(player.handshake);
                player.ready = true;
                command("addEventListener", "onAutoplayBlocked");
                command("addEventListener", "onStateChange");
                command("addEventListener", "onError");
                player.state = state;
                player.started = state === 1;
                player.buffering = state === 3;
                player.finished = state === 0;
                if (info?.muted && !muted && player.started) {
                    // The browser already started silently. Offer a real user gesture.
                    player.quiet = true;
                    showSound();
                } else {
                    command(muted ? "mute" : "unMute");
                }
                if (!player.started && !player.buffering && !player.finished &&
                    !document.hidden && visible(playing.stage)) command("playVideo");
                startCheck();
                return;
            }
            if (!player.ready) return;
            if (data.event === "onError") {
                player.finished = true;
                cancelCheck();
                return;
            }
            if (data.event === "onAutoplayBlocked") { retryStart(true); return; }
            if (data.event === "infoDelivery" && typeof info?.muted === "boolean") {
                observeSound(info.muted);
            }
            if (typeof state === "number") {
                player.state = state;
                if (state === 1) player.started = true;
                if (state === 0) player.finished = true;
                player.buffering = state === 3;
                // A slow download needs time. Re-arm only if it stops before playing.
                if (player.started || player.buffering || player.finished) cancelCheck();
                else startCheck();
            }
        });

        function stop() {
            if (!player) return;
            clearTimeout(player.timer);
            clearInterval(player.handshake);
            player.frame.remove();
            if (playing) playing.stage.replaceChildren(playing.poster);
            playing = player = null;
            showSound();
        }

        function park() {
            if (!playing) return;
            if (!player.ready) { stop(); return; }
            cancelCheck();
            command("pauseVideo");
            player.frame.hidden = true;
            playing.stage.replaceChildren(playing.poster);
            playing = null;
        }

        function playClip(clip) {
            const fresh = !player;
            if (fresh) {
                const frame = document.createElement("iframe");
                frame.className = "home-short-player";
                frame.referrerPolicy = "origin";
                frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
                frame.allowFullscreen = true;
                frame.src = playerOrigin + "/embed/" + clip.id
                    + "?enablejsapi=1&origin=" + encodeURIComponent(location.origin)
                    + "&playsinline=1&rel=0&fs=1&autoplay=1&mute=" + (muted ? "1" : "0");
                player = {frame, id:++serial, ready:false, quiet:muted, pendingUntil:0};
                frame.addEventListener("error", () => {
                    if (player?.frame === frame) stop();
                }, {once:true});
                frame.addEventListener("load", () => {
                    if (player?.frame !== frame || player.ready) return;
                    let attempts = 0;
                    const listen = () => {
                        send({event:"listening"});
                        if (++attempts >= 30) clearInterval(player.handshake);
                    };
                    clearInterval(player.handshake);
                    player.handshake = setInterval(listen, 250);
                    listen();
                }, {once:true});
            }
            playing = clip;
            clip.stage.replaceChildren();
            const frame = player.frame;
            frame.title = clip.title;
            frame.style.left = "calc(" + (current * 100) + "% + 16px)";
            frame.hidden = false;
            player.started = player.buffering = player.finished = false;
            player.state = -1;
            player.attempts = 0;
            if (fresh) {
                track.appendChild(frame);
            } else {
                // One load per visible Short. Keep the browser's temporary
                // mute until the viewer chooses sound on the existing player.
                if (player.quiet) command("mute");
                command("loadVideoById", clip.id);
                startCheck();
            }
            showSound();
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
            next.forEach(button => { button.disabled = current === rows.length - 1; });
            if (!expanded) return;
            if (title.textContent !== clip.title) title.textContent = clip.title;
            const url = "https://www.youtube.com/shorts/" + clip.id;
            if (source.href !== url) source.href = url;
            const position = (current + 1) + " / " + rows.length;
            if (count.textContent !== position) count.textContent = position;
        }

        function update() {
            frameRequest = 0;
            if (!clips.length || document.hidden) { stop(); return; }
            if (document.fullscreenElement && document.fullscreenElement !== view) return;
            const width = track.clientWidth;
            const previousIndex = current;
            current = width ? Math.max(0, Math.min(clips.length - 1,
                Math.round(track.scrollLeft / width))) : 0;
            if (current + 3 >= clips.length) extend(current + 10);
            const clip = clips[current];
            lastId = clip.id;
            details(clip);
            if (playing && playing !== clip) park();
            if (!visible(clip.stage)) { if (settling) park(); else stop(); return; }
            if (playing || !startAutomatically) return;
            if (destination !== null && current !== destination) return;
            // Native drags don't have a known target. Ignore a slide that
            // flashes past for one frame, but never delay an aligned slide.
            if (settling && destination === null && current !== previousIndex &&
                Math.abs(track.scrollLeft - clip.el.offsetLeft) > 1) {
                schedule();
                return;
            }

            playClip(clip);
        }

        function schedule() {
            if (!frameRequest) frameRequest = requestAnimationFrame(update);
        }

        function align() {
            if (clips[current]) track.scrollLeft = clips[current].el.offsetLeft;
            schedule();
        }

        function finishMove() {
            clearTimeout(settling);
            settling = 0;
            destination = null;
            schedule();
        }

        function settle() {
            clearTimeout(settling);
            // Recovery for interrupted scrolls without scrollend. Playback
            // runs in update() throughout the swipe, independent of this timer.
            settling = setTimeout(finishMove, 100);
            schedule();
        }

        function move(direction) {
            const from = destination ?? current;
            const target = Math.min(rows.length - 1, Math.max(0, from + direction));
            if (target < 0 || target === from) return;
            if (target >= clips.length) extend(target + 10);
            destination = target;
            startAutomatically = true;
            park();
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

        // Add the next group before the last loaded snap point. The player
        // remains attached, so swiping forward keeps audio and fullscreen.
        function extend(until) {
            while (clips.length < Math.min(rows.length, until)) {
                const clip = slide(rows[clips.length], clips.length);
                clips.push(clip);
                track.appendChild(clip.el);
            }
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
        track.addEventListener("scrollend", () => {
            if (destination === null ||
                Math.abs(track.scrollLeft - clips[destination].el.offsetLeft) <= 1) finishMove();
        }, {passive:true});
        for (const event of ["touchstart", "wheel", "pointerdown"]) {
            track.addEventListener(event, () => { destination = null; }, {passive:true});
        }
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
            destination = null;
            rows = Array.isArray(feeds?.videos) ? feeds.videos.filter(
                v => /^[A-Za-z0-9_-]{11}$/.test(v?.youtube_id || "")
            ) : [];
            clips = [];
            if (!rows.length) {
                showSound();
                previous.forEach(button => { button.disabled = true; });
                next.forEach(button => { button.disabled = true; });
                const link = empty.cloneNode(true);
                if (feeds) link.textContent = "No Shorts available. Browse videos →";
                track.replaceChildren(link);
                return;
            }
            track.replaceChildren();
            current = Math.max(0, rows.findIndex(c => c.youtube_id === lastId));
            extend(current + 10);
            showSound();
            align();
        };
    }

    // Upgrade the small feed variants for Home only. Other publishers keep
    // their exact URL. All candidates, including larger versions, must pass.
    function articleImageURL(value) {
        if (!value) return "";
        let url;
        try { url = new URL(value); } catch (_) { return ""; }
        if (url.protocol !== "https:" || url.username || url.password || url.port) return "";
        if (url.hostname === "ichef.bbci.co.uk") {
            url.pathname = url.pathname
                .replace(/^\/(ace\/standard|news)\/(\d+)\//, (original, path, size) =>
                    Number(size) < 1280 ? "/" + path + "/1280/" : original)
                .replace(/^\/images\/ic\/(\d+)x(?:n|\d+)\//, (original, size) =>
                    Number(size) < 1280 ? "/images/ic/1280x720/" : original);
        } else if (url.hostname === "cdn.arstechnica.net" &&
                   url.pathname.startsWith("/wp-content/uploads/")) {
            url.pathname = url.pathname.replace(/-\d+x\d+(?=\.(?:webp|png|jpe?g)$)/i, "");
        }
        return url.href;
    }

    // The dimensions reject small files. Check real edge detail too so that a
    // tiny photo resized onto a large canvas is unlikely to pass as a feature.
    function articlePhotoReady(image) {
        const w = image.naturalWidth, h = image.naturalHeight;
        if (!(w >= 1200 && h >= 630 && w / h >= 1.25 && w / h <= 2.4)) return false;
        const canvas = document.createElement("canvas");
        const width = canvas.width = 720, height = canvas.height = 360;
        const ctx = canvas.getContext("2d", {willReadFrequently:true});
        if (!ctx) return false;
        const scale = Math.max(width / w, height / h);
        ctx.drawImage(image, (width - w * scale) / 2, (height - h * scale) / 2,
                      w * scale, h * scale);
        const rgba = ctx.getImageData(0, 0, width, height).data;
        const gray = new Uint8Array(width * height);
        for (let i = 0, k = 0; i < gray.length; i++, k += 4) {
            gray[i] = (3 * rgba[k] + 6 * rgba[k+1] + rgba[k+2]) / 10;
        }
        let detail = 0, contrast = 0, samples = 0;
        for (let y = 3; y < height - 3; y += 2) {
            for (let x = 3; x < width - 3; x += 2) {
                const i = y * width + x;
                const l = gray[i-1], r = gray[i+1], t = gray[i-width], b = gray[i+width];
                detail += (4 * gray[i] - l - r - t - b) ** 2;
                contrast += (l - r) ** 2 + (t - b) ** 2;
                samples++;
            }
        }
        return contrast > 60 * samples && detail > 45 * samples && detail > .23 * contrast;
    }

    function checkPhoto(url, signal) {
        return new Promise(resolve => {
            const image = new Image();
            image.alt = "";
            image.referrerPolicy = "no-referrer";
            image.crossOrigin = "anonymous";
            image.decoding = "async";
            const timeout = setTimeout(cancel, 5000);
            function finish(result) {
                clearTimeout(timeout);
                signal.removeEventListener("abort", cancel);
                image.onload = image.onerror = null;
                if (!result) image.removeAttribute("src");
                resolve(result);
            }
            function cancel() { finish(null); }
            signal.addEventListener("abort", cancel, {once:true});
            image.onerror = cancel;
            image.onload = () => {
                try { finish(articlePhotoReady(image) ? image : null); }
                catch (_) { cancel(); } // No unverifiable photo on Home.
            };
            image.src = url;
        });
    }

    function initializeFeed(feed) {
        if (feed.dataset.discoverFeed === "videos") return initializeShorts(feed);

        const track = feed.querySelector("[data-carousel-track]");
        const previous = feed.querySelector("[data-carousel-prev]");
        const next = feed.querySelector("[data-carousel-next]");
        if (!track || !previous || !next) return;

        const placeholder = track.firstElementChild.cloneNode(true);
        let slides = [];
        let batch = null;

        // Preserve the recommendation order. Check only the current article
        // and the next one until the reader starts moving through the cards.
        async function fill() {
            const work = batch;
            if (!work || work.busy || !track.clientWidth) return;
            work.busy = true;
            try {
                while (work.index < work.rows.length) {
                    if (slides.length >= 2 &&
                        slides[slides.length - 1].offsetLeft > track.scrollLeft + 4) break;
                    const item = work.rows[work.index++];
                    const url = articleImageURL(item?.thumbnail_url);
                    if (!url || work.seen.has(url)) continue;
                    work.seen.add(url);
                    const image = await checkPhoto(url, work.controller.signal);
                    if (work !== batch || work.controller.signal.aborted) return;
                    if (!image) continue;
                    const node = placeholder.cloneNode(true);
                    node.removeAttribute("data-placeholder");
                    node.dataset.title = item.title;
                    node.querySelector("strong").textContent = item.title;
                    node.querySelector(".home-discover-image").replaceChildren(image);
                    if (slides.length) track.appendChild(node);
                    else track.replaceChildren(node);
                    slides.push(node);
                    updateControls();
                }
            } finally {
                work.busy = false;
            }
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

        function updateArticles() {
            updateControls();
            fill();
        }
        track.addEventListener("scroll", updateArticles, {passive:true});
        if ("ResizeObserver" in window) new ResizeObserver(updateArticles).observe(track);
        else window.addEventListener("resize", updateArticles, {passive:true});

        return feeds => {
            batch?.controller.abort();
            const rows = feeds?.articles;
            batch = Array.isArray(rows) && rows.length ? {
                rows, index:0, seen:new Set(), controller:new AbortController()
            } : null;
            slides = [];
            track.replaceChildren(placeholder.cloneNode(true));
            track.scrollLeft = 0;
            updateArticles();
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
