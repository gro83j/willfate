"""Offline frontend regression coverage for the Codex Sol 6.1 selection."""
import json
import subprocess

from test_frontend_astra_waiting_20260922 import HTML, definitions, source_function


def test_sol61_picker_clicks_preserve_all_six_efforts():
    source = HTML.read_text(encoding="utf-8")
    script = definitions(source) + "\n" + source_function(source, "renderHome") + r'''
const authState = {authenticated: false};
let state = normalizeState({modelChoice: 'gpt-5.6-terra', reasoningEffort: 'ultra'});
const appView = {innerHTML: ''};
const floatingGreetingEl = null;
const searchWrap = {classList: {add() {}}};
const bookLibraryState = {status: 'ready', books: []};
let settingsPanelOpen = false;
function currentSession() { return {messages: []}; }
function renderMessage() { return ''; }
function bookById() { return null; }
function escapeHtml(text) { return String(text); }
function syncModelBadgeFromChoice() {}
function bindMessageNoteButtons() {}
function restartChatJobStatusTicker() {}
const controls = new Map();
function buttonNodes(attribute, field) {
  const nodes = [...appView.innerHTML.matchAll(/<button\b[^>]*>/g)]
    .filter(match => match[0].includes(attribute + '="'))
    .map(match => {
      const value = new RegExp(attribute + '="([^"]+)"').exec(match[0])[1];
      return {dataset: {[field]: value}, addEventListener(event, handler) {this[event] = handler;}};
    });
  controls.set(attribute, nodes);
  return nodes;
}
const document = {
  getElementById(id) {
    if (['composerBookSelect', 'cancelChatJobBtn', 'closeComposerSettings'].includes(id)) return null;
    return {style: {}, scrollHeight: 20, addEventListener() {}};
  },
  querySelector() {return null;},
  querySelectorAll(selector) {
    if (selector === '[data-model-choice]') return buttonNodes('data-model-choice', 'modelChoice');
    if (selector === '[data-reasoning-effort]') return buttonNodes('data-reasoning-effort', 'reasoningEffort');
    return [];
  }
};
renderHome();
const models = controls.get('data-model-choice').map(button => button.dataset.modelChoice);
const sol = controls.get('data-model-choice').find(button => button.dataset.modelChoice === 'gpt-6.1-sol');
if (!sol) {process.stdout.write(JSON.stringify({models, selected: null, efforts: [], clicked: []}));}
else {
  sol.click();
  const selected = {model: state.modelChoice, effort: state.reasoningEffort};
  const efforts = controls.get('data-reasoning-effort').map(button => button.dataset.reasoningEffort);
  const clicked = efforts.map(effort => {
    controls.get('data-reasoning-effort').find(button => button.dataset.reasoningEffort === effort).click();
    return {model: state.modelChoice, effort: state.reasoningEffort};
  });
  process.stdout.write(JSON.stringify({models, selected, efforts, clicked}));
}
'''
    result = subprocess.run(["node", "-"], input=script, text=True,
                            encoding="utf-8", capture_output=True)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["selected"] == {"model": "gpt-6.1-sol", "effort": "ultra"}
    assert data["models"] == ["gpt-5.6-terra", "gpt-5.6-sol", "gpt-6-astra", "gpt-6.1-sol", "deepseek-v4-pro"]
    assert data["efforts"] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert data["clicked"] == [
        {"model": "gpt-6.1-sol", "effort": effort}
        for effort in ["low", "medium", "high", "xhigh", "max", "ultra"]
    ]


def test_sol61_six_efforts_survive_storage_and_visible_summaries():
    script = definitions(HTML.read_text(encoding="utf-8")) + r'''
const authState = {authenticated: true, userId: "test"};
const STORE_KEY = "frontend-test";
const storage = new Map();
const localStorage = {setItem: (key, value) => storage.set(key, value)};
let state;
const rows = ["low", "medium", "high", "xhigh", "max", "ultra"].map(effort => {
  state = normalizeState({modelChoice: "gpt-6.1-sol", modelChoiceInitialized: true,
                         reasoningEffort: effort});
  persist();
  state = normalizeState(JSON.parse(storage.get(STORE_KEY)));
  return {model: state.modelChoice, effort: state.reasoningEffort,
          summary: composerSettingsSummary(), badge: modelBadgeForChoice(state.modelChoice).model};
});
const defaultEffort = normalizeState({modelChoice: "gpt-6.1-sol"}).reasoningEffort;
state = normalizeState({modelChoice: "deepseek-v4-pro", reasoningEffort: "medium"});
process.stdout.write(JSON.stringify({rows, defaultEffort, deepseek: composerSettingsSummary()}));
'''
    result = subprocess.run(["node", "-"], input=script, text=True,
                            encoding="utf-8", capture_output=True, check=True)
    data = json.loads(result.stdout)
    assert data["defaultEffort"] == "high"
    for row, effort, label in zip(data["rows"],
                                  ["low", "medium", "high", "xhigh", "max", "ultra"],
                                  ["低", "中", "高", "极高", "Max", "Ultra"]):
        assert row["model"] == "gpt-6.1-sol"
        assert row["effort"] == effort
        assert "Sol 6.1" in row["summary"] and label in row["summary"]
        assert row["badge"] == f"GPT-6.1 Sol · {label}"
    assert "推理自动" in data["deepseek"]


def test_sol61_effort_is_sent_by_chat_fortune_and_all_book_request_paths():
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
    state = normalizeState({modelChoice:'gpt-6.1-sol', reasoningEffort:effort,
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
            assert request["body"]["model_choice"] == "gpt-6.1-sol"
            assert request["body"]["reasoning_effort"] == effort
        assert group[1]["body"]["force_mode"] == "reading"


