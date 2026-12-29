package com.ai.codex;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import org.junit.Test;

import static org.junit.Assert.*;

public final class CodexNetworkProxyTest {
    @Test public void acceptsPublicInternetAndRefusesPrivateOrLoopbackTargets() {
        // The endpoint serves the in-app browser, so any public host is
        // admissible on its normal port. It must never become a pivot into the
        // phone's own network, so private, loopback, link-local, multicast and
        // single-label names stay refused.
        assertTrue(CodexNetworkProxy.isAllowedTarget("example.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("example.com", 80));
        assertTrue(CodexNetworkProxy.isAllowedTarget("openai.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("api.openai.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("chatgpt.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("statsig.anthropic.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("github.com", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("registry.npmjs.org", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("pypi.org", 443));
        assertTrue(CodexNetworkProxy.isAllowedTarget("files.pythonhosted.org", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("localhost", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("127.0.0.1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("10.0.0.1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("172.16.0.1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("192.168.1.1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("169.254.169.254", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("100.64.0.1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("::1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("fe80::1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("fc00::1", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("intranet", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("printer.local", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("box.internal", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("example.com.", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("user@example.com", 443));
        assertFalse(CodexNetworkProxy.isAllowedTarget("example.com", 0));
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

    @Test public void blocksPrivateTargetsBeforeOpeningAnUpstream() throws Exception {
        FakeSocket client = new FakeSocket(
                "CONNECT 127.0.0.1:443 HTTP/1.1\r\nHost: 127.0.0.1:443\r\n\r\n");
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            fail("private target reached the network");
            return null;
        });
        String response = client.output.toString(StandardCharsets.US_ASCII.name());
        assertTrue(response.startsWith("HTTP/1.1 403 "));
    }

    @Test public void forwardsPlainHttpForPublicHostsAfterAdmission() throws Exception {
        FakeSocket client = new FakeSocket(
                "GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n");
        final ByteArrayOutputStream sent = new ByteArrayOutputStream();
        Socket upstream = new Socket() {
            @Override public java.io.InputStream getInputStream() {
                return new ByteArrayInputStream(
                        "HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"
                                .getBytes(StandardCharsets.US_ASCII));
            }
            @Override public java.io.OutputStream getOutputStream() { return sent; }
            @Override public void setSoTimeout(int value) {}
            @Override public synchronized void close() {}
        };
        final String[] connected = new String[2];
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            connected[0] = host;
            connected[1] = Integer.toString(port);
            return upstream;
        });
        assertEquals("example.com", connected[0]);
        assertEquals("80", connected[1]);
        assertTrue(sent.toString(StandardCharsets.US_ASCII.name())
                .startsWith("GET / HTTP/1.1\r\n"));
        assertTrue(client.output.toString(StandardCharsets.US_ASCII.name())
                .contains("HTTP/1.1 200 OK"));
    }

    @Test public void refusesPlainHttpForPrivateHosts() throws Exception {
        FakeSocket client = new FakeSocket(
                "GET http://192.168.1.10/ HTTP/1.1\r\nHost: 192.168.1.10\r\n\r\n");
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            fail("private target reached the network");
            return null;
        });
        String response = client.output.toString(StandardCharsets.US_ASCII.name());
        assertTrue(response.startsWith("HTTP/1.1 403 "));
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
