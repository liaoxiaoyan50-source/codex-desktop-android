package com.ai.codex;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import org.junit.Test;

import static org.junit.Assert.*;

public final class CodexNetworkProxyLoopbackTest {
    @Test public void authenticatedConnectCarriesBytesInBothDirections() throws Exception {
        try (ServerSocket upstream = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))) {
            Thread echo = new Thread(() -> {
                try (Socket socket = upstream.accept()) {
                    byte[] bytes = new byte[7];
                    int count = socket.getInputStream().read(bytes);
                    assertEquals(7, count);
                    socket.getOutputStream().write(bytes);
                } catch (Exception ignored) { }
            });
            echo.start();
            CodexNetworkProxy proxy = CodexNetworkProxy.startForTest((host, port) ->
                    new Socket(InetAddress.getByName("127.0.0.1"), upstream.getLocalPort()));
            try (Socket client = new Socket(InetAddress.getByName("127.0.0.1"), proxy.port())) {
                String auth = java.util.Base64.getEncoder().encodeToString(
                        ("codex:" + proxy.token()).getBytes(StandardCharsets.US_ASCII));
                client.getOutputStream().write(("CONNECT api.openai.com:443 HTTP/1.1\r\n"
                        + "Proxy-Authorization: Basic " + auth + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
                client.getOutputStream().flush();
                InputStream input = client.getInputStream();
                String status = readHeader(input);
                assertTrue(status.startsWith("HTTP/1.1 200 "));
                client.getOutputStream().write("payload".getBytes(StandardCharsets.US_ASCII));
                client.getOutputStream().flush();
                byte[] reply = input.readNBytes(7);
                assertEquals("payload", new String(reply, StandardCharsets.US_ASCII));
            } finally {
                proxy.close();
            }
            echo.join(2_000);
        }
    }

    private static String readHeader(InputStream input) throws Exception {
        StringBuilder text = new StringBuilder();
        int state = 0;
        while (state < 4) {
            int value = input.read();
            if (value < 0) throw new IllegalStateException("incomplete header");
            text.append((char) value);
            state = value == '\r' && (state == 0 || state == 2) ? state + 1
                    : value == '\n' && (state == 1 || state == 3) ? state + 1 : 0;
        }
        return text.toString();
    }
}
