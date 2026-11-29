"""Pinned, local-only taibu runtime; no installation or npx fallback at request time.

Known 3.5.0 layout: MCP imports taibu-core/mcp; ziwei/shared.js imports iztro.
Resolve from those importers, not a top-level iztro that core may never use.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess


RUNTIME_DIR = Path(__file__).resolve().parents[1] / "external" / "taibu-runtime"
EXPECTED_VERSIONS = {"taibu-mcp": "3.5.0", "taibu-core": "3.5.0", "iztro": "2.6.1"}

# Reads module resolution + package metadata only; does not import chart engines.
_PROBE = r"""
const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const root = fs.realpathSync(process.argv[1]);
const modules = path.join(root, 'node_modules');
function local(file) {
  const actual = fs.realpathSync(file);
  const rel = path.relative(modules, actual);
  if (rel === '..' || rel.startsWith('..' + path.sep) || path.isAbsolute(rel))
    throw new Error('ERR_CHART_RUNTIME_OUTSIDE_LOCAL: ' + actual);
  return actual;
}
function pkg(entry, name) {
  let dir = path.dirname(entry);
  while (dir !== path.dirname(dir)) {
    const file = path.join(dir, 'package.json');
    if (fs.existsSync(file)) {
      const data = JSON.parse(fs.readFileSync(file, 'utf8'));
      if (data.name === name) return {dir, data};
    }
    dir = path.dirname(dir);
  }
  throw new Error('Package metadata missing: ' + name);
}
const mcpPackage = path.join(modules, 'taibu-mcp', 'package.json');
const mcpMeta = JSON.parse(fs.readFileSync(local(mcpPackage), 'utf8'));
if (mcpMeta.name !== 'taibu-mcp') throw new Error('Unexpected MCP package');
const mcp = local(path.resolve(path.dirname(mcpPackage), mcpMeta.bin['taibu-mcp']));
const core = local(createRequire(mcp).resolve('taibu-core/mcp'));
const coreMeta = pkg(core, 'taibu-core');
const importer = local(path.join(coreMeta.dir, 'dist', 'domains', 'ziwei', 'shared.js'));
const iztro = local(createRequire(importer).resolve('iztro'));
const iztroMeta = pkg(iztro, 'iztro');
console.log(JSON.stringify({
  versions: {'taibu-mcp': mcpMeta.version, 'taibu-core': coreMeta.data.version,
             iztro: iztroMeta.data.version},
  paths: {'taibu-mcp': mcp, 'taibu-core': core, iztro}
}));
"""


class ChartRuntimeError(RuntimeError):
    def __init__(self, message: str, engine_versions: dict[str, str] | None = None):
        super().__init__(message)
        self.engine_versions = dict(engine_versions or {})


@dataclass(frozen=True)
class ChartRuntime:
    command: str
    args: list[str]
    engine_versions: dict[str, str]
    paths: dict[str, str]


def inspect_chart_runtime(root: Path | None = None) -> dict:
    """Read actual local resolution. Also usable for read-only old/new evaluation."""
    root = Path(root) if root is not None else RUNTIME_DIR
    if not (root / "node_modules" / "taibu-mcp").is_dir():
        raise ChartRuntimeError(
            "ERR_CHART_RUNTIME_MISSING: local taibu runtime is not installed; "
            "run npm install in external/taibu-runtime (no npx fallback)."
        )
    try:
        result = subprocess.run(
            ["node", "-e", _PROBE, str(root.resolve())],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
            check=False,
        )
        if result.returncode:
            raise ValueError("local module resolution failed: " + result.stderr.strip()[:600])
        data = json.loads(result.stdout)
        for key in EXPECTED_VERSIONS:
            if not isinstance(data["versions"][key], str) or not data["versions"][key]:
                raise ValueError("missing package version")
            if not isinstance(data["paths"][key], str) or not data["paths"][key]:
                raise ValueError("missing module path")
        return data
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ChartRuntimeError(f"ERR_CHART_RUNTIME_PROBE: {exc}") from exc


def resolve_chart_runtime(root: Path | None = None) -> ChartRuntime:
    """Fail closed on any mismatch; versions reported are always observed values."""
    data = inspect_chart_runtime(root)
    versions = dict(data["versions"])
    versions["package"] = "taibu-mcp@" + versions["taibu-mcp"]
    mismatches = [f"{name}: actual={versions[name]}, required={wanted}"
                  for name, wanted in EXPECTED_VERSIONS.items() if versions[name] != wanted]
    if mismatches:
        raise ChartRuntimeError("ERR_CHART_RUNTIME_VERSION: " + "; ".join(mismatches), versions)
    adapter = (Path(root) if root is not None else RUNTIME_DIR) / 'willfate-mcp.mjs'
    entry = data['paths']['taibu-mcp']
    if adapter.is_file():
        entry = str(adapter)
        versions['willfate-astrology'] = '1'
    return ChartRuntime("node", [entry], versions, dict(data["paths"]))
