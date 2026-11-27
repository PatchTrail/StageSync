"""
Direct Peer-to-Peer Internet Transport powered by Iroh (`dumbpipe`).

How it works (no login, no VPS, no router port forwarding):
  - Host:
      1. StageSync runs its embedded `StageSyncServer` on `127.0.0.1:<port>`.
      2. This module launches `dumbpipe listen-tcp --host 127.0.0.1:<port>`.
      3. `dumbpipe` prints an encrypted Iroh ticket on stderr. We wrap that ticket
         and the room name into a shareable `stagesync://p2p/<payload>` invite link.
  - Teammate:
      1. Pastes the `stagesync://p2p/...` link into StageSync and clicks Join.
      2. This module picks a free local TCP port and runs:
           `dumbpipe connect-tcp --addr 127.0.0.1:<free_port> <ticket>`
      3. StageSync's normal TCP client connects to `127.0.0.1:<free_port>` and
         streams encrypted QUIC P2P traffic directly to the Host across Windows,
         macOS, and Linux (with automatic encrypted relay fallback on strict NATs).
"""

from __future__ import annotations

import atexit
import base64
import json
import logging
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple


log = logging.getLogger("stagesync.p2p")

INVITE_PREFIX = "stagesync://p2p/"

# Matches Iroh node/endpoint tickets printed by `dumbpipe listen-tcp` on stderr.
# Example stderr line from dumbpipe:
#   `dumbpipe connect-tcp --addr 127.0.0.1:1234 endpointa1b2c3...` (or `nodea1b2c3...`)
_CONNECT_CMD_RE = re.compile(r"connect-tcp(?:\s+--addr\s+\S+)?\s+([a-z0-9]{40,})", re.IGNORECASE)
_RAW_TICKET_RE = re.compile(r"\b((?:endpoint|node)[a-z2-7]{40,})\b", re.IGNORECASE)


