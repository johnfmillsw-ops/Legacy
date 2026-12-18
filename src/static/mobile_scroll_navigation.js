(() => {
    "use strict";

    const body = document.body;
    const header = document.querySelector(".legacy-mobile-header");
    const bottom = document.querySelector(".legacy-mobile-nav");
    if (!body || !header || !bottom || !window.matchMedia) return;

    // The conversation screen has its own nested scroll areas and composer.
    // Preserve its existing viewport and stable navigation.
    if (body.dataset.activePage === "messages") return;

    const mobile = window.matchMedia("(max-width: 900px)");
    const READY = "legacy-scroll-nav-ready";
    const HIDDEN = "legacy-scroll-nav-hidden";
    const DOWN_DISTANCE = 20;
    const UP_DISTANCE = 12;
    const TOP_DISTANCE = 12;
    let active = false, hidden = false, frame = null;
    let lastY = 0, direction = 0, distance = 0;

    function scrollPosition() {
        // Clamp elastic overscroll on iOS so a bounce is not a direction change.
        const root = document.scrollingElement || document.documentElement;
        const limit = Math.max(0, root.scrollHeight - root.clientHeight);
        return Math.max(0, Math.min(limit, root.scrollTop));
    }

    function setHidden(value) {
        if (hidden === value) return;
        hidden = value;
        body.classList.toggle(HIDDEN, value);
    }

    function cancelFrame() {
        if (frame !== null) window.cancelAnimationFrame(frame);
        frame = null;
    }

    function reset() {
        cancelFrame();
        setHidden(false);
        lastY = scrollPosition();
        direction = 0;
        distance = 0;
    }

    function isEditing(node) {
        return !!(node && (
            node.isContentEditable ||
            (node.matches && node.matches("textarea, select, input:not([type='hidden'])")
             && !node.disabled && !node.readOnly)
        ));
    }

    function keepVisible() {
        const focused = document.activeElement;
        const navFocus = focused && (header.contains(focused) || bottom.contains(focused));
        return isEditing(focused)
            || !!(navFocus && focused.matches && focused.matches(":focus-visible"))
            || !!header.querySelector(".legacy-account-menu[open], [data-alert-trigger][aria-expanded='true']")
            || !!document.querySelector("dialog[open]");
    }

    function processScroll() {
        frame = null;
        if (!active || document.hidden) return;
        const y = scrollPosition();
        if (y <= TOP_DISTANCE || keepVisible()) {
            setHidden(false);
            lastY = y;
            direction = 0;
            distance = 0;
            return;
        }

        const delta = y - lastY;
        lastY = y;
        if (delta === 0) return;
        const nextDirection = delta > 0 ? 1 : -1;
        if (direction !== nextDirection) {
            direction = nextDirection;
            distance = 0;
        }
        distance += Math.abs(delta);

        // Wait until the original header has scrolled past its own height;
        // this prevents a blank strip at the very top of short scrolls.
        if (direction > 0 && distance >= DOWN_DISTANCE && y >= header.offsetHeight) {
            setHidden(true);
        } else if (direction < 0 && distance >= UP_DISTANCE) {
            setHidden(false);
        }
    }

    function onScroll() {
        if (!active || document.hidden || frame !== null) return;
        frame = window.requestAnimationFrame(processScroll);
    }

    function onFocus(event) {
        if (!active) return;
        const node = event.target;
        if (header.contains(node) || bottom.contains(node) || isEditing(node)) reset();
    }

    function onVisibility() {
        if (active) reset();
    }

    function changeMode() {
        if (mobile.matches && !active) {
            active = true;
            body.classList.add(READY);
            reset();
            window.addEventListener("scroll", onScroll, {passive: true});
            document.addEventListener("focusin", onFocus);
            document.addEventListener("visibilitychange", onVisibility);
            window.addEventListener("pageshow", reset);
            window.addEventListener("pagehide", reset);
            window.addEventListener("orientationchange", reset);
        } else if (!mobile.matches && active) {
            active = false;
            reset();
            body.classList.remove(READY, HIDDEN);
            window.removeEventListener("scroll", onScroll);
            document.removeEventListener("focusin", onFocus);
            document.removeEventListener("visibilitychange", onVisibility);
            window.removeEventListener("pageshow", reset);
            window.removeEventListener("pagehide", reset);
            window.removeEventListener("orientationchange", reset);
        }
    }

    if (mobile.addEventListener) mobile.addEventListener("change", changeMode);
    else mobile.addListener(changeMode);
    changeMode();
})();
