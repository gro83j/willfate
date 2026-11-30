from __future__ import annotations

import json
import subprocess
from pathlib import Path


BRIDGE_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_PATH = BRIDGE_ROOT / "static" / "index.html"


def _html() -> str:
    return FRONTEND_PATH.read_text(encoding="utf-8")


def _js_function_source(source: str, name: str) -> str:
    marker = f"function {name}("
    function_start = source.find(marker)
    assert function_start >= 0, f"missing JavaScript function: {name}"
    start = function_start
    if source[max(0, function_start - 6) : function_start] == "async ":
        start = function_start - 6
    opening_parenthesis = source.find("(", function_start)
    parenthesis_depth = 0
    quote = ""
    escaped = False
    closing_parenthesis = -1
    for index in range(opening_parenthesis, len(source)):
        char = source[index]
        if escaped:
            escaped = False
            continue
        if quote:
            if char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {'"', "'", "`"}:
            quote = char
            continue
        if char == "(":
            parenthesis_depth += 1
        elif char == ")":
            parenthesis_depth -= 1
            if parenthesis_depth == 0:
                closing_parenthesis = index
                break
    assert closing_parenthesis >= 0, f"unterminated function parameters: {name}"
    brace = source.find("{", closing_parenthesis)
    assert brace >= 0, f"missing function body: {name}"
    depth = 0
    quote = ""
    escaped = False
    for index in range(brace, len(source)):
        char = source[index]
        if escaped:
            escaped = False
            continue
        if quote:
            if char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {'"', "'", "`"}:
            quote = char
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unterminated JavaScript function: {name}")


