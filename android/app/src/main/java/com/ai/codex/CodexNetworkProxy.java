package com.ai.codex;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Loopback-only HTTP CONNECT / HTTP forward proxy for the Codex guest.
 *
 * <p>Android places the chroot guest in a domain whose direct outbound
 * connections can be denied. The app process itself has INTERNET access, so
 * this endpoint lets the in-app browser and native tools reach the public
 * Internet through the application. It binds 127.0.0.1 on an ephemeral port,
 * admits loopback clients only, and refuses loopback, private, link-local,
 * multicast and single-label destinations so it cannot reach local services.
 * It is not an authenticated or general-purpose network service.
 */
public final class CodexNetworkProxy implements AutoCloseable {
    interface Connector { Socket connect(String host, int port) throws Exception; }
    private interface Recorder { void record(String outcome, String target, String error); }

    private static final int MAX_REQUEST = 8192;
    private static final int MAX_CONNECTIONS = 128;
    private static final int IDLE_TUNNEL_TIMEOUT_MS = 30 * 60 * 1000;
    /** Codex service origins kept for diagnostics and reachability checks. */
    private static final List<String> KNOWN_CODEX_ORIGINS = Collections.unmodifiableList(Arrays.asList(
            "openai.com", "api.openai.com", "chatgpt.com", "ab.chatgpt.com", "chat.openai.com",
            "persistent.oaistatic.com", "oaisidekickupdates.blob.core.windows.net",
            "statsig.com", "statsig.anthropic.com", "featuregates.org", "github.com",
            "registry.npmjs.org", "pypi.org", "files.pythonhosted.org"));
    private static final List<String> BLOCKED_SUFFIXES = Arrays.asList(
            "localhost", ".localhost", ".local", ".internal", ".lan", ".home.arpa");

    private final ServerSocket server;
    private final String token;
    private final ExecutorService workers = Executors.newCachedThreadPool(r -> {
        Thread thread = new Thread(r, "Codex-network-proxy");
        thread.setDaemon(true);
        return thread;
    });
    private final AtomicBoolean closed = new AtomicBoolean();
    private final AtomicBoolean selfCheckStarted = new AtomicBoolean();
    private final Connector connector;
    private final AtomicInteger admitted = new AtomicInteger();
    private final AtomicInteger rejected = new AtomicInteger();
    private final AtomicInteger failures = new AtomicInteger();
    private final AtomicReference<String> lastTarget = new AtomicReference<>("");
    private final AtomicReference<String> lastOutcome = new AtomicReference<>("starting");
    private final AtomicReference<String> lastError = new AtomicReference<>("");
    private volatile java.io.File statusPath;
    private volatile InetAddress probeAddress;
    private volatile String selfCheck = "pending";

    /**
     * Records whether a request was admitted and how it ended. Observability
     * only: it never changes how a request is answered. android.util.Log is
     * unavailable in JVM unit tests, so every failure to log is swallowed.
     */
    static void observe(String message) {
        try { android.util.Log.i("Codex-Network", message); }
        catch (Throwable unavailable) { /* host unit tests */ }
    }

    private CodexNetworkProxy(ServerSocket server, String token, Connector connector, java.io.File statusPath) {
        this.server = server;
        this.token = token;
        this.connector = connector;
        this.statusPath = statusPath;
    }

    public static CodexNetworkProxy start() throws Exception {
        return listen(CodexNetworkProxy::resolveAndConnect, null);
    }

    public static CodexNetworkProxy start(java.io.File statusPath) throws Exception {
        return listen(CodexNetworkProxy::resolveAndConnect, statusPath);
    }

    static CodexNetworkProxy startForTest(Connector connector) throws Exception {
        return listen(connector, null);
    }

    static CodexNetworkProxy listen(Connector connector) throws Exception {
        return listen(connector, null);
    }

    static CodexNetworkProxy listen(Connector connector, java.io.File statusPath) throws Exception {
        String token = newToken();
        ServerSocket server = new ServerSocket();
        server.setReuseAddress(false);
        server.bind(new InetSocketAddress("127.0.0.1", 0), 64);
        CodexNetworkProxy proxy = new CodexNetworkProxy(server, token, connector, statusPath);
        Thread accept = new Thread(proxy::accept, "Codex-network-proxy-accept");
        accept.setDaemon(true);
        accept.start();
        proxy.writeStatus();
        proxy.launchSelfCheckIfNeeded();
        return proxy;
    }

    public int port() { return server.getLocalPort(); }
    public String token() { return token; }
    public String proxyUrl() { return "127.0.0.1:" + port(); }

