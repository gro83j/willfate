from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest


BRIDGE_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_PATH = BRIDGE_ROOT / "static" / "index.html"
SAMPLE_PATH = BRIDGE_ROOT / "static" / "immersive-sample.html"
SERVER_PATH = BRIDGE_ROOT / "server.py"
LLM_AGENT_PATH = BRIDGE_ROOT.parent / "agent" / "fortune_agents" / "llm_agent.py"
BASELINE_PATH = (
    BRIDGE_ROOT.parent
    / "memory_store"
    / "pre_upgrade_snapshots"
    / "20260830_four_phase"
    / "bridge-targets"
    / "static"
    / "index.html"
)


def _html() -> str:
    return FRONTEND_PATH.read_text(encoding="utf-8")


def _js_function_source(source: str, name: str) -> str:
    marker = f"function {name}("
    start = source.find(marker)
    assert start >= 0, f"missing JavaScript function: {name}"
    opening_parenthesis = source.find("(", start)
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


def _auth_markup(source: str) -> str:
    start = source.index('  <div id="authOverlay"')
    end = source.index('  <div id="wechatModal"', start)
    return source[start:end]


def _auth_css_blocks(source: str) -> list[str]:
    style = source[source.index("<style>") : source.index("</style>")]
    blocks: list[str] = []
    for match in re.finditer(r"\.auth(?:-[a-z0-9]+)*", style):
        opening = style.find("{", match.start())
        if opening < 0:
            continue
        previous_boundary = max(style.rfind("{", 0, match.start()), style.rfind("}", 0, match.start()))
        selector = style[previous_boundary + 1 : opening]
        if ".auth" not in selector:
            continue
        closing = style.find("}", opening)
        if closing < 0:
            continue
        block = style[previous_boundary + 1 : closing + 1].strip()
        if block not in blocks:
            blocks.append(block)
    return blocks


def _inline_script(source: str) -> str:
    start = source.index("  <script>") + len("  <script>")
    end = source.rindex("</script>")
    return source[start:end]


def _marked_block(source: str, start_marker: str, end_marker: str) -> str:
    start = source.index(start_marker) + len(start_marker)
    end = source.index(end_marker, start)
    return source[start:end].strip()


