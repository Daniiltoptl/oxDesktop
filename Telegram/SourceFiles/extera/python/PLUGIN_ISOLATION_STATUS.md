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

Process isolation is currently unsupported on Windows, Linux, and macOS. No
plugin should be reported as OS-isolated, and no UI setting should imply that
the current in-process runtime has been isolated.

`isolation_protocol.py` now defines the first versioned, bounded JSON-lines
IPC contract. Its initial allowlist is limited to structured logging and
settings reads/writes; it rejects generic method dispatch and unknown
capabilities. It also has a callback-scoped dispatcher that can only route
those three operations and returns sanitized failures. These are protocol and
broker primitives. `isolated_plugin_worker.py` and
`isolated_plugin_sdk.py` add an opt-in worker entry point for one `.py` file,
`on_start(api)`, captured `print()` logging, and the same three API methods.
The worker does not import `_extera` or expose client method dispatch.

These are not yet an end-to-end runtime: the client does not launch the worker
or broker its IPC, and no OS policy launcher is integrated. The worker script
must not be started directly; it does not provide containment itself. The
feature remains unsupported and disabled everywhere.

## Platform implementation status

| Platform | Implemented pieces | Missing before support can be enabled |
| --- | --- | --- |
| Linux x86_64/aarch64 | A fail-closed bwrap command builder; tmpfs-only root and bounded temporary mounts; unshared user/PID/mount/network namespaces; read-only system/runtime mounts and a single-file plugin snapshot; worker-side namespace/mount verification; a C++ seccomp filter blocking network sockets, process execution, namespace/mount changes, io_uring and process inspection, allowing only non-namespace thread clones; CPU, address-space, file-size and descriptor limits. | The client does not call the launcher, broker the request/response loop, or surface worker lifecycle. bwrap, user namespaces and proc namespace handles must be available. Other Linux architectures remain gated. |
| Windows | Worker-side checks for an AppContainer token with no optional capabilities and a Job Object requiring kill-on-close and active-process limit 1. | No `CreateProcessW` `STARTUPINFOEX`/`PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` launcher, pipe broker, or narrowly scoped ACL setup/restoration for the executable, Python runtime and plugin entrypoint exists yet. Windows remains gated. |
| macOS | None. | No equivalent OS profile and worker verifier. Remains gated. |

The Linux launcher is source-only in this revision and was not executed in this
Windows workspace. Python syntax checks passed; no client build or runtime
isolation test was run. These checks do not prove the Linux policy works on a
target system, so Linux support also remains disabled.

## Why a launcher alone is insufficient

Starting the existing embedded runtime inside another restricted process
would not work as a safe drop-in change. Existing plugins expect direct access
to the client bridge, synchronous callbacks, Java/legacy compatibility
modules, client objects, and UI hooks. Those APIs are not represented by a
narrow serializable IPC contract. Passing the current bridge into a worker
would recreate the same authority across IPC and defeat the isolation.

## Requirements before enabling an isolated mode

1. Move arbitrary plugin execution to a separate worker process. Keep the
   client-side broker in the ordinary client process; never run either as
   administrator/root to supervise plugins.
2. Define a versioned, size-limited IPC protocol containing only explicit
   capabilities. Initially support metadata, structured logs, approved
   settings reads/writes, and a small set of asynchronous client actions.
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
5. On Linux, launch through a verified `bwrap`/user-namespace configuration
   with a new mount and PID namespace, no network namespace access, a
   read-only runtime mount, and only the plugin's private writable directory.
   Fail closed if the required kernel features or launcher are unavailable.
6. On macOS, report unsupported until an equivalent OS-enforced profile is
   implemented and verified. Do not silently fall back to Python hooks.
7. Verify the effective token/namespaces and negative access cases before
   showing an enabled state. The visible state must come from the broker's
   verified worker policy, not from plugin metadata or a requested mode.

## Enablement rule

Keep OS-isolation support disabled on every platform until the worker,
capability broker, OS policy enforcement, and negative-access verification
are implemented together. A partially implemented launcher or a Python-level
block list must not be surfaced as an isolated/safe mode.
