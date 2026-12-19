package tracenode;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;

/** Tests without a framework: `java -cp build/java tracenode.TraceTest [path to spec/]`. Exits non-zero on failure. */
public final class TraceTest {
    private static int passed = 0;
    private static final List<String> failures = new ArrayList<>();

    private interface Body {
        void run() throws Exception;
    }

    private static void test(String name, Body body) {
        try {
            body.run();
            passed++;
        } catch (Throwable t) {
            failures.add(name + ": " + t);
        }
    }

    private static void check(boolean condition, String what) {
        if (!condition) throw new AssertionError(what);
    }

    public static void main(String[] args) {
        String spec = args.length > 0 ? args[0] : "spec";
        String t = "0af7651916cd43dd8448eb211c80319c", s = "b7ad6b7169203331";

        test("shared vectors", () -> {
            int n = 0;
            for (String line : Files.readAllLines(Path.of(spec, "traceparent_vectors.txt"), StandardCharsets.UTF_8)) {
                String[] fields = line.split(" ");
                if (fields.length < 2 || fields[0].startsWith("#")) continue;
                String header = fields[1].equals("-") ? "" : new String(HexFormat.of().parseHex(fields[1]), StandardCharsets.UTF_8);
                check((Trace.parseTraceparent(header) != null) == fields[0].equals("ok"), "vector should be " + fields[0] + ": " + line);
                n++;
            }
            check(n >= 40, "only " + n + " vectors read");
        });
        test("parse returns the fields and format inverts it", () -> {
            Trace.Context c = Trace.parseTraceparent("  00-" + t + "-" + s + "-01\t");
            check(c != null && c.traceId().equals(t) && c.spanId().equals(s) && c.flags().equals("01"), "fields");
            check(c.format().equals("00-" + t + "-" + s + "-01"), "format");
            check(c.equals(Trace.parseTraceparent(c.format())), "round trip");
        });
        test("sampled bit", () -> {
            String[] flags = {"00", "01", "02", "03", "ff", "fe"};
            boolean[] want = {false, true, false, true, true, false};
            for (int i = 0; i < flags.length; i++) check(new Trace.Context(t, s, flags[i]).sampled() == want[i], flags[i]);
        });
        test("generated ids are valid and distinct", () -> {
            Set<String> seen = new HashSet<>();
            for (int i = 0; i < 1000; i++) {
                String tr = Trace.newTraceId(), sp = Trace.newSpanId();
                check(tr.matches("[0-9a-f]{32}") && sp.matches("[0-9a-f]{16}"), "shape");
                check(seen.add(tr) && seen.add(sp), "repeated id");
                check(Trace.parseTraceparent(new Trace.Context(tr, sp, "01").format()) != null, "must parse");
            }
        });
        test("fault in baggage", () -> {
            check(new Trace.Fault("pricing", "latency", 20, 40).equals(Trace.parseFault("user=alice, fault=pricing:latency:20:40 ,other=1")), "parse");
            for (String bad : new String[] {"", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0",
                    "fault=pricing:error:-1:0", "fault=pricing:error:x:0", "fault"}) {
                check(Trace.parseFault(bad) == null, "accepted " + bad);
            }
        });
        test("bucket is the last eight hex characters modulo 100", () -> {
            String id = "0af7651916cd43dd8448eb21000000c7";
            check(Trace.bucket(id) == 99 && Trace.bucket("0af7651916cd43dd8448eb2100000064") == 0, "bucket");
            check(Trace.bucket("0af7651916cd43dd8448eb21ffffffff") == (int) (4294967295L % 100), "no overflow at ffffffff");
            check(new Trace.Fault("pricing", "error", 100, 0).applies("pricing", id), "applies");
            check(!new Trace.Fault("pricing", "error", 100, 0).applies("orders", id), "other service");
            check(!new Trace.Fault("pricing", "error", 99, 0).applies("pricing", id), "bucket 99 is outside 99 percent");
        });
        test("span JSON has the fields in order", () -> {
            String line = Trace.spanJson(t, s, "", "orders", "client", "pricing", 1700000000000001L, 1700000000000900L, "error");
            check(line.equals("{\"trace_id\":\"" + t + "\",\"span_id\":\"" + s + "\",\"parent_id\":\"\",\"service\":\"orders\",\"kind\":\"client\","
                    + "\"peer\":\"pricing\",\"start_us\":1700000000000001,\"end_us\":1700000000000900,\"status\":\"error\"}"), line);
        });
        test("stripSpacesAndTabs leaves other whitespace alone", () -> {
            check(Trace.stripSpacesAndTabs(" \t a\u000b \t").equals("a\u000b"), "strip");
            check(Trace.stripSpacesAndTabs("").isEmpty() && Trace.stripSpacesAndTabs("  ").isEmpty(), "empty");
        });

        System.out.println(passed + " passed, " + failures.size() + " failed");
        failures.forEach(f -> System.out.println("FAILED " + f));
        System.exit(failures.isEmpty() ? 0 : 1);
    }
}
