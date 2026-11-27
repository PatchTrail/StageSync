"""
Non-blocking background asyncio TCP client for StageSync.

Blender's main thread pushes outbound frames via `send()` and drains inbound
frames from `drain_inbox()` inside a lightweight timer — zero UI freezing.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .protocol import Frame, read_frame, write_frame


class StageSyncClient:
    def __init__(self) -> None:
        self._inbox: "queue.Queue[Frame]" = queue.Queue()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._out_queue: Optional["asyncio.Queue[Tuple[Dict[str, Any], bytes]]"] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()
        self._connected = threading.Event()
        self.client_id: str = ""
        self.host: str = ""
        self.port: int = 8765
        self.room: str = ""

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def connect(
        self,
        host: str,
        port: int,
        room: str,
        user_name: str,
        color: Tuple[float, float, float],
        password: str = "",
        viewer_only: bool = False,
    ) -> None:
        self.disconnect()
        self._stop_flag.clear()
        self._connected.clear()
        self.host = host
        self.port = port
        self.room = room

        hello_hdr = {
            "type": "hello",
            "room": room,
            "password": password,
            "name": user_name,
            "color": [float(color[0]), float(color[1]), float(color[2])],
            "viewer_only": bool(viewer_only),
        }

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(self._session(host, port, hello_hdr))
            except asyncio.CancelledError:
                pass
            finally:
                self._connected.clear()
                loop.close()
                self._loop = None
                self._out_queue = None

        self._thread = threading.Thread(target=_runner, name="StageSyncClient", daemon=True)
        self._thread.start()

    async def _session(self, host: str, port: int, hello_hdr: Dict[str, Any]) -> None:
        writer: Optional[asyncio.StreamWriter] = None
        reason = "Disconnected"
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=10.0)
            self._out_queue = asyncio.Queue()
            await write_frame(writer, hello_hdr)
            self._connected.set()

            async def _writer_loop() -> None:
                assert self._out_queue is not None
                assert writer is not None
                while not self._stop_flag.is_set():
                    try:
                        hdr, payload = await asyncio.wait_for(self._out_queue.get(), timeout=15.0)
                        await write_frame(writer, hdr, payload)
                    except asyncio.TimeoutError:
                        await write_frame(writer, {"type": "ping", "ts": time.time()})

            async def _reader_loop() -> None:
                while not self._stop_flag.is_set():
                    frame = await read_frame(reader)
                    if frame is None:
                        break
                    if frame.msg_type == "welcome":
                        self.client_id = str(frame.header.get("client_id", ""))
                    if frame.msg_type != "pong":
                        self._inbox.put(frame)

            w_task = asyncio.create_task(_writer_loop())
            r_task = asyncio.create_task(_reader_loop())
            done, pending = await asyncio.wait({w_task, r_task}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
            for d in done:
                exc = d.exception()
                if exc is not None and not isinstance(exc, asyncio.CancelledError):
                    reason = str(exc)
        except Exception as exc:
            reason = str(exc)
        finally:
            self._connected.clear()
            if writer is not None and not writer.is_closing():
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
            self._inbox.put(Frame(header={"type": "disconnected", "reason": reason}))

    def send(self, header: Dict[str, Any], binary: bytes = b"") -> bool:
        loop = self._loop
        out_q = self._out_queue
        if loop is None or out_q is None or not loop.is_running() or self._stop_flag.is_set():
            return False
        try:
            loop.call_soon_threadsafe(out_q.put_nowait, (header, binary))
            return True
        except Exception:
            return False

    def drain_inbox(self, max_items: int = 200) -> List[Frame]:
        items: List[Frame] = []
        for _ in range(max_items):
            try:
                items.append(self._inbox.get_nowait())
            except queue.Empty:
                break
        return items

    def disconnect(self) -> None:
        self._stop_flag.set()
        loop = self._loop
        if loop is not None and not loop.is_closed():
            def _cancel_all() -> None:
                for task in asyncio.all_tasks(loop):
                    task.cancel()
            try:
                loop.call_soon_threadsafe(_cancel_all)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None
        self._connected.clear()
        self.client_id = ""
