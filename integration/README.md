# Hermes runtime activity adapter

This is an opt-in Hermes plugin and a Python reader for the Hub’s HTTP parent. It does not start an HTTP server, change the existing Hub state schema, or replace the existing academic event source. Keep the runtime feed separate (for example, return its snapshot from a separate authenticated or loopback-only endpoint).

## Configure explicitly

1. Choose a short absolute socket path inside a **0700**, same-user directory on local storage (for example, `$XDG_RUNTIME_DIR/pixel-hub/a.sock`, after creating `pixel-hub` privately). Use trusted parent directories; the final directory cannot be a symlink. Producer and HTTP parent must run on the same host and under the same Unix user. The parent owns socket startup and cleanup. It refuses to replace an existing path; after a crash, remove a stale socket only after verifying no reader owns it.
2. In a profile you intend to observe, copy `integration/pixel_hub_activity/` into its `plugins/` directory and add `pixel_hub_activity` to that profile’s `plugins.enabled` in `config.yaml`. On the installed Hermes, plugin discovery is profile-scoped: enable it in each explicitly approved home you want to observe. Nothing here installs or activates it automatically.
3. In the intended Hermes process environment, set `HERMES_PIXEL_HUB_SOCKET` to the reader’s path and `HERMES_PIXEL_HUB_PROFILES` to a JSON object mapping **exact absolute Hermes homes** to unique, intentionally publishable aliases. Example: `{"/opt/example/hermes/profiles/sandbox":"sandbox"}`. Neither home paths nor environment values are sent except for the configured profile aliases. Avoid putting personal identifiers in aliases.
4. By default only an explicit Hermes context-local home override can identify a profile. Unknown overrides and missing scope are dropped; a profile name in hook payloads, a path basename, and the most recent session are never used as fallback. For a known standalone launch only, optionally set `HERMES_PIXEL_HUB_STANDALONE_HOME` to the exact allowlisted home. It is used only with no override, a matching Hermes process home, and multiplex detection off. Leave it unset for multiplex or any runner with uncertain scope. Hermes releases lacking the installed scope APIs leave the plugin inactive. Use [Hermes Agent docs](https://hermes-agent.nousresearch.com/docs/) for release-specific plugin setup.

## HTTP parent read API

```python
from integration.activity_reader import ActivityReader

# Once at startup; keep this instance across requests.
with ActivityReader(socket_path, profiles={"sandbox"}) as activity:
    # An HTTP handler can call this concurrently; e.g. json.dumps(activity.snapshot()).
    snapshot = activity.snapshot()
    # Run the HTTP server within this reader's lifetime.
```

`ActivityReader(path, *, profiles, ttl_seconds=120, max_sessions=128)` starts one receiver thread and binds the socket. `snapshot()` returns a detached, JSON-serializable object, newest activity first. `close()` (or the context manager) stops the thread and unlinks the reader’s socket. An empty feed is `{"version":1,"sessions":[]}`. Each row has exactly `profile` (configured alias), `session` (32 lowercase hex characters, a process-local opaque token), and `activity` (`working`, `idle`, `reading`, `writing`, `browsing`, `terminal`, `delegating`, or generic `tool`). The snapshot is not a history or a liveness check. Do not cache it in HTTP responses or publish it to unauthenticated clients beyond the intended trust boundary.

## Privacy, delivery, and limits

- `on_session_start` marks working; `pre_tool_call` and `post_tool_call` track calls by session and paired call token; `on_session_end` marks idle (it fires per turn on the installed runtime); `on_session_finalize` removes the session. Parallel tools in one session show the latest still-tracked call. `working` does not assert a provider request is in flight. Continuations that emit no observed start/tool event may show only idle, and a short-lived tool may finish between polls.
- Session and tool-call IDs are used only to derive domain-separated HMAC tokens under a random key held in the plugin instance. No raw IDs, arbitrary tool names, arguments, paths, prompts, model names, platform details, results, errors, or terminal output leave the callback. Unknown tool names collapse to `tool`. Call tokens are internal to the wire and never in the snapshot. Independent plugin loads/processes use separate keys; resumed sessions across restarts are intentionally unlinkable.
- No disk event log, retry queue, outbound network, or callback-side lock; the producer attempts a nonblocking datagram and drops on missing/busy collector or any callback error. It always returns `None`. Hermes itself treats `pre_tool_call` as a policy hook and can block if its dispatcher times out a callback; this observer keeps work bounded and does not request blocking, but cannot override Hermes’s timeout behavior.
- State is in memory only, capped at 128 sessions by default (configurable up to 1024), 32 tracked tools per session, 64 profiles, and 256 bytes per packet. TTL uses a local monotonic clock from the last accepted event and expires even active sessions without updates. There is no heartbeat or replay. Missing/out-of-order lifecycle events, simultaneous turns using one session, or non-observed surfaces can make the display incomplete. Approvals and subagent lifecycle hooks are intentionally omitted; no inference from recent unrelated activity.
- The socket directory is the trust boundary; another process under the same Unix identity can inject plausible activity. This is not an authenticated audit feed. No Windows or cross-host/container transport is promised.

## Source and verification

Reviewed the installed Hermes lifecycle dispatcher, profile context/multiplex plumbing, and pre/post tool dispatch. Also reviewed [upstream Pixel Office at `64a2b63`](https://github.com/teknium1/hermes-pixel-office/tree/64a2b63b6eaf71c2388d65d2bf71f240c0a52705): reuse the observer-to-snapshot shape, not its argument previews, raw IDs, JSONL log, or last-session approval heuristic.

From the Hub repository root, with `TMPDIR` set to private local scratch:

```sh
python -B -m unittest -v integration.test_activity
/path/to/installed/hermes/python -B -m integration.smoke_hermes
```

The offline smoke test launches the installed runtime’s Python with fresh `HOME` and `HERMES_HOME` under `TMPDIR`, an environment allowlist, a real plugin manifest/config, and a synthetic file. It exercises real plugin discovery and lifecycle dispatch, including the `post_tool_call` emitted by Hermes after a real built-in `read_file` call. It does not start a model turn, gateway, or real multiplex route. The scope test uses the installed multiplex/context primitives directly; no existing profiles or session data are needed.
