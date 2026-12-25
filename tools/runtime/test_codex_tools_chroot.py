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

    def test_chroot_binds_only_fixed_mounts(self):
        task = self.files / "projects/demo"
        task.mkdir(parents=True)
        args, _ = self.call_invocation(cwd=str(task), environment={})
        command = self.inner_command(args)
        words = shlex.split(command)
        bind_word = [w for w in words if w.startswith("CODEX_EXTRA_BINDS=")]
        self.assertEqual(len(bind_word), 1)
        entries = bind_word[0].split("=", 1)[1].split(";")
        self.assertEqual(entries, [
            str(self.files) + ":" + str(self.files),
            str(self.files.parent / "cache/x11") + ":/tmp",
            str(self.files.parent / "cache/shm") + ":/dev/shm",
        ])
        # No per-task bind is created; the task directory is reached via the files bind.
        self.assertNotIn(str(task) + ":", bind_word[0])
        # cwd passed to the inner shell's cd is the task directory.
        self.assertIn(str(task), words)

    def test_java_pre_creates_bind_mount_points(self):
        java = (Path(__file__).resolve().parents[2]
                / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.assertIn("directory(guestRoot, rel, uid)", java)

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
        self.assertIn("/system/bin/env 'CODEX_EXTRA_BINDS=", command)
        self.assertNotIn("/usr/bin/env -u", command.split("CODEX_EXTRA_BINDS=", 1)[0])

    def test_proot_fallback_when_chroot_disabled(self):
        self.installation.prefer_chroot = False
        args, env = self.call_invocation(environment={})
        self.assertEqual(args[0], str(self.native / "libproot.so"))
        self.assertIn("PROOT_LOADER", env)

    def test_environment_can_disable_chroot_per_call(self):
        args, _ = self.call_invocation(environment={"CODEX_CHROOT": "0"})
        self.assertEqual(args[0], str(self.native / "libproot.so"))

    def test_java_declares_chroot_capability_in_installation_json(self):
        java = (Path(__file__).resolve().parents[2]
                / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.assertIn("CodexChrootChannel.isAvailable(context)", java)
        self.assertIn("CodexChrootChannel.installLauncher(context)", java)
        self.assertIn('config.put("preferChroot"', java)
        self.assertIn('config.put("chrootLauncher"', java)


if __name__ == "__main__":
    unittest.main()