def _run_node(javascript: str) -> dict[str, object]:
    completed = subprocess.run(
        ["node", "-"],
        input=javascript,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def test_waiting_view_reports_real_stage_continuous_time_and_reconnect_state() -> None:
    source = _html()
    javascript = "\n".join(
        _js_function_source(source, name)
        for name in (
            "formatServerDuration",
            "chatJobStageCopy",
            "chatJobElapsedMs",
            "chatJobWaitView",
        )
    )
    node_script = javascript + r"""
const stageLabels = [
  "accepted", "warmup_wait", "chart", "dynamic_charts", "retrieval_plan",
  "book_search", "memory_search", "model", "postprocess", "persist", "completed"
].map((stage) => chatJobStageCopy(stage).label);
const job = {
  status: "running",
  stage: "model",
  startedAt: "2026-09-16T02:00:00.000Z",
  stageEvents: [
    { stage: "accepted", status: "completed", started_at: "2026-09-16T02:00:00.000Z", duration_ms: 1200 },
    { stage: "warmup_wait", status: "completed", started_at: "2026-09-16T02:00:01.200Z", duration_ms: 30000 },
    { stage: "model", status: "running", started_at: "2026-09-16T02:00:31.200Z", finished_at: null, duration_ms: null }
  ],
  pollError: ""
};
const regular = chatJobWaitView(job, Date.parse("2026-09-16T02:01:05.000Z"), false);
const longWait = chatJobWaitView(job, Date.parse("2026-09-16T02:02:10.000Z"), false);
const reconnecting = chatJobWaitView(
  { ...job, pollError: "任务状态暂时不可用：HTTP 503" },
  Date.parse("2026-09-16T02:01:05.000Z"),
  false
);
const background = chatJobWaitView(job, Date.parse("2026-09-16T02:01:05.000Z"), true);
process.stdout.write(JSON.stringify({ stageLabels, regular, longWait, reconnecting, background }));
"""
    result = _run_node(node_script)

    assert result["stageLabels"] == [
        "请求已接收",
        "正在准备推演环境",
        "正在整理命盘基础",
        "正在计算动态盘面",
        "正在规划资料检索",
        "正在检索书库",
        "正在读取相关记录",
        "正在生成回答",
        "正在整理回答",
        "正在保存本轮结果",
        "已经完成",
    ]
    assert result["regular"]["stage"] == "model"
    assert result["regular"]["elapsed"] == "1 分 5 秒"
    assert result["regular"]["statusText"] == "正在生成回答 · 已等待 1 分 5 秒"
    assert "首问" in result["longWait"]["detail"]
    assert "预计" not in result["longWait"]["detail"]
    assert result["reconnecting"]["connectionState"] == "reconnecting"
    assert "正在自动重连" in result["reconnecting"]["detail"]
    assert "后台会继续" in result["background"]["detail"]


def test_accepted_job_without_server_time_keeps_submission_clock_until_server_calibration() -> None:
    source = _html()
    javascript = "\n".join(
        _js_function_source(source, name)
        for name in (
            "chatJobEndpoint", "normalizeChatJob", "formatServerDuration",
            "chatJobStageCopy", "chatJobElapsedMs", "chatJobWaitView", "submitPrompt",
        )
    )
    result = _run_node(javascript + r"""
const session = { id: "session-clock", messages: [] };
const state = { busy: false, currentSessionId: session.id, activeChatJob: null };
const chatJobRuntime = { requestStartedAt: "" };
const RESPONSE_STRENGTHS = ["daily"];
const MODEL_CHOICES = ["gpt-5.6-terra"];
const REASONING_EFFORTS = ["high"];
function currentSession() { return session; }
function detectRisk() { return null; }
function uid() { return "message-clock"; }
function nowIso() { return new Date().toISOString(); }
function extractPreferredNameFromText() { return ""; }
function setBusy(value) { state.busy = value; }
function persist() {}
function render() {}
function refreshChatJobView() {}
async function authFetch() {
  return { ok: true, async json() {
    return { ok: true, job_id: "job-clock", session_id: session.id,
      status: "accepted", stage: "accepted", stage_events: [] };
  } };
}
let observed;
async function pollChatJob() {
  const accepted = state.activeChatJob;
  const requestStart = Date.parse(chatJobRuntime.requestStartedAt);
  const beforeGet = chatJobWaitView(accepted, requestStart + 5000);
  const stillWaiting = chatJobWaitView(accepted, requestStart + 7000);
  const serverAccepted = new Date(requestStart + 1000).toISOString();
  const calibrated = normalizeChatJob({
    job_id: accepted.jobId, session_id: accepted.sessionId, status: "running", stage: "warmup_wait",
    accepted_at: serverAccepted, heartbeat_at: new Date(requestStart + 6000).toISOString()
  }, accepted);
  observed = { accepted, requestStartedAt: chatJobRuntime.requestStartedAt,
    beforeGet, stillWaiting, serverAccepted, calibrated,
    afterGet: chatJobWaitView(calibrated, requestStart + 7000) };
}
(async () => {
  await submitPrompt("等待计时回归用例");
  process.stdout.write(JSON.stringify(observed));
})().catch(error => { process.stderr.write(String(error.stack || error)); process.exit(1); });
""")
    assert result["accepted"]["startedAt"] == result["requestStartedAt"]
    assert result["accepted"]["acceptedAt"] == result["requestStartedAt"]
    assert result["beforeGet"]["statusText"] == "请求已接收 · 已等待 5 秒"
    assert result["stillWaiting"]["statusText"] == "请求已接收 · 已等待 7 秒"
    assert result["calibrated"]["startedAt"] == result["serverAccepted"]
    assert result["calibrated"]["acceptedAt"] == result["serverAccepted"]
    assert result["afterGet"]["statusText"] == "正在准备推演环境 · 已等待 6 秒"


def test_journal_form_makes_migration_title_date_and_paste_flow_visible() -> None:
    source = _html()
    render_form = _js_function_source(source, "renderJournalForm")
    payload_functions = "\n".join(
        _js_function_source(source, name)
        for name in (
            "journalAutoTitle", "journalFormSnapshot", "journalPayloadFromFormData",
            "normalizeJournalItem", "journalDraftValue",
        )
    )
    node_script = payload_functions + "\n" + render_form + r"""
const appView = { innerHTML: "" };
const searchWrap = { classList: { add() {} } };
const journalState = { status: "ready", error: "", saving: false, notice: "" };
let currentDraft = {};
function readJournalDraft() { return currentDraft; }
function uid() { return "journal-new"; }
function nowIso() { return "2026-09-16T00:00:00.000Z"; }
function todayLocalDate() { return "2026-09-16"; }
function escapeHtml(value) {
  return String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");
}
function renderJournalNightHead() { return ""; }
function renderJournalNotice() { return ""; }
function renderJournalTimeline() { return ""; }
function renderJournalPromptButtons() { return ""; }
function quotePolicyLabel(value) { return value; }
function journalNightIcon() { return ""; }
function renderJournalRecentList() { return ""; }
function renderJournalNightFoot() { return ""; }
function journalTextCount(value) { return String(value || "").length; }
function bindJournalFormInteractions() {}
function bindLinks() {}

class Values {
  constructor(values) { this.values = values; }
  get(name) { return this.values[name] ?? ""; }
}
const customValues = new Values({
  title: "  1998 年夏天的决定  ",
  journal_date: "1998-07-03",
  mood: "迟疑",
  user_tags: "旧日记, 搬家",
  quote_policy: "never",
  content: "  原始正文，不应改写。  "
});
const customPayload = journalPayloadFromFormData(customValues);
const autoPayload = journalPayloadFromFormData(new Values({
  title: "",
  journal_date: "1998-07-03",
  content: "原始正文，不应改写。"
}));
const snapshot = journalFormSnapshot(customValues, "archive");

renderJournalForm(null);
const createMarkup = appView.innerHTML;
renderJournalForm({
  id: "journal-old",
  title: "保留我的旧标题",
  journal_date: "2001-02-03",
  content: "旧正文"
});
const editMarkup = appView.innerHTML;
function titleValue(markup) {
  const match = markup.match(/<input\b[^>]*name="title"[^>]*value="([^"]*)"/);
  if (!match) throw new Error("Missing editable title input");
  return match[1];
}
const titleValues = { fresh: titleValue(createMarkup), edit: titleValue(editMarkup) };
currentDraft = { title: "草稿中自己的标题", content: "草稿正文" };
renderJournalForm(null);
titleValues.newDraft = titleValue(appView.innerHTML);
renderJournalForm({ id: "journal-old", title: "保留我的旧标题" });
titleValues.editDraft = titleValue(appView.innerHTML);
currentDraft = { title: "", content: "明确清空标题的草稿" };
renderJournalForm({ id: "journal-old", title: "保留我的旧标题" });
titleValues.emptyDraft = titleValue(appView.innerHTML);
process.stdout.write(JSON.stringify({ customPayload, autoPayload, snapshot, createMarkup, editMarkup, titleValues }));
"""
    result = _run_node(node_script)

    assert result["customPayload"]["title"] == "1998 年夏天的决定"
    assert result["customPayload"]["journal_date"] == "1998-07-03"
    assert result["customPayload"]["content"] == "原始正文，不应改写。"
    assert result["autoPayload"]["title"].startswith("1998-07-03 · 原始正文")
    assert result["snapshot"]["entry_mode"] == "archive"
    assert result["snapshot"]["title"] == "  1998 年夏天的决定  "
    assert result["snapshot"]["content"] == "  原始正文，不应改写。  "

    create_markup = result["createMarkup"]
    assert 'data-journal-entry-mode="archive"' in create_markup
    assert "迁移旧日记" in create_markup
    assert 'name="title"' in create_markup
    assert 'name="journal_date"' in create_markup
    assert "required" in create_markup
    assert "粘贴旧日记正文" in create_markup
    assert 'id="journalFormError"' in create_markup
    assert 'role="alert"' in create_markup
    assert 'value="保留我的旧标题"' in result["editMarkup"]
    assert result["titleValues"] == {
        "fresh": "",
        "edit": "保留我的旧标题",
        "newDraft": "草稿中自己的标题",
        "editDraft": "草稿中自己的标题",
        "emptyDraft": "",
    }


def test_journal_save_failure_keeps_form_values_and_local_draft() -> None:
    source = _html()
    javascript = "\n".join(
        _js_function_source(source, name)
        for name in (
            "journalAutoTitle",
            "journalFormSnapshot",
            "journalPayloadFromFormData",
            "saveJournalDraft",
            "setJournalFormSubmitState",
            "submitJournalForm",
        )
    )
    node_script = javascript + r"""
const stored = Object.create(null);
const localStorage = {
  setItem(key, value) { stored[key] = value; },
  removeItem(key) { delete stored[key]; }
};
const journalState = { status: "ready", error: "", saving: false, notice: "" };
const state = { journal: [] };
const draftState = { textContent: "" };
const errorElement = { textContent: "", hidden: true };
const submitButton = { disabled: false, innerHTML: "" };
const contentControl = { focusCount: 0, focus() { this.focusCount += 1; } };
const values = {
  title: "我的旧标题",
  journal_date: "1999-12-31",
  mood: "平静",
  user_tags: "旧日记, 年末",
  quote_policy: "never",
  content: "  这是粘贴进来的旧正文。\n第二段。  "
};
const form = {
  values,
  dataset: { entryMode: "archive" },
  elements: { namedItem(name) { return name === "content" ? contentControl : null; } },
  querySelector(selector) {
    if (selector === '[type="submit"]') return submitButton;
    if (selector === "#journalFormError") return errorElement;
    return null;
  }
};
class FakeFormData {
  constructor(target) { this.values = target.values; }
  get(name) { return this.values[name] ?? ""; }
}
const FormData = FakeFormData;
const document = { getElementById(id) { return id === "journalDraftState" ? draftState : null; } };
const location = { pathname: "/journal/new" };
function journalDraftKey() { return "draft:test"; }
function journalNightIcon() { return ""; }
function todayLocalDate() { return "2026-09-16"; }
function normalizeJournalItem(item) { return item; }
function persist() {}
function navigate() {}
let renderCount = 0;
function renderJournalForm() { renderCount += 1; }
async function authFetch() {
  return { ok: false, status: 503, async json() { return { error: "保存服务暂时不可用" }; } };
}

(async () => {
  await submitJournalForm({ preventDefault() {}, currentTarget: form }, null);
  process.stdout.write(JSON.stringify({
    values,
    draft: JSON.parse(stored["draft:test"]),
    errorText: errorElement.textContent,
    errorHidden: errorElement.hidden,
    submitDisabled: submitButton.disabled,
    renderCount,
    saving: journalState.saving
  }));
})().catch((error) => {
  process.stderr.write(String(error && error.stack ? error.stack : error));
  process.exit(1);
});
"""
    result = _run_node(node_script)

    assert result["values"]["title"] == "我的旧标题"
    assert result["values"]["content"] == "  这是粘贴进来的旧正文。\n第二段。  "
    assert result["draft"]["title"] == "我的旧标题"
    assert result["draft"]["journal_date"] == "1999-12-31"
    assert result["draft"]["content"] == "  这是粘贴进来的旧正文。\n第二段。  "
    assert "保存失败" in result["errorText"]
    assert "输入和本地草稿仍已保留" in result["errorText"]
    assert result["errorHidden"] is False
    assert result["submitDisabled"] is False
    assert result["renderCount"] == 0
    assert result["saving"] is False
