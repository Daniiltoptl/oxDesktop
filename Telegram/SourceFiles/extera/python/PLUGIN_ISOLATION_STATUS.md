# Plugin process isolation status

## Current state

oxDesktop does **not** provide OS-level isolation for Python plugins. The
Python runtime is embedded in the client process (`extera_plugins.cpp`), and
the host calls plugin callbacks synchronously through the in-process Python
bridge. A plugin that executes arbitrary Python can therefore access the
client process and its effective OS permissions.

`oxd_sandbox.py` installs Python audit hooks and API wrappers for selected
file, network, and process operations. These checks are best-effort
guardrails. They are bypassable from arbitrary Python/native code and must not
be described as a sandbox, a security boundary, or proof that a plugin cannot
read files or use the network. The plugin scanner and permission prompts are
also not containment boundaries.

Full plugin isolation is unsupported on Windows, Linux, and macOS. The global
`OS_LEVEL_PLUGIN_ISOLATION_SUPPORTED` and
`OS_LEVEL_PLUGIN_ISOLATION_ENABLED` flags remain false. No ordinary plugin is
reported as OS-isolated, and no UI setting implies the in-process runtime has
been isolated.

`isolation_protocol.py` now defines the first versioned, bounded JSON-lines
IPC contract. Its initial allowlist is limited to structured logging and
settings reads/writes; it rejects generic method dispatch and unknown
capabilities. It also has a callback-scoped dispatcher that can only route
those three operations and returns sanitized failures. These are protocol and
broker primitives. `isolated_plugin_worker.py` and
`isolated_plugin_sdk.py` add an opt-in worker entry point for one `.py` file,
`on_start(api)`, captured `print()` logging, and the same three API methods.
The worker does not import `_extera` or expose client method dispatch.

There is now a narrow Linux-only prototype wired through the plugin manager:
only a standalone `.py` file declaring `__isolation__ = "worker-v1"` can use
it. The manager launches a separate worker, brokers only the three protocol
capabilities above, and tears it down on disable/reload/safe mode. The manager
does not pass `_extera`, client objects, generic method dispatch, plugin UI,
event hooks, or arbitrary paths through IPC. This prototype is opt-in through
the process environment variable `OXD_ENABLE_LINUX_PLUGIN_WORKER=1`; it is
off by default and is not reported as full isolation support. Windows and
macOS fail closed. The worker script must not be started directly; it does not
provide containment itself.

Worker v1 accepts only a standalone source file with no external requirements.
Its lifecycle is `init -> ready -> start -> capability request/response* ->
idle -> shutdown -> exit`. Frames are capped at 64 KiB; the broker accepts no
generic call message. Startup has a 5-second launcher handshake and a
15-second `on_start` deadline, the process is limited to 180 seconds and
4,096 requests, and IPC reads/writes are nonblocking with bounded timeouts.
If the platform, gate, entrypoint, or requirements check rejects a worker,
the host clears its enabled state instead of leaving a non-running plugin
marked enabled.
The C++ worker syscall filter denies all `clone`/thread creation because this
protocol does not multiplex background callers. A plugin that needs to keep
running, register callbacks, construct UI, access files/network, or call any
client API beyond logging/settings is unsupported and must fail closed.
The host broker's settings callbacks use the plugin settings store's lock and
JSON file persistence only; they do not request UI reloads or call Qt from the
worker thread. Worker writes are capped to 256 KiB of total serialized plugin
settings. Lifecycle callbacks carry a per-run stop-event identity so a late
worker cannot overwrite a restarted plugin's state, and process teardown is
owned by one broker thread after cancellation, avoiding competing IPC readers
or duplicate shutdown commands. The worker process close itself is idempotent
under the IPC lock. The environment gate remains off by default.

## Platform implementation status

| Platform | Implemented pieces | Missing before support can be enabled |
| --- | --- | --- |
| Linux x86_64/aarch64 | The manager calls the bwrap launcher and brokers versioned JSONL for `host.log` and plugin-scoped `settings.get/set`; strict frame/schema validation; safe source snapshot via a sealed anonymous memfd after descriptor-relative path checks under the approved plugin root; standalone source is size-checked before metadata parsing; unshared user/PID/mount/network namespaces; bounded tmpfs root and `/tmp`; read-only runtime/system mounts and the single plugin source file; worker-side namespace/mount verification; C++ seccomp blocking network sockets, process/thread creation, exec, namespace/mount changes, io_uring and process inspection; CPU, address-space, file-size and descriptor limits; sanitized environment for the launcher and clear child environment; bounded startup/runtime/IPC and process-group teardown. Launcher rejects root execution. Runtime paths must remain beneath the executable directory; missing `python311/lib` fails before worker startup. The worker verifies the Python runtime mount and accepts kernel tmpfs size suffixes while enforcing byte limits. | Experimental gate remains off by default and the worker path has not been runtime-tested on Linux. Other architectures fail closed. bwrap, user namespaces and proc namespace handles must be available. Only standalone `.py` plugins with no external requirements and a synchronous `on_start(api)` are supported by this prototype. The host cannot broker UI, client actions, hooks, event callbacks, legacy Java APIs, or background threads. |
| Windows | Worker-side verification code checks for an AppContainer token with no optional capabilities and a Job Object requiring kill-on-close and active-process limit 1. This verifies a process after launch; it does not create that boundary. | No native `CreateProcessW` + `STARTUPINFOEX` + `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` launcher exists. AppContainer with an empty capability list cannot read the shared installed executable/runtime by default. Granting the per-worker SID access to the shared install tree would mutate persistent ACLs and needs crash-safe restoration, so it is intentionally not attempted. A correct design needs a private per-run copy of the executable, its dependent DLL closure, and the complete `python/` runtime; a protected per-run staging DACL granting that unique SID read/execute only; an IPC transport that works with Windows pipe handles (the existing `select`/`killpg` implementation is POSIX-only); and Job assignment/limits before resuming the suspended child. Until that is implemented and negatively tested on Windows, all worker plugins fail closed there. |
| macOS | None. | No equivalent OS profile and worker verifier. Remains gated. |

The Linux launcher and manager broker are source-only in this revision and
were not executed in this Windows workspace. Python syntax checks and static
diff checks may be run, but no client build or runtime isolation test was run.
These checks do not prove the Linux policy works on a target system; keep the
experimental environment gate off until Linux negative-access and lifecycle
checks pass. No Windows native launcher exists: AppContainer token checks in
the worker do not launch or constrain a process by themselves.

## Linux runtime checks still required (not run)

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

Run these checks only in a disposable, unprivileged Linux x86_64/aarch64
environment with bubblewrap available and the explicit
`OXD_ENABLE_LINUX_PLUGIN_WORKER=1` gate set for the test. Restore the gate to
off afterward. These checks are a prerequisite for any support claim.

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
   have safe broker equivalents. Plugins that require them must run only in
   the existing compatibility mode with an accurate warning.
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

Keep full OS-isolation support disabled on every platform until the worker,
capability broker, OS policy enforcement, and negative-access verification
are implemented and verified together. The Linux environment variable is an
explicit prototype gate only, never a support claim or an ordinary UI toggle.
A Python-level block list must not be surfaced as an isolated/safe mode.
