"""Local tools must execute inside real chroot when configured, never PRoot."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import stat
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("codex_tools", Path(__file__).with_name("codex_tools.py"))
codex_tools = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex_tools)


class ChrootInvocationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="codex-tools-chroot-")
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        self.files = base / "files"
        self.guest = self.files / "debian"
        for relative in ("usr/bin/git", "usr/bin/env", "bin/sh", "bin/bash"):
            target = self.guest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"#!/bin/sh\n")
            target.chmod(0o755)
        launcher = self.files / "codex-chroot.sh"
        launcher.write_bytes(b"#!/system/bin/sh\n")
        launcher.chmod(0o700)
        (base / "cache/x11").mkdir(parents=True)
        (base / "cache/shm").mkdir(parents=True)
        self.native = base / "native"
        self.native.mkdir()
        self.installation = object.__new__(codex_tools.Installation)
        self.installation.files = self.files
        self.installation.native = self.native
        self.installation.guest = self.guest
        self.installation.home = "/home/codex"
        self.installation.user = "codex"
        self.installation.ids = "10123:10123"
        self.installation.version = 9001
        self.installation.proot_platform = ""
        self.installation.workspace_runtime = "/home/codex/.cache/codex-runtimes/codex-primary-runtime"
        self.installation.prefer_chroot = True
        self.installation.chroot_launcher = launcher

    def call_invocation(self, command="git", arguments=("--version",), cwd=None, environment=None):
        if cwd is None:
            cwd = str(self.files)
        with mock.patch.object(codex_tools.Installation, "aliases", return_value=[self.files]):
            return self.installation.invocation(command, list(arguments), cwd=cwd, environment=environment)

    def inner_command(self, args):
        self.assertNotEqual(args[0], str(self.native / "libproot.so"))
        self.assertTrue(args[0].endswith("su") or args[0] == "su", args[0])
        self.assertEqual(args[1], "-c")
        self.assertEqual(len(args), 3)
        return args[2]

    def test_chroot_uses_su_and_never_proot(self):
        args, env = self.call_invocation(environment={"PATH": "/usr/bin", "CODEX_CHROOT": "1"})
        command = self.inner_command(args)
        self.assertNotIn("libproot.so", command)
        self.assertNotIn("libproot-loader", command)
        self.assertNotIn("PROOT_LOADER", command)
        self.assertNotIn("LD_PRELOAD", env)
        self.assertNotIn("PROOT_LOADER", env)
        words = shlex.split(command)
        self.assertIn(str(self.installation.chroot_launcher), words)
        self.assertIn(str(self.guest), words)
        self.assertIn("/usr/bin/git", words)

    def test_chroot_binds_only_the_pre_created_files_mount(self):
        task = self.files / "projects/demo"
        task.mkdir(parents=True)
        args, _ = self.call_invocation(cwd=str(task), environment={})
        command = self.inner_command(args)
        words = shlex.split(command)
        bind_word = [w for w in words if w.startswith("CODEX_EXTRA_BINDS=")]
        self.assertEqual(len(bind_word), 1)
        entries = bind_word[0].split("=", 1)[1].split(";")
        # Only the app files tree is bound; /tmp and /dev live in the guest
        # image or the host /dev, so binding them would mkdir on Android or
        # pollute the X11 cache. No per-task bind is created either.
        self.assertEqual(entries, [str(self.files) + ":" + str(self.files)])
        self.assertNotIn(str(task) + ":", bind_word[0])
        self.assertNotIn("/dev/shm", bind_word[0])
        self.assertNotIn("cache/x11", bind_word[0])
        # cwd passed to the inner shell's cd is the task directory.
        self.assertIn(str(task), words)

    def test_tool_launch_uses_fast_restore_not_recursive_chown(self):
        args, _ = self.call_invocation(environment={})
        command = self.inner_command(args)
        self.assertIn("CODEX_CHROOT_FAST_RESTORE=1", command)
        launcher = (Path(__file__).resolve().parents[2]
                    / "android/app/src/main/assets/chroot/codex-chroot.sh").read_text(encoding="utf-8")
        # The fast flag must actually gate the recursive chown of guest home.
        self.assertIn("CODEX_CHROOT_FAST_RESTORE", launcher)
        self.assertIn('if [ "${CODEX_CHROOT_FAST_RESTORE:-0}" != "1" ]; then', launcher)

    def test_bare_su_resolves_through_path(self):
        # KernelSU su may not be stat-able from the app uid; execve("su")
        # would raise ENOENT, so the entrypoint must use PATH lookup.
        source = (Path(__file__).resolve().parent / "codex_tools.py").read_text(encoding="utf-8")
        self.assertIn("os.execvpe(args[0], args, env)", source)
        self.assertIn('os.sep not in args[0]', source)

    def test_su_child_keeps_the_application_path_lookup_dirs(self):
        _, env = self.call_invocation(environment={"PATH": "/product/bin:/system/bin"})
        parts = env["PATH"].split(":")
        # The app's own PATH entry is preserved and the standard Android
        # directories are appended for bare "su" resolution.
        self.assertIn("/product/bin", parts)
        self.assertIn("/system/bin", parts)
        self.assertIn("/system/xbin", parts)

    def test_launcher_fast_restore_still_chowns_proc_mount_points(self):
        launcher = (Path(__file__).resolve().parents[2]
                    / "android/app/src/main/assets/chroot/codex-chroot.sh").read_text(encoding="utf-8")
        # The cheap per-mount chown must remain unconditional.
        self.assertIn('for directory in proc sys dev dev/pts apex; do', launcher)

    def test_java_does_not_pre_create_host_paths_inside_guest(self):
        # Regression for Run91 crash: directory(guestRoot, rel, uid) walked
        # /data/... mount-point chains left root-owned by earlier chroot runs
        # and threw "Codex tool directory is not app-owned" on every start.
        java = (Path(__file__).resolve().parents[2]
                / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.assertNotIn("directory(guestRoot, rel, uid)", java)

    def test_chroot_launcher_unmounts_extra_binds_before_removing_them(self):
        # restore_ownership previously rmdir'd created bind targets while they
        # were still mounted, so every rmdir silently failed inside the namespace.
        launcher = (Path(__file__).resolve().parents[2]
                    / "android/app/src/main/assets/chroot/codex-chroot.sh").read_text(encoding="utf-8")
        start = launcher.index("restore_ownership() {")
        end = launcher.index("\n}\n", start)
        block = launcher[start:end]
        self.assertLess(block.index("umount"), block.index("rmdir"))
        # Orphaned root-owned empty mount-point chains left by earlier versions
        # (e.g. $root/data/...) must be pruned as empty directories only.
        self.assertIn('"$root/data"', block)

    def test_chroot_rejects_cwd_outside_app_files(self):
        with self.assertRaises(ValueError):
            self.call_invocation(cwd="/tmp")

    def test_chroot_single_quotes_hostile_arguments(self):
        hostile = "a'b; echo INJECTED"
        args, _ = self.call_invocation(arguments=[hostile], environment={})
        words = shlex.split(self.inner_command(args))
        self.assertIn(hostile, words)
        # If quoting were broken, "echo INJECTED" would form its own token.
        self.assertNotIn("INJECTED", words)

    def test_unknown_command_still_refused_in_chroot(self):
        with self.assertRaises(ValueError):
            self.call_invocation(command="rm", arguments=("-rf", "/"), environment={})

    def test_outer_env_uses_android_host_path_not_guest_path(self):
        args, _ = self.call_invocation(environment={})
        command = self.inner_command(args)
        self.assertTrue(command.startswith("/system/bin/env "), command[:80])
        self.assertIn("CODEX_EXTRA_BINDS=", command.split(" /system/bin/sh ", 1)[0])
        # /usr/bin/env exists only inside the guest; the outer env must be the
        # Android host path.
        self.assertNotIn("/usr/bin/env", command.split(" /system/bin/sh ", 1)[0])

    def test_git_rename_mode_reaches_the_guest_environment(self):
        args, _ = self.call_invocation(environment={})
        command = self.inner_command(args)
        self.assertIn("GIT_CONFIG_KEY_0=core.createObject", command)
        self.assertIn("GIT_CONFIG_VALUE_0=rename", command)
        self.assertIn("GIT_CONFIG_COUNT=1", command)

    def test_published_loopback_proxy_is_forwarded_to_guest_tools(self):
        proxy = self.files / "codex-tools" / "proxy.json"
        proxy.parent.mkdir(parents=True, exist_ok=True)
        proxy.write_text('{"endpoint":"127.0.0.1:41234"}\n', encoding="utf-8")
        args, _ = self.call_invocation(environment={})
        command = self.inner_command(args)
        self.assertIn("HTTPS_PROXY=http://127.0.0.1:41234", command)
        self.assertIn("HTTP_PROXY=http://127.0.0.1:41234", command)
        self.assertIn("NO_PROXY=127.0.0.1,localhost", command)
        self.assertNotIn("CODEX_NETWORK_PROXY_TOKEN", command)

    def test_proxy_file_must_be_app_owned_loopback(self):
        proxy = self.files / "codex-tools" / "proxy.json"
        proxy.parent.mkdir(parents=True, exist_ok=True)
        for bad in ('{"endpoint":"10.0.0.1:4444"}', '{"endpoint":"evil:80"}', 'not json'):
            proxy.write_text(bad + "\n", encoding="utf-8")
            args, _ = self.call_invocation(environment={})
            self.assertNotIn("HTTPS_PROXY=", self.inner_command(args))
        self.assertIsNone(self.installation.published_proxy_endpoint())

    def test_desktop_session_publishes_and_clears_the_tool_proxy(self):
        service = (Path(__file__).resolve().parents[2]
                   / "android/app/src/main/java/com/termux/x11/CodexRuntimeService.java").read_text(encoding="utf-8")
        self.assertIn("publishToolProxy(activeProxy.proxyUrl());", service)
        self.assertIn("publishToolProxy(null);", service)
        self.assertIn('new java.io.File(getFilesDir(), "codex-tools")', service)
        self.assertIn('"proxy.json"', service)

    def test_aliases_use_the_installed_application_id(self):
        # Run93 workspace is /data/data/com.ai.codex.dev/files; hardcoding
        # com.ai.codex meant aliases() returned only self.files and the
        # /data/user/0/.../files alias never matched for chroot binds.
        source = (Path(__file__).resolve().parent / "codex_tools.py").read_text(encoding="utf-8")
        self.assertIn('package = self.files.parent.name', source)
        self.assertIn('Path("/data/data") / package / "files"', source)
        self.assertNotIn('"com.ai.codex/files"', source)
        self.assertIn('binds = [f"{self.files}:{alias}" for alias in self.aliases()]', source)

    def test_native_launcher_matches_truncated_executable_path(self):
        # main() truncates /proc/self/exe at the last slash before calling
        # installed_package(), so the marker cannot require a trailing slash.
        launcher = (Path(__file__).resolve().parent / "codex-tools-launcher.c").read_text(encoding="utf-8")
        self.assertIn('static const char marker[] = "/lib/arm64";', launcher)
        self.assertNotIn('static const char marker[] = "/lib/arm64/";', launcher)
        self.assertIn("*slash = '\\0';", launcher)

    def test_core_debian_tool_aliases_are_declared(self):
        source = (Path(__file__).resolve().parent / "codex_tools.py").read_text(encoding="utf-8")
        for name in ('"python3": "/usr/bin/python3"', '"pip3": "/usr/bin/pip3"',
                     '"rg": "/usr/bin/rg"', '"npm": "/usr/bin/npm"', '"npx": "/usr/bin/npx"',
                     '"jq": "/usr/bin/jq"', '"curl": "/usr/bin/curl"'):
            self.assertIn(name, source)
        launcher = (Path(__file__).resolve().parent / "codex-tools-launcher.c").read_text(encoding="utf-8")
        for name in ('"python3"', '"pip3"', '"rg"', '"jq"', '"curl"'):
            self.assertIn(name, launcher)
        java = (Path(__file__).resolve().parents[2]
                / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.assertIn('"python3", "pip3", "rg"', java)
        self.assertIn('"jq"', java)
        self.assertIn('"curl"', java)
        rootfs = (Path(__file__).resolve().parents[2] / "tools/install/build_rootfs.py").read_text(encoding="utf-8")
        for package in ("python3-pip", "npm", "make", "poppler-utils", "ripgrep", "jq", "curl", "zip", "unzip"):
            self.assertIn('"' + package + '"', rootfs)

    def test_proot_fallback_when_chroot_disabled(self):
        self.installation.prefer_chroot = False
        args, env = self.call_invocation(environment={})
        self.assertEqual(args[0], str(self.native / "libproot.so"))
        self.assertIn("PROOT_LOADER", env)

    def test_environment_can_disable_chroot_per_call(self):
        args, _ = self.call_invocation(environment={"CODEX_CHROOT": "0"})
        self.assertEqual(args[0], str(self.native / "libproot.so"))

    def test_launcher_parses_package_before_truncating_executable(self):
        # Run92 device evidence: every codex-tools command exited 71 with
        # "cannot identify the installed application id". main() truncated
        # /proc/self/exe at the last slash to .../lib/arm64 BEFORE calling
        # installed_package(), which searches for "/lib/arm64/" (trailing slash).
        source = (Path(__file__).resolve().parent / "codex-tools-launcher.c").read_text(encoding="utf-8")
        call = source.index("installed_package(executable")
        truncate = source.index("*slash = '\\0'")
        self.assertLess(call, truncate)

    def test_launcher_package_parser_matches_truncated_path_simulation(self):
        # Prove the original order cannot work: after truncation the marker
        # "/lib/arm64/" is gone, while the full /proc/self/exe path has it.
        path = ("/data/app/~~N2JtWmQ0G-abc==/com.ai.codex.dev-def==/"
                "lib/arm64/libcodex_tools_launcher.so")
        truncated = path[:path.rfind("/")]
        self.assertIn("/lib/arm64/", path)
        self.assertNotIn("/lib/arm64/", truncated)


    def test_native_launcher_extracts_package_from_real_device_path(self):
        import shutil
        import subprocess
        import tempfile
        cc = shutil.which("cc") or shutil.which("gcc")
        self.assertIsNotNone(cc, "C compiler required for launcher parser test")
        launcher = Path(__file__).resolve().parent / "codex-tools-launcher.c"
        harness = (
            '#define _POSIX_C_SOURCE 200809L\n'
            '#include <limits.h>\n'
            '#include <unistd.h>\n'
            '#include <stdio.h>\n'
            '#define main codex_tools_launcher_main\n'
            f'#include "{launcher}"\n'
            '#undef main\n'
            'int main(int argc, char **argv) {\n'
            '  for (int i = 1; i < argc; ++i) {\n'
            '    char out[256] = {0};\n'
            '    int rc = installed_package(argv[i], out, sizeof out);\n'
            '    printf("%d:%s\\n", rc, rc == 0 ? out : "");\n'
            '  }\n'
            '  return 0;\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "test.c"
            binary = Path(temp) / "test"
            source.write_text(harness)
            subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                            str(source), "-o", str(binary)], check=True)
            full = ("/data/app/~~DxNhaWDvCxeRgJgL3EDX8w==/"
                    "com.ai.codex.dev-b6YxrG6quUXoE1stI3QyDw==/lib/arm64/libcodex_tools_launcher.so")
            trimmed = full.rsplit("/", 1)[0]
            invalid = [
                "/data/app/~~abc==/com.ai.codex.dev-xyz==/lib/arm64_wrong/libcodex_tools_launcher.so",
                "/data/app/lib/arm64/libcodex_tools_launcher.so",
                "/data/user/0/com.ai.codex.dev/files/codex-tools/bin/python3",
            ]
            out = subprocess.check_output([str(binary), full, trimmed, *invalid], text=True).splitlines()
        self.assertEqual(out[0], "0:com.ai.codex.dev", out)
        self.assertEqual(out[1], "0:com.ai.codex.dev", out)
        for line in out[2:]:
            self.assertTrue(line.startswith("-1:"), line)

    def test_java_declares_chroot_capability_in_installation_json(self):
        java = (Path(__file__).resolve().parents[2]
                / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.assertIn("CodexChrootChannel.isAvailable(context)", java)
        self.assertIn("CodexChrootChannel.installLauncher(context)", java)
        self.assertIn('config.put("preferChroot"', java)
        self.assertIn('config.put("chrootLauncher"', java)


if __name__ == "__main__":
    unittest.main()
