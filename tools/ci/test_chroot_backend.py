"""The chroot backend must stay a guarded, opt-in alternative to PRoot.

Chroot needs root, so it may only run when the user enabled the root channel in
this app. These checks keep that contract and the launcher's own guard rails
from drifting, without needing a device or an Android SDK.
"""
from pathlib import Path
import importlib.util
import json
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "android/app/src/main/assets/chroot/codex-chroot.sh"
CHANNEL = ROOT / "android/app/src/main/java/com/ai/codex/CodexChrootChannel.java"
PREPARATION = ROOT / "android/app/src/main/java/com/ai/codex/install/AndroidInactivePreparation.java"


class ChrootLauncherTest(unittest.TestCase):
    def setUp(self):
        self.script = LAUNCHER.read_text(encoding="utf-8")

    def test_launcher_refuses_non_root_and_foreign_roots(self):
        # Root is mandatory and the guest root must live under the app's
        # private debian directory; anything else is refused, never degraded.
        self.assertIn('[ "$(id -u)" = "0" ]', self.script)
        self.assertIn("/data/user/0/*/files/debian", self.script)
        # A first install still has the tree in staging; that path is admitted too.
        self.assertIn(".codex-install/fresh/stages/*/root", self.script)
        self.assertIn('fail "refusing root outside', self.script)

    def test_mounts_are_private_to_the_namespace(self):
        # A plain mount would modify the host mount table; the launcher must
        # enter a private mount namespace first.
        self.assertIn("exec unshare -m", self.script)
        self.assertIn("mount --make-rprivate /", self.script)
        # Essential trees are verified instead of silently missing.
        self.assertIn('$root/proc/self', self.script)
        self.assertIn('$root/dev/null', self.script)

    def test_identity_is_real_and_applied_inside_the_guest(self):
        # Android's chroot is toybox (no --userspec); the guest's own setpriv
        # performs the switch, so the guest passwd database is authoritative.
        self.assertIn("setpriv --reuid", self.script)
        # --userspec may only be mentioned as the reason it is not used.
        executable = "\n".join(line for line in self.script.splitlines()
                                if not line.lstrip().startswith("#"))
        self.assertNotIn("--userspec", executable)

    def test_script_parses_as_shell(self):
        # Let a real shell parser judge the script instead of counting braces,
        # which ${...} expansions would skew.
        import subprocess
        result = subprocess.run(["sh", "-n", str(LAUNCHER)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(0, result.returncode, result.stdout)


class BindTargetCleanupTest(unittest.TestCase):
    """Extra bind targets must not survive as foreign-owned directories.

    The keyring vault lives in no_backup/, bound at its own absolute path. That
    created root-owned directories inside the guest tree, and the installer's
    syncTree then refused to activate:
        Installer sync target is not an owned directory
    """

    def setUp(self):
        self.script = LAUNCHER.read_text(encoding="utf-8")

    def test_created_bind_targets_are_recorded(self):
        self.assertIn(".codex-chroot-created", self.script)

    def test_recorded_targets_are_pruned(self):
        self.assertIn('rmdir "$target"', self.script)
        # Parents created only to hold a bind target are pruned too.
        self.assertIn('rmdir "$parent"', self.script)


class GuestCleanupTest(unittest.TestCase):
    """The launcher must leave the guest tree as the app owns it.

    The installer walks the prepared root and refuses any entry owned by another
    uid; folders a root-privileged guest created would fail that check, and a
    still-attached bind mount would expose kernel-owned /proc entries to it.
    """

    def setUp(self):
        self.script = LAUNCHER.read_text(encoding="utf-8")

    def test_ownership_is_restored_before_exit(self):
        self.assertIn("restore_ownership", self.script)
        self.assertIn('chown -R "$uid:$uid"', self.script)
        # The call must come after the guest command, not just the definition.
        self.assertGreater(self.script.rindex("restore_ownership"),
                           self.script.index("timeout -k 5"))

    def test_namespace_mounts_are_detached(self):
        self.assertIn('umount "$root/$target"', self.script)


class ChrootChannelTest(unittest.TestCase):
    def setUp(self):
        self.java = CHANNEL.read_text(encoding="utf-8")

    def test_root_channel_switch_is_honoured(self):
        # Chroot must not become a side door to root: it needs the same explicit
        # capability the rest of the app requires.
        self.assertIn('CodexDeviceFeatures.enabled(context, "root")', self.java)

    def test_credential_travels_over_a_pipe_not_argv(self):
        # The keyring password is written to stdin and zeroed afterwards; it must
        # never be interpolated into the command line or the environment.
        self.assertIn("stdin.write(credential)", self.java)
        self.assertIn("java.util.Arrays.fill(credential", self.java)
        self.assertNotIn('"credential="', self.java)

    def test_guest_environment_and_binds_are_validated(self):
        self.assertIn("Invalid guest environment entry", self.java)
        self.assertIn("Invalid bind path", self.java)
        # A bind path must be absolute and free of separators that would let it
        # escape the list encoding.
        self.assertIn("path.contains(\";\")", self.java)


class SuResolutionTest(unittest.TestCase):
    """Chroot must resolve su exactly like the working root channel does.

    KernelSU serves su through a path an app process cannot stat, so a probe
    that returns null on failure silently disables chroot even though the app's
    own root channel works. The fallback must be the bare name, resolved by PATH
    inside the privileged call -- that is what CodexRootChannel already does.
    """

    def setUp(self):
        self.channel = CHANNEL.read_text(encoding="utf-8")
        self.root = (ROOT / "android/app/src/main/java/com/ai/codex/CodexRootChannel.java").read_text(encoding="utf-8")

    def test_available_falls_back_to_bare_su(self):
        self.assertIn('return "su";', self.channel)
        # A null return would disable the backend; it must not exist any more.
        self.assertNotIn("return null;\n    }\n\n    /**\n     * Materialise", self.channel)
        self.assertNotIn("no su available for chroot", self.channel)

    def test_candidates_match_the_root_channel(self):
        import re
        pattern = re.compile(r'"(/system/bin/su|/system/xbin/su|/sbin/su|/debug_ramdisk/su)"')
        self.assertEqual(set(pattern.findall(self.channel)), set(pattern.findall(self.root)))


class GuestEnvironmentValidationTest(unittest.TestCase):
    """The validator must not depend on regex escapes Java rejects.

    The previous pattern ended in a NUL escape, which java.util.regex refuses
    with "Unrecognized backslash escape sequence"; that exception escaped the
    launcher and aborted keyring preparation on every start.
    """

    def setUp(self):
        self.channel = CHANNEL.read_text(encoding="utf-8")

    def test_no_unsupported_regex_escapes(self):
        # A NUL character class inside a Java pattern string is the specific
        # mistake; assert the literal never appears in a matches() call.
        for line in self.channel.splitlines():
            if ".matches(" in line and "\\0" in line:
                self.fail("unsupported NUL escape in pattern: " + line.strip())

    def test_environment_entries_are_checked_without_regex(self):
        self.assertIn("isValidEnvironmentEntry", self.channel)
        self.assertIn("c == 0", self.channel)


class ChrootWiringTest(unittest.TestCase):
    def test_preparation_prefers_chroot_and_keeps_proot(self):
        text = PREPARATION.read_text(encoding="utf-8")
        self.assertIn("CodexChrootChannel.isAvailable(context)", text)
        # PRoot must remain the fallback so unrooted devices keep working.
        self.assertIn("SecretPipeProcess.run(process,credential,", text)
        # The activation timeout stays the widened bound.
        self.assertIn("KEYRING_PREPARATION_TIMEOUT_MS", text)


class SmokeTestBackendTest(unittest.TestCase):
    """The activation smoke test must use the same backend choice as keyring.

    It previously always ran through PRoot, so once chroot fixed keyring
    preparation the install still failed at "本机运行环境验证超时".
    """

    def test_smoke_prefers_chroot_and_keeps_proot(self):
        text = PREPARATION.parent.joinpath("PhoneRuntimeInstaller.java").read_text(encoding="utf-8")
        self.assertIn("CodexChrootChannel.isAvailable(context)", text)
        self.assertIn("smokeWithProot", text)
        self.assertIn("CODEX_RUNTIME_SMOKE", text)
        # The old assertion demanded a binary this payload does not ship.
        self.assertNotIn('text.contains("codex-cli")', text)


class RewriteQualificationTest(unittest.TestCase):
    """Rewriting the executor payload must refresh its pinned digests.

    codex-executor-qualification.json records the SHA-256 of the deployment and
    launch assets. Rewriting the application id changed those bytes but left the
    recorded digests stale, so the app refused to start the executor with
    "Native qualification digest mismatch".
    """

    def setUp(self):
        self.text = (ROOT / "tools/workstation/rewrite-application-id.py").read_text(encoding="utf-8")

    def test_qualification_asset_is_rewritten(self):
        self.assertIn("codex-executor-qualification.json", self.text)

    def test_pinned_digests_are_refreshed(self):
        for field in ("deploymentSha256", "sourceManifestSha256",
                      "evidenceSha256", "appLaunchBuildSha256"):
            self.assertIn(field, self.text)

    def test_manifest_entry_digests_are_refreshed(self):
        # The manifest lists every codex-executor/ source file with its digest;
        # the admission loop verifies each one, so a rewritten script must have
        # its entry refreshed before the manifest digest is recorded.
        self.assertIn("codex-executor-manifest.json", self.text)
        self.assertIn('entry["sha256"] = actual', self.text)

    def test_rewrite_is_idempotent(self):
        """Running the rewrite twice must not grow the id to ``...dev.dev``.

        The co-installed build rewrites once during ``recover`` and again after
        compiling the transport library (its digest lands in the deployment
        inventory). A plain substring replace turned the second pass into
        ``com.ai.codex.dev.dev`` and the build died with "Deployment packageName
        was not rewritten", so the rewrite must only match a whole id.
        """
        with tempfile.TemporaryDirectory() as directory:
            assets = Path(directory)
            script = ROOT / "tools" / "workstation" / "rewrite-application-id.py"
            module = importlib.util.spec_from_file_location("rewrite_app_id", script)
            loaded = importlib.util.module_from_spec(module)
            module.loader.exec_module(loaded)

            def write(relative, text):
                path = assets / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

            for relative in loaded.TEXT_ASSETS:
                write(relative, "package com.ai.codex\n# com.ai.codex/private\n")
            write("codex-executor-evidence.json", "{}")
            write("codex-executor-deployment.json", json.dumps({
                "packageName": "com.ai.codex",
                "pythonRuntime": {"path": "/data/user/0/com.ai.codex/files/python",
                                  "manifestAsset": "codex-python-runtime.json",
                                  "manifestSha256": ""},
                "nativeLibraries": {},
            }))
            write("codex-python-runtime.json", json.dumps({"runtimeHome": "/data/user/0/com.ai.codex/files"}))
            write("codex-executor-manifest.json", json.dumps([]))
            write("codex-executor-qualification.json", json.dumps({}))

            loaded.rewrite(assets, "com.ai.codex", "com.ai.codex.dev")
            deployment = json.loads((assets / "codex-executor-deployment.json").read_text())
            self.assertEqual(deployment["packageName"], "com.ai.codex.dev")

            # Second pass over already-rewritten assets: nothing left to change.
            self.assertEqual(loaded.rewrite(assets, "com.ai.codex", "com.ai.codex.dev"), [])
            deployment = json.loads((assets / "codex-executor-deployment.json").read_text())
            self.assertEqual(deployment["packageName"], "com.ai.codex.dev")
            for relative in loaded.TEXT_ASSETS:
                self.assertNotIn("com.ai.codex.dev.dev", (assets / relative).read_text())


class BuildTypeTest(unittest.TestCase):
    """The packaged native executor cannot run inside a debuggable app.

    Android starts debuggable apps without the zygote seccomp filter, and
    admission requires PR_GET_SECCOMP == 2. A debug APK therefore failed with
    "Application transport requires the exact non-root app identity and inherited
    seccomp 2". Verified on device: com.android.settings reported Seccomp 2 while
    the debug build reported 0.
    """

    def setUp(self):
        self.build = (ROOT / "android/app/build.gradle").read_text(encoding="utf-8")
        self.builder = (ROOT / "tools/ci/coinstalled-build.py").read_text(encoding="utf-8")

    def test_release_variant_exists_and_is_not_debuggable(self):
        self.assertIn("release {", self.build)
        self.assertIn("debuggable false", self.build)
        # It still has to be signed, or the APK cannot be installed.
        self.assertIn("signingConfig signingConfigs.debug", self.build)

    def test_target_sdk_is_a_build_input(self):
        # A targetSdk above the platform's API starts the process outside the
        # usual sandbox (Seccomp 0 instead of 2), which the executor refuses.
        self.assertIn("codexTargetSdk", self.build)
        self.assertIn("TARGET_SDK", self.builder)
        self.assertIn("codexTargetSdk=", self.builder)

    def test_coinstalled_build_assembles_release(self):
        self.assertIn("assembleRelease", self.builder)
        # assembleDebug may appear only for the :shizukuTransport module, which has
        # no release variant of its own; the application APK must be a release build.
        for line in self.builder.splitlines():
            if "assembleDebug" in line:
                self.assertIn(":shizukuTransport:", line, line.strip())

    def test_coinstalled_build_embeds_the_complete_environment(self):
        # The test artifact must be self-contained. Rootfs bytes are embedded
        # once; desktop and GNU payloads are recovered from that same image.
        self.assertIn("-PcodexEmbedPhoneImage=true", self.builder)
        self.assertIn("-PcodexPayloadsFromPhoneImage=true", self.builder)
        self.assertIn("codexDesktopClientAssets", self.builder)
        self.assertIn("codexGnuEngineAssets", self.builder)
        self.assertIn("payload-descriptors", self.builder)
        self.assertIn("APK does not embed the complete environment archive", self.builder)
        self.assertIn("Desktop payload is duplicated outside the embedded image", self.builder)
        self.assertIn("GNU payload is duplicated outside the embedded image", self.builder)
        self.assertIn('report["completeEnvironment"] = True', self.builder)
        self.assertNotIn("-PcodexEmbedPhoneImage=false", self.builder)


class SiblingProcessVisibilityTest(unittest.TestCase):
    """Android hides same-UID siblings, so the executor cannot pin their identity.

    Android mounts /proc with hidepid=invisible on this device, and
    proc_pid_permission() only lets a sibling be read when the *target* is
    dumpable. Zygote clears dumpable for ordinary application processes, so
    :runtime could not read the main process's /proc/<pid>/stat. Every launch
    therefore failed with
      java.nio.file.NoSuchFileException: /proc/<pid>/stat
      -> qualified_native_deployment_unavailable
    Measured: root and the u:r:ksu:s0 domain could read it, the app's own
    untrusted_app domain could not, while reading its own /proc/self/stat or a
    child it had just forked worked. This build restores the flag per process.

    The weakening must stay narrowly scoped and documented, and the executor's
    other admission conditions must remain untouched.
    """

    def setUp(self):
        self.c = (ROOT / "tools" / "executor" / "shizuku-service" / "transport"
                  / "src" / "main" / "cpp" / "app-spawn.c").read_text(encoding="utf-8")
        self.java = (ROOT / "tools" / "executor" / "shizuku-service" / "transport"
                     / "src" / "main" / "java" / "com" / "ai" / "codex" / "shizukuexec"
                     / "SiblingProcessVisibility.java").read_text(encoding="utf-8")

    def test_only_the_dumpable_flag_is_restored(self):
        self.assertIn("AppNativeSpawn_makeSiblingVisible", self.c)
        self.assertIn("prctl(PR_SET_DUMPABLE, 1, 0, 0, 0)", self.c)
        # The result is read back from the kernel instead of assumed.
        self.assertIn("prctl(PR_GET_DUMPABLE, 0, 0, 0, 0)", self.c)

    def test_admission_conditions_are_not_relaxed(self):
        # Restoring visibility must not become a way to skip identity checks.
        for condition in ("real != application_uid", "effective != real", "saved != real",
                          "greal != application_uid", "PR_GET_NO_NEW_PRIVS"):
            self.assertIn(condition, self.c)
        self.assertIn("capabilities[i].effective", self.c)

    def test_weakening_is_documented_and_bounded(self):
        self.assertIn("COM_AI_CODEX_ALLOW_SIBLING_PROC_POPULATION", self.c)
        self.assertIn("must not be presented as equivalent", self.c)
        # Only the digest-verified installed library is loaded.
        self.assertIn("InstalledLibrary.verify", self.java)
        self.assertIn("libcodex_app_transport.so", self.java)

    def test_every_process_restores_it_for_itself(self):
        # dumpable is a property of the target, so :runtime cannot do it for the
        # main process; the Application subclass runs in both processes.
        application = (ROOT / "android" / "app" / "src" / "main" / "java" / "com"
                       / "ai" / "codex" / "CodexApplication.java").read_text(encoding="utf-8")
        manifest = (ROOT / "android" / "app" / "src" / "main"
                    / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn("SiblingProcessVisibility.restore", application)
        self.assertIn('android:name=".CodexApplication"', manifest)


class SeccompToleranceTest(unittest.TestCase):
    """Admission accepts a KernelSU-unfiltered sandbox, and only that.

    KernelSU strips the zygote seccomp filter from authorised applications so that
    privilege escalation can work, and admission required PR_GET_SECCOMP == 2.
    Measured on the target device: com.tencent.mm (not authorised) reported 2, while
    com.ai.codex.dev, app.operit and com.droidspaces.app (all authorised) reported 0.
    The guest runtime needs the same authorisation, so the two requirements are
    mutually exclusive.

    This build accepts 0 as well, and nothing else: every identity, gid, NNP and
    capability condition is still enforced.
    """

    def setUp(self):
        self.c = (ROOT / "tools/executor/shizuku-service/transport/src/main/cpp"
                  / "app-spawn.c").read_text(encoding="utf-8")

    def test_seccomp_accepts_filtered_and_unfiltered(self):
        self.assertIn("tolerated_seccomp", self.c)
        self.assertIn("mode == 2 || mode == 0", self.c)
        # Anything other than 0 or 2 must still be rejected.
        self.assertNotIn("prctl(PR_GET_SECCOMP, 0, 0, 0, 0) == 0", self.c)

    def test_other_admission_conditions_are_unchanged(self):
        for condition in ("real != application_uid", "effective != real", "saved != real",
                          "greal != application_uid", "PR_GET_NO_NEW_PRIVS"):
            self.assertIn(condition, self.c)
        self.assertIn("capabilities[i].effective", self.c)

    def test_weakening_is_documented(self):
        self.assertIn("COM_AI_CODEX_ALLOW_UNFILTERED_SECCOMP", self.c)
        # The comment must state that this is a deliberate deviation.
        self.assertIn("must not be presented as equivalent", self.c)


class AppTransportSourceBuildTest(unittest.TestCase):
    """The app transport must be compiled here, not reused from a published APK."""

    def setUp(self):
        self.cmake = (ROOT / "tools/executor/shizuku-service/transport/src/main/cpp"
                      / "CMakeLists.txt").read_text(encoding="utf-8")
        self.gradle = (ROOT / "tools/executor/shizuku-service/transport/build.gradle").read_text(encoding="utf-8")
        self.builder = (ROOT / "tools/ci/coinstalled-build.py").read_text(encoding="utf-8")

    def test_option_is_enabled(self):
        self.assertIn("CODEX_BUILD_APP_TRANSPORT", self.cmake)
        self.assertIn("CODEX_BUILD_APP_TRANSPORT=ON", self.gradle)

    def test_published_copy_is_not_reused(self):
        # Both libraries are compiled here: the transport carries the admission
        # policy, the bootstrap carries the installed application id. Reusing the
        # published bytes of either would point at com.ai.codex again.
        self.assertIn('if name in ("libcodex_app_transport.so", "libcodex_app_bootstrap.so")',
                      self.builder)

    def test_bootstrap_is_rebuilt_with_the_build_package_id(self):
        """A co-installed bootstrap must accept its own private data root.

        native-bootstrap.c compared argv[3] against the literal
        "/data/user/0/com.ai.codex", so a co-installed build died at
        stage=native_inventory with NativeAdmissionError "arguments" before Python
        started. The data root is now a build input.
        """
        source = (ROOT / "tools" / "executor" / "runas-runtime"
                  / "native-bootstrap.c").read_text(encoding="utf-8")
        builder = (ROOT / "tools" / "executor" / "runas-runtime"
                   / "build-bootstrap-windows.py").read_text(encoding="utf-8")
        self.assertIn("CODEX_PACKAGE_ID", source)
        self.assertIn('strcmp(argv[3], DATA)', source)
        self.assertIn("DATA_VIEW", source)
        self.assertIn("--package-id", builder)
        self.assertIn("build_bootstrap", self.builder)
        self.assertIn("openssl_prefix", self.builder)

    def test_bootstrap_toleration_is_narrow_and_documented(self):
        source = (ROOT / "tools" / "executor" / "runas-runtime"
                  / "native-bootstrap.c").read_text(encoding="utf-8")
        # KernelSU strips the filter, so the application origin accepts 0 or 2.
        self.assertIn("tolerated_inherited_seccomp", source)
        self.assertIn("expected == 2 && mode == 0", source)
        self.assertIn("COM_AI_CODEX_ALLOW_UNFILTERED_SECCOMP", source)
        self.assertIn("must not be presented as equivalent", source)

    def test_python_bootstrap_derives_private_paths_from_the_package_id(self):
        """The Python entry must not pin the upstream application id either.

        codex_native_bootstrap.py hard-coded DATA = /data/user/0/com.ai.codex and
        required config["packageName"] == "com.ai.codex", and
        codex_app_bootstrap.py hard-coded the /data/data spelling. A co-installed
        build therefore raised ValueError inside Python and exited 1, which Java
        reports as transportFailed with waitStatus 256 -- after admission had
        already succeeded.
        """
        assets = ROOT / "tools" / "executor" / "shizuku-service" / "transport" / "src" / "main" / "assets" / "codex-executor"
        native = (assets / "codex_native_bootstrap.py").read_text(encoding="utf-8")
        app = (assets / "codex_app_bootstrap.py").read_text(encoding="utf-8")
        # Paths come from one verified id, and are rebound once the asset is accepted.
        self.assertIn("DEFAULT_PACKAGE", native)
        self.assertIn("def private_paths(package)", native)
        self.assertIn("def bind_private_paths(package)", native)
        self.assertIn("bind_private_paths(package)", native)
        self.assertIn('runtime["path"] != expected_runtime.as_posix()', native)
        # No literal may remain outside the documented default and the comments.
        for line in native.splitlines():
            if "com.ai.codex" in line and not line.strip().startswith("#"):
                self.assertIn("DEFAULT_PACKAGE", line, line.strip())
        self.assertIn('application_view = "/data/data/" + canonical.name', app)
        self.assertNotIn('"/data/data/com.ai.codex"', app)

    def test_native_progress_never_shares_the_lifecycle_pipe(self):
        """Diagnostic progress must not pollute the strict fd 2 lifecycle stream.

        The C spawn maps the report pipe to fd 2, and codex_shizuku_bootstrap.report()
        writes only compact JSON frames there. The native bootstrap previously printed
        plain progress text to stderr, so its first progress line made Java reject the
        stream as transportFailed before a setup diagnostic could be emitted.
        """
        assets = ROOT / "tools" / "executor" / "shizuku-service" / "transport" / "src" / "main" / "assets" / "codex-executor"
        native = (assets / "codex_native_bootstrap.py").read_text(encoding="utf-8")
        progress = native.split("    def progress(message):\n", 1)[1].split("\n    stage = ", 1)[0]
        self.assertNotIn("sys.stderr", progress)
        self.assertNotIn("print(", progress)
        self.assertIn("native-bootstrap-progress.txt", progress)
        self.assertIn('os.write(2, encoded)', (assets / "codex_shizuku_bootstrap.py").read_text(encoding="utf-8"))
        # The recovery scanner runs on the same fd 2 stream after setup. Its
        # old progress prints also became malformed lifecycle frames.
        recovery = (ROOT / "tools" / "executor" / "native_session_recovery.py").read_text(encoding="utf-8")
        self.assertNotIn("codex-quiescence: scanning", recovery)
        self.assertNotIn("codex-quiescence: scanned", recovery)

    def test_chroot_keeps_chromium_sandbox_flags(self):
        """Real chroot still needs the Android Chromium compatibility switches.

        The Chromium Linux sandbox has no usable SUID/user-namespace setup in
        the Android guest. Run83 removed --no-sandbox and the client died with
        SIGTRAP (exit 133) before creating a window. Android app isolation is
        a separate boundary; the graphical client must keep these flags.
        """
        session = (ROOT / "runtime/guest/codex-session.sh").read_text(encoding="utf-8")
        block = session.split("client_compat_args=()", 1)[1].split("# The chroot guest", 1)[0]
        self.assertIn("--no-sandbox --no-zygote --enable-logging=stderr", block)
        self.assertNotIn('CODEX_CHROOT:-0}', block)

    def test_python_seccomp_check_matches_the_c_toleration(self):
        assets = ROOT / "tools" / "executor" / "shizuku-service" / "transport" / "src" / "main" / "assets" / "codex-executor"
        native = (assets / "codex_native_bootstrap.py").read_text(encoding="utf-8")
        self.assertIn("tolerated = (seccomp, 0) if seccomp == 2 else (seccomp,)", native)
        self.assertIn("COM_AI_CODEX_ALLOW_UNFILTERED_SECCOMP", native)

    def test_transport_digest_comes_from_the_produced_apk(self):
        """The inventory must describe the packaged bytes, not a separate build.

        A Gradle library's debug and release variants do not produce identical
        bytes, so a digest read from ``:shizukuTransport:assembleDebug`` never
        matched what ``assembleRelease`` packaged. Admission then rejected the
        installed APK with "Packaged native library digest mismatch". The digest
        is now read back out of the produced APK itself.
        """
        self.assertIn("record_transport_digest_from_apk", self.builder)
        self.assertNotIn("sync_transport_digest", self.builder)
        # Packaging happens first, then the digest is corrected and it repackages.
        self.assertIn("hashlib.sha256(archive.read(member)).hexdigest()", self.builder)
        # verify() refuses to publish an APK whose library disagrees with it.
        self.assertIn("does not match the deployment inventory", self.builder)


class FullEnvironmentExtractionTest(unittest.TestCase):
    """A full APK must embed one image, not duplicate its payload files."""

    def test_extract_payload_stages_image_and_descriptors_only(self):
        import hashlib
        import importlib.util
        import io
        import tarfile
        import zipfile

        spec = importlib.util.spec_from_file_location(
            "coinstalled_build_full", ROOT / "tools/ci/coinstalled-build.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        payload = {name: b"x" for name in module.RUNTIME_LIBS}
        payload.update({name: b"x" for name in module.TRANSPORT_LIBS})
        deployment_name = "codex-executor-deployment.json"
        deployment = {"nativeLibraries": {}, "pythonRuntime": {"path": ""}}
        release = {
            "format": "codex.phone-image.v1",
            "archive": "codex-phone-rootfs.tar.gz",
            "accountIncluded": False,
            "keyringIncluded": False,
            "spec": {"compressedBytes": 1, "sha256": "00" * 32},
            "clientPayload": {},
            "enginePayload": {},
        }
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            original = (module.PAYLOAD, module.WORK)
            module.PAYLOAD = temporary / "payload"
            module.WORK = temporary / "work"
            try:
                archive_path = temporary / "full.apk"
                with zipfile.ZipFile(archive_path, "w") as archive:
                    for name, value in payload.items():
                        archive.writestr("lib/arm64-v8a/" + name, value)
                    archive.writestr("lib/arm64-v8a/libXlorie.so", b"x")
                    archive.writestr("assets/" + deployment_name, json.dumps(deployment))
                    archive.writestr("assets/codex-executor-manifest.json", "[]")
                    archive.writestr("assets/codex-executor-qualification.json", "{}")
                    archive.writestr("assets/codex-executor-evidence.json", "{}")
                    archive.writestr("assets/phone-runtime/release.json", json.dumps(release))
                    archive.writestr("assets/phone-runtime/inventory.json", "{}")
                    rootfs = io.BytesIO()
                    with tarfile.open(fileobj=rootfs, mode="w:gz") as image:
                        info = tarfile.TarInfo("./opt/codex-gpu/mesa-26.2.2-codex5/lib/libvulkan_freedreno.so")
                        body = b"gpu"
                        info.size = len(body)
                        image.addfile(info, io.BytesIO(body))
                        info = tarfile.TarInfo("./usr/local/libexec/codex/codex-native")
                        info.size = 6
                        image.addfile(info, io.BytesIO(b"native"))
                    archive.writestr("assets/phone-runtime/codex-phone-rootfs.tgz", rootfs.getvalue())
                    archive.writestr("assets/desktop-client/manifest.json", "{}")
                    archive.writestr("assets/desktop-client/client.tgz", b"desktop")
                    engine_manifest = {"schema": "codex.gnu-engine.payload.v1", "files": [
                        {"name": "codex-native", "bytes": 6,
                         "sha256": hashlib.sha256(b"native").hexdigest()},
                    ]}
                    archive.writestr("assets/gnu-engine/manifest.json", json.dumps(engine_manifest))
                module.extract_payload(archive_path)
                staged = module.PAYLOAD
                self.assertTrue((staged / "phone-image/phone-runtime/codex-phone-rootfs.tar.gz").is_file())
                self.assertTrue((staged / "payload-descriptors/desktop-client/manifest.json").is_file())
                self.assertTrue((staged / "payload-descriptors/gnu-engine/manifest.json").is_file())
                self.assertFalse((staged / "executor-assets/desktop-client/client.tgz").exists())
                self.assertFalse((staged / "executor-assets/gnu-engine/codex-native").exists())
                self.assertTrue((staged / "gnu-engine-assets/manifest.json").is_file())
                self.assertTrue((staged / "gnu-engine-assets/codex-native").is_file())
                self.assertTrue((staged / "payload-descriptors/gpu.tar.gz").is_file())
                self.assertIn("gpuSha256", json.loads((module.WORK / "state.json").read_text()))
            finally:
                module.PAYLOAD, module.WORK = original



class LocalToolsAssetBoundTest(unittest.TestCase):
    """CodexLocalTools must install every reviewed asset without exceeding its bound.

    Regression for Run112: install-workspace-provider.py grew to 82,897 bytes
    while writeAsset still refused anything above 65,536 bytes, throwing
    "Codex tool asset is too large" on every workspace launch.
    """

    def test_write_asset_bound_covers_installed_assets(self):
        java = (ROOT / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        method = java[java.index("private static void writeAsset("):java.index("private static void write(")]
        limit_match = re.search(r"bytes\.size\(\)\s*\+\s*count\s*>\s*([0-9_]+)", method)
        if limit_match:
            limit = int(limit_match.group(1).replace("_", ""))
        else:
            constant_match = re.search(r"MAX_TOOL_ASSET_BYTES\s*=\s*([0-9_]+)(?:\s*\*\s*([0-9_]+))?", java)
            self.assertIsNotNone(constant_match, "writeAsset bound must be an explicit byte constant")
            limit = int(constant_match.group(1).replace("_", ""))
            if constant_match.group(2):
                limit *= int(constant_match.group(2).replace("_", ""))
        # Keep a defensive ceiling (256 KiB), well above provider scripts.
        self.assertLessEqual(limit, 256 * 1024)

        # Map Gradle syncCodexToolsAssets sources to their asset paths.
        sources = {
            "codex-tools/codex_tools.py": "tools/runtime/codex_tools.py",
            "codex-tools/proot_compat.py": "tools/runtime/proot_compat.py",
            "codex-tools/phone_relay.py": "plugins/codex-android/scripts/phone_relay.py",
            "codex-tools/codex_agent_context.py": "tools/context/codex_agent_context.py",
            "codex-tools/codex-workspace-provider.cjs": "tools/runtime/codex-workspace-provider.cjs",
            "codex-tools/install-workspace-provider.py": "tools/runtime/install-workspace-provider.py",
            "codex-tools/codex_phone_profile.py": "tools/runtime/codex_phone_profile.py",
            "codex-tools/install_phone_mcp.py": "tools/runtime/install_phone_mcp.py",
            "codex-tools/codex_native_dialogs.py": "tools/runtime/codex_native_dialogs.py",
            "codex-tools/codex-phone-dialogs.css": "tools/runtime/codex-phone-dialogs.css",
            "codex-tools/codex_ime.py": "runtime/guest/codex_ime.py",
            "codex-tools/keyboard-focus.js": "runtime/guest/keyboard-focus.js",
            "codex-tools/codex_foldable.py": "runtime/guest/codex_foldable.py",
            "codex-tools/foldable-layout.js": "runtime/guest/foldable-layout.js",
            "codex-tools/codex-file-picker.cjs": "tools/runtime/codex-file-picker.cjs",
            "codex-tools/codex-graphics.sh": "runtime/guest/codex-graphics.sh",
            "codex-tools/codex-software-probe.py": "runtime/guest/codex-software-probe.py",
            "codex-tools/codex-session.sh": "runtime/guest/codex-session.sh",
            "codex-tools/workspace-node-check.cjs": "tools/runtime/workspace-node-check.cjs",
            "codex-tools/workspace-python-check.py": "tools/runtime/workspace-python-check.py",
            "codex-tools/workspace-render-check.py": "tools/runtime/workspace-render-check.py",
        }
        # Also verify every literal asset passed to writeAsset is covered.
        write_calls = re.findall(r'writeAsset\([^;]+\);', java)
        for asset in set(re.findall(r'"((?:codex-tools|codex-android)/[A-Za-z0-9_.-]+)"', " ".join(write_calls))):
            self.assertIn(asset, sources, f"Unmapped literal asset in CodexLocalTools: {asset}")
        for asset, relative in sources.items():
            source = ROOT / relative
            self.assertTrue(source.is_file(), f"Missing asset source for {asset}: {source}")
            size = source.stat().st_size
            self.assertLessEqual(size, limit, f"{asset} is {size} bytes, exceeding writeAsset limit {limit}")


if __name__ == "__main__":
    unittest.main()


class ChrootUpstreamContractParityTest(unittest.TestCase):
    """Chroot desktop session must carry the upstream storage/picker/display contracts.

    Keeps the Debian chroot execution backend (no Termux backend, no PRoot for
    the desktop session), while restoring the mounts and host helpers that the
    upstream desktop integration expects.
    """

    def setUp(self):
        self.service = (ROOT / "android/app/src/main/java/com/termux/x11/CodexRuntimeService.java").read_text(encoding="utf-8")
        self.display = (ROOT / "android/app/src/main/java/com/termux/x11/CodexDisplayActivity.java").read_text(encoding="utf-8")
        self.local_tools = (ROOT / "android/app/src/main/java/com/ai/codex/CodexLocalTools.java").read_text(encoding="utf-8")
        self.gradle = (ROOT / "android/app/build.gradle").read_text(encoding="utf-8")
        self.manifest = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
        self.session = (ROOT / "runtime/guest/codex-session.sh").read_text(encoding="utf-8")

    def test_chroot_binds_storage_and_sdcard_and_exports_shared_storage(self):
        chroot_block = self.service[self.service.index("if (useChroot) {"):self.service.index("} else {\n                    started = builder.start();")]
        self.assertIn("isExternalStorageManager()", chroot_block)
        self.assertIn('/storage:/storage', chroot_block)
        self.assertIn(':/sdcard"', chroot_block)
        self.assertIn("CODEX_TERMUX_SHARED_STORAGE=", chroot_block)

    def test_chroot_mounts_display_layout_and_passes_picker_contract(self):
        chroot_block = self.service[self.service.index("if (useChroot) {"):self.service.index("} else {\n                    started = builder.start();")]
        self.assertIn("CodexFoldableLayout.initialize", chroot_block)
        self.assertIn(':/run/codex-display"', chroot_block)
        self.assertIn('CODEX_DISPLAY_STATE=/run/codex-display/layout.json', chroot_block)
        self.assertIn('CODEX_PICKER_DIR=/tmp/picker-', chroot_block)
        self.assertIn('CODEX_PICKER_ROOTS=', chroot_block)

    def test_picker_channel_and_manifest_and_broadcast_wired(self):
        self.assertIn('putExtra("pickerSession", sessionToken)', self.service)
        self.assertIn("PickerHost", self.display)
        self.assertIn("onActivityResult", self.display)
        self.assertIn('.picker.NativePickerActivity', self.manifest)
        picker_host = ROOT / "android/app/src/main/java/com/ai/codex/picker/PickerHost.java"
        self.assertTrue(picker_host.is_file(), "Upstream native picker package must be present")

    def test_picker_and_foldable_assets_packaged_and_installed(self):
        self.assertIn("codex-file-picker.cjs", self.gradle)
        self.assertIn("codex_foldable.py", self.gradle)
        self.assertIn("foldable-layout.js", self.gradle)
        self.assertIn('"codex-tools/codex-file-picker.cjs"', self.local_tools)
        self.assertIn('"codex-tools/codex_foldable.py"', self.local_tools)
        self.assertIn('"codex-tools/foldable-layout.js"', self.local_tools)
        self.assertTrue((ROOT / "tools/runtime/codex-file-picker.cjs").is_file())
        self.assertTrue((ROOT / "runtime/guest/codex_foldable.py").is_file())
        self.assertTrue((ROOT / "runtime/guest/foldable-layout.js").is_file())

    def test_foldable_layout_published_and_read_by_session_and_ime(self):
        activity = (ROOT / "android/app/src/main/java/com/ai/codex/CodexActivity.java").read_text(encoding="utf-8")
        self.assertIn("CodexFoldableLayout.publish", activity)
        self.assertIn("codex_foldable.py --enabled", self.session)
        ime = (ROOT / "runtime/guest/codex_ime.py").read_text(encoding="utf-8")
        self.assertIn("foldable-layout.js", ime)

    def test_keeps_debian_chroot_backend_without_termux_backend(self):
        chroot_block = self.service[self.service.index("if (useChroot) {"):self.service.index("} else {\n                    started = builder.start();")]
        self.assertIn("CODEX_CLI_PATH=/usr/local/bin/codex-native", self.service)
        self.assertNotIn("CODEX_TERMUX=1", chroot_block)
        self.assertNotIn("CODEX_TERMUX_SOCKET", chroot_block)
