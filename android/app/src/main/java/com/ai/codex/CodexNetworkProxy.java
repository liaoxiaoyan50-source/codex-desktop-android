package com.ai.codex;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Loopback-only HTTP CONNECT tunnel for the Codex guest.
 *
 * <p>Android places the chroot guest in the {@code untrusted_app} SELinux
 * domain, which denies its direct network connects. The app process itself
 * has INTERNET access, so this endpoint lets only the explicitly named Codex
 * origins cross into the network through a one-launch bearer token. It is not
 * a general proxy and never binds a public interface.
 */
public final class CodexNetworkProxy implements AutoCloseable {
    interface Connector { Socket connect(String host, int port) throws Exception; }
    private static final int MAX_REQUEST = 8192;
    private static final int MAX_CONNECTIONS = 32;
    private static final int IDLE_TUNNEL_TIMEOUT_MS = 30 * 60 * 1000;
    private static final Set<String> ALLOWED = Collections.unmodifiableSet(new LinkedHashSet<>(
            java.util.Arrays.asList("openai.com", "api.openai.com", "chatgpt.com",
                    "ab.chatgpt.com", "chat.openai.com", "persistent.oaistatic.com",
                    "oaisidekickupdates.blob.core.windows.net", "statsig.com", "statsig.anthropic.com",
                    "featuregates.org")));
    private final ServerSocket server;
    private final String token;
    private final ExecutorService workers = Executors.newFixedThreadPool(8, r -> {
        Thread thread = new Thread(r, "Codex-network-proxy");
        thread.setDaemon(true);
        return thread;
    });
    private final AtomicBoolean closed = new AtomicBoolean();
    private final Connector connector;
    private int active;

    /**
     * Records whether a request carried credentials and how it was handled.
     * Run84/Run85 device logs showed HTTP 407 with no client retry, and the
     * proxy had no trace of the individual requests, so it was impossible to
     * tell whether Chromium ever sent Proxy-Authorization. This is
     * observability only: it never changes how a request is answered.
     * android.util.Log is unavailable in JVM unit tests, so every failure to
     * log is swallowed rather than breaking the request path.
     */
    static void observe(String message) {
        try { android.util.Log.i("Codex-Network", message); }
        catch (Throwable unavailable) { /* host unit tests */ }
    }

    private CodexNetworkProxy(ServerSocket server, String token, Connector connector) {
        this.server = server;
        this.token = token;
        this.connector = connector;
    }

    public static CodexNetworkProxy start() throws Exception {
        return listen((host, port) -> {
            Socket socket = new Socket();
            socket.connect(new InetSocketAddress(host, port), 10_000);
            socket.setSoTimeout(0);
            return socket;
        });
    }

    static CodexNetworkProxy startForTest(Connector connector) throws Exception {
        return listen(connector);
    }

    static CodexNetworkProxy listen(Connector connector) throws Exception {
        String token = newToken();
        ServerSocket server = new ServerSocket();
        server.setReuseAddress(false);
        server.bind(new InetSocketAddress("127.0.0.1", 0), 16);
        CodexNetworkProxy proxy = new CodexNetworkProxy(server, token, connector);
        Thread accept = new Thread(proxy::accept, "Codex-network-proxy-accept");
        accept.setDaemon(true);
        accept.start();
        return proxy;
    }

    public int port() { return server.getLocalPort(); }
    public String token() { return token; }
    public String proxyUrl() { return "127.0.0.1:" + port(); }

