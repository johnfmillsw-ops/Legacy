/* Friend Guidance audio controller: explicit credit playback.
   Loading the controller never generates speech or makes a network request. */
(() => {
    "use strict";

    function create({csrf = "", credits = 0, onCredits = () => {}}) {
        const bindings = new Map();
        const audio = new Audio();
        audio.preload = "none";
        let active = null, audioUrl = null, pending = null;
        let state = "idle", message = "", generation = 0;
        let remaining = Math.max(0, Number(credits) || 0);

        function refresh() {
            for (const binding of bindings.values()) {
                const current = active === binding;
                const replay = current && !!audioUrl;
                const cost = Array.from(binding.text.trim()).length;
                binding.label.textContent = current && state === "loading" ? "Preparing voice..." :
                    current && state === "playing" ? "Pause" :
                    current && state === "paused" ? "Resume" :
                    replay ? "Play again" : "Read aloud · " + cost + " credits";
                binding.play.disabled = state === "loading" ||
                    (!replay && state !== "playing" && state !== "paused" && cost > remaining) ||
                    (!current && state !== "idle" && cost > remaining);
                binding.stop.disabled = !current || state === "idle" || state === "loading";
                binding.status.textContent = current ? message :
                    cost > remaining ? "Not enough voice credits." : "";
            }
        }

        function setState(next, detail = "") {
            state = next;
            message = detail;
            refresh();
        }

        function clear() {
            generation++;
            if (pending) pending.abort();
            pending = null;
            audio.pause();
            audio.removeAttribute("src");
            audio.load();
            if (audioUrl) URL.revokeObjectURL(audioUrl);
            audioUrl = null;
            active = null;
            setState("idle");
        }

        function prune() {
            for (const [key, binding] of bindings) {
                if (!binding.controls.isConnected) {
                    if (active === binding) clear();
                    bindings.delete(key);
                }
            }
            refresh();
        }

        function stop(binding) {
            if (active !== binding || state === "loading") return;
            generation++;
            audio.pause();
            if (audioUrl) audio.currentTime = 0;
            setState("idle");
        }

        async function playRemote(token) {
            try {
                await audio.play();
                if (token === generation && active) setState("playing", "Reading aloud...");
            } catch (_) {
                if (token === generation && active) setState("idle", "Audio is ready. Press Play again.");
            }
        }

        async function choose(binding) {
            if (!binding || state === "loading") return;
            if (active !== binding) {
                clear();
                active = binding;
            }
            if (state === "playing") {
                audio.pause();
                setState("paused", "Playback paused.");
                return;
            }
            if (state === "paused") {
                await playRemote(generation);
                return;
            }
            if (audioUrl) {
                audio.currentTime = 0;
                await playRemote(++generation);
                return;
            }
            if (Array.from(binding.text.trim()).length > remaining) {
                setState("idle", "Not enough voice credits.");
                return;
            }

            const token = ++generation;
            pending = new AbortController();
            setState("loading", "Preparing the cloned voice...");
            try {
                const response = await fetch(binding.endpoint, {
                    method: "POST", credentials: "same-origin", cache: "no-store",
                    signal: pending.signal,
                    body: new URLSearchParams({_csrf_token: csrf, voice_consent: "yes"}),
                });
                if (token !== generation || active !== binding) return;
                if (response.redirected) throw new Error("Please sign in again.");
                const balance = response.headers.get("X-Legacy-Voice-Credits-Remaining");
                if (balance !== null && /^\d+$/.test(balance)) {
                    remaining = Number(balance);
                    onCredits(remaining);
                }
                if (!response.ok) {
                    let detail;
                    try { detail = (await response.json()).error; } catch (_) {}
                    throw new Error(detail || "Voice playback unavailable.");
                }
                if (!(response.headers.get("Content-Type") || "").includes("audio/mpeg")) {
                    throw new Error("Audio unavailable. Refresh your credit balance before retrying.");
                }
                const blob = await response.blob();
                if (token !== generation || active !== binding) return;
                audioUrl = URL.createObjectURL(blob);
                audio.src = audioUrl;
                await playRemote(token);
            } catch (error) {
                if (token === generation && active === binding) {
                    setState("idle", error.message || "Voice playback unavailable.");
                }
            } finally {
                if (token === generation) pending = null;
                refresh();
            }
        }

        function bind(controls, key, {text, endpoint = ""}) {
            if (!controls || typeof text !== "string" || !text.trim()) return;
            const prior = bindings.get(key);
            if (prior && prior.text !== text && active === prior) clear();
            const binding = prior || {};
            Object.assign(binding, {
                controls, text, endpoint,
                play: controls.querySelector("[data-voice-play]"),
                label: controls.querySelector("[data-voice-label]"),
                stop: controls.querySelector("[data-voice-stop]"),
                status: controls.querySelector("[data-voice-status]"),
            });
            if (!binding.play || !binding.label || !binding.stop || !binding.status) return;
            bindings.set(key, binding);
            if (controls.dataset.voiceBound !== "true") {
                controls.dataset.voiceBound = "true";
                binding.play.addEventListener("click", () => void choose(bindings.get(key)));
                binding.stop.addEventListener("click", () => stop(bindings.get(key)));
            }
            refresh();
        }

        audio.addEventListener("ended", () => {
            if (active && audioUrl) setState("idle", "Playback complete.");
        });
        audio.addEventListener("error", () => {
            if (active && audioUrl && state !== "loading") {
                setState("idle", "Unable to play the generated audio.");
            }
        });
        window.addEventListener("pagehide", clear);
        return {bind, prune, clear};
    }

    window.LegacyGuidanceAudio = {create};
})();
