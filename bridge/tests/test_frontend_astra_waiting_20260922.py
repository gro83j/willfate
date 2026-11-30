"""Targeted frontend checks; run by the coordinating agent, never call a model."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest


HTML = Path(os.environ.get("WILLFATE_FRONTEND_HTML") or
            Path(__file__).resolve().parents[1] / "static" / "index.html")


def source_function(source: str, name: str) -> str:
    # Top-level functions have exactly four spaces; retain nested template literals.
    match = re.search(rf"^    (?:async )?function {name}\(", source, re.M)
    assert match, name
    end = source.index("\n    }", match.start()) + len("\n    }")
    return source[match.start():end]


def definitions(source: str) -> str:
    names = ("MODEL_CHOICES", "REASONING_EFFORTS", "REASONING_LABELS",
             "RESPONSE_STRENGTHS", "COMPOSER_MODES", "BREAKTHROUGH_MODES")
    constants = [m.group(0) for name in names
                 if (m := re.search(rf"^    const {name} = .*?;", source, re.M))]
    functions = ["emptyState", "normalizeState", "normalizeChatJob",
                 "modelBadgeForChoice", "composerSettingsSummary", "persist"]
    for name in ("reasoningEffortsForModel", "normalizeReasoningEffort", "reasoningLabelFor"):
        if f"function {name}(" in source:
            functions.append(name)
    return "\n".join(constants + [source_function(source, name) for name in functions])


def test_astra_six_efforts_survive_storage_and_visible_summaries():
    script = definitions(HTML.read_text(encoding="utf-8")) + r'''
const authState = {authenticated: true, userId: "test"};
const STORE_KEY = "frontend-test";
const storage = new Map();
const localStorage = {setItem: (key, value) => storage.set(key, value)};
let state;
const rows = ["low", "medium", "high", "xhigh", "max", "ultra"].map(effort => {
  state = normalizeState({modelChoice: "gpt-6-astra", modelChoiceInitialized: true,
                         reasoningEffort: effort});
  persist();
  state = normalizeState(JSON.parse(storage.get(STORE_KEY)));
  return {model: state.modelChoice, effort: state.reasoningEffort,
          summary: composerSettingsSummary(), badge: modelBadgeForChoice(state.modelChoice).model};
});
const defaultEffort = normalizeState({modelChoice: "gpt-6-astra"}).reasoningEffort;
state = normalizeState({modelChoice: "deepseek-v4-pro", reasoningEffort: "medium"});
process.stdout.write(JSON.stringify({rows, defaultEffort, deepseek: composerSettingsSummary()}));
'''
    result = subprocess.run(["node", "-"], input=script, text=True,
                            encoding="utf-8", capture_output=True, check=True)
    data = json.loads(result.stdout)
    assert data["defaultEffort"] == "medium"
    for row, effort, label in zip(data["rows"],
                                  ["low", "medium", "high", "xhigh", "max", "ultra"],
                                  ["低", "中", "高", "极高", "Max", "Ultra"]):
        assert row["model"] == "gpt-6-astra"
        assert row["effort"] == effort
        assert "Astra" in row["summary"] and label in row["summary"]
        assert row["badge"] == f"GPT-6 Astra · {label}"
    assert "推理自动" in data["deepseek"]


def test_astra_effort_is_sent_by_chat_fortune_and_all_book_request_paths():
    source = HTML.read_text(encoding="utf-8")
    script = definitions(source) + "\n" + "\n".join(source_function(source, name) for name in
        ("submitPrompt", "requestBookCompanion", "submitBookCompanionPrompt", "submitDeepread"))
    script += r'''
const authState = {authenticated: false};
let state = {};
const session = {id: 'test-session', messages: []};
const chatJobRuntime = {};
const bookLibraryState = {status: 'ready'};
const deepreadState = {};
const requests = [];
function currentSession() { return session; }
function detectRisk() { return null; }
function uid() { return 'test-message'; }
function nowIso() { return '2026-09-22T00:00:00Z'; }
function extractPreferredNameFromText() { return ''; }
function setBusy(busy) { state.busy = busy; }
function render() {}
function renderBookLibraryPage() {}
function renderDeepreadPage() {}
function bookById() { return {id:'book-test', title:'测试书'}; }
function truncate(text) { return text; }
class FormData { get(key) { return {title:'测试书', sourceText:'测试内容', focus:'阅读', mode:'standard'}[key]; } }
function authFetch(url, options) {
  requests.push({url, body:JSON.parse(options.body)});
  // Stop at the transport boundary: no network, completion rendering, polling or model.
  return new Promise(() => {});
}
for (const effort of ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']) {
  for (const mode of ['chat', 'fortune', 'book', 'companion', 'deepread']) {
    state = normalizeState({modelChoice:'gpt-6-astra', reasoningEffort:effort,
                           composerMode:mode, composerBookId:'book-test'});
    deepreadState.status = 'idle';
    if (mode === 'chat' || mode === 'fortune') submitPrompt('请帮我整理思路');
    else if (mode === 'book') requestBookCompanion('book-test', '阅读');
    else if (mode === 'companion') submitBookCompanionPrompt('阅读');
    else submitDeepread({});
  }
}
process.stdout.write(JSON.stringify(requests));
'''
    completed = subprocess.run(["node", "-"], input=script, text=True,
                               encoding="utf-8", capture_output=True, check=True)
    requests = json.loads(completed.stdout)
    assert len(requests) == 30
    for index, effort in enumerate(["low", "medium", "high", "xhigh", "max", "ultra"]):
        group = requests[index * 5:index * 5 + 5]
        assert [item["url"] for item in group] == [
            "/api/chat/jobs", "/api/chat/jobs", "/api/user/books/companion",
            "/api/user/books/companion", "/api/user/deepread"]
        for request in group:
            assert request["body"]["model_choice"] == "gpt-6-astra"
            assert request["body"]["reasoning_effort"] == effort
        assert group[1]["body"]["force_mode"] == "reading"


@pytest.mark.skipif(sys.platform != 'win32', reason='Uses the local Windows Playwright/Chrome install')
@pytest.mark.parametrize("width,height", [(1280, 720), (390, 720), (320, 568)])
@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_waiting_layout_keeps_long_messages_and_transition_cards_in_flow(width, height, motion):
    source = HTML.read_text(encoding="utf-8")
    style = re.search(r"<style>(.*?)</style>", source, re.S).group(1)
    functions = "\n".join(source_function(source, name) for name in
                            ("escapeHtml", "renderHexCard", "updateHexCard"))
    driver = Path(__file__).with_name("frontend_astra_waiting_driver.cjs")
    completed = subprocess.run(
        ["node", str(driver)],
        input=json.dumps({"width": width, "height": height, "motion": motion,
                          "style": style, "functions": functions}),
        text=True, encoding="utf-8", capture_output=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    samples = json.loads(completed.stdout)
    assert [sample["phase"] for sample in samples] == ["live", "transition", "settled"]
    for sample in samples:
        boxes = sample["boxes"]
        assert boxes["message"]["bottom"] <= boxes["wait"]["top"] + 1, sample
        assert boxes["bubble"]["bottom"] <= boxes["wait"]["top"] + 1, sample
        assert boxes["visibleCards"], sample
        for visible in boxes["visibleCards"]:
            for part in ("card", "icon", "symbol", "label"):
                assert boxes["bubble"]["bottom"] <= visible[part]["top"] + 1, {
                    "sample": sample, "slot": visible["slot"], "part": part,
                    "reason": "painted hexagram content overlaps preceding user bubble",
                }
        assert boxes["label"]["bottom"] <= boxes["progress"]["top"] + 1, sample
        assert not boxes["horizontalOverflow"], sample
        if sample["phase"] != "transition":
            assert not boxes["stackClips"], sample
