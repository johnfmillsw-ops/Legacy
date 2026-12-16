/*
 * Legacy — Cognitive Home display preference.
 *
 * Uses existing authenticated preference APIs.
 * Independent of assessment scoring and AI integration.
 */

(() => {
    "use strict";

    const container = document.getElementById(
        "iqHomeDisplay"
    );

    const scoreElement = document.getElementById(
        "iqScoreValue"
    );

    const resultsView = document.getElementById(
        "iqResultsView"
    );

    const continueButton = document.getElementById(
        "iqContinueBtn"
    );

    if (!container || !scoreElement || !resultsView) {
        return;
    }

    const toggle = document.getElementById(
        "iqHomeDisplayToggle"
    );

    const status = document.getElementById(
        "iqHomeDisplayStatus"
    );

    const api = container.dataset.api;
    const csrf = container.dataset.csrf;

    let preferences = null;
    let latestAssessment = null;
    let generation = 0;

    function setStatus(message, error = false) {
        status.textContent = message;
        status.dataset.error = String(error);
    }

    async function request(path, options = {}) {
        const response = await fetch(api + path, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(
                result.error || "Unable to update display settings."
            );
        }

        return result;
    }

    function validScore() {
        const value = scoreElement.textContent.trim();

        return (
            value !== "" &&
            Number.isFinite(Number(value)) &&
            resultsView.style.display !== "none"
        );
    }

    async function loadPreference() {
        const revision = ++generation;

        if (!validScore()) {
            container.hidden = true;
            return;
        }

        container.hidden = false;
        toggle.disabled = true;

        setStatus("Loading display preference...");

        try {
            const [settings, history] = await Promise.all([
                request("/preferences"),
                request("/history")
            ]);

            if (revision !== generation) return;

            preferences = settings.preferences;

            if (!preferences) {
                throw new Error("Display settings unavailable.");
            }

            latestAssessment = (
                history.assessments || []
            ).find(assessment =>
                assessment.status === "completed" &&
                assessment.reporting_status === "experimental_raw" &&
                typeof assessment.assessment_id === "string" &&
                assessment.assessment_id.startsWith("batch_")
            );

            toggle.checked =
                preferences.display_on_home === true;

            toggle.disabled =
                !latestAssessment && !toggle.checked;

            setStatus(
                toggle.disabled
                    ? "Complete an assessment to enable this option."
                    : ""
            );

        } catch (error) {
            if (revision !== generation) return;

            toggle.disabled = true;

            setStatus(
                "Unable to load display settings. Refresh to try again.",
                true
            );
        }
    }

    toggle.addEventListener("change", async () => {
        if (!preferences) return;

        const revision = generation;
        const enabled = toggle.checked;

        // Preserve the independent cognitive-page display setting.

        const cognitivePage =
            preferences.display_on_cognitive_page === true;

        let assessmentId = "";

        if (enabled) {
            assessmentId = cognitivePage
                ? preferences.display_assessment_id
                : latestAssessment?.assessment_id;

        } else if (cognitivePage) {
            assessmentId =
                preferences.display_assessment_id;
        }

        if ((enabled || cognitivePage) && !assessmentId) {
            toggle.checked =
                preferences.display_on_home === true;

            setStatus("No completed assessment is available.", true);
            return;
        }

        toggle.disabled = true;
        setStatus("Saving...");

        try {
            const form = new URLSearchParams();

            form.set("_csrf_token", csrf);
            form.set("display_on_home", String(enabled));

            form.set(
                "display_on_cognitive_page",
                String(cognitivePage)
            );

            if (assessmentId) {
                form.set("assessment_id", assessmentId);
            }

            const result = await request(
                "/preferences/display",
                {
                    method: "POST",
                    body: form
                }
            );

            if (revision !== generation) return;

            if (!result.preferences) {
                throw new Error("Display preference not returned.");
            }

            preferences = result.preferences;

            toggle.checked =
                preferences.display_on_home === true;

            setStatus(
                toggle.checked
                    ? "Your cognitive score is now visible on Home."
                    : "Your cognitive score is hidden from Home."
            );

        } catch (error) {
            if (revision !== generation) return;

            toggle.checked =
                preferences.display_on_home === true;

            setStatus(
                error.message || "Unable to save display preference.",
                true
            );

        } finally {
            if (revision === generation) {
                toggle.disabled = false;
            }
        }
    });

    // Hide the preference while another batch is in progress.

    continueButton?.addEventListener("click", () => {
        generation += 1;
        container.hidden = true;
        toggle.disabled = true;
    });

    // React only when existing assessment results are rendered.
    // No polling is introduced.

    new MutationObserver(loadPreference).observe(
        scoreElement,
        {
            childList: true,
            characterData: true,
            subtree: true
        }
    );

    loadPreference();

})();
