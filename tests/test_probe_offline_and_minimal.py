"""Tests for the offline capability probe (issue #4 acceptance gate)."""

import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from importlib import import_module
from pathlib import Path
from types import ModuleType

import pytest

import deliverable_render.probe as probe
from deliverable_render.probe.build_probe import build_probe

ROOT = Path(__file__).resolve().parents[1]
_PROBE_CLI_ENV = {
    **os.environ,
    "PYTHONPATH": str(ROOT / "src"),
    "PYTHONOPTIMIZE": "",  # Keep the assertions in the import-order subprocesses enabled.
}

EXTERNAL_URL_RE = re.compile(
    r"""(?:src|href)\s*=\s*["'](?:https?:|//)[^"']+["']""",
    re.IGNORECASE,
)
FETCH_CALL_RE = re.compile(r"\bfetch\s*\(\s*['\"]https?://", re.IGNORECASE)
FORBIDDEN_SUMMARY_RE = re.compile(
    r"(?:/Users/|/home/|C:\\\\|localhost|file://|\\\\)",
    re.IGNORECASE,
)
INLINE_SCRIPT_RE = re.compile(r"<script>\s*(.*?)\s*</script>", re.DOTALL)
ES5_FORBIDDEN_RE = re.compile(r"\b(const|let)\s+|async\s+function\b")


class _TagScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {k: v or "" for k, v in attrs}))


def _scan(html: str) -> _TagScanner:
    parser = _TagScanner()
    parser.feed(html)
    return parser


def _extract_inline_script(html: str) -> str:
    match = INLINE_SCRIPT_RE.search(html)
    assert match is not None, "inline probe script missing"
    return match.group(1)


def _probe_dom_mock() -> str:
    return """
var captured = {};
var cells = {};
function makeCell(initial) {
  return { textContent: initial };
}
["wasm","worker","sab","idb","ls","fetch","link","js","pyodide"].forEach(function(key) {
  cells[key] = makeCell("pending");
});
function noopButton() {
  return { disabled: false, addEventListener: function() {} };
}
function gestureControl() {
  var listeners = {};
  return {
    disabled: false,
    addEventListener: function(type, fn) {
      listeners[type] = fn;
    },
    click: function() {
      if (listeners.click) listeners.click({ preventDefault: function() {} });
    }
  };
}
var summaryArea = { value: "", select: function() {} };
var copyButton = noopButton();
var localCheckBanner = { style: { display: "none" } };
var localLinkAnchor = gestureControl();
var linkConfirmPass = gestureControl();
var linkConfirmBlocked = gestureControl();
var linkConfirmMissing = gestureControl();
var localLinkOpenDiagnostic = { textContent: "" };
var document = {
  getElementById: function(id) {
    if (id === "summary") return summaryArea;
    if (id === "copy-summary") return copyButton;
    if (id === "run-probe") return noopButton();
    if (id === "run-pyodide") return noopButton();
    if (id === "pyodide-status") return { textContent: "" };
    if (id === "local-check-banner") return localCheckBanner;
    if (id === "open-local-check") return localLinkAnchor;
    if (id === "link-confirm-pass") return linkConfirmPass;
    if (id === "link-confirm-blocked") return linkConfirmBlocked;
    if (id === "link-confirm-missing") return linkConfirmMissing;
    if (id === "local-link-open-diagnostic") return localLinkOpenDiagnostic;
    if (id.indexOf("row-") === 0) {
      var key = id.slice(4);
      return {
        querySelector: function() { return cells[key]; }
      };
    }
    return null;
  },
  querySelector: function(selector) {
    if (selector === "#row-pyodide .result") return cells.pyodide;
    return null;
  },
  querySelectorAll: function(selector) {
    if (selector === "#results .result") {
      return Object.keys(cells).map(function(key) { return cells[key]; });
    }
    return [];
  },
  createElement: function() { return {}; },
  head: { appendChild: function() {} },
  body: { appendChild: function() {} },
  execCommand: function() { return true; }
};
Object.defineProperty(globalThis, "navigator", {
  value: { userAgent: "Mozilla/5.0 Chrome/120.0.0.0", clipboard: null },
  configurable: true
});
var openedWindow = { closed: false, close: function() { this.closed = true; } };
var openedUrl = "";
var window = {
  open: function(url) {
    openedUrl = String(url);
    return openedWindow;
  },
  indexedDB: undefined,
  location: { href: "file:///probe.html", hash: "" }
};
"""


