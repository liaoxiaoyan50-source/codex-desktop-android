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
        # Keep the endpoint out of the Linux/GNOME proxy parser, whose
        # credentials are ignored (Chromium bug 16709), and let Electron's
        # login handler answer the proxy challenge.
        self.assertIn('--proxy-bypass-list="<-loopback>"', self.session)
        self.assertIn('https_proxy="$proxy_env" http_proxy="$proxy_env"', self.session)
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

    def test_java_proxy_refuses_before_connecting(self):
        java = JAVA.read_text(encoding="utf-8")
        self.assertIn("isAllowedTarget", java)
        self.assertIn("MessageDigest.isEqual", java)
        self.assertIn("Proxy-Authenticate: Basic", java)
        self.assertIn('"127.0.0.1"', java)
        self.assertIn("parseConnectAuthority", java)
        # The upstream connector must be reached only after method, auth and
        # target admission.
        auth = java.index("MessageDigest.isEqual")
        method = java.index('request[0].equals("CONNECT")')
        target = java.index("isAllowedTarget(host, port)")
        connect = java.index("connector.connect(host, port)")
        self.assertLess(auth, method)
        self.assertLess(method, target)
        self.assertLess(target, connect)


if __name__ == "__main__":
    unittest.main()
