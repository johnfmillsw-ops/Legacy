(() => {
    "use strict";

    const badges = Array.from(
        document.querySelectorAll("[data-tag-notification]")
    );

    if (!badges.length) return;

    let loading = false;
    let lastRefresh = 0;
    let refreshPending = false;

    function render(total) {
        badges.forEach(badge => {
            badge.hidden = total === 0;
            badge.textContent = total > 99
                ? "99+"
                : String(total);

            const link = badge.closest("a");

            if (!link) return;

            const destination = new URL(
                link.href,
                window.location.origin
            );

            if (total > 0) {
                destination.searchParams.set(
                    "tags", "incoming"
                );

                link.setAttribute(
                    "aria-label",
                    `Friends, ${total} pending historical tags`
                );
            } else {
                destination.searchParams.delete("tags");
                link.removeAttribute("aria-label");
            }

            link.href = destination.toString();
        });
    }

    async function refresh(force = false, initial = false) {
        if (document.hidden) return;

        if (loading) {
            if (force) refreshPending = true;
            return;
        }

        if (!force && Date.now() - lastRefresh < 10000) {
            return;
        }

        loading = true;
        lastRefresh = Date.now();

        try {
            if (initial && window.LegacyNavigationStart) {
                const summary = await window.LegacyNavigationStart;
                if (summary?.denied || document.hidden) return;
                const total = summary?.tags?.total;
                if (Number.isSafeInteger(total) && total >= 0) {
                    render(total);
                    return;
                }
            }
            const response = await fetch(
                "/api/memory-tags/notifications",
                {
                    credentials: "same-origin",
                    cache: "no-store",
                }
            );

            if (!response.ok) return;

            const data = await response.json();

            if (
                data.success &&
                Number.isInteger(data.total) &&
                data.total >= 0
            ) {
                render(data.total);
            }
        } catch (error) {
            console.warn(
                "Historical tag notifications unavailable.",
                error
            );
        } finally {
            loading = false;

            if (refreshPending) {
                refreshPending = false;
                refresh(true);
            }
        }
    }

    document.addEventListener(
        "visibilitychange",
        () => {
            if (!document.hidden) refresh();
        }
    );

    window.addEventListener(
        "focus",
        () => refresh()
    );

    window.addEventListener(
        "pageshow",
        event => {
            if (event.persisted) refresh(true);
        }
    );

    window.addEventListener(
        "legacy:tags-changed",
        () => refresh(true)
    );

    refresh(true, true);
})();