def _node_probe_runtime(script: str, prelude: str = "") -> dict[str, object]:
    runner = f"""{_probe_dom_mock()}
{script}
{prelude}
captured.summary = buildSummary();
captured.results = results;
captured.summaryArea = summaryArea.value;
captured.copyDisabled = copyButton.disabled;
captured.openedUrl = openedUrl;
captured.openedWindowClosed = openedWindow.closed;
captured.bannerDisplay = localCheckBanner.style.display;
captured.openDiagnostic = localLinkOpenDiagnostic.textContent;
console.log(JSON.stringify(captured));
"""
    proc = subprocess.run(
        ["node", "-e", runner],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"node probe runtime failed ({proc.returncode}): {proc.stderr.strip()}"
        )
    return json.loads(proc.stdout.strip())


def test_built_probe_is_single_file_without_external_resources() -> None:
    html = build_probe()
    assert html.startswith("<!DOCTYPE html>")
    assert EXTERNAL_URL_RE.search(html) is None
    assert FETCH_CALL_RE.search(html) is None
    parsed = _scan(html)
    for tag, attrs in parsed.tags:
        for key in ("src", "href"):
            value = attrs.get(key, "")
            if value.startswith(("http://", "https://", "//")):
                raise AssertionError(f"external {key}={value} in <{tag}>")


def test_generated_summary_privacy_and_shape() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    controlled = _node_probe_runtime(
        script,
        prelude="""
setResult("wasm", "pass");
setResult("worker", "pass");
setResult("sab", "blocked");
setResult("idb", "pass");
setResult("ls", "pass");
setResult("fetch", "blocked");
setResult("link", "unverified");
setResult("js", "pass");
""",
    )
    summary = controlled["summary"]
    assert isinstance(summary, str)
    assert FORBIDDEN_SUMMARY_RE.search(summary) is None
    assert summary.startswith("cap-probe|")
    assert "wasm=pass" in summary
    assert "worker=pass" in summary
    assert "link=unverified" in summary
    assert "engine=Chrome/120.0.0.0" in summary
    assert "pyodide=" not in summary

    for link_value in ("unverified", "missing-target", "blocked", "pass"):
        shaped = _node_probe_runtime(
            script,
            prelude=f'setResult("link", "{link_value}");',
        )
        link_summary = shaped["summary"]
        assert FORBIDDEN_SUMMARY_RE.search(link_summary) is None
        assert f"link={link_value}" in link_summary


def test_generated_bootstrap_is_es5_parse_safe() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    assert ES5_FORBIDDEN_RE.search(script) is None
    assert "new Function(" in script


def test_deliberate_remote_script_tag_fails_external_scan() -> None:
    html = build_probe()
    broken = html.replace(
        "</head>",
        '<script src="https://evil.example.invalid/track.js"></script></head>',
    )
    assert EXTERNAL_URL_RE.search(broken) is not None
    assert EXTERNAL_URL_RE.search(html) is None


