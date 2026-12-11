# Plugin process isolation status

## Current state

oxDesktop provides OS-restricted worker processes for a limited, explicitly
supported subset of Python plugins on Linux x86_64/aarch64 and Windows. It
does **not** isolate every plugin: plugins that require unsupported APIs,
external requirements, archives, or native/client access can still use the
legacy in-process runtime. Such plugins are shown as not isolated. A plugin
that declares `worker-v1`, or a compatible plugin routed to a worker, must
never be silently retried inside the client if OS policy setup fails.

`oxd_sandbox.py` installs Python audit hooks and API wrappers for selected
file, network, and process operations. These checks are best-effort
guardrails. They are bypassable from arbitrary Python/native code and must not
be described as a sandbox, a security boundary, or proof that a plugin cannot
read files or use the network. The plugin scanner and permission prompts are
also not containment boundaries.

Full isolation of all Python plugins is unsupported. The global
`OS_LEVEL_PLUGIN_ISOLATION_SUPPORTED` and
`OS_LEVEL_PLUGIN_ISOLATION_ENABLED` flags remain false because legacy plugins
can still run in-process. The narrower Linux/Windows worker gates are separate
and enabled only for the worker-compatible subset after platform runtime
checks. macOS remains unsupported. A per-plugin UI status reports the actual
worker state, not the plugin's requested metadata.

`isolation_protocol.py` now defines the first versioned, bounded JSON-lines
IPC contract. Its initial allowlist is limited to structured logging and
settings reads/writes; it rejects generic method dispatch and unknown
capabilities. It also has a callback-scoped dispatcher that can only route
those three operations and returns sanitized failures. These are protocol and
broker primitives. `isolated_plugin_worker.py` and
`isolated_plugin_sdk.py` add a gated worker entry point for one `.py` file,
`on_start(api)`, captured `print()` logging, and the same three API methods.
The worker does not import `_extera` or expose client method dispatch.

There are now worker launch paths for Linux and Windows, with manager
activation gated independently on both platforms. A standalone `.py` file
declaring `__isolation__ = "worker-v1"` can enter the worker API; compatible
ordinary `.plugin` files can use the separate `compat` adapter described
below.
The manager brokers only the three protocol capabilities above and tears down
the worker on disable/reload/safe mode. It does not pass `_extera`, client
objects, generic method dispatch, plugin UI, event hooks, or arbitrary paths
through IPC. Both platform gates are enabled after their runtime checks
passed on packaged builds. Environment variables cannot enable a gate. This is not reported as full isolation support. macOS fails
closed. The worker script must not be started directly; it does not
provide containment itself.

Worker v1 accepts only a standalone source file with no external requirements.
Its lifecycle is `init -> ready -> start -> capability request/response* ->
idle -> shutdown -> exit`. Frames are capped at 64 KiB; the broker accepts no
generic call message. Startup has a 5-second launcher handshake and a
15-second `on_start` deadline, the process is limited to 180 seconds and
4,096 requests, and IPC reads/writes are nonblocking with bounded timeouts.
Deeply nested JSON that exceeds Python's parser limits is rejected as a
protocol error.
If the platform, verification gate, entrypoint, requirements check, or OS
policy setup rejects a worker, the host clears its enabled state instead of
leaving a non-running plugin marked enabled or falling back to in-process
execution.
On Linux, the C++ worker syscall filter denies all `clone`/thread creation
because this protocol does not multiplex background callers. The Windows
AppContainer/Job path does not currently prohibit creating threads; its
one-process Job limit is not a thread limit. Thread floods are bounded by the
1 GiB Job memory limit, the 180-second lifetime and kill-on-close. A plugin that needs to keep running, register
callbacks, construct UI, access files/network, or call any client API beyond
logging/settings is unsupported and must fail closed.
The host broker's settings callbacks use the plugin settings store's lock and
JSON file persistence only; they do not request UI reloads or call Qt from the
worker thread. Worker writes are capped to 256 KiB of total serialized plugin
settings. Lifecycle callbacks carry a per-run stop-event identity so a late
worker cannot overwrite a restarted plugin's state, and process teardown is
owned by one broker thread after cancellation, avoiding competing IPC readers
or duplicate shutdown commands. The worker process close itself is idempotent
under the IPC lock. Runtime activation is gated in source per platform and is on for Linux
and Windows after their runtime checks passed; an environment variable
cannot enable an unverified worker.

## Automatic isolation of ordinary plugins (compat mode)

Opt-in `worker-v1` alone protected nothing in practice: no existing plugin
declares it. Since this revision ordinary `.plugin` files are isolated
automatically when they only use what the sandbox can serve:

