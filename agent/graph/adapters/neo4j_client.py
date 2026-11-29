from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import time

FALSE_ENV_VALUES = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class GraphHealth:
    available: bool
    enabled: bool
    fail_open: bool
    uri: str
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


class Neo4jClient:
    def __init__(self, config_path: Path | None = None, env_path: Path | None = None) -> None:
        root = Path(__file__).resolve().parents[1]
        self.config_path = config_path or root / "config" / "graph_config.json"
        self.env_path = env_path or root / "config" / "neo4j.env"
        self.config = self._load_config()
        self._load_env_file()
        self._driver = None

    def _load_config(self) -> dict:
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"enabled": False, "fail_open": True, "neo4j": {}, "config_error": str(exc)}

    def _load_env_file(self) -> None:
        if not self.env_path.exists():
            return
        for line in self.env_path.read_text(encoding="utf-8").splitlines():
            item = line.strip()
            if not item or item.startswith("#") or "=" not in item:
                continue
            key, value = item.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

    @property
    def fail_open(self) -> bool:
        return bool(self.config.get("fail_open", True))

    @property
    def enabled(self) -> bool:
        env_value = os.getenv("DESTINY_GRAPH_ENABLED", "").strip().lower()
        if env_value in FALSE_ENV_VALUES:
            return False
        return bool(self.config.get("enabled", True))

    @property
    def write_enabled(self) -> bool:
        env_value = os.getenv("DESTINY_GRAPH_WRITE_ENABLED", "").strip().lower()
        return env_value not in FALSE_ENV_VALUES

    @property
    def neo4j_config(self) -> dict:
        return self.config.get("neo4j", {}) if isinstance(self.config.get("neo4j"), dict) else {}

    def _connect(self):
        if self._driver is not None:
            return self._driver
        if not self.enabled:
            raise RuntimeError("Graph is disabled in graph_config.json.")
        try:
            from neo4j import GraphDatabase
        except Exception as exc:
            raise RuntimeError(f"neo4j Python driver is not installed: {exc}") from exc
        cfg = self.neo4j_config
        uri = str(cfg.get("uri") or "bolt://localhost:7687")
        user = str(cfg.get("user") or "neo4j")
        password_env = str(cfg.get("password_env") or "NEO4J_PASSWORD")
        password = os.getenv(password_env, "")
        if not password:
            raise RuntimeError(f"Neo4j password env is empty: {password_env}")
        self._driver = GraphDatabase.driver(
            uri,
            auth=(user, password),
            connection_timeout=float(cfg.get("connection_timeout_seconds") or 3),
            max_transaction_retry_time=float(cfg.get("max_transaction_retry_time_seconds") or 5),
        )
        return self._driver

    def health(self) -> GraphHealth:
        cfg = self.neo4j_config
        uri = str(cfg.get("uri") or "")
        if not self.enabled:
            return GraphHealth(False, False, self.fail_open, uri, "disabled")
        try:
            driver = self._connect()
            with driver.session(database=str(cfg.get("database") or "neo4j")) as session:
                session.run("RETURN 1 AS ok").single()
            return GraphHealth(True, True, self.fail_open, uri, "ok")
        except Exception as exc:
            return GraphHealth(False, True, self.fail_open, uri, str(exc))

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def run_write(self, cypher: str, parameters: dict | None = None) -> dict:
        if not self.write_enabled:
            return {
                "ok": True,
                "skipped": True,
                "reason": "graph_write_disabled_by_env",
                "env": "DESTINY_GRAPH_WRITE_ENABLED",
            }
        health = self.health()
        if not health.available:
            return {"ok": False, "skipped": True, "health": health.to_dict()}
        last_error = ""
        max_attempts = int(self.config.get("write_retry_attempts") or 3)
        try:
            cfg = self.neo4j_config
            driver = self._connect()
            for attempt in range(1, max(1, max_attempts) + 1):
                try:
                    with driver.session(database=str(cfg.get("database") or "neo4j")) as session:
                        result = session.run(cypher, parameters or {})
                        summary = result.consume()
                    break
                except Exception as exc:
                    last_error = str(exc)
                    if attempt >= max(1, max_attempts) or not self._is_transient_write_error(last_error):
                        raise
                    time.sleep(min(0.2 * attempt, 1.0))
            return {
                "ok": True,
                "skipped": False,
                "counters": {
                    "nodes_created": summary.counters.nodes_created,
                    "nodes_deleted": summary.counters.nodes_deleted,
                    "relationships_created": summary.counters.relationships_created,
                    "relationships_deleted": summary.counters.relationships_deleted,
                    "properties_set": summary.counters.properties_set,
                    "labels_added": summary.counters.labels_added,
                },
            }
        except Exception as exc:
            if self.fail_open:
                return {"ok": False, "skipped": True, "error": str(exc) or last_error, "fail_open": True}
            raise

    @staticmethod
    def _is_transient_write_error(error_text: str) -> bool:
        lowered = str(error_text or "").lower()
        markers = [
            "deadlockdetected",
            "deadlock",
            "transienterror",
            "lockclient",
            "forseti",
            "database unavailable",
            "service unavailable",
        ]
        return any(marker in lowered for marker in markers)

    def run_read(self, cypher: str, parameters: dict | None = None) -> dict:
        health = self.health()
        if not health.available:
            return {"ok": False, "skipped": True, "health": health.to_dict(), "records": []}
        try:
            cfg = self.neo4j_config
            driver = self._connect()
            with driver.session(database=str(cfg.get("database") or "neo4j")) as session:
                records = [dict(record) for record in session.run(cypher, parameters or {})]
            return {"ok": True, "skipped": False, "records": records}
        except Exception as exc:
            if self.fail_open:
                return {"ok": False, "skipped": True, "error": str(exc), "fail_open": True, "records": []}
            raise

    def apply_cypher_file(self, path: Path) -> dict:
        text = path.read_text(encoding="utf-8")
        statements = [stmt.strip() for stmt in text.split(";") if stmt.strip()]
        results = []
        for statement in statements:
            results.append(self.run_write(statement))
        return {"file": str(path), "statements": len(statements), "results": results}

    def apply_cypher_files(self, paths: list[Path]) -> dict:
        return {"files": [self.apply_cypher_file(path) for path in paths]}
