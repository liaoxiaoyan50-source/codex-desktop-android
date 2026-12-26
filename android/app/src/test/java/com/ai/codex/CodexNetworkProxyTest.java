package com.ai.codex;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import org.junit.Test;

import static org.junit.Assert.*;

public final class CodexNetworkProxyTest {
    @Test public void acceptsOnlyExplicitCodexOrigins() {
        // The proxy exists only for Codex networking, not as a general-purpose
        // Android proxy for any process that discovers the loopback port.
        assertTrue(CodexNetworkProxy.isAllowedTarget("openai.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("api.openai.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("chatgpt.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("ab.chatgpt.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("chat.openai.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("persistent.oaistatic.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("statsig.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("statsig.anthropic.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("github.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("featuregates.org", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("registry.npmjs.org", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("pypi.org", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("files.pythonhosted.org", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("example.com", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("api.openai.com.evil.test", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("openai.com", 80));
        assertFalse(CodexNetworkProxy.isAllowedTarget("localhost", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("127.0.0.1", 443));
    }

    @Test public void parsesConnectAuthorityWithoutFollowingAmbiguousSyntax() {
        assertEquals("api.openai.com:443", CodexNetworkProxy.parseConnectAuthority(
                "api.openai.com:443"));
        assertEquals("[::1]:443", CodexNetworkProxy.parseConnectAuthority("[::1]:443"));
        for (String value : new String[] {null, "", "api.openai.com", "api.openai.com:443/path",
                "api.openai.com:443 ", "api.openai.com:0443", "api.openai.com:65536",
                "api.openai.com:443:1", "user@api.openai.com:443", "api.openai.com:"}) {
            try {
                CodexNetworkProxy.parseConnectAuthority(value);
                fail("invalid authority accepted: " + value);
            } catch (IllegalArgumentException expected) {
                assertFalse(expected.getMessage() == null ? "" : expected.getMessage().contains("openai"));
            }
        }
    }

    @Test public void loopbackConnectIsAdmittedWithoutBrowserAuthentication() throws Exception {
        // Chromium on this Linux build closes the transfer after the first
        // bare 407; it never starts Electron's login flow. Loopback is the
        // trust boundary (the endpoint is ephemeral and binds 127.0.0.1 only).
        FakeSocket client = new FakeSocket(
                "CONNECT api.openai.com:443 HTTP/1.1\r\nHost: api.openai.com:443\r\n\r\n");
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> null);
        String response = client.output.toString(StandardCharsets.US_ASCII.name());
        assertTrue(response.startsWith("HTTP/1.1 502 "));
        assertFalse(response.contains("407"));
    }

    @Test public void rejectsNonConnectMethodsWithoutOpeningAnUpstream() throws Exception {
        FakeSocket client = new FakeSocket(
                "GET /wham/usage HTTP/1.1\r\nHost: api.openai.com\r\n"
                        + "Proxy-Authorization: Bearer the-secret\r\n\r\n");
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            fail("non-CONNECT request reached the network");
            return null;
        });
        String response = client.output.toString(StandardCharsets.US_ASCII.name());
        assertTrue(response.startsWith("HTTP/1.1 405 "));
    }

    private static final class FakeSocket extends Socket {
        private final ByteArrayInputStream input;
        final ByteArrayOutputStream output = new ByteArrayOutputStream();
        FakeSocket(String request) {
            input = new ByteArrayInputStream(request.getBytes(StandardCharsets.US_ASCII));
        }
        @Override public java.io.InputStream getInputStream() { return input; }
        @Override public java.io.OutputStream getOutputStream() { return output; }
        @Override public synchronized void close() {}
    }
}
