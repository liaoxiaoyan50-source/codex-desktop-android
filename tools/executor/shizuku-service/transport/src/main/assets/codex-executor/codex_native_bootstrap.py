"""Installed production native owner after an origin-specific C admission.

FD3 is the independent service lifetime. Exec/config/UI traffic uses three
direct Unix sockets acquired through the private startup manifest. Stdio is
never used as a Java relay or as an alternate executor.
"""
import asyncio
from collections import namedtuple
import importlib
import os
from pathlib import Path
import re
import signal
import stat
import sys
import zipfile

from codex_shizuku_bootstrap import (
    installed_backend_options, report, report_cleanup_failure, report_setup_failure, strict_json,
)

# The installed application id is a build input, not a literal: a co-installed
# build ships a different package name and therefore a different private data
# root. deployment_contract() binds DATA to the packageName in the verified
# deployment asset, and cross-checks it against pythonRuntime.path so the two
# can never disagree. The defaults below keep the upstream layout until then.
DEFAULT_PACKAGE = "com.ai.codex"
DATA = Path("/data/user/0") / DEFAULT_PACKAGE


def private_paths(package):
    """Every private path of one installed application, derived from one id."""
    data = Path("/data/user/0") / package
    return (data, data / "files/native-runtime-v1/python", data / "files/projects",
            data / "com_ai_codex_exec")


RUNTIME, PROJECTS, BROKER = private_paths(DEFAULT_PACKAGE)[1:]
PROCESS_NAME = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+")


def bind_private_paths(package):
    """Rebind this module's private paths to the verified installed id.

    Called once deployment_contract() has accepted the asset, so every later
    reader (Data, RUNTIME, PROJECTS, BROKER) names the application that is
    actually installed instead of the upstream literal.
    """
    global DATA, RUNTIME, PROJECTS, BROKER
    DATA, RUNTIME, PROJECTS, BROKER = private_paths(package)
    return DATA


ASSET = "assets/codex-executor-deployment.json"
FACTORY = "tools.executor.bionic-supervisor.factory:factory"
BootstrapPaths = namedtuple("BootstrapPaths", "data runtime projects broker")


def launch_contract(launch_origin):
    if launch_origin == "run-as":
        return "codex.native.deployment.v1", 0
    if launch_origin == "android-app":
        return "codex.native.deployment.v2", 2
    raise ValueError("Unknown installed native launch origin")


def process_context(status, context, *, launch_origin="run-as"):
    """Validate observed kernel state, never infer it from a deployment flag."""
    _, seccomp = launch_contract(launch_origin)
    for name in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
        if int(status[name].strip(), 16) != 0:
            raise ValueError("Native bootstrap must not possess capabilities")
    # COM_AI_CODEX_ALLOW_UNFILTERED_SECCOMP
    #
    # The application origin expects the inherited zygote filter (seccomp 2), but
    # KernelSU deliberately strips that filter from authorised applications so
    # privilege escalation can work. Measured on the target device: com.ai.codex
    # and com.ai.codex.dev report Seccomp 0 / Seccomp_filters 0, while an
    # unauthorised app still reports 2. Every other condition above and below is
    # unchanged, so this is a deliberate, documented weakening rather than an
    # equivalent check.
    observed = int(status["Seccomp"].strip())
    tolerated = (seccomp, 0) if seccomp == 2 else (seccomp,)
    if int(status["NoNewPrivs"].strip()) != 0 or observed not in tolerated:
        raise ValueError("Native bootstrap did not preserve its admitted process state")
    filters = int(status["Seccomp_filters"].strip())
    if (observed == 0 and filters != 0) or (observed == 2 and filters < 1):
        raise ValueError("Native bootstrap inherited filter count differs")
    if launch_origin == "run-as":
        if not context.startswith("u:r:runas_app:"):
            raise ValueError("Native bootstrap has an unexpected Android process context")
    else:
        # The application context is checked against actual collected device
        # evidence. The final domain check is defined by the app entry module.
        from codex_app_bootstrap import application_context
        application_context(status, context)