def test_local_link_handle_alone_is_not_pass() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    with_handle = _node_probe_runtime(
        script,
        prelude="""
openLocalLinkCheck();
""",
    )
    assert with_handle["results"]["link"] == "unverified"
    assert with_handle["results"]["link"] != "pass"
    assert with_handle["openedWindowClosed"] is False
    assert "link=unverified" in with_handle["summary"]

    without_handle = _node_probe_runtime(
        script,
        prelude="""
window.open = function() { return null; };
openLocalLinkCheck();
""",
    )
    assert without_handle["results"]["link"] == "unverified"
    assert without_handle["results"]["link"] != "pass"
    assert "link=unverified" in without_handle["summaryArea"]

    open_sentinel = "/Users/sentinel/issue-142-must-not-leak"
    open_threw = _node_probe_runtime(
        script,
        prelude=f"""
window.open = function() {{ throw new Error("open failed {open_sentinel}"); }};
openLocalLinkCheck();
""",
    )
    assert open_threw["results"]["link"] == "unverified"
    assert "link=unverified" in open_threw["summaryArea"]
    assert (
        open_threw["openDiagnostic"]
        == "The open attempt raised an error; report what you observed."
    )
    assert open_sentinel not in str(open_threw["openDiagnostic"])
    assert open_sentinel not in str(open_threw["summaryArea"])

    open_cleared = _node_probe_runtime(
        script,
        prelude=f"""
window.open = function() {{ throw new Error("open failed {open_sentinel}"); }};
openLocalLinkCheck();
window.open = function(url) {{ openedUrl = String(url); return openedWindow; }};
openLocalLinkCheck();
""",
    )
    assert open_cleared["openDiagnostic"] == ""
    assert open_cleared["results"]["link"] == "unverified"

    confirmed = _node_probe_runtime(
        script,
        prelude="""
openLocalLinkCheck();
linkConfirmPass.click();
""",
    )
    assert confirmed["results"]["link"] == "pass"
    assert "link=pass" in confirmed["summary"]


def test_local_link_opens_same_probe_with_check_fragment() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    payload = _node_probe_runtime(
        script,
        prelude="""
localLinkAnchor.click();
""",
    )
    assert payload["openedUrl"] == "file:///probe.html#local-check"
    assert payload["results"]["link"] == "unverified"


def test_operator_confirmation_buttons_set_distinct_link_outcomes() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    for button, outcome in (
        ("linkConfirmPass", "pass"),
        ("linkConfirmBlocked", "blocked"),
        ("linkConfirmMissing", "missing-target"),
    ):
        payload = _node_probe_runtime(
            script,
            prelude=f"{button}.click();",
        )
        assert payload["results"]["link"] == outcome
        assert f"link={outcome}" in payload["summary"]


def test_local_check_banner_visible_when_fragment_matches() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    hidden = _node_probe_runtime(
        script,
        prelude="""
window.location.hash = "";
revealLocalCheckBanner();
""",
    )
    assert hidden["bannerDisplay"] == "none"

    visible = _node_probe_runtime(
        script,
        prelude="""
window.location.hash = "#local-check";
revealLocalCheckBanner();
""",
    )
    assert visible["bannerDisplay"] == "block"


def test_disabling_wasm_reports_fail_not_blank() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    runtime = _node_probe_runtime(
        script,
        prelude="""
WebAssembly = undefined;
testWasm();
""",
    )
    assert runtime["results"]["wasm"] == "fail"