- `isolation_classifier.py` parses the plugin (AST, no execution) and accepts
  it only if every import is pure standard library or the SDK subset below,
  it defines a `BasePlugin` subclass, adds no request hooks other than
  `updateNewMessage`, does not override `pre_request_hook` /
  `post_request_hook` / `on_updates_hook`, and uses no Java bridge, menu
  items, method hooks, `eval`/`exec` or async code. Archives and plugins with
  external requirements stay in-process. Anything unknown keeps the plugin
  in-process (and marked) rather than isolating a plugin that would break.
- Accepted plugins run in the same AppContainer + Job (Windows) / bwrap +
  seccomp (Linux) worker as `worker-v1`, but in `compat` mode: the worker
  stays alive while the plugin is enabled and `isolated_compat.py` provides
  `BasePlugin`, `HookResult`, `ui.settings`, `ui.bulletin`, and the
  `android_utils` / `client_utils` functions listed in the classifier.
- The broker sends events (`send_message`, `update`, `app_event`,
  `settings`, `setting_changed`, `setting_click`); the worker answers each
  with one `event_result`. A send hook that does not answer in 2 s, or any
  event in 5 s, tears the worker down.
- Two capabilities are added for compat workers only: `ui.toast` (512 chars)
  and `messages.send` (plain text, 4096 chars). The host accepts a send only
  to dialogs the plugin was shown in an event and at most 20 per minute.
- Compat workers have no lifetime or total-request cap; requests are
  rate-limited (100/s, 3000/min) instead. Memory stays under the 1 GiB Job
  limit on Windows and the existing rlimits on Linux.
- If the OS cannot start the worker at all (no bubblewrap, AppContainer API
  refused), the plugin is disabled with the failure reason; it is never run
  in-process as a fallback.
- Every plugin card shows "Isolated" or "Runs without isolation" with the
  classifier's reasons. `plugins_auto_isolation` (on by default) turns the
  automatic mode off.

`tools/plugin_isolation_tests/harness.py` runs a compat plugin in the real
sandbox: boundary probes from inside `on_plugin_load`, send hook default /
cancel / modify, settings rows and change callback, update -> toast + send,
and a send to an unknown dialog that must be refused.

## Platform implementation status

| Platform | Implemented pieces | Current limitations |
| --- | --- | --- |
| Linux x86_64/aarch64 | The manager has a source-level bwrap launcher and versioned JSONL broker for `host.log` and plugin-scoped `settings.get/set`; strict frame/schema validation; safe source snapshot via a sealed anonymous memfd after component-by-component `openat`/`O_NOFOLLOW` checks from filesystem root through the approved plugin root, with the final entrypoint opened nonblocking before regular-file validation and rejected unless singly linked; standalone source is size-checked before metadata parsing; unshared user/PID/mount/network namespaces; bounded tmpfs root and `/tmp`; read-only runtime/system mounts and the single plugin source file; worker-side namespace/mount verification; C++ seccomp blocking network sockets, process/thread creation, exec, namespace/mount changes, io_uring and process inspection; CPU, address-space, file-size and descriptor limits; sanitized environment and bounded startup/runtime/IPC teardown. Runtime checks pass on the packaged client (see "Linux runtime results"), so the Linux worker gate is enabled for opt-in `worker-v1` plugins. Other architectures fail closed. bwrap, user namespaces and proc namespace handles must be available. Only standalone `.py` plugins without external requirements and with synchronous `on_start(api)` are implemented. The host cannot broker UI, client actions, hooks, event callbacks, legacy Java APIs, or background threads. |
| Windows | A source launcher creates an AppContainer profile without optional capabilities, copies the client EXE, same-directory DLLs, and Python runtime to a private per-run directory, writes one plugin snapshot beside the staged worker, applies a protected DACL granting that unique AppContainer SID read/execute, and starts `CreateProcessAsUserW` suspended with `STARTUPINFOEX` security-capabilities and an explicit anonymous-pipe handle list. The child environment is allowlisted and `SystemRoot`/`WINDIR`/`PATH` system directories come from Win32 OS path APIs rather than inherited environment values; Python bytecode writes are disabled. It assigns a Job Object with kill-on-close, active-process limit 1, and 1 GiB process-memory limit before resume. The supervisor uses bounded pipe queues and kills only its owned Job/process. Worker code verifies AppContainer, non-elevated/restricted token, optional-capability list with a fail-closed size query, active-process and memory Job policy, and resolves the staged plugin beside itself; source snapshots reject hard-linked files. Packaged-client runtime probes passed (see "Windows runtime results"). Known limits: Windows system files such as `win.ini` remain readable for runtime loading, threads are not capped by Job Objects, and plugin-private persistent data is not exposed. The launcher fails closed if native APIs, staging, DACL setup, process creation, or Job assignment fails. IPC uses anonymous inherited handles restricted by the process attribute handle list; no external endpoint is exposed. macOS remains unsupported. |
| macOS | None. | No equivalent OS profile and worker verifier. Remains gated. |

