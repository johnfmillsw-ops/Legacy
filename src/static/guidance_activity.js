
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


    function element(tag, className, text) {
        const node = document.createElement(tag);
        node.className = className;
        node.textContent = text || "";
        return node;
    }

    function render(jobs) {
        const active = jobs.filter(job =>
            job.status === "queued" ||
            job.status === "running"
        );

        const finished = jobs.filter(job =>
            job.status === "completed" ||
            job.status === "failed"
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

                        const csrf = document.querySelector(
                            'meta[name="guidance-csrf-token"]'
                        );

                        try {
                            const body = new URLSearchParams();

                            if (csrf) {
                                body.set("_csrf_token", csrf.content);
                            }

                            await fetch(
                                "/api/guidance/jobs/" +
                                encodeURIComponent(job.id) +
                                "/acknowledge",
                                {
                                    method: "POST",
                                    credentials: "same-origin",
                                    body: body,
                                    keepalive: true
                                }
                            );

                        } catch (error) {
                            console.warn(
                                "Notification acknowledgment unavailable."
                            );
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

                window.location.replace(
                    "/guidance?job=" +
                    encodeURIComponent(completed.id)
                );

                return;
            }
        }



        window.dispatchEvent(new CustomEvent(
            "legacy:guidance-status",
            {detail: jobs}
        ));
    }

    async function refresh() {
        if (polling) return;

        polling = true;

        let delay = 5000;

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
                panel.hidden = true;
                return;
            }

            if (!response.ok) {
                throw new Error("Status unavailable");
            }

            const data = await response.json();

            if (data.success) {
                render(data.jobs || []);

                if (data.jobs.some(job =>
                    job.status === "queued" ||
                    job.status === "running"
                )) {
                    delay = 2000;
                }
            }

        } catch (error) {
            delay = 10000;

        } finally {
            polling = false;
            clearTimeout(timer);
            timer = setTimeout(refresh, delay);
        }
    }

    window.addEventListener(
        "legacy:guidance-queued",
        function (event) {
            latestSubmittedJob = event.detail.job_id;
            clearTimeout(timer);
            refresh();
        }
    );

    window.addEventListener("pageshow", refresh);

    document.addEventListener(
        "visibilitychange",
        function () {
            if (!document.hidden) refresh();
        }
    );

    refresh();
})();
