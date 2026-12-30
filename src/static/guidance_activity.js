
(function () {
    "use strict";

    const panel = document.createElement("aside");

    panel.className = "guidance-activity";
    panel.hidden = true;
    panel.setAttribute("aria-live", "polite");

    document.body.appendChild(panel);

    let polling = false;
    let timer = null;
    const dismissedJobs = new Set();


    function element(tag, className, text) {
        const node = document.createElement(tag);
        node.className = className;
        node.textContent = text || "";
        return node;
    }

    async function acknowledge(jobId) {
        const csrf = document.querySelector(
            'meta[name="guidance-csrf-token"]'
        );
        const body = new URLSearchParams();

        if (csrf) {
            body.set("_csrf_token", csrf.content);
        }

        const response = await fetch(
            "/api/guidance/jobs/" + encodeURIComponent(jobId) + "/acknowledge",
            {method: "POST", credentials: "same-origin", body, keepalive: true}
        );

        if (!response.ok || response.redirected) {
            throw new Error("Notification acknowledgment unavailable.");
        }
    }

    function render(jobs) {
        const active = jobs.filter(job =>
            job.status === "queued" ||
            job.status === "running"
        );

        const inlineConversation =
            window.location.pathname.replace(/\/+$/, "") === "/guidance" &&
            document.documentElement.dataset.ownerGuidanceReady === "true";

        const finished = jobs.filter(job =>
            !dismissedJobs.has(job.id) &&
            (job.status === "completed" || job.status === "failed")
        );

        panel.replaceChildren();

        if (active.length && !inlineConversation) {
            const row = element(
                "div", "guidance-activity-row"
            );

            row.appendChild(
                element("span", "guidance-activity-spinner")
            );

            row.appendChild(element(
                "span",
                "",
                active.length === 1
                    ? "Guidance is working..."
                    : "Guidance: " + active.length + " requests"
            ));

            panel.appendChild(row);
        }


        finished.forEach(job => {

            const row = element(
                "div", "guidance-activity-result"
            );

            const action = job.action_result;

            const collections = (
                job.status === "completed" &&
                action &&
                action.status === "completed" &&
                Array.isArray(action.collections)
            ) ? action.collections : [];

            if (collections.length) {
                const dismiss = element("button", "guidance-activity-dismiss", "×");
                dismiss.type = "button";
                dismiss.setAttribute("aria-label", "Dismiss completed Guidance alert");
                dismiss.addEventListener("click", async function () {
                    if (dismissedJobs.has(job.id)) return;

                    dismissedJobs.add(job.id);
                    row.remove();
                    panel.hidden = !panel.childElementCount;

                    try {
                        await acknowledge(job.id);
                    } catch (error) {
                        dismissedJobs.delete(job.id);
                        console.warn(error);
                        refresh();
                    }
                });
                row.appendChild(dismiss);

                collections.forEach(collection => {

                    const isJournal =
                        collection.type === "journal";

                    row.appendChild(element(
                        "strong",
                        "",
                        isJournal
                            ? "Your journal is ready"
                            : "Your archive is ready"
                    ));

                    row.appendChild(element(
                        "span",
                        "",
                        collection.title
                    ));

                    const link = element(
                        "a",
                        "",
                        isJournal
                            ? (
                                collection.native_journal_id
                                    ? "Open journal"
                                    : "View journals"
                            )
                            : "View archives"
                    );

                    link.href = isJournal
                        ? (
                            collection.native_journal_id
                                ? "/journal?journal_id=" +
                                  encodeURIComponent(
                                      collection.native_journal_id
                                  )
                                : "/journal"
                        )
                        : "/collections";


                    link.addEventListener("click", async function (event) {

                        if (
                            event.ctrlKey ||
                            event.metaKey ||
                            event.shiftKey ||
                            event.altKey
                        ) return;

                        event.preventDefault();

                        const destination = link.href;

                        try {
                            await acknowledge(job.id);
                        } catch (error) {
                            console.warn(error);
                        } finally {
                            window.location.assign(destination);
                        }
                    });

                    row.appendChild(link);
                });

            } else {

                // The account-holder conversation renders the same completed
                // jobs in place. Keep ordinary notifications elsewhere.
                if (inlineConversation) return;

                row.appendChild(element(
                    "strong",
                    "",
                    job.status === "failed"
                        ? "Guidance request interrupted"
                        : action && action.status === "no_matches"
                            ? "No matching memories found"
                            : "Your response is ready"
                ));

                const link = element(
                    "a",
                    "",
                    job.status === "failed"
                        ? "View details"
                        : "View response"
                );

                link.href = "/guidance?job=" +
                    encodeURIComponent(job.id);

                row.appendChild(link);
            }

            panel.appendChild(row);
        });

        panel.hidden = !panel.childElementCount;

        window.dispatchEvent(new CustomEvent(
            "legacy:guidance-status",
            {detail: jobs}
        ));
    }


    const IDLE_INTERVAL = 60000;
    const ACTIVE_INTERVAL = 2000;
    const ERROR_INTERVAL = 10000;

    let refreshPending = false;
    let authorized = true;

    function stopTimer() {
        clearTimeout(timer);
        timer = null;
    }

    const ownerPage = location.pathname.replace(/\/+$/, "") === "/guidance";

    async function jobStatus(initial) {
        if (initial && !ownerPage && window.LegacyNavigationStart) {
            const summary = await window.LegacyNavigationStart;
            if (summary?.denied) return null;
            if (Array.isArray(summary?.jobs)) return summary.jobs;
        }
        const response = await fetch(
            "/api/guidance/jobs" + (ownerPage ? "" : "?summary=1"),
            {credentials: "same-origin", cache: "no-store"}
        );
        if (response.status === 401 || response.status === 403 || response.redirected) return null;
        if (!response.ok) throw new Error("Status unavailable");
        const data = await response.json();
        if (!data.success || !Array.isArray(data.jobs)) throw new Error("Invalid Guidance status");
        return data.jobs;
    }

    async function refresh(initial = false) {
        stopTimer();

        if (document.hidden || !authorized) return;

        if (polling) {
            refreshPending = true;
            return;
        }

        polling = true;
        refreshPending = false;

        let delay = IDLE_INTERVAL;

        try {
            const rows = await jobStatus(initial);
            if (!rows) {
                authorized = false;
                panel.hidden = true;
                return;
            }
            if (document.hidden) return;
            render(rows);

            if (rows.some(job =>
                job.status === "queued" ||
                job.status === "running"
            )) {
                delay = ACTIVE_INTERVAL;
            }

        } catch (error) {
            delay = ERROR_INTERVAL;

        } finally {
            polling = false;
            stopTimer();

            if (authorized && !document.hidden) {
                if (refreshPending) {
                    refreshPending = false;
                    refresh();
                } else {
                    timer = setTimeout(refresh, delay);
                }
            }
        }
    }

    window.addEventListener(
        "legacy:guidance-queued",
        function () {
            refresh();
        }
    );

    document.addEventListener(
        "visibilitychange",
        function () {
            if (document.hidden) {
                stopTimer();
            } else {
                refresh();
            }
        }
    );

    refresh(true);

})();