def encode_invite_link(ticket: str, room: str, password_required: bool = False) -> str:
    """Pack an Iroh P2P ticket + room name into a single copy-pasteable invite link."""
    payload = {
        "v": 2,
        "t": ticket.strip(),
        "r": room.strip() or "studio",
        "pw": bool(password_required),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{INVITE_PREFIX}{token}"


def decode_invite_link(text: str) -> Tuple[str, str, bool]:
    """
    Decode a `stagesync://p2p/...` link (or raw dumbpipe ticket).
    Returns `(iroh_ticket, room_name, password_required)`.
    """
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Invite link is empty")

    if cleaned.lower().startswith(INVITE_PREFIX):
        b64 = cleaned[len(INVITE_PREFIX) :].strip()
        pad = "=" * ((4 - len(b64) % 4) % 4)
        try:
            payload = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        except Exception as exc:
            raise ValueError("Malformed StageSync invite link") from exc
        ticket = str(payload.get("t", "")).strip()
        room = str(payload.get("r", "studio")).strip() or "studio"
        pw_req = bool(payload.get("pw", False))
        if not ticket:
            raise ValueError("Invite link is missing its Iroh P2P ticket")
        return ticket, room, pw_req

    # Fallback: allow pasting a raw dumbpipe ticket directly
    if len(cleaned) >= 40 and cleaned.isalnum():
        return cleaned, "studio", False
    raise ValueError("Expected a 'stagesync://p2p/...' invite link")


def find_dumbpipe_binary() -> Optional[str]:
    """
    Locate the bundled Iroh `dumbpipe` executable inside `extension/stagesync/bin/`,
    falling back to `dumbpipe` on the system PATH if installed separately.
    """
    is_win = platform.system().lower() == "windows"
    exe_name = "dumbpipe.exe" if is_win else "dumbpipe"

    # 1. Bundled binary shipped inside the per-OS StageSync extension zip
    ext_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bundled = os.path.join(ext_root, "bin", exe_name)
    if os.path.isfile(bundled):
        if not is_win:
            try:
                mode = os.stat(bundled).st_mode
                if not (mode & stat.S_IXUSR):
                    os.chmod(bundled, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
        return bundled

    # 2. Fallback to system PATH (useful for developers and Linux/macOS package managers)
    return shutil.which(exe_name) or shutil.which("dumbpipe")


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _extract_ticket_from_line(line: str) -> Optional[str]:
    m = _CONNECT_CMD_RE.search(line)
    if m:
        return m.group(1)
    m2 = _RAW_TICKET_RE.search(line)
    if m2:
        return m2.group(1)
    return None


class IrohP2PBridge:
    """
    Manages the lifecycle of a single `dumbpipe` child process for either hosting
    (`listen-tcp`) or joining (`connect-tcp`) a StageSync P2P room.
    """

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen[str]] = None
        self._drain_thread: Optional[threading.Thread] = None
        self._ticket_event = threading.Event()
        self.ticket: str = ""
        self.local_proxy_port: int = 0
        self.recent_logs: List[str] = []
        atexit.register(self.stop)

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _spawn(self, args: List[str]) -> subprocess.Popen[str]:
        kwargs: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        # Avoid flashing a black console window on Windows when Blender launches dumbpipe.
        if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.Popen(args, **kwargs)

    def _start_log_drain(self, proc: subprocess.Popen[str], look_for_ticket: bool) -> None:
        def _reader() -> None:
            stream = proc.stdout
            if stream is None:
                return
            for raw_line in stream:
                line = raw_line.strip()
                if not line:
                    continue
                self.recent_logs.append(line)
                if len(self.recent_logs) > 40:
                    self.recent_logs.pop(0)
                if look_for_ticket and not self.ticket:
                    found = _extract_ticket_from_line(line)
                    if found:
                        self.ticket = found
                        self._ticket_event.set()

        self._drain_thread = threading.Thread(target=_reader, name="StageSyncIrohDrain", daemon=True)
        self._drain_thread.start()

    def start_host(self, local_server_port: int, timeout: float = 15.0) -> str:
        """
        Expose `127.0.0.1:<local_server_port>` over Iroh P2P and return the raw Iroh ticket.
        Raises RuntimeError if `dumbpipe` is missing or fails to initialize.
        """
        self.stop()
        binary = find_dumbpipe_binary()
        if not binary:
            raise RuntimeError(
                "Iroh P2P binary ('dumbpipe') not found. Install the OS-specific StageSync zip "
                "(Windows/macOS/Linux) from GitHub Releases."
            )

        self.ticket = ""
        self.recent_logs.clear()
        self._ticket_event.clear()

        cmd = [binary, "listen-tcp", "--host", f"127.0.0.1:{local_server_port}"]
        log.info("Starting Iroh P2P host: %s", " ".join(cmd))
        self._proc = self._spawn(cmd)
        self._start_log_drain(self._proc, look_for_ticket=True)

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._ticket_event.wait(timeout=0.15):
                return self.ticket
            if self._proc.poll() is not None:
                tail = " | ".join(self.recent_logs[-4:])
                raise RuntimeError(f"Iroh P2P host exited early (code {self._proc.returncode}): {tail}")

        self.stop()
        raise TimeoutError(
            "Timed out waiting for Iroh P2P ticket (check your internet connection / firewall)."
        )

    def start_client(self, ticket: str, startup_wait: float = 0.35) -> int:
        """
        Open a local TCP proxy (`127.0.0.1:<free_port>`) forwarding over encrypted Iroh P2P
        to the Host identified by `ticket`. Returns the bound local port.
        """
        self.stop()
        binary = find_dumbpipe_binary()
        if not binary:
            raise RuntimeError(
                "Iroh P2P binary ('dumbpipe') not found. Install the OS-specific StageSync zip "
                "(Windows/macOS/Linux) from GitHub Releases."
            )

        local_port = _pick_free_local_port()
        self.ticket = ticket.strip()
        self.local_proxy_port = local_port
        self.recent_logs.clear()

        cmd = [binary, "connect-tcp", "--addr", f"127.0.0.1:{local_port}", self.ticket]
        log.info("Starting Iroh P2P client proxy on 127.0.0.1:%s", local_port)
        self._proc = self._spawn(cmd)
        self._start_log_drain(self._proc, look_for_ticket=False)

        # Wait briefly for dumbpipe to bind its local TCP listener (abort fast if it crashes).
        deadline = time.monotonic() + max(startup_wait, 0.2)
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                tail = " | ".join(self.recent_logs[-4:])
                raise RuntimeError(f"Iroh P2P client failed (code {self._proc.returncode}): {tail}")
            time.sleep(0.05)

        return local_port

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        self.local_proxy_port = 0
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