def test_generated_run_probe_updates_summary_with_worker_result() -> None:
    html = build_probe()
    script = _extract_inline_script(html)
    proc = subprocess.run(
        [
            "node",
            "-e",
            f"""{_probe_dom_mock()}
var WebAssembly = {{ instantiate: function() {{ return Promise.resolve(); }} }};
var Worker = function(url) {{
  this.onmessage = null;
  setImmediate(function() {{ if (this.onmessage) this.onmessage({{ data: "ok" }}); }}.bind(this));
}};
var URL = {{ createObjectURL: function() {{ return "blob:probe"; }}, revokeObjectURL: function() {{}} }};
var Blob = function() {{}};
var localStorage = {{
  _data: {{}},
  setItem: function(k, v) {{ this._data[k] = String(v); }},
  getItem: function(k) {{ return this._data[k] || null; }},
  removeItem: function(k) {{ delete this._data[k]; }}
}};
var fetch = function() {{ return Promise.reject(new Error("blocked")); }};
{script}
runProbe().then(function() {{
  console.log(JSON.stringify({{ summary: summaryArea.value, worker: results.worker, wasm: results.wasm }}));
}});
""",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip())
    payload = json.loads(proc.stdout.strip())
    assert payload["wasm"] == "pass"
    assert payload["worker"] == "pass"
    assert "worker=pass" in payload["summary"]
    assert "wasm=pass" in payload["summary"]


def test_probe_includes_all_required_capability_rows() -> None:
    html = build_probe()
    for label in (
        "WebAssembly",
        "Web Worker",
        "SharedArrayBuffer",
        "IndexedDB",
        "localStorage",
        "fetch same-directory",
        "local-file link",
        "ES2015 JavaScript",
    ):
        assert label in html


def test_pyodide_stage_is_optional() -> None:
    with_stage = build_probe(include_pyodide_stage=True)
    without_stage = build_probe(include_pyodide_stage=False)
    assert "run-pyodide" in with_stage
    assert "run-pyodide" not in without_stage


def test_operator_instructions_present() -> None:
    html = build_probe()
    assert "Operator instructions" in html
    assert "Nothing is transmitted" in html or "nothing is transmitted" in html.lower()
    assert "Saw the check target text" in html
    assert 'id="link-confirm-pass"' in html
    assert "Local-file link check target." in html


def test_probe_package_export_survives_repeated_calls() -> None:
    script = """
import deliverable_render.probe as probe

first = probe.build_probe()
second = probe.build_probe()
assert first == second
assert callable(probe.build_probe)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr


def test_probe_submodule_function_survives_repeated_calls() -> None:
    script = """
from deliverable_render.probe.build_probe import build_probe

first = build_probe()
second = build_probe()
assert first == second
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("first_use", ["package_call", "direct_call", "module_import"])
def test_probe_package_export_survives_package_first_import(first_use: str) -> None:
    script = """
import sys
from importlib import import_module

import deliverable_render.probe as probe
from deliverable_render.probe import build_probe as package_build_probe

module_name = "deliverable_render.probe.build_probe"
assert module_name not in sys.modules
if sys.argv[1] == "module_import":
    import_module(module_name)
    from deliverable_render.probe import build_probe as package_build_probe_after_import

    assert package_build_probe_after_import is package_build_probe
    first = package_build_probe_after_import()
elif sys.argv[1] == "direct_call":
    from deliverable_render.probe.build_probe import build_probe as direct_build_probe

    first = direct_build_probe()
else:
    first = package_build_probe()

from deliverable_render.probe import build_probe as package_build_probe_after
from deliverable_render.probe.build_probe import build_probe as direct_build_probe

assert module_name in sys.modules
submodule = import_module(module_name)
assert sys.modules[module_name] is submodule
assert submodule.build_probe is direct_build_probe
assert probe.build_probe is package_build_probe is package_build_probe_after
assert package_build_probe_after() == direct_build_probe() == first
assert package_build_probe_after(False) == direct_build_probe(False)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, first_use],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("first_import", ["from-import", "dotted-import", "importlib"])
def test_probe_package_export_survives_submodule_first_import(first_import: str) -> None:
    script = """
import sys
from importlib import import_module

module_name = "deliverable_render.probe.build_probe"
if sys.argv[1] == "dotted-import":
    import deliverable_render.probe.build_probe
elif sys.argv[1] == "importlib":
    first_module = import_module(module_name)
else:
    from deliverable_render.probe.build_probe import build_probe as direct_build_probe

import deliverable_render.probe as probe
from deliverable_render.probe import build_probe as package_build_probe

assert module_name in sys.modules
assert callable(package_build_probe), "the submodule import replaced the package function"
assert probe.build_probe is package_build_probe
submodule = import_module(module_name)
assert submodule is sys.modules[module_name]
if sys.argv[1] == "importlib":
    assert submodule is first_module
if sys.argv[1] != "from-import":
    from deliverable_render.probe.build_probe import build_probe as direct_build_probe
assert submodule.build_probe is direct_build_probe
assert package_build_probe() == direct_build_probe()
assert package_build_probe(include_pyodide_stage=False) == direct_build_probe(
    include_pyodide_stage=False
)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, first_import],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr


def test_probe_package_preserves_ordinary_attribute_assignments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submodule = import_module("deliverable_render.probe.build_probe")
    same_name_module = ModuleType(submodule.__name__)

    monkeypatch.setattr(probe, "module_alias", submodule, raising=False)
    assert vars(probe)["module_alias"] is submodule
    monkeypatch.setattr(probe, "build_probe", same_name_module)
    assert vars(probe)["build_probe"] is same_name_module


def test_probe_package_export_remains_callable_after_builder_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submodule = import_module("deliverable_render.probe.build_probe")
    package_build_probe = probe.build_probe

    def fail_build(include_pyodide_stage: bool) -> str:
        raise OSError("probe build failed")

    with monkeypatch.context() as patch:
        patch.setattr(submodule, "build_probe", fail_build)
        with pytest.raises(OSError, match="probe build failed"):
            probe.build_probe()

    assert probe.build_probe is package_build_probe
    assert probe.build_probe() == submodule.build_probe()


def test_probe_submodule_access_with_package_function_binding() -> None:
    # Issue #308 asks for the package function to win over the child-module binding, so
    # ``import ... as`` yields that function; the module is reached through importlib.
    script = """
import sys
from importlib import import_module
from unittest import mock

import deliverable_render.probe as probe
import deliverable_render.probe.build_probe as bound

module_name = "deliverable_render.probe.build_probe"
submodule = import_module(module_name)
assert submodule is sys.modules[module_name]
assert callable(submodule.main)
assert bound is probe.build_probe
assert bound is not submodule
assert bound() == submodule.build_probe()

with mock.patch(f"{module_name}.build_probe", return_value="patched") as patched:
    assert submodule.build_probe is patched
    assert probe.build_probe() == "patched"
assert probe.build_probe() == submodule.build_probe() != "patched"
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr


def test_build_probe_cli_writes_expected_html(tmp_path: Path) -> None:
    out = tmp_path / "probe.html"
    module = ["-m", "deliverable_render.probe.build_probe"]

    proc = subprocess.run(
        [sys.executable, *module, "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc.returncode == 0, proc.stderr
    assert "found in sys.modules after import of package" not in proc.stderr
    written = out.read_text(encoding="utf-8")
    assert written == build_probe()
    assert out.stat().st_size > 1000
    assert "Run probe" in written

    no_pyodide = tmp_path / "probe-no-pyodide.html"
    proc_no_pyodide = subprocess.run(
        [sys.executable, *module, "--no-pyodide", "--out", str(no_pyodide)],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc_no_pyodide.returncode == 0, proc_no_pyodide.stderr
    assert no_pyodide.read_text(encoding="utf-8") == build_probe(include_pyodide_stage=False)

    sentinel = "<!-- refuse-overwrite-sentinel -->\n"
    out.write_text(sentinel, encoding="utf-8")

    proc_overwrite = subprocess.run(
        [sys.executable, *module, "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc_overwrite.returncode == 2
    assert "already exists" in proc_overwrite.stderr
    assert out.read_text(encoding="utf-8") == sentinel

    proc_force = subprocess.run(
        [sys.executable, *module, "--force", "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
        env=_PROBE_CLI_ENV,
    )
    assert proc_force.returncode == 0, proc_force.stderr
    assert out.read_text(encoding="utf-8") == build_probe()


def test_build_probe_cli_is_byte_exact_without_runtime_warnings(tmp_path: Path) -> None:
    def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [sys.executable, "-m", "deliverable_render.probe.build_probe", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
            env={**_PROBE_CLI_ENV, "PYTHONWARNINGS": "default"},
        )
        assert "RuntimeWarning" not in proc.stderr, proc.stderr
        return proc

    out = tmp_path / "probe.html"
    sentinel = b"existing output\r\n"
    out.write_bytes(sentinel)
    assert run_cli("--out", out.name).returncode == 2
    assert out.read_bytes() == sentinel

    assert run_cli("--force", "--out", out.name).returncode == 0
    assert out.read_bytes() == build_probe().encode("utf-8")

    assert run_cli("--force", "--no-pyodide", "--out", out.name).returncode == 0
    assert out.read_bytes() == build_probe(include_pyodide_stage=False).encode("utf-8")
