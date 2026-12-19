package tracenode;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;

/**
 * The Java service node.
 *
 * <pre>
 * java -cp build/java tracenode.Node parse
 * java -cp build/java tracenode.Node serve name=inventory port=9003 work_ms=1 calls=notify:9005 collector=9000
 * </pre>
 */
public final class Node {
    private String name = "";
    private int port;
    private int workMs;
    private final List<String[]> calls = new ArrayList<>();
    private String collector = "";
    private long offsetUs;
    private String mode = "propagate";
    private int percent = 100;
    private boolean tracing = true;
    private boolean nodelay = true;
    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).connectTimeout(Duration.ofSeconds(5)).build();

    private Node(String[] args) {
        for (String arg : args) {
            int eq = arg.indexOf('=');
            if (eq < 0) continue;
            String key = arg.substring(0, eq), value = arg.substring(eq + 1);
            switch (key) {
                case "name" -> name = value;
                case "port" -> port = Integer.parseInt(value);
                case "work_ms" -> workMs = Integer.parseInt(value);
                case "collector" -> collector = value;
                case "offset_ms" -> offsetUs = Long.parseLong(value) * 1000;
                case "tracing" -> tracing = !value.equals("0");
                case "nodelay" -> nodelay = !value.equals("0");   // Java node only
                case "sampling" -> {
                    String[] p = value.split(":");
                    mode = p[0];
                    percent = p.length > 1 ? Integer.parseInt(p[1]) : 100;
                }
                case "calls" -> {
                    for (String item : value.split(",")) if (item.contains(":")) calls.add(item.split(":"));
                }
                default -> { }
            }
        }
    }

    private long now() {
        Instant t = Instant.now();
        return t.getEpochSecond() * 1_000_000 + t.getNano() / 1000 + offsetUs;
    }

    private void work(HttpExchange exchange) throws IOException {
        String header = exchange.getRequestHeaders().getFirst("traceparent");
        Trace.Context parent = header == null ? null : Trace.parseTraceparent(header);
        String traceId = parent != null ? parent.traceId() : Trace.newTraceId();
        String parentId = parent != null ? parent.spanId() : "";
        String flags = parent != null ? parent.flags() : "01";
        String baggage = exchange.getRequestHeaders().getFirst("baggage");
        if (baggage == null) baggage = "";
        String serverId = Trace.newSpanId();
        long start = now();
        boolean sampled = (Integer.parseInt(flags, 16) & 1) == 1;
        if (mode.equals("independent")) sampled = Long.parseLong(serverId.substring(0, 8), 16) % 100 < percent;
        Trace.Fault fault = Trace.parseFault(baggage);
        boolean hit = fault != null && fault.applies(name, traceId);
        try {
            Thread.sleep(workMs + (hit && fault.kind().equals("latency") ? fault.millis() : 0));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        String status = "ok";
        List<String> spans = new ArrayList<>();
        if (hit && fault.kind().equals("error")) {
            status = "error";
        } else {
            for (String[] call : calls) {
                String clientId = Trace.newSpanId();
                long clientStart = now();
                String clientStatus = "ok";
                HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + call[1] + "/work")).timeout(Duration.ofSeconds(10)).GET();
                if (tracing) request.header("traceparent", new Trace.Context(traceId, clientId, flags).format());
                if (!baggage.isEmpty()) request.header("baggage", baggage);
                try {
                    if (http.send(request.build(), HttpResponse.BodyHandlers.discarding()).statusCode() != 200) clientStatus = "error";
                } catch (IOException e) {
                    clientStatus = "error";
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    clientStatus = "error";
                }
                if (clientStatus.equals("error")) status = "error";
                spans.add(Trace.spanJson(traceId, clientId, serverId, name, "client", call[0], clientStart, now(), clientStatus));
            }
        }
        spans.add(Trace.spanJson(traceId, serverId, parentId, name, "server", "", start, now(), status));
        reply(exchange, status.equals("ok") ? 200 : 500, status);
        if (tracing && sampled && !collector.isEmpty()) export(spans);
    }

    private static void reply(HttpExchange exchange, int code, String body) throws IOException {
        byte[] data = body.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(code, data.length);
        exchange.getResponseBody().write(data);
        exchange.close();
    }

    /** Runs on the handler thread after the response has been sent, so the caller does not wait for it. */
    private void export(List<String> spans) {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + collector + "/v1/spans"))
                .timeout(Duration.ofSeconds(2)).header("Content-Type", "application/x-ndjson")
                .POST(HttpRequest.BodyPublishers.ofString(String.join("\n", spans) + "\n")).build();
        try {
            http.send(request, HttpResponse.BodyHandlers.discarding());
        } catch (IOException e) {
            // a collector that is down must not break the service
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private void serve() throws IOException {
        // The JDK's server writes the response headers and the body separately. With Nagle's algorithm on, a
        // Java caller waited about 44 ms for every reply. Found by the hop-cost experiment; see the README.
        if (nodelay) System.setProperty("sun.net.httpserver.nodelay", "true");
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 128);
        server.setExecutor(Executors.newCachedThreadPool());
        server.createContext("/work", this::work);
        server.createContext("/health", exchange -> reply(exchange, 200, "ok"));
        server.start();
    }

    private static void parseLoop() throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(System.out, false, StandardCharsets.UTF_8);
        StringBuilder all = new StringBuilder();
        char[] buffer = new char[1 << 16];
        for (int n; (n = in.read(buffer)) > 0; ) all.append(buffer, 0, n);
        String[] lines = all.toString().split("\n", -1);
        for (int i = 0; i < lines.length - 1; i++) {
            Trace.Context c = Trace.parseTraceparent(lines[i]);
            out.print(c == null ? "invalid\n" : "ok " + c.traceId() + " " + c.spanId() + " " + c.flags() + "\n");
        }
        out.flush();
    }

    public static void main(String[] args) throws IOException {
        if (args.length >= 1 && args[0].equals("parse")) {
            parseLoop();
        } else if (args.length >= 2 && args[0].equals("serve")) {
            new Node(java.util.Arrays.copyOfRange(args, 1, args.length)).serve();
        } else {
            System.err.println("usage: Node parse | Node serve name=... port=... [...]");
            System.exit(2);
        }
    }
}
