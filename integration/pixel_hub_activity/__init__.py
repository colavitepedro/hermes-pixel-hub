"""Hermes plugin: send only sanitized activity to the local Pixel Hub reader."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import socket
import stat

ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,31}")
MAX_PACKET = 256
HOOKS = {
    "on_session_start": "start",
    "pre_tool_call": "tool_start",
    "post_tool_call": "tool_end",
    "on_session_end": "idle",  # Installed Hermes dispatches this per turn.
    "on_session_finalize": "close",
}
TOOLS = {
    "read_file": "reading", "search_files": "reading",
    "write_file": "writing", "patch": "writing",
    "web_search": "browsing", "web_extract": "browsing",
    "browser_navigate": "browsing", "browser_snapshot": "browsing",
    "terminal": "terminal", "delegate_task": "delegating",
}
ACTIVITIES = frozenset(TOOLS.values()) | {"tool"}


def private_socket_path(value):
    """The operator must supply a short absolute path in a private directory."""
    path = Path(value)
    if not path.is_absolute() or len(os.fsencode(path)) > 103:
        raise ValueError("expected a short absolute socket path")
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError("socket directory must be owned by this user and private")
    return str(path)


def _aliases(raw):
    if len(raw) > 32768:
        raise ValueError("profile map too large")
    pairs = json.loads(raw, object_pairs_hook=lambda pairs: pairs)
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 64:
        raise ValueError("expected a profile map")
    aliases = {}
    for pair in pairs:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise ValueError("expected an object mapping homes to aliases")
        home, alias = pair
        if (not Path(home).is_absolute() or str(Path(home)) != home or ".." in Path(home).parts
                or not isinstance(alias, str) or not ALIAS.fullmatch(alias)
                or home in aliases or alias in aliases.values()):
            raise ValueError("invalid or duplicate profile mapping")
        aliases[home] = alias
    return aliases


def _token(key, namespace, identifier):
    if type(identifier) is not str or not 1 <= len(identifier) <= 512:
        return None
    return hmac.digest(key, namespace + b"\0" + identifier.encode(), hashlib.sha256)[:16].hex()


def _observer(event, aliases, active_home, send, key):
    def observe(*, session_id=None, tool_call_id=None, tool_name=None, **_ignored):
        try:
            profile = aliases.get(active_home())
            if profile is None:
                return
            session = _token(key, b"session\0" + profile.encode(), session_id)
            if session is None:
                return
            packet = [event, profile, session]
            if event in {"tool_start", "tool_end"}:
                call = _token(key, b"tool\0" + session.encode(), tool_call_id)
                if call is None:
                    return
                packet.append(call)
                if event == "tool_start":
                    activity = "tool"
                    if type(tool_name) is str and len(tool_name) <= 64:
                        activity = TOOLS.get(tool_name, "tool")
                    packet.append(activity)
            send(json.dumps(packet, separators=(",", ":")).encode("ascii"))
        except Exception:
            # Missing/full collector, invalid metadata, or incompatible runtime: drop.
            pass
        # Never return a Hermes policy directive or modify the hook payload.
    return observe


def register(ctx):
    """Opt-in plugin; inactive without valid environment and supported scope APIs."""
    try:
        from agent.secret_scope import is_multiplex_active
        from hermes_constants import get_hermes_home_override, get_process_hermes_home

        target = private_socket_path(os.environ["HERMES_PIXEL_HUB_SOCKET"])
        aliases = _aliases(os.environ["HERMES_PIXEL_HUB_PROFILES"])
        standalone = os.environ.get("HERMES_PIXEL_HUB_STANDALONE_HOME")
        if standalone not in aliases:
            standalone = None
        key = os.urandom(32)
        channel = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        channel.setblocking(False)
    except (ImportError, AttributeError, KeyError, ValueError, RecursionError, OSError):
        return

    def active_home():
        override = get_hermes_home_override()
        if override:
            return override  # Exact match; no filesystem lookup or basename fallback.
        if standalone and not is_multiplex_active() and str(get_process_hermes_home()) == standalone:
            return standalone
        return None

    def send(payload):
        channel.sendto(payload, target)

    for hook, event in HOOKS.items():
        ctx.register_hook(hook, _observer(event, aliases, active_home, send, key))
