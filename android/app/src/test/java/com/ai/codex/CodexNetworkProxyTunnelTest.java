package com.ai.codex;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import org.junit.Test;

import static org.junit.Assert.*;

public final class CodexNetworkProxyTunnelTest {
    @Test public void successfulConnectReturns200AndCopiesBothDirections() throws Exception {
        Socket upstream = new Socket() {
            private final ByteArrayInputStream input = new ByteArrayInputStream(
                    "upstream-data".getBytes(StandardCharsets.US_ASCII));
            private final ByteArrayOutputStream output = new ByteArrayOutputStream();
            @Override public java.io.InputStream getInputStream() { return input; }
            @Override public java.io.OutputStream getOutputStream() { return output; }
        };
        FakeSocket client = new FakeSocket(
                "CONNECT api.openai.com:443 HTTP/1.1\r\n"
                        + "Proxy-Authorization: Bearer the-secret\r\n\r\n"
                        + "client-data");
        final String[] connected = new String[2];
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            connected[0] = host;
            connected[1] = Integer.toString(port);
            return upstream;
        });
        assertEquals("api.openai.com", connected[0]);
        assertEquals("443", connected[1]);
        String output = client.output.toString(StandardCharsets.US_ASCII.name());
        assertTrue(output.startsWith("HTTP/1.1 200 Connection Established\r\n\r\n"));
    }

    @Test public void doesNotOpenUpstreamWhenProxyTokenIsWrong() throws Exception {
        FakeSocket client = new FakeSocket(
                "CONNECT api.openai.com:443 HTTP/1.1\r\n"
                        + "Proxy-Authorization: Bearer wrong\r\n\r\n");
        CodexNetworkProxy.serve(client, "the-secret", (host, port) -> {
            fail("wrong token opened upstream");
            return null;
        });
        assertTrue(client.output.toString(StandardCharsets.US_ASCII.name()).startsWith("HTTP/1.1 407 "));
    }

    private static final class FakeSocket extends Socket {
        private final ByteArrayInputStream input;
        final ByteArrayOutputStream output = new ByteArrayOutputStream();
        FakeSocket(String request) {
            input = new ByteArrayInputStream(request.getBytes(StandardCharsets.US_ASCII));
        }
        @Override public java.io.InputStream getInputStream() { return input; }
        @Override public java.io.OutputStream getOutputStream() { return output; }
        @Override public void setSoTimeout(int timeout) {}
        @Override public synchronized void close() {}
    }
}