The Linux and Windows launchers and manager broker were not executed locally
in this workspace. The runtime results below are from disposable CI runners;
they do not replace testing the exact release package and target machines.
Python syntax checks and static diff review alone do not prove either policy
works. Windows worker-side token checks alone do not launch or constrain a
process; the native launcher creates the intended boundary.

Static review also found a Windows launch-failure cleanup gap: the exception
path could delete the staged runtime and AppContainer profile without checking
whether the suspended/resumed child had actually exited. The cleanup path now
checks the process handle after termination attempts and retains the private
stage/profile if exit cannot be confirmed. This is fail-safe against deleting
files still in use, but leaves an orphaned private stage/profile for manual
cleanup; no runtime failure-path test has exercised it.

Static review found a manager-side disable/re-enable race as well: after a
750 ms join timeout, `_deactivate()` used to discard the worker identity even
though its process teardown could still be running. It now retains the worker
references until the completion callback confirms teardown, and a re-enabled
plugin is restarted only after that callback. The completion callback handles
host-requested shutdown before normal worker exit: a clean shutdown frame from
the old worker no longer clears the enabled state before a requested restart.
The install/update path also leaves the existing record and plugin files in
place when a prior worker has not exited within the join window; it disables
that entry and reports that installation can be retried after teardown. This
prevents losing callback ownership or starting an overlapping replacement.
This is source-reviewed only; the rapid-toggle and failed-close scenarios
remain runtime checks.

Static review found that a plugin entrypoint could be a hard link to another
file reachable by the host broker. Linux and Windows snapshot readers now
reject source files whose inode/file record reports anything other than one
hard link, before reading plugin bytes. The IPC parser/serializer also maps
Python recursion-limit failures from deeply nested JSON to a bounded protocol
error, allowing the existing worker failure path to close the IPC channel.
These are source-level checks only and have not been exercised on either OS.
The Windows worker verifier now requires the initial `TokenCapabilities`
buffer-size query to fail specifically with `ERROR_INSUFFICIENT_BUFFER` and a
bounded nonzero size, then requires a successful bounded second query; query
errors can no longer be interpreted as an empty capability list. This is
source-reviewed only, and the platform gate remains false.

## Linux runtime results (packaged client, GitHub-hosted Ubuntu runner)

`tools/plugin_isolation_tests/harness.py` via the "Plugin isolation runtime
checks" workflow runs every case in its own worker started by the shipped
launcher against the packaged `oxDesktop-linux-x64` build. All pass:

- **Denied:** reading `$HOME`, a host secret file, `/etc/passwd`, the client
  binary and install directory, a sibling plugin; writing to `$HOME`; seeing
  host `/tmp` markers or host processes; TCP connect, DNS, subprocess, `fork`,
  thread creation (`clone3` is now filtered on old kernel headers), io_uring
  and a 2 GiB allocation. Baseline log/settings round trip works.
- **Fail-closed inputs:** oversized (>16 MiB), hard-linked, symlinked and
  out-of-root sources are refused before a worker starts.
- **Hostile IPC:** raw frames written past the SDK — an unknown capability,
  duplicate keys, NaN, a >64 KiB frame — make the broker close the worker; the
  plugin's next request is never served. 4,096+ requests stop the worker.
  A 16 KiB+ setting value is refused.
- **Lifecycle:** an `on_start` exception reports failure; a plugin sleeping in
  `on_start` is torn down at the 15 s deadline; the worker process is gone
  after every close.

Fixed while running these: namespace verification under a nested user
namespace, a Qt-free worker interpreter init, bwrap `/dev` nodes in the mount
allowlist, the `clone3`/io_uring/new-mount syscall numbers, the startup
deadline (previously only checked between frames) and SDK-bypassing requests
(previously answered with an error and kept alive).

Not yet exercised at runtime: root execution, missing bwrap/user
namespaces/memfd seals, the 256 KiB total-settings cap and Qt-thread behaviour
in the real manager, and rapid disable/re-enable/safe mode/client exit in the
running client. `LINUX_PLUGIN_WORKER_RUNTIME_VERIFIED` is enabled.

