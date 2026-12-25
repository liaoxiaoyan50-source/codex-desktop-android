"""On-device Codex tools. Diagnostics read app state; commands use the guest ABI.

Run by the APK's Android Python launcher under the ordinary application UID.
No daemon, privileged API, remote execution or replacement Codex runtime.
"""
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys

COMMANDS = {
    "git": "/usr/bin/git", "make": "/usr/bin/make",
    "node": "/usr/lib/chatgpt/resources/cua_node/bin/node",
    "npm": "/usr/lib/chatgpt/resources/cua_node/bin/npm",
    "npx": "/usr/lib/chatgpt/resources/cua_node/bin/npx",
    "gcc": "/usr/bin/gcc", "g++": "/usr/bin/g++",
    "diff": "/usr/bin/diff", "tar": "/usr/bin/tar",
    "gzip": "/usr/bin/gzip", "xz": "/usr/bin/xz",
    "workspace-node": "@workspace/dependencies/node/bin/node",
    "workspace-python3": "@workspace/dependencies/python/bin/python3",
    "pnpm": "@workspace/dependencies/bin/fallback/pnpm",
    "pdftoppm": "/usr/bin/pdftoppm", "pdftotext": "/usr/bin/pdftotext",
    "pdfinfo": "/usr/bin/pdfinfo", "libreoffice": "@workspace/dependencies/bin/fallback/libreoffice",
    "soffice": "@workspace/dependencies/bin/fallback/soffice", "heif-convert": "/usr/bin/heif-convert",
    "JxrDecApp": "/usr/bin/JxrDecApp",
}
GUEST_PATH = "/usr/lib/chatgpt/resources/cua_node/bin:/usr/local/bin:/usr/bin:/bin"


def read_json(path, limit=65536):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Expected app-owned regular JSON file")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("JSON input exceeds limit")
    return json.loads(data)


