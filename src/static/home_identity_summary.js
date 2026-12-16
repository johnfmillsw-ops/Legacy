/*
 * Legacy Home — Identity summary.
 *
 * Displays the existing rendered Big Five scores.
 * No model access, scoring, analysis or database writes.
 */

(() => {
    "use strict";

    const summary = document.getElementById(
        "homePersonalitySummary"
    );

    if (!summary) return;

    const url = summary.getAttribute("href");

    const traitKeys = [
        "openness",
        "conscientiousness",
        "extraversion",
        "agreeableness",
        "emotional_stability"
    ];

    async function loadPersonalitySummary() {
        const controller = new AbortController();

        const timeout = window.setTimeout(
            () => controller.abort(),
            8000
        );

        try {
            const response = await fetch(url, {
                credentials: "same-origin",
                cache: "no-store",
                headers: {
                    Accept: "text/html"
                },
                signal: controller.signal
            });

            if (!response.ok || response.redirected) {
                return;
            }

            const html = await response.text();

            const identityPage = new DOMParser()
                .parseFromString(html, "text/html");

            const coreSection = identityPage.querySelector(
                ".psych-core-grid"
            );

            if (!coreSection) return;

            for (const key of traitKeys) {

                const source = coreSection.querySelector(
                    "#psych-trait-" + key
                );

                const destination = summary.querySelector(
                    '[data-trait="' + key + '"]'
                );

                if (!source || !destination) continue;

                const displayedScore = source.querySelector(
                    ".psych-core-score"
                )?.textContent.trim();

                if (!displayedScore) continue;

                const numericValue = Number(displayedScore);

                if (
                    !Number.isFinite(numericValue) ||
                    numericValue < 0 ||
                    numericValue > 100
                ) {
                    continue;
                }

                // Copy the existing displayed value unchanged.
                destination.textContent = displayedScore;
            }

        } catch {
            // Preserve the Identity link and empty score indicators.
        } finally {
            window.clearTimeout(timeout);
        }
    }

    loadPersonalitySummary();

})();