## Linux runtime check plan (original list)

1. **Filesystem:** confirm access to `$HOME`, `.ssh`, client data, neighboring
   plugin files, arbitrary `/etc`, and host `/tmp` is denied; only the single
   `/plugin/main.py` entrypoint and read-only packaged runtime/system mounts
   are visible. Confirm `/tmp` is a separate bounded tmpfs and symlink/path
   traversal cannot expose host paths. Verify source files above 16 MiB fail
   before metadata parsing or worker launch.
2. **Network and process control:** verify socket/socketpair/connect/DNS,
   subprocess/exec/fork/thread creation, `clone`/`clone3`, namespace/mount
   changes, ptrace, and io_uring fail. Confirm only loopback appears and the
   worker's network/PID/mount/user namespace inodes differ from host PID 1.
3. **Policy fail-closed paths:** root execution, unsupported architectures,
   absent/untrusted bwrap, unavailable user namespaces, missing
   `python311/lib`, unsupported `--ro-bind-data` or memfd seals, malformed
   mountinfo, and oversized runtime/source inputs must leave no running worker
   and must not leave the plugin marked enabled.
4. **IPC and capabilities:** reject duplicate keys, NaN, partial/oversized
   frames, unknown fields/capabilities, malformed shutdown, and requests
   outside the fixed log/settings allowlist. Verify settings remain scoped to
   the plugin ID and `_extera`/generic dispatch is unreachable.
5. **Lifecycle:** test startup timeout, runtime/request limits, plugin
   exception, disable/reload/safe mode, client exit, and rapid disable/re-enable.
   Confirm the worker process is fully terminated, failures clear enabled
   state, and stale callbacks cannot affect a replacement worker.
6. **Persistence and thread behavior:** verify per-value (16 KiB) and total
   settings (256 KiB) limits, and confirm worker settings/log callbacks do not
   call Qt/UI code from the broker thread.

Run additional checks only in a disposable, unprivileged Linux x86_64/aarch64
environment with bubblewrap available, using a separate test-only checkout or
harness. The existing worker gate applies only to the compatible subset
covered by the packaged-client runtime probes above; these additional checks
must not be used to imply support for all plugins.

## Windows runtime results (packaged client, GitHub-hosted Windows runner)

The same harness runs against the packaged `oxDesktop-windows-portable`
build. The runner account is an administrator with UAC off, the worst case
for token inheritance.

- **Denied:** reading `%USERPROFILE%`, a host secret file, Documents,
  `%APPDATA%`, the client EXE and install directory, a sibling plugin and
  `C:\Users`; writing to the profile, `C:\Windows\Temp`, `C:\ProgramData` and
  `HKCU\Software`; TCP, DNS, named pipes, subprocesses and a 2 GiB allocation
  (Job memory limit). Baseline log/settings round trip works.
- **Fail-closed inputs, hostile IPC and lifecycle:** same results as Linux
  (oversized/hard-linked/symlinked/out-of-root sources refused; forged,
  duplicate-key, NaN and oversized frames close the worker; request limit;
  `on_start` exception; startup deadline; process gone after close).
- **Allowed by the OS model, not an escape:** reading system directories such
  as `C:\Windows\win.ini` (ALL APPLICATION PACKAGES, needed to load system
  DLLs) and creating threads (no Job thread-count limit; bounded as above).

Fixed while running these: 8.3 short TEMP paths rejected as reparse points;
missing `LOCALAPPDATA`/`TEMP`/`TMP` in the AppContainer environment (error
203); the worker EXE path split only on `/`; a raw-int handle filter; an
elevated token inherited by the AppContainer (the worker now starts via
CreateProcessAsUserW from a DISABLE_MAX_PRIVILEGE | LUA_TOKEN restricted
token); stage ACLs that did not grant that token read/execute.

Not yet exercised at runtime: rapid disable/re-enable/safe mode/client exit in
the running client, orphaned-stage cleanup after a failed launch, and the
256 KiB total-settings cap in the real manager.
`WINDOWS_PLUGIN_WORKER_RUNTIME_VERIFIED` is enabled. On both platforms,
ordinary plugins outside the classifier's supported subset still run
in-process, and the global `OS_LEVEL_*` flags stay false to indicate that
all-plugin isolation is not available. Explicit `worker-v1` plugins and
classifier-approved ordinary plugins use the OS worker.

## Windows runtime check plan (original list)

