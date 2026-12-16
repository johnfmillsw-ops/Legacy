
(function () {
    "use strict";

    const panel = document.createElement("aside");

    panel.className = "guidance-activity";
    panel.hidden = true;
    panel.setAttribute("aria-live", "polite");

    document.body.appendChild(panel);

    let polling = false;
    let timer = null;
    let latestSubmittedJob = null;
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

        const finished = jobs.filter(job =>
            !dismissedJobs.has(job.id) &&
            (job.status === "completed" || job.status === "failed")
        );

        panel.replaceChildren();

        if (active.length) {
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

        const currentPage = window.location.pathname
            .replace(/\/+$/, "");

        if (
            currentPage === "/guidance" &&
            latestSubmittedJob
        ) {
            const completed = finished.find(
                job => job.id === latestSubmittedJob
            );

            const input = document.getElementById(
                "guidanceQuestion"
            );

            const hasDraft = input && input.value.trim();

            const audioPlaying = Array.from(
                document.querySelectorAll("audio")
            ).some(audio => !audio.paused);

            if (
                completed &&
                !(
                    completed.action_result &&
                    completed.action_result.status === "completed" &&
                    completed.action_result.collections &&
                    completed.action_result.collections.length
                ) &&
                !hasDraft &&
                !audioPlaying &&
                !document.hidden
            ) {
                latestSubmittedJob = null;

                // Insert the answer into the conversation without reloading
                fetch("/api/guidance/jobs/" + encodeURIComponent(completed.id), {
                    credentials: "same-origin",
                    cache: "no-store"
                })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.success && data.answer) {
                        const conversation = document.querySelector(".guidance-conversation");
                        if (conversation) {
                            const article = document.createElement("article");
                            article.className = "guidance-answer";
                            article.innerHTML =
                                '<div class="guidance-answer-body">' +
                                    '<div class="guidance-answer-heading">Legacy</div>' +
                                    '<div class="guidance-answer-content">' +
                                        data.answer +
                                    '</div>' +
                                '</div>';
                            conversation.appendChild(article);
                            conversation.scrollTop = conversation.scrollHeight;
                        }
                    }
                })
                .catch(function (err) {
                    console.warn(err);
                });

                return;
            }
        }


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

    async function refresh() {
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
            const response = await fetch(
                "/api/guidance/jobs",
                {
                    credentials: "same-origin",
                    cache: "no-store"
                }
            );

            if (
                response.status === 401 ||
                response.status === 403 ||
                response.redirected
            ) {
                authorized = false;
                panel.hidden = true;
                return;
            }

            if (!response.ok) {
                throw new Error("Status unavailable");
            }

            const data = await response.json();

            if (!data.success || !Array.isArray(data.jobs)) {
                throw new Error("Invalid Guidance status");
            }

            render(data.jobs);

            if (data.jobs.some(job =>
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
        function (event) {
            latestSubmittedJob = event.detail.job_id;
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

    refresh();

})();