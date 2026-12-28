(() => {
    "use strict";
    const $ = id => document.getElementById(id);
    const dialog = $("journalDictation");
    if (!dialog) return;

    const status = $("dictationStatus"), timer = $("dictationTimer");
    const start = $("dictationStart"), stop = $("dictationStop"), close = $("dictationClose");
    const preview = $("dictationPreview"), playback = $("dictationPlayback");
    const keep = $("dictationKeep"), title = $("dictationTitle"), titleField = $("dictationTitleField");
    const again = $("dictationAgain"), insert = $("dictationInsert");
    const review = $("dictationReview"), transcript = $("dictationTranscript"), useText = $("dictationUseText");
    const recordingPanel = $("dictationRecording");
    const MAX_MS = 90000, MAX_BYTES = 8 * 1024 * 1024;
    let target = null, context = null, ownerDialog = null;
    let stream = null, recorder = null, blob = null, url = null;
    let started = 0, clock = null, generation = 0, processing = false, pending = false;
    let savedNotice = "", recordingId = "";

    const supported = Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
    const message = text => { status.textContent = text; };

    function available(input) {
        return Boolean(input && input.dataset.dictationContext && !input.disabled && !input.readOnly &&
            input.closest("dialog")?.open && !input.closest("[hidden]"));
    }

    function sameTarget() {
        return available(target) && ownerDialog?.open && target.dataset.dictationContext === context;
    }

    for (const button of document.querySelectorAll("[data-dictation-target]")) {
        const input = $(button.dataset.dictationTarget);
        if (!input) continue;
        const sync = () => { button.disabled = !supported || !available(input); };
        new MutationObserver(sync).observe(input, {
            attributes: true, attributeFilter: ["disabled", "readonly", "data-dictation-context"]
        });
        const parent = input.closest("dialog");
        if (parent) new MutationObserver(sync).observe(parent, {
            attributes: true, attributeFilter: ["open", "hidden"]
        });
        const form = input.closest("form");
        if (form) new MutationObserver(sync).observe(form, {
            attributes: true, attributeFilter: ["hidden"]
        });
        sync();
        button.addEventListener("click", () => {
            if (dialog.open || !available(input) || !supported) return;
            reset();
            target = input;
            context = input.dataset.dictationContext;
            ownerDialog = input.closest("dialog");
            title.value = (ownerDialog.querySelector("header h2")?.textContent.trim() || "Journal") + " recording";
            title.value = title.value.slice(0, 200);
            dialog.showModal();
            begin();
        });
    }

    function stopTracks() {
        if (stream) {
            stream.getTracks().forEach(track => track.stop());
            stream = null;
        }
    }

    function stopClock() {
        if (clock !== null) clearInterval(clock);
        clock = null;
    }

    function releaseBlob() {
        playback.pause();
        playback.removeAttribute("src");
        playback.load();
        if (url) URL.revokeObjectURL(url);
        url = null;
        blob = null;
    }

    function reset() {
        generation++;
        stopClock();
        if (recorder && recorder.state !== "inactive") {
            try { recorder.stop(); } catch (_) {}
        }
        recorder = null;
        stopTracks();
        releaseBlob();
        keep.checked = false;
        titleField.hidden = true;
        preview.hidden = true;
        review.hidden = true;
        transcript.value = "";
        recordingPanel.hidden = false;
        timer.textContent = "00:00";
        start.hidden = false;
        start.disabled = false;
        stop.hidden = true;
        close.disabled = false;
        close.textContent = "Cancel";
        pending = false;
        processing = false;
        savedNotice = "";
        recordingId = "";
        message("Ready to record");
    }

    function stopRecording() {
        if (!recorder || recorder.state === "inactive") return;
        stopClock();
        stop.disabled = true;
        message("Preparing recording…");
        try { recorder.stop(); } catch (_) {
            reset();
            message("Recording could not be completed. Please try again.");
        }
    }

    const mimeTypes = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg;codecs=opus"];

    async function begin() {
        if (pending || processing || !dialog.open) return;
        reset();
        const run = generation;
        pending = true;
        start.disabled = true;
        message("Allow microphone access to begin.");
        try {
            const acquired = await navigator.mediaDevices.getUserMedia({audio: true});
            if (run !== generation || !dialog.open || !sameTarget()) {
                acquired.getTracks().forEach(track => track.stop());
                if (run === generation && dialog.open) {
                    reset();
                    message("The journal changed. Close and reopen dictation.");
                }
                return;
            }
            stream = acquired;
            const mime = mimeTypes.find(type => MediaRecorder.isTypeSupported?.(type));
            const active = mime ? new MediaRecorder(stream, {mimeType: mime}) : new MediaRecorder(stream);
            recorder = active;
            const chunks = [];
            let size = 0, tooLarge = false;
            active.ondataavailable = event => {
                if (run !== generation || !event.data?.size) return;
                size += event.data.size;
                if (size > MAX_BYTES) {
                    tooLarge = true;
                    stopRecording();
                } else chunks.push(event.data);
            };
            active.onerror = () => {
                if (run !== generation) return;
                reset();
                message("Microphone recording failed. Please try again.");
            };
            active.onstop = () => {
                if (run !== generation) return;
                stopClock();
                stopTracks();
                recorder = null;
                if (tooLarge || !size) {
                    reset();
                    message(tooLarge ? "Recording exceeds 8 MB. Try a shorter clip." : "No audio was recorded.");
                    return;
                }
                blob = new Blob(chunks, {type: active.mimeType || mime || chunks[0]?.type});
                recordingId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                    byte => byte.toString(16).padStart(2, "0")).join("");
                url = URL.createObjectURL(blob);
                playback.src = url;
                recordingPanel.hidden = true;
                preview.hidden = false;
                insert.disabled = again.disabled = keep.disabled = title.disabled = false;
                message("Review the recording or insert your spoken text.");
            };
            active.start(500);
            started = Date.now();
            pending = false;
            start.hidden = true;
            stop.hidden = false;
            stop.disabled = false;
            message("Recording…");
            clock = setInterval(() => {
                const elapsed = Math.min(MAX_MS, Date.now() - started);
                const seconds = Math.floor(elapsed / 1000);
                timer.textContent = String(Math.floor(seconds / 60)).padStart(2, "0") + ":" +
                    String(seconds % 60).padStart(2, "0");
                if (elapsed >= MAX_MS) stopRecording();
            }, 200);
        } catch (_) {
            if (run !== generation) return;
            reset();
            message("Microphone unavailable. Check browser permissions and try again.");
        }
    }

    function insertIntoJournal(text) {
        if (!sameTarget()) {
            message("The journal changed. Copy the text below before closing.");
            useText.disabled = true;
            return false;
        }
        const existing = target.value;
        const separator = existing && !/\s$/.test(existing) ? "\n\n" : "";
        const next = existing + separator + text.trim();
        if (!text.trim() || (target.maxLength >= 0 && next.length > target.maxLength)) {
            message("The text does not fit in this entry. Shorten it below or copy it before closing." + savedNotice);
            return false;
        }
        const input = target;
        input.value = next;
        input.dispatchEvent(new Event("input", {bubbles: true}));
        dialog.close();
        input.focus();
        input.setSelectionRange(next.length, next.length);
        return true;
    }

    function extension(type) {
        if (type.includes("mp4") || type.includes("aac")) return ".m4a";
        if (type.includes("ogg")) return ".ogg";
        if (type.includes("wav")) return ".wav";
        if (type.includes("mpeg")) return ".mp3";
        if (type.includes("webm")) return ".webm";
        return null;
    }

    async function transcribe() {
        if (processing || !blob) return;
        if (!sameTarget()) { message("The journal changed. Close and reopen dictation."); return; }
        const suffix = extension(blob.type);
        if (!suffix) {
            message("This browser produced an unsupported audio format. Try another browser.");
            return;
        }
        const token = document.querySelector('input[name="_csrf_token"]')?.value ||
            $("philosopher-csrf")?.value;
        if (!token) { message("Security token unavailable. Reload your journals."); return; }
        const data = new FormData();
        data.append("_csrf_token", token);
        data.append("audio", blob, "dictation" + suffix);
        data.append("keep_audio", keep.checked ? "true" : "false");
        data.append("recording_id", recordingId);
        data.append("title", title.value.trim());
        processing = true;
        close.disabled = insert.disabled = again.disabled = keep.disabled = title.disabled = true;
        playback.pause();
        message("Transcribing your recording…");
        try {
            const response = await fetch("/voice-journal/dictate", {
                method: "POST", credentials: "same-origin", body: data, cache: "no-store"
            });
            if (!(response.headers.get("content-type") || "").includes("application/json")) {
                throw new Error("Unable to transcribe. Check your connection and sign-in.");
            }
            const result = await response.json();
            if (!response.ok || !result.success || typeof result.transcript !== "string") {
                throw new Error(result.error || "Unable to transcribe.");
            }
            savedNotice = result.audio_saved ? " Original recording saved in Archive." : "";
            if (result.warning) savedNotice = " " + result.warning;
            releaseBlob();
            preview.hidden = true;
            review.hidden = false;
            transcript.value = result.transcript;
            useText.disabled = false;
            close.textContent = "Close";
            // For explicit audio retention, confirm whether it actually succeeded.
            // Ordinary dictation inserts immediately without another click.
            if (savedNotice) {
                message("Your text is ready." + savedNotice);
            } else {
                insertIntoJournal(transcript.value);
            }
        } catch (error) {
            message(error.message || "Unable to transcribe. Try again.");
        } finally {
            processing = false;
            close.disabled = insert.disabled = again.disabled = keep.disabled = title.disabled = false;
        }
    }

    start.addEventListener("click", begin);
    again.addEventListener("click", begin);
    stop.addEventListener("click", stopRecording);
    keep.addEventListener("change", () => { titleField.hidden = !keep.checked; });
    insert.addEventListener("click", transcribe);
    useText.addEventListener("click", () => insertIntoJournal(transcript.value));
    close.addEventListener("click", () => { if (!processing) dialog.close(); });
    dialog.addEventListener("cancel", event => { if (processing) event.preventDefault(); });
    dialog.addEventListener("close", () => {
        reset();
        target = context = ownerDialog = null;
    });
    window.addEventListener("pagehide", () => {
        generation++;
        stopClock();
        stopTracks();
        releaseBlob();
    });
})();