1. **Token and filesystem:** confirm the process has an AppContainer SID,
   non-elevated restricted token, zero optional capabilities, and only the
   staged runtime/plugin paths are readable. Attempt reads from the client
   install, `%USERPROFILE%`, Documents, sibling plugins, and arbitrary paths;
   attempt writes to every staged file and directory. Confirm only the staged
   worker/runtime can be read and that its DACL is read/execute for the
   package SID.
2. **Network and process limits:** attempt DNS, TCP/UDP, raw socket, named
   pipe, and WinHTTP/WinINet access. Verify that no network capability is
   present and the Job refuses a second process. Stress thread creation
   explicitly: the current Job policy limits processes and memory but does
   not impose a thread-count limit. Confirm the supervisor terminates a
   thread-flooding worker within its runtime bound and that memory pressure
   cannot destabilize the client. If this fails, add and validate an OS-level
   resource policy before enabling the gate. Confirm the 1 GiB process limit
   and kill-on-close behavior.
3. **Environment and staging:** poison the parent `SystemRoot`, `WINDIR`,
   `PATH`, and Python-related environment values before launch; verify the
   child receives only the allowlisted environment and OS-derived system
   paths. Inject a reparse point, staging ACL failure, unsupported native API,
   and process/Job assignment failure; each must abort before plugin code and
   clean up the owned process and stage safely.
4. **Lifecycle and IPC:** exercise handshake timeout, malformed/oversized
   frames, worker exception, disable/reload, parent exit, and repeated close.
   Verify only the owned worker/Job is terminated, the stage is removed only
   after process exit is confirmed, and plugin enabled state is cleared on all
   failures. Force termination and process-handle wait failures separately;
   confirm the launch exception path retains the stage/profile when exit is
   unknown and document a safe orphan cleanup procedure after verifying the
   PID is gone. During rapid disable/re-enable, confirm the prior worker has
   exited before a replacement starts, the enabled state is reconciled after
   teardown, and any close failure is visible instead of silently ignored.

Run supplemental checks as an ordinary unprivileged Windows user in a
disposable test environment using a separate harness/checkout. Do not run the
plugin or supervisor elevated. Existing worker support remains limited to the
cases covered by the packaged-client runtime probes above.

## Why a launcher alone is insufficient

Starting the existing embedded runtime inside another restricted process
would not work as a safe drop-in change. Existing plugins expect direct access
to the client bridge, synchronous callbacks, Java/legacy compatibility
modules, client objects, and UI hooks. Those APIs are not represented by a
narrow serializable IPC contract. Passing the current bridge into a worker
would recreate the same authority across IPC and defeat the isolation.

## Requirements before enabling an isolated mode

1. Keep arbitrary plugin execution in a separate worker process. Keep the
   client-side broker in the ordinary client process; never run either as
   administrator/root to supervise plugins.
2. Extend the versioned, size-limited IPC protocol only with explicit
   capabilities. The first prototype supports structured logs and
   plugin-scoped settings reads/writes; adding metadata or client actions
   requires a separate narrow schema and review.
   Do not expose native object handles, arbitrary method dispatch, raw paths,
   arbitrary URLs, or generic filesystem/network calls.
3. Treat legacy Java/Android APIs, UI construction, arbitrary hooks, and
   synchronous callbacks as unsupported in the isolated worker until they
   have safe broker equivalents. Plugins that require them cannot be reported
   as isolated; if they remain available through the legacy runtime, show an
   explicit in-process warning.
4. On Windows, create the worker with an AppContainer/lowbox identity,
   deny network capability by default, grant only the minimum read access to
   runtime files and a per-plugin writable data directory, and place it in a
   Job Object with process and resource limits. Fail closed if policy setup
   or verification fails.
5. On Linux, verify the existing bwrap prototype with negative access tests
   and lifecycle tests on each shipped architecture. It currently provides a
   bounded `/tmp`, no network interface, a read-only runtime and plugin source,
   and no plugin-private persistent writable directory. Fail closed if the
   required kernel features or launcher are unavailable.
6. On macOS, report unsupported until an equivalent OS-enforced profile is
   implemented and verified. Do not silently fall back to Python hooks.
7. Verify the effective token/namespaces and negative access cases before
   showing an enabled state. The visible state must come from the broker's
   verified worker policy, not from plugin metadata or a requested mode.

## Enablement rule

Keep full all-plugin OS isolation unavailable on every platform until the
worker API covers the legacy functionality safely. Per-platform worker gates
are enabled only for the compatible subset covered by the packaged-client
negative-access and lifecycle probes, and they are not user-configurable. A
Python-level block list must not be surfaced as an isolated/safe mode. If an
OS worker cannot be created for a plugin routed to it, disable that plugin;
never downgrade it to in-process execution.
