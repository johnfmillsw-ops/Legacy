(() => {
    "use strict";

    const world = document.getElementById(
        "friendGuidanceWorld"
    );

    if (!world) return;

    const openButton = document.getElementById(
        "friendGuidanceOpen"
    );

    const conversation = document.getElementById(
        "friendGuidanceConversation"
    );

    const messages = document.getElementById(
        "friendGuidanceMessages"
    );

    const status = document.getElementById(
        "friendGuidanceStatus"
    );

    const form = document.getElementById(
        "friendGuidanceForm"
    );

    const question = document.getElementById(
        "friendGuidanceQuestion"
    );

    const sendButton = document.getElementById(
        "friendGuidanceSend"
    );

    const subject = world.dataset.subjectName;
    const submitUrl = world.dataset.submitUrl;
    const historyUrl = world.dataset.historyUrl;
    const voiceTemplate = document.getElementById("friendGuidancePlaybackTemplate");
    const voiceCredits = document.getElementById("friendVoiceCredits");
    const voicePlayer = world.dataset.voiceEnabled === "true" && voiceTemplate &&
        window.LegacyGuidanceAudio?.create({
            csrf: form.querySelector('[name="_csrf_token"]').value,
            credits: Number(world.dataset.voiceCredits),
            onCredits: remaining => { if (voiceCredits) voiceCredits.textContent = String(remaining); },
        });

    const jobs = new Map();

    let opened = false;
    let available = false;
    let submitting = false;
    let polling = false;
    let pollTimer = null;
    let pollDelay = 1500;

    function setStatus(message) {
        status.textContent = message || "";
    }

    function pendingJobs() {
        return Array.from(jobs.values()).filter(
            job => (
                job.status === "queued" ||
                job.status === "running"
            )
        );
    }

    function updateControls() {
        sendButton.disabled = (
            !available ||
            submitting ||
            pendingJobs().length > 0 ||
            !question.value.trim()
        );
    }

    function addMessage(author, content, type, voiceJob = null) {
        const article = document.createElement("article");

        article.className =
            "friend-guidance-message " +
            "friend-guidance-message-" + type;

        const heading = document.createElement("span");

        heading.className =
            "friend-guidance-message-author";

        heading.textContent = author;

        const body = document.createElement("div");

        body.className =
            "friend-guidance-message-body";

        body.textContent = content;

        article.append(heading, body);
        messages.appendChild(article);
        if (voicePlayer && voiceJob && typeof content === "string" &&
            content.trim() && Array.from(content.trim()).length <= 4000) {
            const controls = voiceTemplate.content.firstElementChild.cloneNode(true);
            article.appendChild(controls);
            voicePlayer.bind(controls, voiceJob.id, {
                text: content,
                endpoint: submitUrl + "/" + encodeURIComponent(voiceJob.id) + "/speak",
            });
        }
    }

    function renderConversation() {
        messages.replaceChildren();

        const ordered = Array.from(jobs.values());

        for (const job of ordered) {
            if (job.question) {
                addMessage(
                    "You",
                    job.question,
                    "visitor"
                );
            }

            if (
                job.status === "completed" &&
                job.answer
            ) {
                addMessage(
                    subject + " · Legacy",
                    job.answer,
                    "legacy",
                    job
                );
            }

            if (job.status === "failed") {
                addMessage(
                    "Legacy",
                    job.error_message ||
                    "Unable to complete this response.",
                    "legacy"
                );
            }
        }

        if (voicePlayer) voicePlayer.prune();
        messages.scrollTop = messages.scrollHeight;

        updateControls();
    }

    function stopPolling() {
        if (pollTimer !== null) {
            clearTimeout(pollTimer);
            pollTimer = null;
        }
    }

    function disableConversation(message) {
        available = false;

        stopPolling();

        jobs.clear();
        if (voicePlayer) voicePlayer.clear();
        messages.replaceChildren();
        if (voicePlayer) voicePlayer.prune();

        setStatus(message);
        updateControls();
    }

    async function requestJson(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });

        if (response.redirected) {
            const error = new Error(
                "Please sign in again."
            );

            error.status = 401;
            throw error;
        }

        let data;

        try {
            data = await response.json();
        } catch {
            const error = new Error(
                "Unable to connect to Guidance."
            );

            error.status = response.status;
            throw error;
        }

        if (!response.ok || !data.success) {
            const error = new Error(
                data.error || "Guidance is unavailable."
            );

            error.status = response.status;
            throw error;
        }

        return data;
    }

    function schedulePolling(delay = pollDelay) {
        stopPolling();

        if (
            !opened ||
            !available ||
            document.hidden ||
            !pendingJobs().length
        ) {
            return;
        }

        pollTimer = setTimeout(
            pollPendingJobs,
            delay
        );
    }

    async function pollPendingJobs() {
        if (
            polling ||
            !available ||
            document.hidden
        ) {
            return;
        }

        polling = true;

        try {
            for (const job of pendingJobs()) {
                const url =
                    submitUrl + "/" +
                    encodeURIComponent(job.id);

                try {
                    const data = await requestJson(url);

                    jobs.set(job.id, data.job);

                } catch (error) {
                    if (error.status === 404) {
                        jobs.delete(job.id);
                        continue;
                    }

                    throw error;
                }
            }

            renderConversation();

            pollDelay = 1500;

            setStatus(
                pendingJobs().length
                    ? "Preparing a response..."
                    : ""
            );

        } catch (error) {
            if (
                error.status === 401 ||
                error.status === 403
            ) {
                disableConversation(error.message);
                return;
            }

            setStatus(
                "Connection interrupted. Reconnecting..."
            );

            pollDelay = Math.min(
                pollDelay * 2,
                15000
            );

        } finally {
            polling = false;
            schedulePolling();
        }
    }

    async function loadHistory() {
        setStatus("Opening conversation...");

        const data = await requestJson(
            historyUrl + "?limit=20"
        );

        jobs.clear();

        for (const job of data.jobs.slice().reverse()) {
            jobs.set(job.id, job);
        }

        available = true;

        renderConversation();

        setStatus(
            pendingJobs().length
                ? "Preparing a response..."
                : ""
        );

        schedulePolling();
    }

    openButton.addEventListener("click", async () => {
        if (opened) return;

        opened = true;
        openButton.hidden = true;
        conversation.hidden = false;

        try {
            await loadHistory();
            question.focus();

        } catch (error) {
            disableConversation(error.message);

            opened = false;
            openButton.hidden = false;
            openButton.textContent = "Try again";
        }
    });

    question.addEventListener(
        "input",
        updateControls
    );

    form.addEventListener("submit", async event => {
        event.preventDefault();

        const text = question.value.trim();

        if (
            !available ||
            submitting ||
            pendingJobs().length ||
            !text ||
            text.length > 4000
        ) {
            return;
        }

        submitting = true;
        updateControls();

        setStatus("Sending question...");

        const body = new FormData(form);
        body.set("question", text);

        try {
            const data = await requestJson(
                submitUrl,
                {
                    method: "POST",
                    body
                }
            );

            jobs.set(data.job_id, {
                id: data.job_id,
                question: text,
                status: data.status
            });

            question.value = "";

            renderConversation();

            setStatus("Preparing a response...");

            pollDelay = 1500;
            schedulePolling();

        } catch (error) {
            if (
                error.status === 401 ||
                error.status === 403
            ) {
                disableConversation(error.message);
            } else {
                setStatus(error.message);
            }

        } finally {
            submitting = false;
            updateControls();
        }
    });

    document.addEventListener(
        "visibilitychange",
        () => {
            if (document.hidden) {
                stopPolling();
            } else {
                schedulePolling(0);
            }
        }
    );

    window.addEventListener(
        "pagehide",
        stopPolling
    );

    window.addEventListener(
        "pageshow",
        () => schedulePolling(0)
    );

    updateControls();
})();
