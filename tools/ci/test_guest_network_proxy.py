"""Guard the chroot-only Codex network bridge in the guest session."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SESSION = ROOT / "runtime/guest/codex-session.sh"
JAVA = ROOT / "android/app/src/main/java/com/ai/codex/CodexNetworkProxy.java"


class GuestNetworkProxyTest(unittest.TestCase):
    def setUp(self):
        self.session = SESSION.read_text(encoding="utf-8")

    def test_proxy_is_opt_in_and_loopback_only(self):
        # The desktop launcher must not invoke an unconfigured direct-network
        # path. A missing proxy is a visible failure, not an implicit fallback.
        self.assertIn('CODEX_NETWORK_PROXY', self.session)
        self.assertIn('--proxy-server="http://${CODEX_NETWORK_PROXY}"', self.session)
        self.assertIn('proxy_env="http://codex:${CODEX_NETWORK_PROXY_TOKEN}@${CODEX_NETWORK_PROXY}"', self.session)
        self.assertIn('NO_PROXY', self.session)
        self.assertIn('127.0.0.1', self.session)
        # Chromium keeps using the loopback endpoint, which now admits public
        # Internet destinations while refusing private, loopback, link-local,
        # multicast and single-label targets. Native HTTP clients keep the
        # authenticated proxy env.
        self.assertIn('https_proxy="$proxy_env" http_proxy="$proxy_env"', self.session)
        self.assertIn('--proxy-bypass-list="<-loopback>"', self.session)
        # PRoot remains a supported no-root fallback: absence of the proxy must
        # not turn into a mandatory token check there.
        self.assertIn('if [[ -n "${CODEX_NETWORK_PROXY:-}" ]]; then', self.session)

    def test_proxy_token_is_not_written_to_argv_or_logs(self):
        executable = "\n".join(line for line in self.session.splitlines()
                                if not line.lstrip().startswith("#"))
        self.assertNotIn('CODEX_NETWORK_PROXY_TOKEN=', executable)
        self.assertIn('CODEX_NETWORK_PROXY_TOKEN', executable)

    def test_proxy_is_released_with_the_session(self):
        service = (ROOT / "android/app/src/main/java/com/termux/x11/CodexRuntimeService.java").read_text(encoding="utf-8")
        self.assertIn("activeProxy = com.ai.codex.CodexNetworkProxy.start();", service)
        self.assertIn('network-proxy-status.json', service)
        self.assertIn("if (activeProxy != null) activeProxy.close();", service)
        self.assertIn('guestEnv.add("CODEX_NETWORK_PROXY=" + activeProxy.proxyUrl());',
                      service)
        self.assertIn('guestEnv.add("CODEX_NETWORK_PROXY_TOKEN=" + activeProxy.token());',
                      service)
        self.assertIn('guestEnv.add("CODEX_CHROOT=1");', service)
        self.assertIn('--no-sandbox --no-zygote --enable-logging=stderr', self.session)

    def test_provider_accepts_a_coinstalled_app_id_but_checks_the_descriptor(self):
        provider = (ROOT / "tools/runtime/codex-workspace-provider.cjs").read_text(encoding="utf-8")
        # The allowed location is an application-id shape, not the upstream
        # package name. The descriptor must still bind that exact directory.
        self.assertIn(r"\/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\/files\/codex-tools$", provider)
        self.assertNotIn(r"com\.ai\.codex\/files\/codex-tools$", provider)
        self.assertIn("path.resolve(config.filesDir, 'codex-tools')", provider)

    def test_native_executor_exposes_android_workspace_tools(self):
        bootstrap = (ROOT / "tools/executor/shizuku-service/transport/src/main/assets/codex-executor/codex_native_bootstrap.py").read_text(encoding="utf-8")
        # The native shell must publish the app-private launcher directory and
        # the workspace entry points it actually owns. Run89 device feedback
        # showed the agent only saw the Bionic Python and /system/bin.
        self.assertIn('files/codex-tools/bin', bootstrap)
        self.assertIn('workspace-python3', bootstrap)
        self.assertIn('workspace-node', bootstrap)

    def test_tool_launcher_derives_the_installed_application_id(self):
        launcher = (ROOT / "tools/runtime/codex-tools-launcher.c").read_text(encoding="utf-8")
        # A co-installed build owns a different private data directory, so the
        # launcher cannot hardcode the upstream package name.
        self.assertNotIn('com.ai.codex/files/codex-tools/codex_tools.py', launcher)
        self.assertIn('installed_package', launcher)
        self.assertIn('/lib/arm64/', launcher)

    def test_local_tools_accept_the_coinstalled_application_id(self):
        tools = (ROOT / "tools/runtime/codex_tools.py").read_text(encoding="utf-8")
        self.assertNotIn(r"/data/(?:data|user/[0-9]+)/com\.ai\.codex/files", tools)
        self.assertIn('packageName', tools)

    def test_proxy_allows_npm_and_pypi_package_origins(self):
        java = JAVA.read_text(encoding="utf-8")
        for origin in ('"registry.npmjs.org"', '"pypi.org"', '"files.pythonhosted.org"'):
            self.assertIn(origin, java)
        test = (ROOT / "android/app/src/test/java/com/ai/codex/CodexNetworkProxyTest.java").read_text(encoding="utf-8")
        for origin in ('"registry.npmjs.org"', '"pypi.org"', '"files.pythonhosted.org"'):
            self.assertIn(origin, test)

    def test_java_proxy_refuses_before_connecting(self):
        java = JAVA.read_text(encoding="utf-8")
        self.assertIn("isAllowedTarget", java)
        self.assertIn('"127.0.0.1"', java)
        self.assertIn("parseConnectAuthority", java)
        # The upstream connector must be reached only after method and target
        # admission. Loopback is the client boundary; public-destination
        # admission is still mandatory before any outbound connection.
        method = java.index('request[0].equals("CONNECT")')
        target = java.index("isAllowedTarget(host, port)")
        connect = java.index("connector.connect(host, port)")
        self.assertLess(method, target)
        self.assertLess(target, connect)


    def test_proxy_status_and_self_check_are_exported(self):
        service = (ROOT / "android/app/src/main/java/com/termux/x11/CodexRuntimeService.java").read_text(encoding="utf-8")
        self.assertIn("activeProxy.publishStatusTo(", service)
        export = (ROOT / "android/app/src/main/java/com/ai/codex/CodexLogExport.java").read_text(encoding="utf-8")
        self.assertIn('"network-proxy-status.json"', export)
        java = JAVA.read_text(encoding="utf-8")
        self.assertIn("selfCheckStarted.compareAndSet(false, true)", java)
        self.assertIn("new java.net.Proxy(java.net.Proxy.Type.HTTP", java)


if __name__ == "__main__":
    unittest.main()