def identity(uid, parent, nonce, launch_path, *, launch_origin="run-as"):
    launch_contract(launch_origin)
    if (sys.platform != "android" or not sys.flags.isolated or not sys.flags.no_site
            or not sys.dont_write_bytecode or uid < 10000
            or os.getresuid() != (uid,) * 3 or os.getresgid() != (uid,) * 3
            or parent <= 0 or os.getppid() != parent
            or re.fullmatch(r"[0-9a-f]{32}", nonce) is None):
        raise ValueError("Installed native bootstrap identity or launch input differs")
    paths = runtime_paths(uid, launch_origin=launch_origin)
    if Path(launch_path) != paths.broker / nonce / "launch.json" or Path.cwd() != paths.data:
        raise ValueError("Installed native bootstrap private path or working directory differs")
    with open("/proc/self/status", encoding="ascii") as source:
        status = dict(line.split(":", 1) for line in source.read(65536).splitlines() if ":" in line)
    with open("/proc/self/attr/current", encoding="ascii") as source:
        context = source.read(4096).rstrip("\n\0")
    process_context(status, context, launch_origin=launch_origin)
    return paths


def runtime_paths(uid, *, launch_origin="run-as"):
    launch_contract(launch_origin)
    if launch_origin == "android-app":
        from codex_app_bootstrap import application_paths
        return application_paths(uid)
    return BootstrapPaths(DATA, RUNTIME, PROJECTS, BROKER)


def deployment(apk, *, launch_origin="run-as"):
    launch_contract(launch_origin)
    if not apk.startswith("/data/app/") or os.path.realpath(apk) != apk:
        raise ValueError("Native bootstrap must load its installed canonical APK")
    with zipfile.ZipFile(apk) as archive:
        item = archive.getinfo(ASSET)
        if item.file_size > 65536 or archive.namelist().count(ASSET) != 1:
            raise ValueError("Native deployment asset is not uniquely bounded")
        config = strict_json(archive.read(item))
    return deployment_contract(config, launch_origin=launch_origin)