class Installation:
    def __init__(self, config):
        if config.get("schema") != "codex.local-tools.v1" or config.get("uid") != os.getuid() or os.getuid() == 0:
            raise ValueError("Local tools require the ordinary Codex UID")
        self.files = Path(config["filesDir"]).resolve(strict=True)
        package = config.get("packageName")
        if (not isinstance(package, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", package)
                or not re.fullmatch(
                    rf"/data/(?:data|user/[0-9]+)/{re.escape(package)}/files",
                    str(self.files))):
            raise ValueError("Unexpected application files directory")
        if self.files.stat().st_uid != os.getuid():
            raise ValueError("Application files owner differs")
        self.native = Path(config["nativeLibraryDir"]).resolve(strict=True)
        if not str(self.native).startswith("/data/app/"):
            raise ValueError("Expected APK-owned native libraries")
        executable = Path("/proc/self/exe").resolve(strict=True)
        if executable != self.native / "libcodex_python_cli.so":
            raise ValueError("Invoke local tools with Codex's native Python")
        self.guest = self.files / "debian"
        self.home = config["guestHome"]
        self.user = config["guestUser"]
        self.ids = config["guestIds"]
        if self.home != "/home/" + self.user or not re.fullmatch(r"[a-z_][a-z0-9_-]*", self.user):
            raise ValueError("Guest identity differs")
        if not re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", self.ids):
            raise ValueError("Guest tools must use the selected nonroot identity")
        self.version = config["versionCode"]
        self.proot_platform = config.get("prootPlatform", "")
        self.workspace_runtime = self.home + "/.cache/codex-runtimes/codex-primary-runtime"
        prefer_chroot = config.get("preferChroot", False)
        if not isinstance(prefer_chroot, bool):
            raise ValueError("preferChroot must be boolean")
        self.prefer_chroot = prefer_chroot
        launcher = Path(config.get("chrootLauncher", str(self.files / "codex-chroot.sh")))
        if launcher != Path(str(launcher)) or ".." in launcher.parts or launcher.is_absolute() is False:
            raise ValueError("Invalid chroot launcher path")
        try:
            launcher.resolve(strict=False).relative_to(self.files)
        except ValueError as error:
            raise ValueError("Chroot launcher must live inside app files") from error
        self.chroot_launcher = launcher

    def tool_target(self, command):
        return COMMANDS[command].replace("@workspace", self.workspace_runtime)

    def physical(self, value):
        path = PurePosixPath(value)
        if not path.is_absolute() or ".." in path.parts or "\0" in value:
            raise ValueError("Use an absolute path without parent traversal")
        for candidate in self.aliases():
            if value == str(candidate) or value.startswith(str(candidate) + "/"):
                return str(self.files) + value[len(str(candidate)):]
        for guest, native in (("/dev/shm", self.files.parent / "cache/shm"),
                              ("/tmp", self.files.parent / "cache/x11")):
            if value == guest or value.startswith(guest + "/"):
                return str(native) + value[len(guest):]
        if any(value == root or value.startswith(root + "/")
               for root in ("/dev", "/proc", "/sys", "/system", "/apex")):
            return value
        return str(self.guest / value.lstrip("/"))

    def aliases(self):
        candidates = [self.files, Path("/data/data/com.ai.codex/files"),
                      Path("/data/user") / str(os.getuid() // 100000) / "com.ai.codex/files"]
        result = []
        for path in candidates:
            if path not in result and path.exists() and os.path.samefile(path, self.files):
                result.append(path)
        return result

    def invocation(self, command, arguments, cwd=None, environment=None):
        if command not in COMMANDS:
            raise ValueError("Unknown guest tool")
        target = self.tool_target(command)
        # Opening the actual file also works when an Android access(2) probe
        # cannot model the permissions of the eventual interpreter.
        with (self.guest / target.lstrip("/")).open("rb") as stream:
            stream.read(1)
        cwd = os.path.realpath(cwd or os.getcwd(), strict=True)
        if not any(cwd == str(p) or cwd.startswith(str(p) + "/") for p in self.aliases()):
            raise ValueError("Run guest tools from Codex's app-private files")
        env = dict(os.environ if environment is None else environment)
        for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX"):
            env.pop(name, None)
        guest_environment = []
        guest_path = GUEST_PATH
        metadata_path = self.guest / self.workspace_runtime.lstrip("/") / "runtime.json"
        if metadata_path.is_file():
            metadata = read_json(metadata_path)
            if metadata.get("provider") != "Codex":
                provider = read_json(self.guest / 'usr/local/share/codex/workspace-runtime/provider.json')
                if provider.get('source') not in ('official-manifest', 'official-catalog'):
                    raise ValueError("Unexpected workspace dependency provider")
            if metadata.get("targetArch", "arm64") not in ("arm64", "aarch64"):
                raise ValueError("Unexpected workspace dependency architecture")
            runtime = self.workspace_runtime
            guest_path = runtime + "/dependencies/node/bin:" + runtime + "/dependencies/python/bin:" + \
                runtime + "/dependencies/bin/fallback:" + GUEST_PATH
            guest_environment += ["PYTHONHOME=" + runtime + "/dependencies/python", "PYTHONPATH=",
                "PYTHONDONTWRITEBYTECODE=1", "NODE_PATH=" + runtime + "/dependencies/node/node_modules"]
            # Helpers launched inside GNU must use GNU engines directly. Map
            # only this bundle's published paths; preserve explicit other inputs.
            helpers = {
                "RUNTIME_NODE": ("codex-tools/bin/workspace-node", runtime + "/dependencies/node/bin/node"),
                "RUNTIME_PYTHON": ("codex-tools/bin/workspace-python3", runtime + "/dependencies/python/bin/python3"),
                "RUNTIME_NODE_MODULES": ("debian" + runtime + "/dependencies/node/node_modules", runtime + "/dependencies/node/node_modules"),
                "RUNTIME_BIN_DIR": ("codex-tools/bin", runtime + "/dependencies/bin/override"),
            }
            for key, (published, guest) in helpers.items():
                if key not in env or any(env[key] == str(alias / published) for alias in self.aliases()):
                    guest_environment.append(key + "=" + guest)
        # Android denies hardlink creation in app data. Git supports publishing
        # completed objects with rename on such filesystems; use that mode also
        # for Git invoked by npm/Make, without changing the user's config files.
        count = env.get("GIT_CONFIG_COUNT", "0")
        if not count.isdecimal():
            raise ValueError("Invalid inherited Git config count")
        index = int(count)
        env["GIT_CONFIG_KEY_" + str(index)] = "core.createObject"
        env["GIT_CONFIG_VALUE_" + str(index)] = "rename"
        env["GIT_CONFIG_COUNT"] = str(index + 1)
        if self.use_chroot(env):
            return self.chroot_invocation(target, arguments, cwd, env, guest_path, guest_environment)
        env.update(LD_LIBRARY_PATH=str(self.files / "native") + ":" + str(self.native),
                   PROOT_LOADER=str(self.native / "libproot-loader.so"),
                   PROOT_LOADER_32=str(self.native / "libproot-loader32.so"),
                   PROOT_TMP_DIR=str(self.files.parent / "cache/x11"))
        # link2symlink would leave artificial .l2s aliases in Git's object store,
        # which the native workspace's startup validation correctly refuses.
        args = [str(self.native / "libproot.so"), "--kill-on-exit", "--sysvipc",
                "-r", str(self.guest), "-i", self.ids, "-w", cwd]
        for mount in ["/dev", "/proc", "/sys", "/system", "/apex"]:
            args += ["-b", mount]
        for alias in self.aliases():
            args += ["-b", str(self.files) + ":" + str(alias)]
        args += ["-b", str(self.files.parent / "cache/x11") + ":/tmp",
                 "-b", str(self.files.parent / "cache/shm") + ":/dev/shm"]
        home = env.get("HOME", self.home)
        args += ["/usr/bin/env", "-u", "LD_LIBRARY_PATH", "PATH=" + guest_path,
                 "HOME=" + home, "USER=" + self.user, "LOGNAME=" + self.user,
                 "SHELL=/bin/bash", "TMPDIR=/tmp", "LANG=" + env.get("LANG", "C.UTF-8"),
                 "SAL_ENABLE_FILE_LOCKING=1",
                 *guest_environment, target, *arguments]
        return args, env

    def use_chroot(self, env):
        return bool(self.prefer_chroot) and env.get("CODEX_CHROOT", "1") != "0"

    def published_proxy_endpoint(self):
        """Return the running desktop session's loopback proxy endpoint, if any.

        The Android app process owns the proxy (it holds INTERNET); the chroot
        guest cannot connect directly under its SELinux domain. Only a
        loopback endpoint on this app's own 0600 state file is accepted.
        """
        path = self.files / "codex-tools" / "proxy.json"
        try:
            info = path.lstat()
        except OSError:
            return None
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_size > 4096):
            return None
        try:
            value = read_json(path)
        except (OSError, ValueError):
            return None
        endpoint = value.get("endpoint") if isinstance(value, dict) else None
        if (not isinstance(endpoint, str)
                or not re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", endpoint)):
            return None
        return endpoint

    @staticmethod
    def su_executable():
        for candidate in ("/system/bin/su", "/system/xbin/su", "/sbin/su", "/debug_ramdisk/su"):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return "su"

    def chroot_invocation(self, target, arguments, cwd, env, guest_path, guest_environment):
        """Run the guest target through real chroot(2) via su and codex-chroot.sh.

        Only fixed bind targets are used. The Android installer pre-creates
        their mount points inside the guest root owned by the application UID,
        so codex-chroot.sh never has to mkdir them or touch its shared
        .codex-chroot-created ledger. cwd is verified to live under self.files.
        """
        import shlex
        launcher = str(self.chroot_launcher)
        if not launcher.startswith("/") or "\0" in launcher or ".." in Path(launcher).parts:
            raise ValueError("Invalid chroot launcher")
        guest_cwd = os.path.realpath(cwd, strict=True)
        # Only the app-private files tree is bound: it is pre-created inside
        # the guest root by the Android installer, so the chroot launcher
        # never has to mkdir a mount point or touch its shared ledger. Guest
        # /tmp is a writable 1777 directory inside the image; /dev is a bind of
        # the host /dev, so binding a missing /dev/shm would mkdir on Android.
        binds = [f"{self.files}:{self.files}"]
        clean_binds = []
        for entry in dict.fromkeys(binds):
            if ";" in entry or "\n" in entry or "\r" in entry or "\0" in entry:
                raise ValueError("Unsafe bind path")
            clean_binds.append(entry)
        # Pass guest environment through /usr/bin/env argv rather than
        # CODEX_GUEST_ENV, which the launcher splits on spaces.
        inner_environment = [
            "PATH=" + guest_path, "HOME=" + self.home, "USER=" + self.user,
            "LOGNAME=" + self.user, "SHELL=/bin/bash", "TMPDIR=/tmp",
            "LANG=" + env.get("LANG", "C.UTF-8"), "SAL_ENABLE_FILE_LOCKING=1",
            # The explicit env list would otherwise drop the Git rename mode
            # that invocation() added for Android's no-hardlink app data.
            *(f"{key}={value}" for key, value in env.items()
              if key.startswith("GIT_CONFIG_")),
            *(guest_environment or []),
        ]
        # The guest uid has no direct network under Android's per-app domain;
        # the desktop session reaches the app's loopback proxy endpoint. Reuse
        # that same endpoint for tool commands when the session published it.
        endpoint = self.published_proxy_endpoint()
        if endpoint:
            proxy = "http://" + endpoint
            inner_environment += ["HTTPS_PROXY=" + proxy, "HTTP_PROXY=" + proxy,
                                  "https_proxy=" + proxy, "http_proxy=" + proxy,
                                  "NO_PROXY=127.0.0.1,localhost", "no_proxy=127.0.0.1,localhost"]
        inner = [
            "/usr/bin/env", "-u", "LD_LIBRARY_PATH", *inner_environment,
            "/bin/sh", "-c", 'cd -- "$1" && shift && exec "$@"',
            "codex-tool", guest_cwd, target, *arguments,
        ]
        # The outer env runs in Android's root shell, not inside the guest.
        privileged = ["/system/bin/env",
                      "CODEX_EXTRA_BINDS=" + ";".join(clean_binds),
                      # Tool calls run as the ordinary app uid, so guest writes
                      # stay owned by that uid. The launcher's recursive
                      # chown -R of the whole guest home (hundreds of MB of
                      # downloaded runtime) is only needed for the long-lived
                      # desktop session, not per command.
                      "CODEX_CHROOT_FAST_RESTORE=1",
                      "/system/bin/sh", launcher, str(self.guest),
                      self.ids.split(":")[0], self.home, "600", *inner]
        launch = [self.su_executable(), "-c",
                  " ".join(shlex.quote(word) for word in privileged)]
        clean_env = {key: value for key, value in env.items()
                     if key not in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PROOT_LOADER",
                                    "PROOT_LOADER_32", "PROOT_TMP_DIR", "PYTHONHOME",
                                    "PYTHONPATH", "CODEX_EXTRA_BINDS")}
        # Keep the app's PATH (KernelSU's su is usually resolved through it)
        # and append the standard Android binary directories.
        inherited_path = env.get("PATH", "")
        fallbacks = "/system/bin:/system/xbin:/sbin:/debug_ramdisk:/vendor/bin:/product/bin"
        clean_env["PATH"] = (inherited_path + ":" if inherited_path else "") + fallbacks
        clean_env["HOME"] = "/"
        return launch, clean_env

    def status(self):
        value = read_json(self.files / "native-executor-status.json")
        native = value.get("lastNativeSessionStatus") or {}
        pid = native.get("bootstrapPid")
        processes = []
        for path in Path("/proc").iterdir():
            if not path.name.isdecimal():
                continue
            try:
                if path.stat().st_uid != os.getuid():
                    continue
                fields = dict(line.split(":", 1) for line in (path / "status").read_text().splitlines() if ":" in line)
                processes.append({"pid": int(path.name), "name": fields["Name"].strip(),
                                  "parentPid": int(fields["PPid"]), "tracerPid": int(fields["TracerPid"])})
            except (OSError, KeyError, ValueError):
                continue
        return {"schema": "codex.local-status.v1", "versionCode": self.version,
                "uid": os.getuid(), "platform": sys.platform, "python": sys.version.split()[0],
                "cwd": os.getcwd(), "filesDir": str(self.files), "guestRoot": str(self.guest),
                "guestHome": self.home, "guestHomePhysical": self.physical(self.home),
                "codexHomePhysical": self.physical(self.home + "/.codex"),
                "recordedRuntimeState": value.get("state"), "recordedOwnerPid": pid,
                "recordedOwnerPresent": any(row["pid"] == pid for row in processes),
                "appProcessCount": len(processes), "processes": processes,
                "countScope": "Current readable UID processes, including this diagnostic; not Android's global phantom-process count",
                "tools": {name: {"guestPath": target, "physicalPath": self.physical(target),
                                  "present": (self.guest / target.lstrip("/")).exists(), "abi": "GNU/Linux ARM64 through chroot" if self.prefer_chroot else "GNU/Linux ARM64 through PRoot"}
                          for name in COMMANDS for target in [self.tool_target(name)]}}

    def logs(self):
        # Report known error families, without copying tokens, prompts, URLs
        # with credentials or arbitrary text from application logs into a chat.
        path = self.files / "runtime.log"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise ValueError("Runtime log owner or type differs")
            offset = max(0, info.st_size - 262144)
            stream.seek(offset)
            data = stream.read(262144).decode("utf-8", "replace")
        markers = {"workspace_manifest_404": "Failed to download primary runtime manifest (404",
                   "workspace_dependencies_missing": "installed=false problemCount=",
                   "procps_boot_time": "Unable to get system boot time",
                   "pthread_getschedparam": "pthread_getschedparam failed",
                   "xlib_missing_extension": "Xlib:  extension",
                   "native_runtime_failure": "Native endpoint failure"}
        return {"source": str(path), "bytesRead": len(data.encode()), "tailOnly": offset > 0,
                "knownErrors": {key: data.count(marker) for key, marker in markers.items()},
                "scope": "Counts of known error text in the bounded log tail; zero is not a clean-health assertion"}


def main():
    installation = Installation(read_json(Path(__file__).with_name("installation.json")))
    arguments = sys.argv[1:]
    if not arguments or arguments[0] in ("help", "--help", "-h"):
        print("codex-tools status [--logs] | logs | path ABSOLUTE_GUEST_PATH\nGuest tools: " + ", ".join(COMMANDS))
        return
    command, *rest = arguments
    if command in COMMANDS:
        args, env = installation.invocation(command, rest)
        if args and Path(args[0]).name != "libproot.so":
            pass
        else:
            # The APK deliberately starts Python with -I, which excludes this
            # script's directory from sys.path. Load only our installed sibling.
            import runpy
            compatibility = runpy.run_path(str(Path(__file__).with_name("proot_compat.py")))
            compatibility["configure"](args, env, installation.files, installation.proot_platform)
        if os.sep not in args[0]:
            # KernelSU's su may not be stat-able from the app uid; execvp-style
            # PATH lookup is what the Java root channel already relies on.
            os.execvpe(args[0], args, env)
        os.execve(args[0], args, env)
    if command == "status" and rest in ([], ["--logs"]):
        value = installation.status()
        if rest:
            value["logs"] = installation.logs()
    elif command == "logs" and not rest:
        value = installation.logs()
    elif command == "path" and len(rest) == 1:
        print(installation.physical(rest[0]))
        return
    else:
        raise ValueError("Unknown command or arguments; use codex-tools --help")
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print("codex-tools: " + str(error), file=sys.stderr)
        raise SystemExit(1)