    private static String newToken() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        StringBuilder text = new StringBuilder(64);
        for (byte value : bytes) text.append(String.format(Locale.ROOT, "%02x", value & 255));
        return text.toString();
    }

    private void accept() {
        while (!closed.get()) {
            try {
                Socket client = server.accept();
                synchronized (this) {
                    if (active >= MAX_CONNECTIONS) {
                        closeQuietly(client);
                        continue;
                    }
                    active++;
                }
                workers.execute(() -> {
                    try { serve(client, token, connector, this::release); }
                    finally { release(); }
                });
            } catch (Exception stopped) {
                if (!closed.get()) {
                    android.util.Log.w("Codex-Network", "Endpoint accept stopped");
                }
                return;
            }
        }
    }

    private synchronized void release() { if (active > 0) active--; }

    @Override public void close() {
        if (!closed.compareAndSet(false, true)) return;
        try { server.close(); } catch (Exception ignored) { }
        workers.shutdownNow();
    }

    static boolean isAllowedTarget(String host, int port) {
        if (host == null || port != 443) return false;
        String normalized = host.toLowerCase(Locale.ROOT);
        if (!normalized.equals(host) || normalized.endsWith(".") || normalized.contains("..")) return false;
        for (String allowed : ALLOWED) {
            if (normalized.equals(allowed) || normalized.endsWith("." + allowed)) return true;
        }
        return false;
    }

    static String parseConnectAuthority(String authority) {
        if (authority == null || authority.isEmpty() || !authority.equals(authority.trim())
                || authority.indexOf('@') >= 0 || authority.indexOf('/') >= 0
                || authority.indexOf(' ') >= 0 || authority.indexOf('\t') >= 0) {
            throw new IllegalArgumentException("Invalid CONNECT authority");
        }
        int colon;
        String host;
        if (authority.startsWith("[")) {
            int bracket = authority.indexOf(']');
            if (bracket <= 1 || authority.indexOf('[', 1) >= 0
                    || authority.indexOf(']', bracket + 1) >= 0) {
                throw new IllegalArgumentException("Invalid CONNECT authority");
            }
            host = authority.substring(0, bracket + 1);
            colon = bracket + 1;
            if (colon >= authority.length() || authority.charAt(colon) != ':') {
                throw new IllegalArgumentException("Invalid CONNECT authority");
            }
            if (host.indexOf(':') < 0) throw new IllegalArgumentException("Invalid CONNECT authority");
        } else {
            colon = authority.lastIndexOf(':');
            if (colon <= 0 || authority.indexOf(':') != colon) {
                throw new IllegalArgumentException("Invalid CONNECT authority");
            }
            host = authority.substring(0, colon);
        }
        String portText = authority.substring(colon + 1);
        if (!portText.matches("[1-9][0-9]{0,4}")) {
            throw new IllegalArgumentException("Invalid CONNECT authority");
        }
        int port;
        try { port = Integer.parseInt(portText); }
        catch (NumberFormatException error) { throw new IllegalArgumentException("Invalid CONNECT authority"); }
        if (port < 1 || port > 65535) throw new IllegalArgumentException("Invalid CONNECT authority");
        return host + ":" + port;
    }

    static void serve(Socket client, String token, Connector connector) throws Exception {
        serve(client, token, connector, () -> { });
    }

    private static void serve(Socket client, String token, Connector connector, Runnable finished) {
        Socket upstream = null;
        try (Socket downstream = client) {
            client.setSoTimeout(5_000);
            InputStream input = client.getInputStream();
            String requestLine = line(input, MAX_REQUEST);
            String[] request = requestLine.split(" ", -1);
            if (request.length != 3 || !request[2].equals("HTTP/1.1")) {
                reply(client, 400, "Bad Request");
                return;
            }
            String auth = null;
            int total = requestLine.length();
            for (int count = 0; count < 40; count++) {
                String header = line(input, MAX_REQUEST);
                total += header.length();
                if (total > MAX_REQUEST) throw new IllegalArgumentException("Proxy request too large");
                if (header.isEmpty()) break;
                int colon = header.indexOf(':');
                if (colon <= 0) throw new IllegalArgumentException("Invalid proxy header");
                String name = header.substring(0, colon).trim().toLowerCase(Locale.ROOT);
                String value = header.substring(colon + 1).trim();
                if (name.equals("proxy-authorization")) {
                    if (auth != null) throw new IllegalArgumentException("Duplicate proxy authorization");
                    auth = value;
                }
                if (count == 39) throw new IllegalArgumentException("Too many proxy headers");
            }
            observe("request method=" + request[0] + " target=" + request[1]
                    + " credentials=" + (auth == null ? "none" : "present"));
            byte[] actual = (auth == null ? "" : auth).getBytes(StandardCharsets.US_ASCII);
            byte[] bearer = ("Bearer " + token).getBytes(StandardCharsets.US_ASCII);
            byte[] basic = ("Basic " + java.util.Base64.getEncoder().encodeToString(
                    ("codex:" + token).getBytes(StandardCharsets.US_ASCII))).getBytes(StandardCharsets.US_ASCII);
            if (!MessageDigest.isEqual(actual, bearer) && !MessageDigest.isEqual(actual, basic)) {
                observe("challenged target=" + request[1] + " credentials="
                        + (auth == null ? "none" : "rejected"));
                client.getOutputStream().write("HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm=\"Codex\"\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".getBytes(StandardCharsets.US_ASCII));
                return;
            }
            if (!request[0].equals("CONNECT")) {
                reply(client, 405, "Method Not Allowed");
                return;
            }
            String authority = parseConnectAuthority(request[1]);
            int colon = authority.lastIndexOf(':');
            String host = authority.substring(0, colon);
            int port = Integer.parseInt(authority.substring(colon + 1));
            if (host.startsWith("[") && host.endsWith("]")) host = host.substring(1, host.length() - 1);
            if (!isAllowedTarget(host, port)) {
                reply(client, 403, "Forbidden");
                return;
            }
            upstream = connector.connect(host, port);
            if (upstream == null) throw new IllegalStateException("Proxy connector returned no socket");
            client.getOutputStream().write("HTTP/1.1 200 Connection Established\r\n\r\n"
                    .getBytes(StandardCharsets.US_ASCII));
            client.getOutputStream().flush();
            Socket target = upstream;
            client.setSoTimeout(IDLE_TUNNEL_TIMEOUT_MS);
            target.setSoTimeout(IDLE_TUNNEL_TIMEOUT_MS);
            Thread upload = new Thread(() -> copy(input, silentOutput(target)), "Codex-network-proxy-up");
            upload.setDaemon(true);
            upload.start();
            copy(target.getInputStream(), client.getOutputStream());
            try { upload.join(2_000); } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        } catch (Exception failed) {
            try { if (client != null && !client.isClosed()) reply(client, 502, "Bad Gateway"); }
            catch (Exception ignored) { }
        } finally {
            closeQuietly(upstream);
            finished.run();
        }
    }

    private static OutputStream silentOutput(Socket socket) {
        try { return socket.getOutputStream(); }
        catch (Exception error) { throw new IllegalStateException(error); }
    }

    private static void copy(InputStream input, OutputStream output) {
        byte[] buffer = new byte[32 * 1024];
        try {
            int count;
            while ((count = input.read(buffer)) >= 0) {
                if (count == 0) continue;
                output.write(buffer, 0, count);
                output.flush();
            }
        } catch (Exception ignored) {
            // A peer closing either half of an opaque tunnel is normal.
        }
    }

    private static String line(InputStream input, int limit) throws Exception {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        for (int index = 0; index < limit; index++) {
            int value = input.read();
            if (value < 0) throw new IllegalArgumentException("Incomplete proxy request");
            if (value == '\n') {
                byte[] data = bytes.toByteArray();
                int length = data.length;
                if (length > 0 && data[length - 1] == '\r') length--;
                return new String(data, 0, length, StandardCharsets.US_ASCII);
            }
            bytes.write(value);
        }
        throw new IllegalArgumentException("Proxy line too large");
    }

    private static void reply(Socket socket, int status, String reason) throws Exception {
        String text = "HTTP/1.1 " + status + " " + reason
                + "\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";
        socket.getOutputStream().write(text.getBytes(StandardCharsets.US_ASCII));
        socket.getOutputStream().flush();
    }

    private static void closeQuietly(Socket socket) {
        if (socket != null) try { socket.close(); } catch (Exception ignored) { }
    }
}
