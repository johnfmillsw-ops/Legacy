/* Offline browser-controller contract tests. Run: node test_guidance_audio.js */
"use strict";
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const path = require("path");

const code = fs.readFileSync(path.join(__dirname, "static", "guidance_audio.js"), "utf8");
const wait = () => new Promise(resolve => setImmediate(resolve));
function control() {
    const parts = {};
    for (const name of ["play", "label", "stop", "status"]) {
        parts[name] = {
            disabled: false, textContent: "", event: {},
            addEventListener(type, cb) { this.event[type] = cb; },
            click() { if (!this.disabled) this.event.click?.(); },
        };
    }
    return {
        parts, dataset: {}, isConnected: true,
        querySelector(selector) { return parts[selector.slice(12, -1)]; }
    };
}

async function main() {
    const requests = [], audioObjects = [];
    let audioPlays = 0;
    let nextResponse = {
        ok: true, redirected: false,
        headers: {get: name => ({
            "X-Legacy-Voice-Credits-Remaining": "6",
            "Content-Type": "audio/mpeg",
        })[name] ?? null},
        blob: async () => ({type: "audio/mpeg"}),
    };
    class Audio {
        constructor() { this.events = {}; audioObjects.push(this); }
        addEventListener(type, cb) { this.events[type] = cb; }
        pause() {}
        play() { audioPlays++; return Promise.resolve(); }
        removeAttribute(name) { delete this[name]; }
        load() {}
    }
    const window = {addEventListener() {}};
    const context = {
        window, Audio, document: {documentElement: {lang: "en"}},
        URL: {createObjectURL: () => "blob:fake", revokeObjectURL() {}},
        URLSearchParams, AbortController,
        fetch: async (url, options) => {
            requests.push({url, options});
            return nextResponse;
        },
    };
    vm.runInNewContext(code, context);
    const create = window.LegacyGuidanceAudio.create;

    const ownerTemplate = fs.readFileSync(path.join(__dirname, "templates", "guidance.html"), "utf8");
    const ownerScript = fs.readFileSync(path.join(__dirname, "static", "owner_guidance.js"), "utf8");
    assert(!/guidance_audio\.js|data-voice-play|legacyPlayback|Read aloud/.test(ownerTemplate));
    assert(!/LegacyGuidanceAudio|voicePlayer|data-owner-playback/.test(ownerScript));
    assert(!/speechSynthesis|startLocal/.test(code));
    console.log("PASS: Owner is text-only; no narrator or audio client loaded.");

    const balances = [];
    const visitor = create({csrf: "fixture", credits: 10,
        onCredits: value => balances.push(value)});
    const button = control();
    visitor.bind(button, "job-a", {text: "abcd", endpoint: "/stored-job/speak"});
    assert.strictEqual(button.parts.label.textContent, "Read aloud · 4 credits");
    assert.strictEqual(requests.length, 0);
    button.parts.play.click();
    await wait();
    assert.strictEqual(requests.length, 1);
    assert.strictEqual(requests[0].url, "/stored-job/speak");
    assert.strictEqual(requests[0].options.body.toString(), "_csrf_token=fixture&voice_consent=yes");
    assert.deepStrictEqual(balances, [6]);
    assert.strictEqual(audioPlays, 1);
    console.log("PASS: Explicit visitor click submits only authorized job, CSRF, consent; balance updates.");

    const replacement = control();
    button.isConnected = false;
    visitor.bind(replacement, "job-a", {text: "abcd", endpoint: "/stored-job/speak"});
    visitor.prune();
    audioObjects[0].events.ended();
    replacement.parts.play.click();
    await wait();
    assert.strictEqual(requests.length, 1);
    assert.strictEqual(audioPlays, 2);
    console.log("PASS: Conversation rerender and replay do not regenerate audio.");

    audioObjects[0].events.ended();
    const expensive = control();
    visitor.bind(expensive, "job-b", {text: "1234567", endpoint: "/too-expensive/speak"});
    assert.strictEqual(expensive.parts.play.disabled, true);
    expensive.parts.play.click();
    assert.strictEqual(requests.length, 1);
    console.log("PASS: Insufficient visitor credits disable paid audio.");

    const failed = control();
    nextResponse = {
        ok: false, redirected: false,
        headers: {get: name => name === "X-Legacy-Voice-Credits-Remaining" ? "2" : null},
        json: async () => ({error: "Audio unavailable."}),
    };
    visitor.bind(failed, "job-c", {text: "abcd", endpoint: "/failed/speak"});
    failed.parts.play.click();
    await wait();
    assert.strictEqual(requests.length, 2);
    assert.deepStrictEqual(balances, [6, 2]);
    assert.strictEqual(failed.parts.play.disabled, true);
    assert.strictEqual(failed.parts.status.textContent, "Audio unavailable.");
    console.log("PASS: Failed provider attempt updates credit display; no automatic retry.");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
