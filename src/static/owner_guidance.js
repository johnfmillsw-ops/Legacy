/* Account-holder Guidance: the existing job queue drives one conversation. */
(function () {
    "use strict";

    const conversation = document.getElementById("ownerGuidanceConversation");
    const template = document.getElementById("ownerGuidanceMessageTemplate");
    const end = document.getElementById("ownerGuidanceEnd");
    const older = document.getElementById("guidanceOlder");
    const form = document.getElementById("guidanceForm");
    const input = document.getElementById("guidanceQuestion");
    const send = document.getElementById("guidanceSend");
    const loading = document.getElementById("guidanceLoading");
    if (!conversation || !template || !end || !older || !form || !input || !send || !loading) return;

    const loadingText = loading.lastElementChild;
    const csrf = form.querySelector('input[name="_csrf_token"]').value;
    const voiceEnabled = conversation.dataset.voiceEnabled === "true";
    const voiceEndpoint = conversation.dataset.voiceEndpoint;
    const focusId = new URLSearchParams(window.location.search).get("job");
    const fallback = Array.from(conversation.querySelectorAll("[data-guidance-fallback]"));
    const jobs = new Map();
    const nodes = new Map();
    const acking = new Set();
    const reconciling = new Set();
    const terminal = new Set(["completed", "failed"]);
    const validStates = new Set(["queued", "running", "completed", "failed"]);
    let submitting = false;
    let historyBusy = false;
    let historyLoaded = false;
    let olderCursor = null;
    let ownSubmission = null;
    let notice = "";
    let fallbackRemoved = false;

    async function requestJson(url, options = {}) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options,
        });
        if (response.redirected || response.status === 401 || response.status === 403) {
            throw new Error("Your session or Guidance access has changed. Please reopen Guidance.");
        }
        let data;
        try { data = await response.json(); }
        catch (_) { throw new Error("Guidance is temporarily unavailable."); }
        if (!response.ok || !data.success) {
            throw new Error(data.error || "Guidance is temporarily unavailable.");
        }
        return data;
    }

    function resizeInput() {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 160) + "px";
    }

    function isActive(job) {
        return job.status === "queued" || job.status === "running";
    }

    function hasActive() {
        return Array.from(jobs.values()).some(isActive);
    }

    function syncComposer() {
        const working = hasActive();
        input.readOnly = submitting;
        send.disabled = submitting || working || (historyBusy && !historyLoaded);
        if (submitting) {
            loading.hidden = false;
            loadingText.textContent = "Submitting your request...";
        } else if (notice) {
            loading.hidden = false;
            loadingText.textContent = notice;
        } else if (working) {
            loading.hidden = false;
            loadingText.textContent =
                "Legacy is working on your response. You can continue using the app.";
        } else {
            loading.hidden = true;
        }
    }

    function collectionsFor(job) {
        const action = job.action_result;
        return job.status === "completed" && action && action.status === "completed" &&
            Array.isArray(action.collections) ? action.collections : [];
    }

    async function acknowledge(job) {
        if (!job || !terminal.has(job.status) || job.acknowledged_utc || acking.has(job.id)) return;
        acking.add(job.id);
        try {
            const body = new URLSearchParams({_csrf_token: csrf});
            await requestJson("/api/guidance/jobs/" + encodeURIComponent(job.id) + "/acknowledge", {
                method: "POST", body, keepalive: true,
            });
            const current = jobs.get(job.id);
            if (current) current.acknowledged_utc = current.acknowledged_utc || new Date().toISOString();
        } catch (error) {
            // Acknowledgment only dismisses the activity notification; the
            // response remains available. Retry on a later status update.
            console.warn("Guidance acknowledgment unavailable.");
        } finally {
            acking.delete(job.id);
        }
    }

    function acknowledgeVisible() {
        if (document.hidden) return;
        jobs.forEach(job => {
            if (nodes.has(job.id) && terminal.has(job.status) && !collectionsFor(job).length) {
                void acknowledge(job);
            }
        });
    }

    /* One player at a time. Keep the existing signed-token voice endpoint,
       consent disclosure, pause/resume/replay and cleanup behavior. */
    const audio = new Audio();
    audio.preload = "none";
    let voice = null;
    let audioUrl = null;
    let voiceState = "idle";
    let voiceGeneration = 0;

    function voiceControls(state, message = "") {
        voiceState = state;
        if (!voice) return;
        voice.label.textContent = state === "loading" ? "Preparing voice..." :
            state === "playing" ? "Pause" :
            state === "paused" ? "Resume" :
            audioUrl ? "Play again" : "Read aloud";
        voice.speak.disabled = state === "loading";
        voice.stop.disabled = state === "idle" || state === "loading";
        voice.status.textContent = message;
    }

    function clearVoice() {
        voiceGeneration++;
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        if (audioUrl) URL.revokeObjectURL(audioUrl);
        audioUrl = null;
        voiceControls("idle");
        voice = null;
    }

    async function playAudio(generation) {
        try {
            await audio.play();
            if (generation !== voiceGeneration || !voice) return;
            voiceControls("playing", "Reading aloud...");
        } catch (_) {
            if (generation === voiceGeneration && voice) {
                voiceControls("idle", "Audio is ready. Press Play again.");
            }
        }
    }

    async function chooseVoice(player) {
        if (voice === player && voiceState === "loading") return;
        if (voice !== player) {
            clearVoice();
            voice = player;
        }
        if (voiceState === "playing") {
            voiceGeneration++;
            audio.pause();
            voiceControls("paused", "Playback paused.");
            return;
        }
        if (voiceState === "paused") {
            await playAudio(++voiceGeneration);
            return;
        }
        if (audioUrl) {
            audio.currentTime = 0;
            await playAudio(++voiceGeneration);
            return;
        }

        const generation = ++voiceGeneration;
        voiceControls("loading", "Preparing voice...");
        try {
            let token = player.fallbackToken;
            if (player.jobId) {
                const details = await requestJson(
                    "/api/guidance/jobs/" + encodeURIComponent(player.jobId)
                );
                token = details.voice_token;
            }
            if (!token) throw new Error("Voice playback is unavailable.");
            if (generation !== voiceGeneration || voice !== player) return;

            const body = new URLSearchParams({
                _csrf_token: csrf,
                voice_token: token,
                voice_consent: "yes",
            });
            const response = await fetch(voiceEndpoint, {
                method: "POST",
                credentials: "same-origin",
                cache: "no-store",
                body,
            });
            if (!response.ok || response.redirected) {
                if (response.status === 403) throw new Error("Voice playback is unavailable.");
                if (response.status === 400) throw new Error("This response cannot be played aloud.");
                if (response.status === 429) throw new Error("Voice playback is temporarily unavailable.");
                throw new Error("Unable to prepare voice. Please try again later.");
            }
            if (!(response.headers.get("Content-Type") || "").includes("audio/mpeg")) {
                throw new Error("Unable to load voice playback.");
            }
            const blob = await response.blob();
            if (generation !== voiceGeneration || voice !== player) return;
            audioUrl = URL.createObjectURL(blob);
            audio.src = audioUrl;
            await playAudio(generation);
        } catch (error) {
            if (generation === voiceGeneration && voice === player) {
                voiceControls("idle", error.message || "Voice playback unavailable.");
            }
        }
    }

    function wireVoice(controls, jobId, fallbackToken = null) {
        if (!controls || controls.dataset.voiceBound === "true") return;
        const player = {
            controls, jobId, fallbackToken,
            speak: controls.querySelector("[data-owner-speak], #legacySpeak"),
            label: controls.querySelector("[data-owner-speak-label], #legacySpeakLabel"),
            stop: controls.querySelector("[data-owner-stop], #legacyStop"),
            status: controls.querySelector("[data-owner-speech-status], #legacySpeechStatus"),
        };
        if (!player.speak || !player.label || !player.stop || !player.status) return;
        controls.dataset.voiceBound = "true";
        player.speak.addEventListener("click", () => void chooseVoice(player));
        player.stop.addEventListener("click", () => {
            if (voice !== player) return;
            voiceGeneration++;
            audio.pause();
            if (audioUrl) audio.currentTime = 0;
            voiceControls("idle");
        });
    }

    audio.addEventListener("ended", () => {
        if (voice) voiceControls("idle", "Playback complete.");
    });
    audio.addEventListener("error", () => {
        if (voice && voiceState !== "loading") voiceControls("idle", "Unable to play the generated audio.");
    });
    window.addEventListener("pagehide", clearVoice);
    const fallbackPlayer = document.getElementById("legacyPlayback");
    if (fallbackPlayer) wireVoice(fallbackPlayer, focusId, fallbackPlayer.dataset.token);

    function renderCollections(target, job) {
        target.replaceChildren();
        collectionsFor(job).forEach(collection => {
            if (!collection || typeof collection !== "object") return;
            const journal = collection.type === "journal" || collection.collection_type === "journal";
            const link = document.createElement("a");
            link.className = "legacy-button";
            link.textContent = (journal ? "Open journal" : "View archive") +
                (collection.title ? ": " + String(collection.title) : "");
            link.href = journal ?
                (collection.native_journal_id ? "/journal?journal_id=" +
                    encodeURIComponent(collection.native_journal_id) : "/journal") :
                "/collections";
            link.addEventListener("click", event => {
                if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                event.preventDefault();
                void acknowledge(job).finally(() => window.location.assign(link.href));
            });
            target.appendChild(link);
        });
    }

    function createNodes(job) {
        const fragment = template.content.cloneNode(true);
        const user = fragment.querySelector(".guidance-user-message");
        const answer = fragment.querySelector(".guidance-answer");
        user.dataset.guidanceJob = job.id;
        answer.dataset.guidanceJob = job.id;
        conversation.insertBefore(fragment, end);
        const item = {
            user, answer,
            question: user.querySelector("[data-owner-question]"),
            body: answer.querySelector("[data-owner-answer]"),
            actions: answer.querySelector("[data-owner-actions]"),
            playback: answer.querySelector("[data-owner-playback]"),
            painted: null,
        };
        nodes.set(job.id, item);
        return item;
    }

    function paint(job, item) {
        const actionKey = JSON.stringify(job.action_result || null);
        const signature = JSON.stringify([job.question, job.answer, job.status, job.error_message, actionKey]);
        if (signature === item.painted) return;
        item.painted = signature;
        item.question.textContent = job.question || "";
        item.body.textContent = job.status === "completed" ?
            (job.answer || "No response was returned.") :
            job.status === "failed" ?
                (job.error_message || "Guidance could not complete your request. Please try again.") :
                (job.status === "queued" ? "Waiting for Legacy..." : "Exploring your question...");
        renderCollections(item.actions, job);

        const canPlay = voiceEnabled && job.status === "completed" &&
            typeof job.answer === "string" && job.answer.trim().length > 0 &&
            job.answer.trim().length <= 4000;
        item.playback.style.display = canPlay ? "" : "none";
        if (canPlay) wireVoice(item.playback, job.id);
    }

    function chronological(a, b) {
        const difference = Date.parse(a.created_utc || "") - Date.parse(b.created_utc || "");
        if (Number.isFinite(difference) && difference) return difference;
        return a.id.localeCompare(b.id);
    }

    function arrange() {
        const ordered = Array.from(jobs.values()).sort(chronological);
        let reference = end;
        for (let index = ordered.length - 1; index >= 0; index--) {
            const job = ordered[index];
            const item = nodes.get(job.id) || createNodes(job);
            paint(job, item);
            if (item.answer.nextElementSibling !== reference) {
                conversation.insertBefore(item.answer, reference);
            }
            if (item.user.nextElementSibling !== item.answer) {
                conversation.insertBefore(item.user, item.answer);
            }
            reference = item.user;
        }
        if (ordered.length) {
            const empty = conversation.querySelector(".guidance-empty");
            if (empty) empty.remove();
        }
    }

    function merge(rows) {
        if (!Array.isArray(rows)) return;
        for (const row of rows) {
            if (!row || typeof row.id !== "string" || !validStates.has(row.status)) continue;
            const prior = jobs.get(row.id);
            if (prior && terminal.has(prior.status) && !terminal.has(row.status)) continue;
            const next = {...prior, ...row};
            // History uses precise ISO dates; a notification can use a
            // coarser HTTP date. Preserve a server-provided precise date.
            if (prior && prior.created_utc && prior.created_utc.includes("T") &&
                row.created_utc && !row.created_utc.includes("T") && !prior.localDate) {
                next.created_utc = prior.created_utc;
            }
            if (prior && prior.acknowledged_utc) next.acknowledged_utc = prior.acknowledged_utc;
            if (row.created_utc && !row.localDate) next.localDate = false;
            jobs.set(row.id, next);
        }

        arrange();
        if (focusId && jobs.has(focusId) && !fallbackRemoved) {
            if (voice && fallback.some(node => node.contains(voice.controls))) clearVoice();
            fallback.forEach(node => node.remove());
            fallbackRemoved = true;
        }
        acknowledgeVisible();
        if (ownSubmission && jobs.has(ownSubmission) && terminal.has(jobs.get(ownSubmission).status)) {
            const job = nodes.get(ownSubmission);
            ownSubmission = null;
            notice = "";
            if (job && !document.hidden) job.answer.scrollIntoView({block: "end"});
        }
        syncComposer();
    }

    function updateOlder() {
        older.style.display = olderCursor || (!historyLoaded && !historyBusy) ? "" : "none";
        older.disabled = historyBusy;
        older.textContent = historyLoaded ? "Load earlier messages" : "Retry conversation";
    }

    async function loadHistory(before = null, initial = false) {
        if (historyBusy) return;
        historyBusy = true;
        updateOlder();
        syncComposer();
        const first = conversation.querySelector("[data-guidance-job]");
        const priorTop = before && first ? first.getBoundingClientRect().top : null;
        try {
            const url = "/api/guidance/history?limit=20" +
                (before ? "&before=" + encodeURIComponent(before) : "");
            const page = await requestJson(url);
            if (!Array.isArray(page.jobs)) throw new Error("Conversation history unavailable.");
            merge(page.jobs);
            olderCursor = page.has_more && page.next_cursor ? page.next_cursor : null;
            historyLoaded = true;
            notice = "";

            if (initial && focusId && !jobs.has(focusId)) {
                // A notification can point to an exchange outside the first page.
                // The server still enforces the same owner/profile boundary.
                const detail = await requestJson("/api/guidance/jobs/" + encodeURIComponent(focusId));
                if (detail.job) merge([detail.job]);
            }

            if (before && first && priorTop !== null) {
                const delta = first.getBoundingClientRect().top - priorTop;
                if (delta) window.scrollBy(0, delta);
            } else if (initial && !document.hidden) {
                const focused = focusId && nodes.get(focusId);
                if (focused) focused.answer.scrollIntoView({block: "center"});
                else if (!fallback.length || fallbackRemoved) {
                    const last = Array.from(jobs.values()).sort(chronological).at(-1);
                    if (last) nodes.get(last.id).answer.scrollIntoView({block: "end"});
                }
            }
        } catch (error) {
            notice = error.message || "Conversation history could not be loaded.";
        } finally {
            historyBusy = false;
            updateOlder();
            syncComposer();
        }
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question || submitting || hasActive() || (historyBusy && !historyLoaded)) return;
        if (question.length > 4000) {
            notice = "Enter a question between 1 and 4,000 characters.";
            syncComposer();
            return;
        }
        const body = new FormData(form);
        submitting = true;
        notice = "";
        syncComposer();
        try {
            const data = await requestJson("/api/guidance/jobs", {method: "POST", body});
            if (!data.job_id || !validStates.has(data.status)) throw new Error("Invalid Guidance response.");
            ownSubmission = data.job_id;
            merge([{
                id: data.job_id, question, status: data.status,
                created_utc: new Date().toISOString(), localDate: true,
            }]);
            input.value = "";
            resizeInput();
            nodes.get(data.job_id).user.scrollIntoView({block: "end"});
            window.dispatchEvent(new CustomEvent("legacy:guidance-queued", {detail: data}));
        } catch (error) {
            // Retain the user's draft when submission fails.
            notice = error.message || "Unable to submit request.";
        } finally {
            submitting = false;
            syncComposer();
            input.focus();
        }
    });

    input.addEventListener("input", resizeInput);
    input.addEventListener("keydown", event => {
        if (window.matchMedia("(pointer: fine)").matches &&
            event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            if (input.value.trim() && !send.disabled) form.requestSubmit();
        }
    });
    document.querySelectorAll(".guidance-suggestion").forEach(button => {
        button.addEventListener("click", () => {
            if (submitting) return;
            input.value = button.dataset.question;
            resizeInput();
            input.focus();
        });
    });
    older.addEventListener("click", () => {
        void loadHistory(historyLoaded ? olderCursor : null, !historyLoaded);
    });
    window.addEventListener("legacy:guidance-status", event => {
        const rows = event.detail;
        if (!Array.isArray(rows)) return;
        merge(rows);
        // The global notification feed omits acknowledged completed jobs.
        // If another tab acknowledged a job, reconcile our pending bubble
        // with its owner-scoped detail endpoint instead of waiting forever.
        const reported = new Set(rows.map(row => row.id));
        jobs.forEach(job => {
            if (!isActive(job) || reported.has(job.id) || reconciling.has(job.id)) return;
            reconciling.add(job.id);
            void requestJson("/api/guidance/jobs/" + encodeURIComponent(job.id))
                .then(data => {
                    notice = "";
                    if (data.job) merge([data.job]);
                })
                .catch(() => {
                    notice = "Could not confirm the request status. Return to Guidance to retry.";
                    syncComposer();
                })
                .finally(() => reconciling.delete(job.id));
        });
    });
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) acknowledgeVisible();
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) {
            submitting = false;
            resizeInput();
            void loadHistory();
        }
    });

    // The existing global status poller remains the sole recurring poller.
    // It suppresses duplicate normal notifications only on this ready page.
    document.documentElement.dataset.ownerGuidanceReady = "true";
    resizeInput();
    void loadHistory(null, true);
})();
