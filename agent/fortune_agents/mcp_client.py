from __future__ import annotations

from dataclasses import dataclass
import json
import os
import queue
import shutil
import signal
import subprocess
import threading
import time
from typing import Any


class McpError(RuntimeError):
    pass


@dataclass
class McpToolResult:
    server: str
    tool: str
    ok: bool
    result: dict[str, Any] | None = None
    error: str = ""
    stderr: list[str] | None = None


class StdioMcpClient:
    def __init__(self, command: str, args: list[str] | tuple[str, ...] | None = None, timeout: int = 25) -> None:
        self.command = command
        self.args = list(args or [])
        self.timeout = max(5, int(timeout))
        self.proc: subprocess.Popen | None = None
        self._stdout_q: queue.Queue[str] = queue.Queue()
        self._stderr_q: queue.Queue[str] = queue.Queue()
        self._next_id = 1

    @staticmethod
    def _resolve_command(command: str) -> str:
        if os.name == "nt" and command.lower() == "npx":
            return shutil.which("npx.cmd") or shutil.which("npx") or command
        return shutil.which(command) or command

    @staticmethod
    def _reader(stream, out_q: queue.Queue[str]) -> None:
        try:
            for raw in iter(stream.readline, b""):
                out_q.put(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        except Exception:
            return

    def __enter__(self) -> "StdioMcpClient":
        cmd = [self._resolve_command(self.command), *self.args]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            start_new_session=(os.name != "nt"),
        )
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        threading.Thread(target=self._reader, args=(self.proc.stdout, self._stdout_q), daemon=True).start()
        threading.Thread(target=self._reader, args=(self.proc.stderr, self._stderr_q), daemon=True).start()
        try:
            self.initialize()
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except Exception:
                    self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        self.proc = None

    def _stderr_lines(self) -> list[str]:
        lines: list[str] = []
        while True:
            try:
                lines.append(self._stderr_q.get_nowait())
            except queue.Empty:
                break
        return lines

    def _send(self, method: str, params: dict[str, Any] | None = None, request_id: int | None = None) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise McpError("MCP process is not running")
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if request_id is not None:
            msg["id"] = request_id
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        self._send(method, params=params, request_id=request_id)

        deadline = time.time() + self.timeout
        seen: list[str] = []
        while time.time() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                raise McpError(f"MCP process exited with code {self.proc.returncode}; stderr={self._stderr_lines()}")
            try:
                line = self._stdout_q.get(timeout=0.25)
            except queue.Empty:
                continue
            seen.append(line)
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("id") == request_id:
                if "error" in payload:
                    raise McpError(json.dumps(payload["error"], ensure_ascii=False))
                return payload

        raise McpError(f"MCP request timed out: method={method}; seen={seen[:5]}; stderr={self._stderr_lines()[:5]}")

    def initialize(self) -> dict[str, Any]:
        payload = self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "destiny-studio-agent", "version": "0.1.0"},
            },
        )
        self._send("notifications/initialized", params={})
        return payload

    def list_tools(self) -> dict[str, Any]:
        return self._request("tools/list", params={})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._request("tools/call", params={"name": name, "arguments": arguments})


def call_stdio_mcp_tool(
    *,
    server: str,
    command: str,
    args: list[str] | tuple[str, ...],
    tool: str,
    arguments: dict[str, Any],
    timeout: int = 25,
) -> McpToolResult:
    try:
        with StdioMcpClient(command=command, args=args, timeout=timeout) as client:
            payload = client.call_tool(tool, arguments)
            return McpToolResult(server=server, tool=tool, ok=True, result=payload.get("result", payload))
    except Exception as exc:
        return McpToolResult(server=server, tool=tool, ok=False, error=str(exc))


def list_stdio_mcp_tools(
    *,
    server: str,
    command: str,
    args: list[str] | tuple[str, ...],
    timeout: int = 25,
) -> McpToolResult:
    try:
        with StdioMcpClient(command=command, args=args, timeout=timeout) as client:
            payload = client.list_tools()
            return McpToolResult(server=server, tool="tools/list", ok=True, result=payload.get("result", payload))
    except Exception as exc:
        return McpToolResult(server=server, tool="tools/list", ok=False, error=str(exc))