def deployment_contract(config, *, launch_origin="run-as"):
    schema, _ = launch_contract(launch_origin)
    fields = {"schema", "packageName", "pythonLibrary", "pythonSha256", "nativeLibraries",
              "pythonRuntime", "backendFactory", "backendOptions"}
    if launch_origin == "android-app":
        fields.add("launchOrigin")
    package = config.get("packageName") if type(config) is dict else None
    if (type(config) is not dict or set(config) != fields
            or config["schema"] != schema
            or launch_origin == "android-app" and config["launchOrigin"] != "android-app"
            # The application id must be a well-formed installed id, and this
            # module's private paths must then be derived from exactly it.
            or type(package) is not str or PROCESS_NAME.fullmatch(package) is None
            or config["pythonLibrary"] != "libcodex_python_cli.so"
            or config["backendFactory"] != FACTORY):
        raise ValueError("Native deployment differs from its exact installed contract")
    runtime = config["pythonRuntime"]
    expected_runtime = private_paths(package)[1]
    if (type(runtime) is not dict or set(runtime) != {"path", "manifestAsset", "manifestSha256"}
            # pythonRuntime.path is rewritten with the package id, so comparing it
            # against the same id proves the asset and this module agree.
            or runtime["path"] != expected_runtime.as_posix()
            or runtime["manifestAsset"] != "codex-python-runtime.json"
            or type(runtime["manifestSha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", runtime["manifestSha256"]) is None):
        raise ValueError("Native Python runtime differs from the admitted production prefix")
    bind_private_paths(package)
    options = config["backendOptions"]
    required = {"helper", "handleHelper", "processRunner", "executables", "runtime", "limits", "cwdShim"}
    if (type(options) is not dict or not required <= set(options)
            or set(options) - required - {"ordinaryUid"}):
        raise ValueError("Native deployment must not supply a model workspace or inherited environment")
    if "ordinaryUid" in options:
        direct = options["ordinaryUid"]
        if (type(direct) is not dict or not {"processRunner", "limits"} <= set(direct)
                or set(direct) - {"processRunner", "limits", "ptyProcessRunner"}
                or direct["processRunner"] != "@nativeLibraryDir/libcodex_direct_runner.so"
                or "ptyProcessRunner" in direct and direct["ptyProcessRunner"] != "@nativeLibraryDir/libcodex_direct_pty_supervisor.so"
                or type(direct["limits"]) is not dict or direct["limits"]):
            raise ValueError("Ordinary UID production execution requires its installed runner and standard limits")
    return config


def production_entrypoints(executables, native, libraries):
    """Admit only the exact installed commands, with their identical absolute paths."""
    bash, python = str(native / "libcodex_bash.so"), str(native / "libcodex_python_cli.so")
    expected = {"bash": bash, "python": python, "python3": python}
    if "libcodex_rg.so" in libraries:
        expected["rg"] = str(native / "libcodex_rg.so")
    if executables != expected:
        raise ValueError("Production entrypoints must identify the exact installed native commands")
    # environment/info advertises absolute shell paths. They must name these
    # same admitted executables; no RPC-selected or external ELF is admitted.
    return {**expected, **{path: path for path in expected.values()}}


def production_options(config, workspace, *, launch_origin="run-as"):
    from tools.executor.native_path_uri import path_uri
    paths = runtime_paths(os.getuid(), launch_origin=launch_origin)
    options = installed_backend_options(config)
    native = Path(os.readlink("/proc/self/exe")).parent
    if not str(native).startswith("/data/app/") or native.resolve(strict=True) != native:
        raise ValueError("Production native executable directory differs")
    names = {"helper": "libcodex_native_files.so", "handleHelper": "libcodex_native_file_handle.so",
             "processRunner": "libcodex_bionic_supervisor.so"}
    if any(options[name] != str(native / library) for name, library in names.items()):
        raise ValueError("Production helper does not identify its installed executable")
    if "ordinaryUid" in options and options["ordinaryUid"]["processRunner"] != str(native / "libcodex_direct_runner.so"):
        raise ValueError("Ordinary UID runner does not identify its installed executable")
    if ("ordinaryUid" in options and "ptyProcessRunner" in options["ordinaryUid"]
            and options["ordinaryUid"]["ptyProcessRunner"] != str(native / "libcodex_direct_pty_supervisor.so")):
        raise ValueError("Ordinary UID PTY runner does not identify its installed executable")
    bash, python = str(native / "libcodex_bash.so"), str(native / "libcodex_python_cli.so")
    options["executables"] = production_entrypoints(options["executables"], native, config["nativeLibraries"])
    options["workspace"] = workspace
    if launch_origin == "android-app":
        # Only the exact compiled Python prefix may change spelling, after the
        # local same-inode app-root and exact private suffix checks above.
        options["runtime"] = [dict(grant, path=str(paths.runtime))
                              if grant["path"] == str(RUNTIME) else grant
                              for grant in options["runtime"]]
    options["runtime"] = [*options["runtime"], {"path": str(native), "execute": True}]
    temporary = str(Path(workspace) / ".codex-tmp")
    # The native shell has no inherited PATH from the desktop host. Expose the
    # app-private launcher directory before the Bionic interpreter so the
    # installed workspace-python3/workspace-node/pnpm entry points are visible
    # to the model. PATH lookup is only a name-to-file step; the process owner
    # still admits only its fixed executable map and never authorizes an
    # arbitrary file from this directory.
    codex_tools = DATA / "files/codex-tools/bin"
    parent_path = str(codex_tools) + ":" + str(paths.runtime / "bin") + ":/system/bin"
    options["parentEnvironment"] = {"HOME": workspace, "TMPDIR": temporary,
        "PATH": parent_path, "SHELL": bash, "LANG": "C.UTF-8"}
    info = {"cwd": path_uri(workspace), "userHomeDir": path_uri(workspace),
        "platformOs": "android", "shell": {"name": "bash", "path": bash},
        "temporaryDirectories": [path_uri(temporary)], "tempDir": path_uri(temporary),
        "path": parent_path,
        "workspaceTools": {"directory": path_uri(codex_tools),
            "python": path_uri(codex_tools / "workspace-python3"),
            "node": path_uri(codex_tools / "workspace-node"),
            "pnpm": path_uri(codex_tools / "pnpm"),
            "git": path_uri(codex_tools / "git")}}
    return options, info, native


def temporary_directory(backend):
    # Acquire the backend's actual workspace lock before preparing its temporary
    # directory. Existing contents are retained; aliases and foreign ownership
    # are refused instead of changing existing permissions or replacing paths.
    try:
        os.mkdir(".codex-tmp", mode=0o700, dir_fd=backend.files.root)
    except FileExistsError:
        pass
    descriptor = os.open(".codex-tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                         dir_fd=backend.files.root)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Native temporary directory must remain private and owned")
    finally:
        os.close(descriptor)


async def cleanup_resources(backend, server, acquisition, manifest, owner, factory_entered):
    """Return actual cleanup outcome and its first bounded diagnostic input."""
    clean = not factory_entered
    stage = "backend_close"
    try:
        if backend is not None:
            await backend.close(server.session_id if server is not None else None)
            stage = "process_cleanup"
            if backend.processes.quarantined:
                raise RuntimeError("Production native process cleanup is unresolved")
            clean = True
        if clean:
            if acquisition is not None:
                stage = "acquisition_close"
                acquisition.close_endpoint()
            if manifest is not None:
                stage = "manifest_remove"
                manifest.remove()
                stage = "manifest_close"
                manifest.close()
            if owner is not None:
                if owner.process_identity is not None:
                    stage = "session_finish"
                    owner.finish_process_session()
                stage = "owner_close"
                owner.close()
    except BaseException as error:
        return False, (stage, error)
    return clean, None


def trace_stage(stage):
    """Best-effort progress marker for diagnosing a hang.

    A bootstrap that never reaches report() leaves the owner with no evidence at
    all (setupError null, waitStatus -1). Appending one line per stage makes the
    stuck step identifiable from the device without attaching a debugger.
    """
    try:
        (DATA / "files" / "native-bootstrap-stage.txt").write_text(str(stage) + "\n",
                                                                  encoding="utf-8")
    except BaseException:
        pass


async def run(apk, uid, parent, nonce, launch_path, control_fd=3, *, launch_origin="run-as"):
    backend = server = owner = acquisition = manifest = None
    factory_entered = ready = reader_registered = False
    exit_code = 0
    serving = stopping = None
    cancelled = asyncio.Event()
    loop = asyncio.get_running_loop()

    def control_ready():
        try:
            os.read(control_fd, 1)
        except BlockingIOError:
            return
        loop.remove_reader(control_fd)
        cancelled.set()

    def progress(message):
        # FD 2 is the sole private lifecycle-report stream. Diagnostic text
        # here would make the strict JSON parser fail before any setup error
        # can be reported. Keep bounded progress in app-private storage; the
        # Android window wait renews its deadline from runtime.log separately.
        try:
            path = DATA / "files" / "native-bootstrap-progress.txt"
            with path.open("a", encoding="utf-8") as stream:
                if stream.tell() > 1 << 20:
                    stream.seek(0)
                    stream.truncate()
                stream.write(f"[codex-bootstrap] {message}\n")
        except BaseException:
            pass

    stage = "control"
    trace_stage(stage)
    try:
        paths = identity(uid, parent, nonce, launch_path, launch_origin=launch_origin)
        os.set_inheritable(control_fd, False)
        os.set_blocking(control_fd, False)
        loop.add_reader(control_fd, control_ready)
        reader_registered = True
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, cancelled.set)
        progress("loading runtime modules")
        stage = "imports"
        trace_stage(stage)
        from tools.executor.native_runtime_acquisition import NativeRuntimeAcquisition, SessionExecServer
        from tools.executor.native_runtime_startup import StartupManifest, read_launch
        from tools.executor.native_path_uri import path_uri
        from tools.executor.native_host_bootstrap_v2 import installed_host_factory
        from tools.executor.private_exec_broker import PrivateSessionOwner
        progress("reading executor deployment")
        stage = "deployment"
        trace_stage(stage)
        config = deployment(apk, launch_origin=launch_origin)
        launch = read_launch(launch_path, uid=uid, broker_directory=paths.broker / nonce,
                             projects_directory=paths.projects, launch_origin=launch_origin)
        stage = "native_inventory"
        trace_stage(stage)
        options, environment, native = production_options(config, launch["workspace"], launch_origin=launch_origin)
        host_factory = installed_host_factory(apk, config, options, native)
        progress("opening the native broker; verifying session identities")
        stage = "broker_open"
        trace_stage(stage)
        recovery = {}
        if launch_origin == "android-app":
            from tools.executor.native_session_recovery import verify_application_processes
            verify_application_processes(launch["androidProcesses"], parent)
            recovery = {"application_processes": launch["androidProcesses"],
                        "parent_pid": parent, "workspace": launch["workspace"]}
        owner = PrivateSessionOwner(paths.broker,
            boot_epoch=launch["bootEpoch"] if launch_origin == "android-app" else None, **recovery)
        progress("claiming the process session; recovery may scan the pid space for minutes")
        stage = "workspace_claim"
        trace_stage(stage)
        owner.begin_process_session(launch["workspace"])
        progress("importing the native backend factory")
        stage = "factory_import"
        trace_stage(stage)
        module = importlib.import_module(FACTORY.split(":", 1)[0])
        if not getattr(module, "__file__", "").startswith(apk + "/assets/codex-executor/"):
            raise ValueError("Native backend factory must come from this installed APK")
        stage = "factory_construct"
        trace_stage(stage)
        factory_entered = True
        backend = module.factory(options)
        stage = "workspace_verify"
        trace_stage(stage)
        declared = os.stat(launch["workspace"], follow_symlinks=False)
        pinned = os.fstat(backend.files.root)
        if (not stat.S_ISDIR(pinned.st_mode)
                or (declared.st_dev, declared.st_ino) != (pinned.st_dev, pinned.st_ino)
                or path_uri(backend.mount.path) != environment["cwd"]):
            raise ValueError("Production workspace differs from the actual pinned backend")
        temporary_directory(backend)
        stage = "server_construct"
        trace_stage(stage)
        trace_stage("server_exec_server")
        server = SessionExecServer(backend, environment_info=environment)
        trace_stage("native_runtime_acquisition")
        acquisition = NativeRuntimeAcquisition(launch["socketPath"], server, controller_uid=uid,
            host_channel_factory=host_factory)
        trace_stage("startup_manifest")
        manifest = StartupManifest(launch["manifestPath"], socket_path=acquisition.path,
            workspace=launch["workspace"], shared_paths=[launch["workspace"], str(paths.runtime), str(native)],
            controller_roots=launch["controllerRoots"],
            parent_environment=dict(backend.processes.parent_environment), directory_fd=acquisition.directory_fd,
            host_schema=host_factory.schema if host_factory is not None else None)
        # The C setup alarm stays active throughout imports and publication.
        # The acquisition now owns bounded admission and the persistent native
        # owner owns cleanup/quarantine; no process has been admitted yet.
        signal.alarm(0)
        trace_stage("acquisition_run")
        serving = asyncio.create_task(acquisition.run())
        stopping = asyncio.create_task(cancelled.wait())
        report("ready")
        ready = True
        trace_stage("ready")
        await asyncio.wait((serving, stopping), return_when=asyncio.FIRST_COMPLETED)
        if stopping.done() and not serving.done():
            serving.cancel()
        results = await asyncio.gather(serving, return_exceptions=True)
        result = results[0]
        if isinstance(result, BaseException) and not (
                isinstance(result, asyncio.CancelledError) and cancelled.is_set()
                or isinstance(result, EOFError) and server.initialized):
            exit_code = 70
    except BaseException as error:
        exit_code = 70
        if not ready:
            report_setup_failure(stage, error)
    finally:
        # Do not let an inherited setup alarm destroy an unresolved owner.
        signal.alarm(0)
        if reader_registered:
            loop.remove_reader(control_fd)
        for task in (stopping, serving):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in (stopping, serving) if task is not None), return_exceptions=True)
        clean, cleanup_error = await cleanup_resources(backend, server, acquisition, manifest, owner, factory_entered)
        if not clean:
            if owner is not None:
                owner.quarantined = True
                owner.retained_backend = backend
            try:
                if cleanup_error is not None:
                    report_cleanup_failure(*cleanup_error)
                report("quarantined", cleanupComplete=False)
            finally:
                for descriptor in (0, 1):
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
                # A broken diagnostic pipe cannot release an unresolved owner.
                # The same lock, marker, backend and native children stay alive.
                await asyncio.Event().wait()
        report("closed", cleanupComplete=True, exitCode=exit_code)
    return exit_code


def main(arguments):
    if len(arguments) != 5:
        raise ValueError("Installed native launch argument count differs")
    apk, uid, parent, nonce, launch_path = arguments
    try:
        os._exit(asyncio.run(run(apk, int(uid), int(parent), nonce, launch_path)))
    except BaseException:
        # run() already reports its own handled failures on the private channel.
        # Anything reaching here escaped before that channel could be used (an
        # import error, or a rejected diagnostic), and would otherwise leave the
        # owner with a bare exit status and no cause. Best-effort: write the
        # traceback beside the launch input, then keep the original status.
        try:
            import traceback
            note = (DATA / "files" / "native-bootstrap-crash.txt")
            note.write_text("package=" + DEFAULT_PACKAGE + "\n"
                            + traceback.format_exc(limit=40), encoding="utf-8",
                            errors="replace")
        except BaseException:
            pass
        raise