    /** Publishes ongoing connectivity self-check counters to an app-private file. */
    public void publishStatusTo(java.io.File path) {
        this.statusPath = path;
        launchSelfCheckIfNeeded();
        writeStatus();
    }

    private void launchSelfCheckIfNeeded() {
        if (statusPath == null || !selfCheckStarted.compareAndSet(false, true)) return;
        Thread probe = new Thread(this::runSelfCheck, "Codex-network-selfcheck");
        probe.setDaemon(true);
        probe.start();
    }

    /** Probes https://example.com through this proxy once; diagnostics only. */
    private void runSelfCheck() {
        HttpURLConnection connection = null;
        String result;
        try {
            java.net.Proxy proxy = new java.net.Proxy(java.net.Proxy.Type.HTTP,
                    new InetSocketAddress("127.0.0.1", port()));
            connection = (HttpURLConnection) java.net.URI.create("https://example.com/").toURL().openConnection(proxy);
            connection.setRequestMethod("HEAD");
            connection.setConnectTimeout(8000);
            connection.setReadTimeout(8000);
            connection.setInstanceFollowRedirects(false);
            int code = connection.getResponseCode();
            result = "ok:" + code;
            recordProbeAddress("example.com");
        } catch (Exception error) {
            result = "error:" + error.getClass().getSimpleName();
        } finally {
            if (connection != null) connection.disconnect();
        }
        selfCheck = result;
        writeStatus();
    }

    /** Records the address a self-check probe resolved, for diagnostics only. */
    public void recordProbeAddress(String host) {
        try { this.probeAddress = InetAddress.getByName(host); } catch (Exception ignored) { }
    }