def _overlay_controller_contract(source: str) -> dict[str, object]:
    javascript = "\n".join(
        (
            _js_function_source(source, "createDelayedOverlayController"),
            _js_function_source(source, "setupImmersiveEdgePanels"),
        )
    )
    node_script = javascript + r"""
class FakeClassList {
  constructor() { this.values = new Set(); }
  toggle(name, force) {
    const enabled = force === undefined ? !this.values.has(name) : Boolean(force);
    if (enabled) this.values.add(name);
    else this.values.delete(name);
    return enabled;
  }
  contains(name) { return this.values.has(name); }
}

class FakeElement {
  constructor(id) {
    this.id = id;
    this.listeners = Object.create(null);
    this.attributes = Object.create(null);
    this.classList = new FakeClassList();
    this.textContent = "";
    this.focusCount = 0;
    this.children = new Set();
  }
  addEventListener(type, listener) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(listener);
  }
  dispatch(type, event = {}) {
    let prevented = false;
    const payload = {
      key: "",
      relatedTarget: null,
      target: this,
      preventDefault() { prevented = true; },
      stopPropagation() {},
      ...event
    };
    (this.listeners[type] || []).forEach((listener) => listener(payload));
    payload.defaultPrevented = prevented;
    return payload;
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  contains(target) { return target === this || this.children.has(target); }
  focus() {
    this.focusCount += 1;
    this.dispatch("focus");
  }
}

let clock = 0;
let nextTimerId = 1;
const timers = new Map();
const window = {
  setTimeout(callback, delay) {
    const id = nextTimerId++;
    timers.set(id, { callback, due: clock + Number(delay || 0) });
    return id;
  },
  clearTimeout(id) { timers.delete(id); }
};

function advance(milliseconds) {
  const target = clock + milliseconds;
  while (true) {
    let nextId = null;
    let nextTask = null;
    for (const [id, task] of timers.entries()) {
      if (task.due <= target && (!nextTask || task.due < nextTask.due)) {
        nextId = id;
        nextTask = task;
      }
    }
    if (!nextTask) break;
    clock = nextTask.due;
    timers.delete(nextId);
    nextTask.callback();
  }
  clock = target;
}

const ids = [
  "edgeNavSensor", "leftPanel", "closeNavPanel", "edgeNavStatus",
  "topAccessSensor", "topAccessPanel", "closeTopAccessPanel", "topAccessStatus"
];
const elements = Object.fromEntries(ids.map((id) => [id, new FakeElement(id)]));
elements.leftPanel.children.add(elements.closeNavPanel);
elements.topAccessPanel.children.add(elements.closeTopAccessPanel);
const document = { getElementById(id) { return elements[id] || null; } };

const controllers = setupImmersiveEdgePanels();
const nav = controllers.nav;
const top = controllers.top;
const initialNavExpanded = elements.edgeNavSensor.attributes["aria-expanded"] === "false";
const initialTopExpanded = elements.topAccessSensor.attributes["aria-expanded"] === "false";

elements.edgeNavSensor.dispatch("pointerenter");
advance(600);
elements.edgeNavSensor.dispatch("pointerleave");
advance(1000);
const navCancelled = !nav.isOpen();

elements.edgeNavSensor.dispatch("pointerenter");
advance(999);
const navBeforeDelay = nav.isOpen();
advance(1);
const navAtDelay = nav.isOpen();

elements.edgeNavSensor.dispatch("pointerleave");
elements.leftPanel.dispatch("pointerenter");
advance(180);
const navRetainedInPanel = nav.isOpen();
elements.leftPanel.dispatch("pointerleave");
advance(179);
const navDuringGrace = nav.isOpen();
advance(1);
const navAfterGrace = nav.isOpen();

elements.edgeNavSensor.dispatch("focus");
const navFocusImmediate = nav.isOpen();
const escapeEvent = elements.leftPanel.dispatch("keydown", { key: "Escape" });
const navEscapeClosed = !nav.isOpen();
const navEscapeRestoredFocus = elements.edgeNavSensor.focusCount === 1;

elements.edgeNavSensor.dispatch("click");
const navClickImmediate = nav.isOpen();
nav.closeNow();

elements.topAccessSensor.dispatch("pointerenter");
advance(1500);
elements.topAccessSensor.dispatch("pointerleave");
advance(3000);
const topCancelled = !top.isOpen();

elements.topAccessSensor.dispatch("pointerenter");
advance(2999);
const topBeforeDelay = top.isOpen();
advance(1);
const topAtDelay = top.isOpen();

process.stdout.write(JSON.stringify({
  initialNavExpanded,
  initialTopExpanded,
  navCancelled,
  navBeforeDelay,
  navAtDelay,
  navRetainedInPanel,
  navDuringGrace,
  navAfterGrace,
  navFocusImmediate,
  navEscapeClosed,
  navEscapeRestoredFocus,
  navEscapePrevented: escapeEvent.defaultPrevented,
  navClickImmediate,
  topCancelled,
  topBeforeDelay,
  topAtDelay,
  navStatus: elements.edgeNavStatus.textContent,
  topStatus: elements.topAccessStatus.textContent
}));
"""
    completed = subprocess.run(
        ["node", "-e", node_script],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


@pytest.mark.skipif(not BASELINE_PATH.is_file(), reason="Pre-upgrade UI snapshot is not bundled in the open-source cleanroom")
def test_login_markup_styles_and_behavior_match_pre_upgrade_snapshot() -> None:
    current = _html()
    baseline = BASELINE_PATH.read_text(encoding="utf-8")

    assert _auth_markup(current) == _auth_markup(baseline)
    assert _auth_css_blocks(current) == _auth_css_blocks(baseline)
    for name in (
        "renderAuthShell",
        "applyAuthenticatedUser",
        "lockForLogin",
        "authFetch",
        "checkAuthSession",
        "submitLogin",
        "logout",
    ):
        assert _js_function_source(current, name) == _js_function_source(baseline, name)


def test_inline_javascript_parses_without_syntax_errors() -> None:
    completed = subprocess.run(
        ["node", "--check", "-"],
        input=_inline_script(_html()),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert completed.returncode == 0, completed.stderr


@pytest.mark.skipif(not BASELINE_PATH.is_file(), reason="Pre-upgrade UI snapshot is not bundled in the open-source cleanroom")
def test_authenticated_immersive_edge_panels_and_standalone_sample_contract() -> None:
    source = _html()
    production_syntax = subprocess.run(
        ["node", "--check", "-"],
        input=_inline_script(source),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert production_syntax.returncode == 0, production_syntax.stderr

    baseline = BASELINE_PATH.read_text(encoding="utf-8")
    assert _auth_markup(source) == _auth_markup(baseline)
    assert _auth_css_blocks(source) == _auth_css_blocks(baseline)
    for function_name in (
        "renderAuthShell",
        "applyAuthenticatedUser",
        "lockForLogin",
        "authFetch",
        "checkAuthSession",
        "submitLogin",
        "logout",
    ):
        assert _js_function_source(source, function_name) == _js_function_source(baseline, function_name)

    marker = "/* Four-phase authenticated UI */"
    assert marker in source
    css = source[source.index(marker) : source.index("</style>", source.index(marker))]

    assert not re.search(r"\.app-shell\s*\{[^}]*grid-template-columns:\s*198px\s+minmax\(0,\s*1fr\)", css, re.S)
    assert re.search(r"\.app-shell\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)", css, re.S)
    assert re.search(r"\.nav\s*\{[^}]*--navH:\s*48px;[^}]*--navGap:\s*[678]px;", css, re.S)
    assert re.search(r"\.nav\s+\.nav-link\s*\{[^}]*min-height:\s*var\(--navH\)", css, re.S)
    assert re.search(r"\.nav-orb\s*\{[^}]*width:\s*20px;[^}]*height:\s*20px;", css, re.S)

    left_panel_rules = re.findall(r"\.left-panel\s*\{([^}]*)\}", css, re.S)
    floating_left_rule = next(rule for rule in left_panel_rules if "position: fixed" in rule)
    assert "width: 198px" in floating_left_rule
    assert "z-index:" in floating_left_rule
    assert "pointer-events: none" in floating_left_rule
    assert re.search(r"\.left-panel\.is-open\s*\{[^}]*pointer-events:\s*auto", css, re.S)

    top_panel_rule = re.search(r"\.top-access-panel\s*\{([^}]*)\}", css, re.S)
    assert top_panel_rule is not None
    assert "position: absolute" in top_panel_rule.group(1)
    assert "z-index:" in top_panel_rule.group(1)
    assert re.search(
        r"\.chat-stage\s*\{[^}]*grid-template-rows:\s*minmax\(0,\s*1fr\)\s+auto",
        css,
        re.S,
    )
    assert re.search(r"\.center-panel\s*>\s*\.view\s*>\s*\.home-grid\s*\{[^}]*padding:\s*0", css, re.S)

    render_home = _js_function_source(source, "renderHome")
    assert '<div class="chat-head">' not in render_home
    assert 'floatingGreetingEl.textContent = greeting' in render_home
    settings_tag = re.search(r'<details\s+class="composer-settings"([^>]*)>', render_home)
    assert settings_tag is not None
    assert "open" not in settings_tag.group(1).split()
    for preserved_token in (
        'data-composer-mode="chat"',
        'data-composer-mode="fortune"',
        'data-composer-mode="book_companion"',
        'data-response-strength="daily"',
        'data-response-strength="deep"',
        'data-breakthrough-mode="blindspot"',
        'data-reasoning-effort="ultra"',
        'id="closeComposerSettings"',
    ):
        assert preserved_token in render_home
    prompt_keydown = render_home[render_home.index('promptEl.addEventListener("keydown"') :]
    assert 'event.key === "Enter" && !event.shiftKey' in prompt_keydown
    assert "event.preventDefault()" in prompt_keydown
    assert "submitPrompt(promptEl.value)" in prompt_keydown
    submit_prompt = _js_function_source(source, "submitPrompt")
    for payload_field in (
        "composer_mode:",
        "force_mode:",
        "response_strength:",
        "breakthrough_mode:",
        "model_choice:",
        "reasoning_effort:",
    ):
        assert payload_field in submit_prompt
    assert 'id="edgeNavSensor"' in source
    assert 'aria-controls="leftPanel"' in source
    assert 'id="topAccessSensor"' in source
    assert 'aria-controls="topAccessPanel"' in source
    assert source.count('aria-live="off"') >= 2
    assert 'aria-label="打开导航"' in source
    assert 'aria-label="打开问候与书库快捷面板"' in source

    controllers_source = "\n".join(
        (
            _js_function_source(source, "createDelayedOverlayController"),
            _js_function_source(source, "setupImmersiveEdgePanels"),
        )
    )
    assert "Date.now" not in controllers_source
    behavior = _overlay_controller_contract(source)
    assert behavior == {
        "initialNavExpanded": True,
        "initialTopExpanded": True,
        "navCancelled": True,
        "navBeforeDelay": False,
        "navAtDelay": True,
        "navRetainedInPanel": True,
        "navDuringGrace": True,
        "navAfterGrace": False,
        "navFocusImmediate": True,
        "navEscapeClosed": True,
        "navEscapeRestoredFocus": True,
        "navEscapePrevented": True,
        "navClickImmediate": True,
        "topCancelled": True,
        "topBeforeDelay": False,
        "topAtDelay": True,
        "navStatus": "导航面板已关闭",
        "topStatus": "问候与书库面板已打开",
    }

    mobile_start = css.index("@media (max-width: 780px), (hover: none), (pointer: coarse)")
    mobile_end = css.index("@media (max-width: 640px)", mobile_start)
    mobile_css = css[mobile_start:mobile_end]
    assert ".edge-access-sensor" in mobile_css
    assert ".edge-sensor-label" in mobile_css
    assert "display: inline" in mobile_css
    reduced_start = css.index("@media (prefers-reduced-motion: reduce)", mobile_end)
    reduced_motion = css[reduced_start:]
    assert ".left-panel" in reduced_motion
    assert ".top-access-panel" in reduced_motion


@pytest.mark.skipif(not SAMPLE_PATH.is_file(), reason="Optional desktop sample is no longer installed")
def test_standalone_immersive_sample_matches_production_when_present() -> None:
    source = _html()
    behavior = _overlay_controller_contract(source)
    sample = SAMPLE_PATH.read_text(encoding="utf-8")
    assert sample.lstrip().lower().startswith("<!doctype html>")
    assert "REUSABLE PRODUCTION IMMERSIVE HTML START" in sample
    assert "REUSABLE PRODUCTION IMMERSIVE CSS START" in sample
    assert "REUSABLE PRODUCTION IMMERSIVE JS START" in sample
    for start_marker, end_marker in (
        (
            "<!-- REUSABLE PRODUCTION IMMERSIVE HTML START -->",
            "<!-- REUSABLE PRODUCTION IMMERSIVE HTML END -->",
        ),
        (
            "<!-- REUSABLE PRODUCTION IMMERSIVE TOP PANEL HTML START -->",
            "<!-- REUSABLE PRODUCTION IMMERSIVE TOP PANEL HTML END -->",
        ),
        (
            "/* REUSABLE PRODUCTION IMMERSIVE CSS START */",
            "/* REUSABLE PRODUCTION IMMERSIVE CSS END */",
        ),
    ):
        production_block = re.sub(r"\s+", " ", _marked_block(source, start_marker, end_marker))
        sample_block = re.sub(r"\s+", " ", _marked_block(sample, start_marker, end_marker))
        assert sample_block == production_block
    for function_name in ("createDelayedOverlayController", "setupImmersiveEdgePanels"):
        assert _js_function_source(sample, function_name) == _js_function_source(source, function_name)
    for label in ("茶墨青", "月白青", "夜墨金"):
        assert label in sample
    for theme in ("tea-ink", "moon-cyan", "night-gold"):
        assert f'data-theme-choice="{theme}"' in sample
        assert re.search(rf'\[data-theme="{theme}"\]\s*\{{[^}}]*--bg:', sample, re.S)
    assert re.search(r"\.reading-prose\s*\{[^}]*max-width:\s*(?:7[6-9]\d|8[0-2]\d)px", sample, re.S)
    assert '<section class="main-answer"' in sample
    advisory = re.search(r'<details class="advisory-boundaries"([^>]*)>', sample)
    assert advisory is not None
    assert "open" not in advisory.group(1).split()
    assert "回到底部" in sample
    assert "继续提问" in sample
    assert "@media (prefers-reduced-motion: reduce)" in sample
    assert "openDelay: 1000" in _js_function_source(sample, "setupImmersiveEdgePanels")
    assert "openDelay: 3000" in _js_function_source(sample, "setupImmersiveEdgePanels")
    assert _overlay_controller_contract(sample) == behavior

    forbidden_apis = (
        "localStorage",
        "sessionStorage",
        "document.cookie",
        "indexedDB",
        "caches.open",
        "serviceWorker",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "EventSource",
        "sendBeacon",
        "WebTransport",
        "showOpenFilePicker",
        "showSaveFilePicker",
        "FileSystemHandle",
    )
    for token in forbidden_apis:
        assert token not in sample
    assert not re.search(r'(?:src|href)\s*=\s*["\'](?:https?:|//|file:|[A-Za-z]:[\\/])', sample, re.I)
    assert not re.search(r"<(?:iframe|img|link)\b", sample, re.I)
    assert not re.search(r"<script\b[^>]+\bsrc\s*=", sample, re.I)
    assert "@import" not in sample
    assert "url(" not in sample

    sample_script = _inline_script(sample)
    syntax = subprocess.run(
        ["node", "--check", "-"],
        input=sample_script,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert syntax.returncode == 0, syntax.stderr


def test_composer_settings_are_closed_compact_and_preserve_all_controls() -> None:
    source = _html()
    render_home = _js_function_source(source, "renderHome")
    settings_summary = _js_function_source(source, "composerSettingsSummary")

    details_match = re.search(r'<details\s+class="composer-settings"([^>]*)>', render_home)
    assert details_match is not None
    assert "open" not in details_match.group(1).split()
    assert "<summary>" in render_home
    assert "推演设置" in render_home
    assert "composer-settings-summary" in render_home

    details_start = render_home.index('<details class="composer-settings"')
    details_end = render_home.index("</details>", details_start)
    assert details_start < render_home.index('class="composer-controls"') < details_end
    assert details_start < render_home.index('id="composerBookSelect"') < details_end

    for token in (
        'data-composer-mode="chat"',
        'data-composer-mode="fortune"',
        'data-composer-mode="book_companion"',
        'data-response-strength="daily"',
        'data-response-strength="deep"',
        'data-breakthrough-mode="blindspot"',
        'data-model-choice="gpt-5.6-terra"',
        'data-model-choice="gpt-5.6-sol"',
        'data-model-choice="deepseek-v4-pro"',
        'data-reasoning-effort="high"',
        'data-reasoning-effort="xhigh"',
    ):
        assert token in render_home

    for state_field in (
        "state.composerMode",
        "state.responseStrength",
        "state.breakthroughMode",
        "state.composerBookId",
        "state.modelChoice",
        "state.reasoningEffort",
    ):
        assert state_field in settings_summary

    submit_prompt = _js_function_source(source, "submitPrompt")
    submit_book = _js_function_source(source, "submitBookCompanionPrompt")
    for payload_field in (
        "composer_mode:",
        "force_mode:",
        "response_strength:",
        "breakthrough_mode:",
        "model_choice:",
        "reasoning_effort:",
    ):
        assert payload_field in submit_prompt
    assert "book_id: activeBook.id" in submit_book
    assert "model_choice:" in submit_book
    assert "reasoning_effort:" in submit_book


def test_authenticated_home_greeting_settings_and_ultra_ui_behavior() -> None:
    source = _html()
    marker = "/* Four-phase authenticated UI */"
    css = source[source.index(marker) : source.index("</style>", source.index(marker))]
    greeting_rule = re.search(r"\.top-access-panel\s+\.word-greeting\s*\{([^}]*)\}", css, re.S)
    assert greeting_rule is not None
    greeting_size = re.search(
        r"font-size:\s*clamp\(\s*(\d+)px\s*,[^,]+,\s*(\d+)px\s*\)",
        greeting_rule.group(1),
    )
    assert greeting_size is not None
    assert int(greeting_size.group(1)) <= 20
    assert int(greeting_size.group(2)) <= 24
    assert re.search(r"\.top-access-panel\s*\{[^}]*transform:[^}]*transition:", css, re.S)
    close_rule = re.search(r"\.composer-settings-close\s*\{([^}]*)\}", css, re.S)
    assert close_rule is not None
    assert "background:" in close_rule.group(1)
    assert "font-weight:" in close_rule.group(1)

    assert re.search(r"\blet\s+settingsPanelOpen\s*=\s*false\s*;", source)
    render_home = _js_function_source(source, "renderHome")
    assert 'floatingGreetingEl.textContent = greeting' in render_home
    assert '<div class="chat-head">' not in render_home
    assert 'id="closeComposerSettings"' in render_home
    assert 'aria-label="关闭推演设置"' in render_home
    assert ">关闭设置</button>" in render_home
    assert 'data-reasoning-effort="ultra"' in render_home
    assert render_home.count('${state.modelChoice === "deepseek-v4-pro" ? "disabled" : ""}') >= 3

    keydown = render_home[render_home.index('promptEl.addEventListener("keydown"') :]
    assert 'event.key === "Enter" && !event.shiftKey' in keydown
    assert "event.preventDefault()" in keydown

    def array_declaration(name: str) -> str:
        match = re.search(rf"const\s+{re.escape(name)}\s*=\s*\[[\s\S]*?\];", source)
        assert match is not None, f"missing JavaScript array: {name}"
        return match.group(0)

    javascript = "\n".join(
        [
            array_declaration("RESPONSE_STRENGTHS"),
            array_declaration("COMPOSER_MODES"),
            array_declaration("BREAKTHROUGH_MODES"),
            array_declaration("MODEL_CHOICES"),
            array_declaration("REASONING_EFFORTS"),
            array_declaration("CHAT_JOB_TERMINAL_STATUSES"),
            "let settingsPanelOpen = false;",
            _js_function_source(source, "escapeHtml"),
            _js_function_source(source, "emptyState"),
            _js_function_source(source, "isChatJobTerminal"),
            _js_function_source(source, "chatJobEndpoint"),
            _js_function_source(source, "normalizeChatJob"),
            _js_function_source(source, "normalizeState"),
            _js_function_source(source, "composerSettingsSummary"),
            _js_function_source(source, "modelBadgeForChoice"),
            _js_function_source(source, "clearChatJobStatusTimer"),
            _js_function_source(source, "scheduleChatJobStatusTick"),
            _js_function_source(source, "restartChatJobStatusTicker"),
            render_home,
            "async " + _js_function_source(source, "submitPrompt"),
        ]
    )
    node_script = javascript + r"""
class FakeElement {
  constructor(options = {}) {
    this.dataset = options.dataset || {};
    this.open = Boolean(options.open);
    this.value = options.value || "";
    this.style = {};
    this.scrollHeight = 28;
    this.scrollTop = 0;
    this.disabled = false;
    this.listeners = Object.create(null);
    this.focused = false;
    this.summary = null;
    this.textContent = "";
  }
  addEventListener(type, listener) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(listener);
  }
  dispatch(type, event = {}) {
    const payload = { preventDefault() {}, ...event };
    (this.listeners[type] || []).forEach((listener) => listener(payload));
  }
  querySelector(selector) {
    return selector === "summary" ? this.summary : null;
  }
  focus() {
    this.focused = true;
  }
}

const session = { id: "session-1", messages: [], date: "", summary: "" };
const chatJobRuntime = { requestStartedAt: "", statusTimer: null };
let state = {
  currentSessionId: session.id,
  currentUserName: "小<script>",
  busy: false,
  sessions: [session],
  notes: [],
  journal: [],
  archive: [],
  activeChatJob: null,
  responseStrength: "daily",
  composerMode: "chat",
  breakthroughMode: "",
  composerBookId: "",
  modelChoice: "gpt-5.6-terra",
  modelChoiceInitialized: true,
  reasoningEffort: "high"
};
const bookLibraryState = {
  status: "ready",
  books: [{ id: "book-1", title: "书<script>" }],
  activeBookId: "",
  companionError: "",
  error: ""
};
const dom = {};
const floatingGreetingEl = new FakeElement();

function buttons(datasetName, values) {
  return values.map((value) => new FakeElement({ dataset: { [datasetName]: value } }));
}

function installDom(html) {
  dom.html = html;
  dom.prompt = new FakeElement();
  dom.form = new FakeElement();
  dom.sendButton = new FakeElement();
  dom.messageList = new FakeElement();
  dom.settingsSummary = new FakeElement();
  dom.settingsDetails = new FakeElement({
    open: /<details class="composer-settings"\s+open>/.test(html)
  });
  dom.settingsDetails.summary = dom.settingsSummary;
  dom.closeSettings = html.includes('id="closeComposerSettings"') ? new FakeElement() : null;
  dom.bookSelect = html.includes('id="composerBookSelect"')
    ? new FakeElement({ value: state.composerBookId })
    : null;
  dom.modeButtons = buttons("composerMode", ["chat", "fortune", "book_companion"]);
  dom.strengthButtons = buttons("responseStrength", ["daily", "deep"]);
  dom.breakthroughButtons = buttons("breakthroughMode", ["blindspot"]);
  dom.modelButtons = buttons("modelChoice", ["gpt-5.6-terra", "gpt-5.6-sol", "deepseek-v4-pro"]);
  dom.reasoningButtons = buttons("reasoningEffort", ["high", "xhigh", "ultra"]);
}

const appView = {};
Object.defineProperty(appView, "innerHTML", {
  get() { return dom.html || ""; },
  set(value) { installDom(String(value)); }
});
const searchWrap = { classList: { add() {} } };
const document = {
  getElementById(id) {
    return {
      prompt: dom.prompt,
      composer: dom.form,
      sendButton: dom.sendButton,
      messageList: dom.messageList,
      composerBookSelect: dom.bookSelect,
      closeComposerSettings: dom.closeSettings,
      cancelChatJobBtn: null
    }[id] || null;
  },
  querySelector(selector) {
    return selector === ".composer-settings" ? dom.settingsDetails : null;
  },
  querySelectorAll(selector) {
    return {
      "[data-composer-mode]": dom.modeButtons,
      "[data-response-strength]": dom.strengthButtons,
      "[data-breakthrough-mode]": dom.breakthroughButtons,
      "[data-model-choice]": dom.modelButtons,
      "[data-reasoning-effort]": dom.reasoningButtons
    }[selector] || [];
  }
};

function currentSession() { return session; }
function bookById(id) { return bookLibraryState.books.find((book) => book.id === id) || null; }
function loadBookLibrary() {}
function renderMessage() { return ""; }
function renderThinking() { return ""; }
function submitBookCompanionPrompt() {}
function cancelActiveChatJob() {}
function persist() {}
function syncModelBadgeFromChoice() {}
function bindMessageNoteButtons() {}
function detectRisk() { return null; }
function uid(prefix) { return `${prefix}-1`; }
function nowIso() { return "2026-08-30T00:00:00Z"; }
function extractPreferredNameFromText() { return ""; }
function applyUserDisplayUpdate() {}
function setBusy(value) { state.busy = Boolean(value); }
function render() {}
function createSessionFrom() { return session; }
function truncate(value) { return String(value || ""); }
function pathSection() { return "home"; }
function renderNav() {}
const authState = { user: null, userId: "001" };
let capturedRequest = null;
async function authFetch(url, options) {
  capturedRequest = { url, options };
  return {
    ok: true,
    async json() {
      return {
        ok: true,
        job_id: "job-1",
        session_id: session.id,
        poll_url: "/api/chat/jobs/job-1",
        cancel_url: "/api/chat/jobs/job-1/cancel",
        status: "accepted",
        stage: "accepted",
        stage_events: []
      };
    }
  };
}
async function pollChatJob() {}
function refreshChatJobView() {}

function clickCurrent(group, value, openChecks) {
  const button = dom[group].find((item) => Object.values(item.dataset).includes(value));
  if (!button) throw new Error(`missing ${group} option: ${value}`);
  button.dispatch("click");
  openChecks.push({ group, value, open: dom.settingsDetails.open });
}

function decodedGreeting(html) {
  const match = html.match(/<h2 class="word-greeting">([\s\S]*?)<\/h2>/);
  if (!match) return "";
  return match[1]
    .replace(/<[^>]+>/g, "")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&#039;", "'")
    .replaceAll("&amp;", "&");
}

(async () => {
  const restored = normalizeState({ reasoningEffort: "ultra" });
  state.reasoningEffort = restored.reasoningEffort;
  renderHome();
  const initialHtml = dom.html;
  const initialClosed = !dom.settingsDetails.open;

  dom.settingsDetails.open = true;
  dom.settingsDetails.dispatch("toggle");
  const nativeOpenState = settingsPanelOpen;
  const openChecks = [];
  for (const mode of ["chat", "fortune", "book_companion"]) {
    clickCurrent("modeButtons", mode, openChecks);
  }
  if (!dom.bookSelect) throw new Error("book selector missing in companion mode");
  dom.bookSelect.value = "book-1";
  dom.bookSelect.dispatch("change");
  openChecks.push({ group: "bookSelect", value: "book-1", open: dom.settingsDetails.open });
  clickCurrent("strengthButtons", "deep", openChecks);
  clickCurrent("breakthroughButtons", "blindspot", openChecks);
  clickCurrent("modelButtons", "gpt-5.6-sol", openChecks);
  clickCurrent("reasoningButtons", "ultra", openChecks);

  const selectedState = {
    composerMode: state.composerMode,
    composerBookId: state.composerBookId,
    responseStrength: state.responseStrength,
    breakthroughMode: state.breakthroughMode,
    modelChoice: state.modelChoice,
    reasoningEffort: state.reasoningEffort
  };
  const explicitOpenAfterSelections = settingsPanelOpen;
  const summaryText = composerSettingsSummary();
  const terraBadge = modelBadgeForChoice("gpt-5.6-terra");
  const solBadge = modelBadgeForChoice("gpt-5.6-sol");

  state.modelChoice = "deepseek-v4-pro";
  renderHome();
  const deepseekDisabled = ["high", "xhigh", "ultra"].map((effort) => {
    const match = dom.html.match(new RegExp(`<button[^>]*data-reasoning-effort="${effort}"[^>]*>`));
    return Boolean(match && /\sdisabled(?:\s|>)/.test(match[0]));
  });

  state.modelChoice = "gpt-5.6-terra";
  state.reasoningEffort = "ultra";
  renderHome();
  const summaryBeforeClose = dom.settingsSummary;
  dom.closeSettings.dispatch("click");
  const closeResult = {
    open: dom.settingsDetails.open,
    explicitState: settingsPanelOpen,
    summaryFocused: summaryBeforeClose.focused
  };
  dom.settingsDetails.open = true;
  dom.settingsDetails.dispatch("toggle");
  const nativeReopenedState = settingsPanelOpen;
  dom.settingsDetails.open = false;
  dom.settingsDetails.dispatch("toggle");
  const nativeClosedState = settingsPanelOpen;

  state.busy = false;
  state.composerMode = "fortune";
  state.responseStrength = "deep";
  state.breakthroughMode = "blindspot";
  state.modelChoice = "gpt-5.6-sol";
  state.reasoningEffort = "ultra";
  await submitPrompt("测试 ultra");
  const payload = JSON.parse(capturedRequest.options.body);

  process.stdout.write(JSON.stringify({
    restoredReasoningEffort: restored.reasoningEffort,
    greetingText: floatingGreetingEl.textContent,
    greetingEscaped: !initialHtml.includes("<script>"),
    initialClosed,
    nativeOpenState,
    openChecks,
    selectedState,
    explicitOpenAfterSelections,
    summaryText,
    terraBadge,
    solBadge,
    deepseekDisabled,
    closeResult,
    nativeReopenedState,
    nativeClosedState,
    requestUrl: capturedRequest.url,
    payload
  }));
})().catch((error) => {
  process.stderr.write(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
"""
    completed = subprocess.run(
        ["node", "-"],
        input=node_script,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    result = json.loads(completed.stdout)

    assert result["restoredReasoningEffort"] == "ultra"
    assert result["greetingText"] == "你好，小<script>"
    assert result["greetingEscaped"] is True
    assert result["initialClosed"] is True
    assert result["nativeOpenState"] is True
    assert all(item["open"] for item in result["openChecks"])
    assert result["selectedState"] == {
        "composerMode": "book_companion",
        "composerBookId": "book-1",
        "responseStrength": "deep",
        "breakthroughMode": "blindspot",
        "modelChoice": "gpt-5.6-sol",
        "reasoningEffort": "ultra",
    }
    assert result["explicitOpenAfterSelections"] is True
    assert "Ultra" in result["summaryText"]
    assert result["terraBadge"] == {"provider": "codex-local", "model": "GPT-5.6 Terra · Ultra"}
    assert result["solBadge"] == {"provider": "codex-local", "model": "GPT-5.6 Sol · Ultra"}
    assert result["deepseekDisabled"] == [True, True, True]
    assert result["closeResult"] == {"open": False, "explicitState": False, "summaryFocused": True}
    assert result["nativeReopenedState"] is True
    assert result["nativeClosedState"] is False
    assert result["requestUrl"] == "/api/chat/jobs"
    assert {
        "composer_mode": result["payload"]["composer_mode"],
        "force_mode": result["payload"]["force_mode"],
        "response_strength": result["payload"]["response_strength"],
        "breakthrough_mode": result["payload"]["breakthrough_mode"],
        "model_choice": result["payload"]["model_choice"],
        "reasoning_effort": result["payload"]["reasoning_effort"],
    } == {
        "composer_mode": "fortune",
        "force_mode": "reading",
        "response_strength": "deep",
        "breakthrough_mode": "blindspot",
        "model_choice": "gpt-5.6-sol",
        "reasoning_effort": "ultra",
    }


def test_ultra_reasoning_backend_whitelist_and_codex_cli_plumbing(tmp_path, monkeypatch) -> None:
    import importlib.util
    import sys

    monkeypatch.delenv("MINGLI_DEFAULT_CHAT_REASONING_EFFORT", raising=False)
    module_name = "_willfate_bridge_server_ultra_contract"
    spec = importlib.util.spec_from_file_location(module_name, SERVER_PATH)
    assert spec is not None and spec.loader is not None
    bridge_server = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = bridge_server
    try:
        spec.loader.exec_module(bridge_server)

        assert [item["id"] for item in bridge_server.CHAT_REASONING_EFFORT_CHOICES] == [
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
            "ultra",
        ]
        assert bridge_server.CHAT_REASONING_EFFORT_IDS == {"low", "medium", "high", "xhigh", "max", "ultra"}
        assert bridge_server.DEFAULT_CHAT_REASONING_EFFORT == "high"
        assert bridge_server.MingliBackend._normalize_chat_reasoning_effort("ULTRA") == "ultra"
        assert bridge_server.MingliBackend._normalize_chat_reasoning_effort("unsupported") == "high"

        backend = object.__new__(bridge_server.MingliBackend)
        context = bridge_server.UserContext(
            user_id=bridge_server.LEGACY_PRIMARY_USER_ID,
            subject_id="subject-ultra",
            data_dir=tmp_path,
            journal_path=tmp_path / "journal.json",
        )
        monkeypatch.setattr(bridge_server, "_read_simple_env_file", lambda _path: {})
        for model_choice in (bridge_server.DEFAULT_CODEX_MODEL, bridge_server.GPT_56_SOL_MODEL):
            policy = backend._chat_model_policy(
                context,
                model_choice=model_choice,
                reasoning_effort="ultra",
            )
            assert policy["reasoning_effort"] == "ultra"
            environment = backend._account_llm_environment(context, policy)
            assert environment["DESTINY_CODEX_CHAT_REASONING_EFFORT"] == "ultra"
            assert environment["DESTINY_CODEX_READING_REASONING_EFFORT"] == "ultra"

        llm_agent_source = LLM_AGENT_PATH.read_text(encoding="utf-8")
        assert 'os.getenv("DESTINY_CODEX_CHAT_REASONING_EFFORT", "high").strip().lower()' in llm_agent_source
        assert 'model_reasoning_effort="{reasoning_effort}"' in llm_agent_source
    finally:
        sys.modules.pop(module_name, None)


def test_main_chat_uses_persisted_job_poll_cancel_and_server_timing_contract() -> None:
    source = _html()
    submit = _js_function_source(source, "submitPrompt")
    poll = _js_function_source(source, "pollChatJob")
    cancel = _js_function_source(source, "cancelActiveChatJob")
    recover = _js_function_source(source, "recoverActiveChatJob")
    normalize = _js_function_source(source, "normalizeState")
    progress = _js_function_source(source, "serverJobProgress")

    assert 'authFetch("/api/chat/jobs"' in submit
    assert 'authFetch("/api/chat"' not in submit
    assert 'method: "POST"' in submit
    assert "data.job_id" in submit
    assert "data.poll_url" in submit
    assert "data.cancel_url" in submit
    assert "state.activeChatJob" in submit
    assert submit.index("state.activeChatJob") < submit.index("persist()", submit.index("state.activeChatJob"))

    assert "job.pollUrl" in poll
    assert '"X-WillFate-Chat-Session"' in poll
    assert "job.sessionId" in poll
    assert "stage_events" in poll
    assert "result" in poll

    assert "job.cancelUrl" in cancel
    assert 'method: "POST"' in cancel
    assert '"X-WillFate-Chat-Session"' in cancel

    assert "merged.activeChatJob" in normalize
    assert "pollChatJob" in recover
    assert "duration_ms" in progress
    assert "chatJobElapsedMs" in progress
    assert "busyStartedAt" not in source
    assert "thinkingElapsedText" not in source

    javascript = "\n".join(
        _js_function_source(source, name)
        for name in (
            "chatJobEndpoint", "normalizeChatJob", "formatServerDuration",
            "chatJobElapsedMs", "serverJobProgress", "chatJobStageCopy", "chatJobWaitView",
        )
    )
    node_script = javascript + r"""
const job = normalizeChatJob({
  job_id: "job-clock", session_id: "session-clock", status: "running", stage: "model",
  accepted_at: "2026-09-16T02:00:00.000Z",
  started_at: "2026-09-16T02:00:10.000Z",
  heartbeat_at: "2026-09-16T02:01:00.000Z",
  stage_events: [{stage: "model", status: "running", started_at: "2026-09-16T02:00:30.000Z", duration_ms: null}]
});
const now = Date.parse("2026-09-16T02:01:05.000Z");
const restored = normalizeChatJob(JSON.parse(JSON.stringify(job)));
process.stdout.write(JSON.stringify({
  job, first: serverJobProgress(job, now), later: serverJobProgress(job, now + 1000),
  restored: serverJobProgress(restored, now + 1000),
  wait: chatJobWaitView(job, now), longWait: chatJobWaitView(job, now + 120000)
}));
"""
    completed = subprocess.run(
        ["node", "-"], input=node_script, check=True,
        capture_output=True, text=True, encoding="utf-8",
    )
    result = json.loads(completed.stdout)
    assert result["job"]["acceptedAt"] == "2026-09-16T02:00:00.000Z"
    assert result["job"]["heartbeatAt"] == "2026-09-16T02:01:00.000Z"
    assert result["first"] == {"stage": "model", "elapsed": "1 分 5 秒", "elapsedMs": 65000}
    assert result["later"] == {"stage": "model", "elapsed": "1 分 6 秒", "elapsedMs": 66000}
    assert result["restored"] == result["later"]
    assert result["wait"]["statusText"] == "正在生成回答 · 已等待 1 分 5 秒"
    for view in (result["wait"], result["longWait"]):
        displayed = view["statusText"] + view["detail"]
        assert not re.search(r"\d+(?:\.\d+)?\s*[%％]", displayed)
        assert "预计" not in displayed
        assert "马上完成" not in displayed
        assert "percent" not in view and "eta" not in view


def test_job_state_normalization_retains_cancel_and_server_duration_values() -> None:
    source = _html()
    javascript = "\n".join(
        _js_function_source(source, name)
        for name in ("chatJobEndpoint", "normalizeChatJob", "formatServerDuration", "chatJobElapsedMs", "serverJobProgress")
    )
    fixture = {
        "job_id": "job-1",
        "session_id": "session-1",
        "poll_url": "/api/chat/jobs/job-1",
        "cancel_url": "/api/chat/jobs/job-1/cancel",
        "status": "running",
        "stage": "model",
        "cancel_requested": True,
        "stage_events": [
            {"stage": "accepted", "duration_ms": 125},
            {"stage": "warmup_wait", "duration_ms": 875},
            {"stage": "model", "duration_ms": None},
        ],
    }
    node_script = f"""
{javascript}
const job = normalizeChatJob(JSON.parse(process.argv[2]));
process.stdout.write(JSON.stringify({{ job, progress: serverJobProgress(job) }}));
"""
    completed = subprocess.run(
        ["node", "-", json.dumps(fixture)],
        input=node_script,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    result = json.loads(completed.stdout)

    assert result["job"]["pollUrl"] == "/api/chat/jobs/job-1"
    assert result["job"]["cancelUrl"] == "/api/chat/jobs/job-1/cancel"
    assert result["job"]["cancelRequested"] is True
    assert result["job"]["cancelPending"] is True
    assert result["progress"] == {"stage": "model", "elapsed": "1 秒", "elapsedMs": 1000}


def test_record_refresh_preserves_session_owned_by_active_job() -> None:
    source = _html()
    merge_source = _js_function_source(source, "mergeRecordSessions")
    load_records = _js_function_source(source, "loadRecords")
    fixture = {
        "server": [
            {"id": "history", "messages": [{"id": "h1", "content": "old"}]},
            {"id": "active", "title": "server", "messages": [{"id": "a1", "content": "saved"}]},
        ],
        "local": [
            {
                "id": "active",
                "title": "local pending",
                "messages": [
                    {"id": "a1", "content": "saved"},
                    {"id": "a2", "content": "pending question"},
                ],
            }
        ],
        "job": {"sessionId": "active"},
    }
    node_script = f"""
{merge_source}
const fixture = JSON.parse(process.argv[1]);
process.stdout.write(JSON.stringify(mergeRecordSessions(fixture.server, fixture.local, fixture.job)));
"""
    completed = subprocess.run(
        ["node", "-e", node_script, json.dumps(fixture)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    merged = json.loads(completed.stdout)

    active = next(item for item in merged if item["id"] == "active")
    assert active["title"] == "local pending"
    assert [message["id"] for message in active["messages"]] == ["a1", "a2"]
    assert "const protectedJob = state.activeChatJob" in load_records
    assert "mergeRecordSessions" in load_records


def test_structured_answer_renderer_expands_content_and_escapes_model_text() -> None:
    source = _html()
    function_names = (
        "escapeHtml",
        "renderMarkdown",
        "displayMessageContent",
        "renderBookEvidence",
        "renderActionableContent",
        "renderJudgmentBoundaries",
        "renderToolFailure",
        "renderMessage",
    )
    javascript = "\n".join(_js_function_source(source, name) for name in function_names)
    fixture = {
        "id": "msg-1",
        "role": "assistant",
        "content": "主回答 <img src=x onerror=alert(1)>",
        "recommendation": "下一步 <script>alert(2)</script>",
        "bookEvidence": {
            "passages": [
                {
                    "id": "B1",
                    "title": "<b>书名</b>",
                    "citation": "章节 <svg onload=alert(3)>",
                    "snippet": "证据 <iframe src=x></iframe>",
                    "chunk_index": 7,
                }
            ]
        },
        "judgmentBoundary": {
            "items": [
                {
                    "id": "J1",
                    "kind": "校验 <em>提示</em>",
                    "severity": "advisory",
                    "impact": "建议边界 <script>alert(4)</script>",
                    "action": "核对 <img src=x>",
                },
                {
                    "id": "J2",
                    "kind": "证据阻断",
                    "severity": "blocking",
                    "impact": "不能形成正式结论",
                    "action": "重新检索",
                },
                {
                    "id": "J3",
                    "kind": "安全边界",
                    "severity": "safety",
                    "impact": "不能给操作建议",
                    "action": "咨询专业人士",
                },
            ]
        },
        "toolFailure": "工具降级 <iframe src=x></iframe>",
    }
    node_script = f"""
{javascript}
process.stdout.write(renderMessage(JSON.parse(process.argv[1])));
"""
    completed = subprocess.run(
        ["node", "-e", node_script, json.dumps(fixture, ensure_ascii=False)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    rendered = completed.stdout

    assert '<section class="message-book-evidence"' in rendered
    assert '<section class="message-actionable"' in rendered
    assert rendered.index("message-book-evidence") < rendered.index("boundary-details")
    assert rendered.index("message-actionable") < rendered.index("boundary-details")
    details_tag = re.search(r'<details class="boundary-details"([^>]*)>', rendered)
    assert details_tag is not None
    assert "open" not in details_tag.group(1).split()
    assert rendered.count('role="alert"') >= 3
    assert "&lt;img" in rendered
    assert "&lt;script" in rendered
    assert "&lt;iframe" in rendered
    assert "<img" not in rendered
    assert "<script" not in rendered
    assert "<iframe" not in rendered


def test_authenticated_chat_accessibility_and_keyboard_contract() -> None:
    source = _html()
    render_nav = _js_function_source(source, "renderNav")
    render_home = _js_function_source(source, "renderHome")
    render_thinking = _js_function_source(source, "renderThinking")
    submit = _js_function_source(source, "submitPrompt")
    poll = _js_function_source(source, "pollChatJob")
    recover = _js_function_source(source, "recoverActiveChatJob")

    app_view_tag = re.search(r'<main id="appView"[^>]*>', source)
    assert app_view_tag is not None
    assert "aria-live" not in app_view_tag.group(0)
    assert 'aria-current="page"' in render_nav
    assert "personaShortcut.setAttribute(\"aria-current\", \"page\")" in render_nav
    assert 'aria-busy="${state.busy ? "true" : "false"}"' in render_home
    assert render_thinking.count('role="status"') == 1
    assert 'aria-live="polite"' not in render_thinking

    keydown = render_home[render_home.index('promptEl.addEventListener("keydown"') :]
    assert 'event.key === "Enter" && !event.shiftKey' in keydown
    assert "event.preventDefault()" in keydown
    assert "submitPrompt(promptEl.value)" in keydown
    for function_source in (submit, poll, recover):
        assert ".focus(" not in function_source


def test_authenticated_chat_motion_layout_and_fullscreen_reader_regression() -> None:
    source = _html()
    style = source[source.index("<style>") : source.index("</style>")]
    violations: list[str] = []

    refresh_source = _js_function_source(source, "refreshChatJobView")
    update_thinking_source = _js_function_source(source, "updateThinkingView")
    lifecycle_source = "\n".join(
        _js_function_source(source, name)
        for name in ("beginHexTransition", "startHexCycle", "stopHexCycle", "setBusy")
    )
    if "state.busy && updateChatJobProgressView()" not in refresh_source:
        violations.append("busy job polling does not patch the existing progress DOM")
    if ".innerHTML" in update_thinking_source:
        violations.append("hexagram ticks replace the thinking stack instead of its text nodes")
    if "setInterval" in lifecycle_source or "transitionTimer" in lifecycle_source:
        violations.append("hexagram switching still overlaps interval and transition timers")
    if source.count('document.addEventListener("visibilitychange", handleHexCycleVisibilityChange)') != 1:
        violations.append("hexagram visibility cleanup is not installed exactly once")
    if source.count('hexagramMotionQuery.addEventListener("change", handleHexCycleMotionChange)') != 1:
        violations.append("reduced-motion lifecycle cleanup is not installed exactly once")

    for animation_name in ("hexEnter", "hexExit", "hexGlyphScan"):
        match = re.search(
            rf"@keyframes\s+{animation_name}\s*\{{(?P<body>[\s\S]*?)\n\s*\}}",
            style,
        )
        if match is None:
            violations.append(f"missing {animation_name} animation")
            continue
        animated_properties = set(
            re.findall(r"(?<![-\w])([a-z-]+)\s*:", match.group("body"))
        )
        unsupported = animated_properties - {"opacity", "transform"}
        if unsupported:
            violations.append(
                f"{animation_name} animates non-composited properties: {sorted(unsupported)}"
            )

    compact_contract = {
        "compact authenticated topbar": "--authenticated-topbar-height: 52px",
        "shell uses reclaimed topbar height": (
            "height: calc(100dvh - var(--authenticated-topbar-height))"
        ),
        "composer keeps only safe-area bottom space": (
            "padding: 10px 14px max(6px, env(safe-area-inset-bottom))"
        ),
        "fullscreen reader covers viewport": ".message-reader-overlay",
        "fullscreen reader is fixed": "position: fixed",
        "fullscreen reader is inset": "inset: 0",
        "fullscreen reader scrolls": "overflow-y: auto",
        "reader locks background scroll": "body.message-reader-open",
        "reader has comfortable width": "width: min(820px, 100%)",
        "reader has responsive type": "font-size: clamp(17px, 1.45vw, 20px)",
        "reader has reading line height": "line-height: 1.85",
    }
    for label, snippet in compact_contract.items():
        if snippet not in style:
            violations.append(label)

    overlay_tag = re.search(r'<div id="messageReader"[^>]*>', source)
    if overlay_tag is None:
        violations.append("missing fullscreen reader dialog")
    else:
        for attribute in ('role="dialog"', 'aria-modal="true"', 'aria-labelledby="messageReaderTitle"', "hidden"):
            if attribute not in overlay_tag.group(0):
                violations.append(f"reader dialog missing {attribute}")

    required_functions = (
        "hexCycleCanRun",
        "clearHexTimer",
        "updateHexCard",
        "finishHexTransition",
        "scheduleHexCycle",
        "runHexCycle",
        "handleHexCycleVisibilityChange",
        "handleHexCycleMotionChange",
        "updateChatJobProgressView",
        "renderMessageReaderContent",
        "openMessageReader",
        "closeMessageReader",
        "handleMessageReaderKeydown",
    )
    missing_functions = [
        name for name in required_functions if f"function {name}(" not in source
    ]
    violations.extend(f"missing JavaScript behavior: {name}" for name in missing_functions)

    if not missing_functions:
        function_names = (
            "escapeHtml",
            "renderMarkdown",
            "displayMessageContent",
            "renderBookEvidence",
            "renderActionableContent",
            "renderJudgmentBoundaries",
            "renderToolFailure",
            "renderMessage",
            "hexCycleCanRun",
            "clearHexTimer",
            "updateHexCard",
            "updateThinkingView",
            "finishHexTransition",
            "scheduleHexCycle",
            "beginHexTransition",
            "runHexCycle",
            "startHexCycle",
            "stopHexCycle",
            "handleHexCycleVisibilityChange",
            "handleHexCycleMotionChange",
            "setBusy",
            "thinkingStatusText",
            "updateChatJobProgressView",
            "refreshChatJobView",
            "renderMessageReaderContent",
            "openMessageReader",
            "closeMessageReader",
            "handleMessageReaderKeydown",
        )
        javascript = "\n".join(_js_function_source(source, name) for name in function_names)
        node_script = javascript + r"""
class FakeClassList {
  constructor(initial = []) { this.values = new Set(initial); }
  add(...names) { names.forEach((name) => this.values.add(name)); }
  remove(...names) { names.forEach((name) => this.values.delete(name)); }
  contains(name) { return this.values.has(name); }
}

class FakeElement {
  constructor() {
    this.hidden = false;
    this.disabled = false;
    this.innerHTML = "";
    this.textContent = "";
    this.isConnected = true;
    this.focusCount = 0;
    this.attributes = Object.create(null);
    this.classList = new FakeClassList();
  }
  focus() { this.focusCount += 1; document.activeElement = this; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  querySelectorAll() { return [messageReaderCloseButton, messageReaderContent]; }
}

function makeHexCard(slot) {
  const parts = Object.fromEntries(
    [".hex-symbol", ".hex-meta", ".hex-title", ".hex-line-name", ".hex-line-text"]
      .map((selector) => [selector, new FakeElement()])
  );
  const card = new FakeElement();
  card.dataset = { hexSlot: String(slot) };
  card.className = slot === 0 ? "hex-card is-live" : "hex-card is-idle";
  card.querySelector = (selector) => parts[selector] || null;
  card.parts = parts;
  return card;
}

let nextTimerId = 1;
let maxActiveTimers = 0;
const timers = new Map();
const window = {
  setTimeout(callback, delay) {
    const id = nextTimerId++;
    timers.set(id, { callback, delay });
    maxActiveTimers = Math.max(maxActiveTimers, timers.size);
    return id;
  },
  clearTimeout(id) { timers.delete(id); }
};
function runNextTimer() {
  const entry = timers.entries().next().value;
  if (!entry) throw new Error("expected a pending timer");
  const [id, task] = entry;
  timers.delete(id);
  task.callback();
}

const cards = [makeHexCard(0), makeHexCard(1)];
const thinkingStack = {
  isConnected: true,
  querySelectorAll(selector) { return selector === ".hex-card" ? cards : []; }
};
const thinkingElapsed = new FakeElement();
const cancelButton = new FakeElement();
const progressAlert = new FakeElement();
const chatStage = new FakeElement();
const messageReaderOverlay = new FakeElement();
messageReaderOverlay.hidden = true;
const messageReaderContent = new FakeElement();
const messageReaderCloseButton = new FakeElement();
const body = new FakeElement();
const elementsById = {
  thinkingElapsed,
  cancelChatJobBtn: cancelButton,
  thinkingProgressAlert: progressAlert
};
const document = {
  hidden: false,
  activeElement: null,
  body,
  getElementById(id) { return elementsById[id] || null; },
  querySelector(selector) {
    if (selector === ".thinking-stack") return thinkingStack;
    if (selector === ".thinking-layer") return thinkingStack;
    if (selector === ".chat-stage") return chatStage;
    return null;
  }
};
const hexagramMotionQuery = { matches: false };
const HEXAGRAM_HOLD_MS = 7200;
const HEXAGRAM_TRANSITION_MS = 700;
const hexagramState = {
  items: [], status: "ready", current: null, transition: null,
  activeSlot: 0, timer: null
};
const state = {
  busy: true,
  activeChatJob: {
    jobId: "job-1", sessionId: "session-1", stage: "model",
    stageEvents: [{ duration_ms: 900 }], cancelPending: false, pollError: ""
  },
  currentSessionId: "session-1"
};
let hexIndex = 0;
function loadHexagrams() {}
function pickRandomHexagram() {
  hexIndex += 1;
  return { index: hexIndex, name: `卦${hexIndex}`, symbol: "䷀", line: "初九", text: `辞${hexIndex}` };
}
function pathSection() { return "home"; }
function serverJobProgress(job) { return { stage: job ? job.stage : "", elapsed: "900 毫秒" }; }
let renderCount = 0;
let navRenderCount = 0;
function render() { renderCount += 1; }
function renderNav() { navRenderCount += 1; }

const session = { id: "session-1", messages: [] };
function currentSession() { return session; }
const messageReaderState = { trigger: null };

startHexCycle();
const timersAfterFirstStart = timers.size;
startHexCycle();
const timersAfterSecondStart = timers.size;
runNextTimer();
const timersDuringTransition = timers.size;
runNextTimer();
const timersAfterTransition = timers.size;
const switchedSmallNodes = cards[1].parts[".hex-title"].textContent === "卦2";

document.hidden = true;
handleHexCycleVisibilityChange();
const timersWhileHidden = timers.size;
document.hidden = false;
handleHexCycleVisibilityChange();
const timersAfterVisible = timers.size;
hexagramMotionQuery.matches = true;
handleHexCycleMotionChange();
const timersReducedMotion = timers.size;
hexagramMotionQuery.matches = false;
state.busy = false;
setBusy(false);
const timersAfterBusy = timers.size;

state.busy = true;
updateChatJobProgressView();
refreshChatJobView("session-1");
const busyRenderCount = renderCount;
state.busy = false;
refreshChatJobView("session-1");
const terminalRenderCount = renderCount;

const malicious = {
  id: "assistant-1",
  role: "assistant",
  content: "正文 <script>alert(1)</script>",
  recommendation: "建议 <img src=x onerror=alert(2)>",
  bookEvidence: { passages: [{ title: "<b>书</b>", snippet: "<iframe src=x></iframe>" }] },
  judgmentBoundary: { items: [{ severity: "advisory", kind: "<em>边界</em>", impact: "核对" }] }
};
const userMessage = { id: "user-1", role: "user", content: "用户" };
const errorMessage = { id: "error-1", role: "assistant", error: true, content: "失败" };
session.messages = [malicious, userMessage, errorMessage];
const assistantMarkup = renderMessage(malicious);
const userMarkup = renderMessage(userMessage);
const errorMarkup = renderMessage(errorMessage);
const readerMarkup = renderMessageReaderContent(malicious);
const trigger = new FakeElement();
openMessageReader(malicious, trigger);
const opened = !messageReaderOverlay.hidden
  && body.classList.contains("message-reader-open")
  && messageReaderCloseButton.focusCount === 1;
let escapePrevented = false;
handleMessageReaderKeydown({
  key: "Escape",
  preventDefault() { escapePrevented = true; }
});
const closed = messageReaderOverlay.hidden
  && !body.classList.contains("message-reader-open")
  && trigger.focusCount === 1
  && escapePrevented;

process.stdout.write(JSON.stringify({
  timersAfterFirstStart,
  timersAfterSecondStart,
  timersDuringTransition,
  timersAfterTransition,
  timersWhileHidden,
  timersAfterVisible,
  timersReducedMotion,
  timersAfterBusy,
  maxActiveTimers,
  switchedSmallNodes,
  busyRenderCount,
  terminalRenderCount,
  progressText: thinkingElapsed.textContent,
  assistantHasReader: assistantMarkup.includes("data-reader-message-id"),
  userHasReader: userMarkup.includes("data-reader-message-id"),
  errorHasReader: errorMarkup.includes("data-reader-message-id"),
  readerEscaped: readerMarkup.includes("&lt;script")
    && readerMarkup.includes("&lt;img")
    && readerMarkup.includes("&lt;iframe")
    && !readerMarkup.includes("<script")
    && !readerMarkup.includes("<img")
    && !readerMarkup.includes("<iframe"),
  opened,
  closed
}));
"""
        completed = subprocess.run(
            ["node", "-e", node_script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        result = json.loads(completed.stdout)
        expected = {
            "timersAfterFirstStart": 1,
            "timersAfterSecondStart": 1,
            "timersDuringTransition": 1,
            "timersAfterTransition": 1,
            "timersWhileHidden": 0,
            "timersAfterVisible": 1,
            "timersReducedMotion": 0,
            "timersAfterBusy": 0,
            "maxActiveTimers": 1,
            "switchedSmallNodes": True,
            "busyRenderCount": 0,
            "terminalRenderCount": 1,
            "progressText": "阶段 model · 已记录 900 毫秒",
            "assistantHasReader": True,
            "userHasReader": False,
            "errorHasReader": False,
            "readerEscaped": True,
            "opened": True,
            "closed": True,
        }
        for key, expected_value in expected.items():
            if result.get(key) != expected_value:
                violations.append(
                    f"{key}: expected {expected_value!r}, got {result.get(key)!r}"
                )

    assert not violations, "\n".join(violations)
