"""In-memory Hermes activity reader for a local HTTP parent."""

from collections import OrderedDict
from dataclasses import dataclass, field
import json
import math
import os
import re
import socket
import threading
import time

from .pixel_hub_activity import ACTIVITIES, ALIAS, MAX_PACKET, private_socket_path

_TOKEN = re.compile(r"[0-9a-f]{32}")
_LENGTHS = {"start": 3, "idle": 3, "close": 3, "tool_start": 5, "tool_end": 4}
_MAX_TOOLS = 32


def _decode(payload, profiles):
    if len(payload) > MAX_PACKET:
        return None
    try:
        packet = json.loads(payload.decode("ascii"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(packet, list) or not all(type(x) is str for x in packet):
        return None
    if not packet or len(packet) != _LENGTHS.get(packet[0]):
        return None
    _, profile, session, *tool = packet
    if profile not in profiles or not _TOKEN.fullmatch(session):
        return None
    if tool and not _TOKEN.fullmatch(tool[0]):
        return None
    if len(tool) == 2 and tool[1] not in ACTIVITIES:
        return None
    return packet


@dataclass
class _Session:
    updated: float
    started: bool = False
    tools: OrderedDict = field(default_factory=OrderedDict)


class ActivityReader:
    """Own one local socket; call snapshot() from any HTTP handler thread."""

    def __init__(self, path, *, profiles, ttl_seconds: float = 120, max_sessions: int = 128):
        self._profiles = frozenset(profiles)
        if not 1 <= len(self._profiles) <= 64 or not all(
            isinstance(p, str) and ALIAS.fullmatch(p) for p in self._profiles
        ):
            raise ValueError("expected 1–64 allowed profile aliases")
        if not math.isfinite(ttl_seconds) or not 0 < ttl_seconds <= 3600:
            raise ValueError("invalid TTL")
        if type(max_sessions) is not int or not 1 <= max_sessions <= 1024:
            raise ValueError("invalid session capacity")
        self._path = private_socket_path(path)
        self._ttl = ttl_seconds
        self._limit = max_sessions
        self._rows = OrderedDict()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self._socket.bind(self._path)  # Never unlink an existing socket on bind failure.
        except BaseException:
            self._socket.close()
            raise
        info = os.lstat(self._path)
        self._identity = info.st_dev, info.st_ino
        self._socket.settimeout(0.1)
        self._thread = threading.Thread(target=self._receive, name="pixel-hub-activity", daemon=True)
        self._thread.start()

    def _prune(self, now):
        while self._rows and now - next(iter(self._rows.values())).updated >= self._ttl:
            self._rows.popitem(last=False)

    def _receive(self):
        while not self._stop.is_set():
            try:
                payload = self._socket.recv(MAX_PACKET + 1)
            except socket.timeout:
                with self._lock:
                    self._prune(time.monotonic())
                continue
            except OSError:
                return
            packet = _decode(payload, self._profiles)
            if packet is not None:
                with self._lock:
                    self._apply(packet, time.monotonic())

    def _apply(self, packet, now):
        self._prune(now)
        event, profile, session, *tool = packet
        key = profile, session
        if event == "close":
            self._rows.pop(key, None)
            return
        row = self._rows.get(key)
        if event == "tool_end" and (row is None or tool[0] not in row.tools):
            return  # Missing start, expired call or late completion after an idle/close.
        if row is None:
            row = self._rows[key] = _Session(now)
        row.updated = now
        self._rows.move_to_end(key)
        if event == "start":
            row.started = True
        elif event == "idle":
            row.started = False
            row.tools.clear()
        elif event == "tool_start":
            row.started = True
            row.tools[tool[0]] = tool[1]
            row.tools.move_to_end(tool[0])
            if len(row.tools) > _MAX_TOOLS:
                row.tools.popitem(last=False)
        elif event == "tool_end":
            del row.tools[tool[0]]
        if len(self._rows) > self._limit:
            self._rows.popitem(last=False)

    def snapshot(self):
        """Return a fresh, JSON-serializable schema-v1 snapshot (newest first)."""
        with self._lock:
            self._prune(time.monotonic())
            sessions = [
                {"profile": profile, "session": token,
                 "activity": (row.tools[next(reversed(row.tools))] if row.tools
                              else "working" if row.started else "idle")}
                for (profile, token), row in reversed(self._rows.items())
            ]
        return {"version": 1, "sessions": sessions}

    def close(self):
        """Stop the receiver and remove its socket; the parent owns lifecycle."""
        self._stop.set()
        self._thread.join()
        self._socket.close()
        try:
            info = os.lstat(self._path)
            if (info.st_dev, info.st_ino) == self._identity:
                os.unlink(self._path)
        except FileNotFoundError:
            pass
        with self._lock:
            self._rows.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