    private static Socket resolveAndConnect(String host, int port) throws Exception {
        InetAddress[] addresses = InetAddress.getAllByName(host);
        for (InetAddress address : addresses) {
            if (!isPublicAddress(address)) {
                throw new java.io.IOException("Blocked non-public destination: " + host);
            }
        }
        Exception last = null;
        for (InetAddress address : addresses) {
            Socket socket = new Socket();
            try {
                socket.connect(new InetSocketAddress(address, port), 10_000);
                socket.setSoTimeout(0);
                return socket;
            } catch (Exception error) {
                last = error;
                try { socket.close(); } catch (Exception ignored) { }
            }
        }
        if (last != null) throw last;
        throw new java.io.IOException("Destination has no usable address: " + host);
    }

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
                        publish("blocked", "", "connection limit");
                        closeQuietly(client);
                        continue;
                    }
                    active++;
                }
                workers.execute(() -> {
                    try { serve(client, token, connector, this::release, this::publish); }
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

    private int active;

    private synchronized void release() { if (active > 0) active--; }

    @Override public void close() {
        if (!closed.compareAndSet(false, true)) return;
        try { server.close(); } catch (Exception ignored) { }
        workers.shutdownNow();
    }

    static boolean isBlockedHostName(String host) {
        if (host == null) return true;
        String normalized = host.toLowerCase(Locale.ROOT);
        if (normalized.isEmpty() || normalized.endsWith(".") || normalized.contains("..")) return true;
        for (String suffix : BLOCKED_SUFFIXES) {
            if (normalized.equals(suffix) || normalized.endsWith(suffix)) return true;
        }
        return !normalized.contains(".");
    }

    private static boolean isIpLiteral(String value) {
        if (value.indexOf(':') >= 0) return true;
        return value.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}");
    }

    static boolean isAllowedTarget(String host, int port) {
        if (host == null || port < 1 || port > 65535) return false;
        String normalized = host;
        if (normalized.startsWith("[") && normalized.endsWith("]")) {
            normalized = normalized.substring(1, normalized.length() - 1);
        }
        if (normalized.isEmpty() || normalized.endsWith(".") || normalized.contains("..")) return false;
        try {
            if (isIpLiteral(normalized)) {
                return isPublicAddress(InetAddress.getByName(normalized));
            }
            if (isBlockedHostName(normalized)) return false;
            return normalized.toLowerCase(Locale.ROOT)
                    .matches("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+");
        } catch (Exception invalid) {
            return false;
        }
    }

    static boolean isPublicAddress(InetAddress address) {
        if (address == null) return false;
        if (address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isSiteLocalAddress() || address.isMulticastAddress()) return false;
        byte[] raw = address.getAddress();
        if (raw == null) return false;
        if (address instanceof Inet4Address || raw.length == 4) {
            return isPublicIpv4(raw);
        }
        if (raw.length == 16) {
            boolean mapped = true;
            for (int i = 0; i < 10; i++) if (raw[i] != 0) { mapped = false; break; }
            if (mapped && (raw[10] & 255) == 0xff && (raw[11] & 255) == 0xff) {
                byte[] v4 = new byte[] {raw[12], raw[13], raw[14], raw[15]};
                return isPublicIpv4(v4);
            }
            int first = raw[0] & 255;
            if ((first & 0xfe) == 0xfc) return false; // fc00::/7 unique local
            if (first == 0xfe && (raw[1] & 0xc0) == 0x80) return false; // fe80::/10 link local
            if (first == 0xff) return false; // multicast
            if (first == 0) return false; // unspecified / reserved
            return true;
        }
        return false;
    }

    private static boolean isPublicIpv4(byte[] raw) {
        int first = raw[0] & 255, second = raw[1] & 255;
        if (first == 0 || first == 10 || first == 127) return false;
        if (first == 169 && second == 254) return false;
        if (first == 172 && second >= 16 && second <= 31) return false;
        if (first == 192 && second == 168) return false;
        if (first == 100 && second >= 64 && second <= 127) return false;
        if (first >= 224) return false;
        return true;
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

    static void serve(Socket client, String token, Connector connector, Runnable finished) {
        serve(client, token, connector, finished, null);
    }

    private static void serve(Socket client, String token, Connector connector, Runnable finished, Recorder recorder) {
        Socket upstream = null;
        try (Socket downstream = client) {
            client.setSoTimeout(5_000);
            InputStream input = client.getInputStream();
            String requestLine = line(input, MAX_REQUEST);
            String[] request = requestLine.split(" ", -1);
            if (request.length != 3 || !request[2].equals("HTTP/1.1")) {
                reply(client, 400, "Bad Request");
                recordOutcome(recorder, "blocked", requestLine, "malformed request");
                return;
            }
            List<String> headers = new ArrayList<>();
            int total = requestLine.length();
            for (int count = 0; count < 40; count++) {
                String header = line(input, MAX_REQUEST);
                total += header.length();
                if (total > MAX_REQUEST) throw new IllegalArgumentException("Proxy request too large");
                if (header.isEmpty()) break;
                int colon = header.indexOf(':');
                if (colon <= 0) throw new IllegalArgumentException("Invalid proxy header");
                headers.add(header);
                if (count == 39) throw new IllegalArgumentException("Too many proxy headers");
            }
            observe("request method=" + request[0] + " target=" + request[1]);
            // Loopback is the admission boundary. The socket is bound to
            // 127.0.0.1 on an ephemeral port. Destinations must be public
            // Internet addresses; loopback, private, link-local, multicast
            // and single-label hosts are refused before any connection.
            if (request[0].equals("CONNECT")) {
                String authority = parseConnectAuthority(request[1]);
                int colon = authority.lastIndexOf(':');
                String host = authority.substring(0, colon);
                int port = Integer.parseInt(authority.substring(colon + 1));
                if (host.startsWith("[") && host.endsWith("]")) host = host.substring(1, host.length() - 1);
                if (!isAllowedTarget(host, port)) {
                    recordOutcome(recorder, "blocked", request[1], "destination not allowed");
                    reply(client, 403, "Forbidden");
                    return;
                }
                upstream = connector.connect(host, port);
                if (upstream == null) throw new IllegalStateException("Proxy connector returned no socket");
                recordOutcome(recorder, "allowed", request[1], null);
                client.getOutputStream().write("HTTP/1.1 200 Connection Established\r\n\r\n"
                        .getBytes(StandardCharsets.US_ASCII));
                client.getOutputStream().flush();
                pump(client, input, upstream);
                return;
            }
            if (!request[0].matches("[A-Z]+")) {
                recordOutcome(recorder, "blocked", request[1], "unsupported method");
                reply(client, 405, "Method Not Allowed");
                return;
            }
            URI uri;
            try { uri = new URI(request[1]); }
            catch (Exception invalid) {
                recordOutcome(recorder, "blocked", request[1], "invalid url");
                reply(client, 400, "Bad Request");
                return;
            }
            if (uri.getScheme() == null || !uri.getScheme().equalsIgnoreCase("http") || uri.getHost() == null
                    || uri.getRawUserInfo() != null) {
                recordOutcome(recorder, "blocked", request[1], "unsupported scheme");
                if (request[1].startsWith("/")) reply(client, 405, "Method Not Allowed");
                else reply(client, 400, "Bad Request");
                return;
            }
            String host = uri.getHost();
            if (host.startsWith("[") && host.endsWith("]")) host = host.substring(1, host.length() - 1);
            int port = uri.getPort() < 0 ? 80 : uri.getPort();
            if (!isAllowedTarget(host, port)) {
                recordOutcome(recorder, "blocked", request[1], "destination not allowed");
                reply(client, 403, "Forbidden");
                return;
            }
            upstream = connector.connect(host, port);
            if (upstream == null) throw new IllegalStateException("Proxy connector returned no socket");
            recordOutcome(recorder, "allowed", request[1], null);
            StringBuilder forwarded = new StringBuilder();
            String path = uri.getRawPath();
            if (path == null || path.isEmpty()) path = "/";
            if (uri.getRawQuery() != null) path += "?" + uri.getRawQuery();
            forwarded.append(request[0]).append(' ').append(path).append(" HTTP/1.1\r\n");
            boolean sawHost = false;
            for (String header : headers) {
                int colon = header.indexOf(':');
                String name = header.substring(0, colon).trim().toLowerCase(Locale.ROOT);
                if (name.equals("proxy-authorization") || name.equals("proxy-connection")
                        || name.equals("connection") || name.equals("keep-alive")) continue;
                if (name.equals("host")) sawHost = true;
                forwarded.append(header).append("\r\n");
            }
            if (!sawHost) forwarded.append("Host: ").append(host).append("\r\n");
            forwarded.append("Connection: close\r\n\r\n");
            upstream.getOutputStream().write(forwarded.toString().getBytes(StandardCharsets.ISO_8859_1));
            upstream.getOutputStream().flush();
            pump(client, input, upstream);
        } catch (Exception failed) {
            recordOutcome(recorder, "error", "", failed.getClass().getSimpleName());
            try { if (client != null && !client.isClosed()) reply(client, 502, "Bad Gateway"); }
            catch (Exception ignored) { }
        } finally {
            closeQuietly(upstream);
            finished.run();
        }
    }

    private static void pump(Socket client, InputStream input, Socket upstream) throws Exception {
        client.setSoTimeout(IDLE_TUNNEL_TIMEOUT_MS);
        upstream.setSoTimeout(IDLE_TUNNEL_TIMEOUT_MS);
        Thread upload = new Thread(() -> copy(input, silentOutput(upstream)), "Codex-network-proxy-up");
        upload.setDaemon(true);
        upload.start();
        copy(upstream.getInputStream(), client.getOutputStream());
        try { upload.join(2_000); } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    private static void recordOutcome(Recorder recorder, String outcome, String target, String error) {
        if (recorder != null) recorder.record(outcome, target == null ? "" : target, error);
    }

    private void publish(String outcome, String target, String error) {
        if ("allowed".equals(outcome)) admitted.incrementAndGet();
        else if ("blocked".equals(outcome)) rejected.incrementAndGet();
        else if ("error".equals(outcome)) failures.incrementAndGet();
        lastTarget.set(target == null ? "" : target);
        lastOutcome.set(outcome == null ? "" : outcome);
        lastError.set(error == null ? "" : error);
        observe("outcome=" + outcome + " target=" + (target == null ? "" : target)
                + (error == null || error.isEmpty() ? "" : " error=" + error));
        writeStatus();
    }

    private synchronized void writeStatus() {
        java.io.File path = statusPath;
        if (path == null) return;
        try {
            java.io.File parent = path.getParentFile();
            if (parent != null && !parent.isDirectory() && !parent.mkdirs()) return;
            InetAddress probe = probeAddress;
            String text = "{\"schema\":\"codex.network-proxy.v1\""
                    + ",\"endpoint\":\"" + escape(proxyUrl()) + "\""
                    + ",\"allowed\":" + admitted.get()
                    + ",\"blocked\":" + rejected.get()
                    + ",\"errors\":" + failures.get()
                    + ",\"knownCodexOrigins\":" + KNOWN_CODEX_ORIGINS.size()
                    + ",\"lastTarget\":\"" + escape(lastTarget.get()) + "\""
                    + ",\"lastOutcome\":\"" + escape(lastOutcome.get()) + "\""
                    + ",\"lastError\":\"" + escape(lastError.get()) + "\""
                    + ",\"probeAddress\":\"" + escape(probe == null ? "" : probe.getHostAddress()) + "\""
                    + ",\"selfCheck\":\"" + escape(selfCheck) + "\""
                    + ",\"updatedAt\":" + System.currentTimeMillis() + "}\n";
            Path target = path.toPath();
            Path temporary = target.resolveSibling(".network-proxy-status.tmp");
            Files.write(temporary, text.getBytes(StandardCharsets.UTF_8));
            try { Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING); }
            catch (Exception moveError) { Files.deleteIfExists(temporary); throw moveError; }
        } catch (Exception ignored) { }
    }

    private static String escape(String value) {
        if (value == null) return "";
        StringBuilder out = new StringBuilder(value.length() + 16);
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c == '"' || c == '\\') out.append('\\').append(c);
            else if (c < 0x20 || c == 0x7f) out.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
            else out.append(c);
        }
        return out.toString();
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
