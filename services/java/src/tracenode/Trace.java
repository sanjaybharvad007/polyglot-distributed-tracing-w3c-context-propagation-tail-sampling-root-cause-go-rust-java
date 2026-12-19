package tracenode;

import java.security.SecureRandom;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Trace context, baggage faults and span encoding: the Java implementation of spec/SPEC.md. */
public final class Trace {
    private Trace() { }

    public record Context(String traceId, String spanId, String flags) {
        public String format() {
            return "00-" + traceId + "-" + spanId + "-" + flags;
        }

        public boolean sampled() {
            return (Integer.parseInt(flags, 16) & 1) == 1;
        }
    }

    private static final Pattern TRACEPARENT = Pattern.compile("([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})(-.*)?", Pattern.DOTALL);
    private static final Pattern ZEROS = Pattern.compile("0+");
    private static final Pattern DIGITS = Pattern.compile("[0-9]+");
    private static final SecureRandom RANDOM = new SecureRandom();

    /** The context in a traceparent header value, or null if it is not valid. */
    public static Context parseTraceparent(String header) {
        Matcher m = TRACEPARENT.matcher(stripSpacesAndTabs(header));
        if (!m.matches()) return null;
        String version = m.group(1), traceId = m.group(2), spanId = m.group(3);
        if (version.equals("ff") || ZEROS.matcher(traceId).matches() || ZEROS.matcher(spanId).matches()) return null;
        if (version.equals("00") && m.group(5) != null) return null;
        return new Context(traceId, spanId, m.group(4));
    }

    /** String.trim() would also remove every control character, and strip() every Unicode space. */
    static String stripSpacesAndTabs(String s) {
        int start = 0, end = s.length();
        while (start < end && (s.charAt(start) == ' ' || s.charAt(start) == '\t')) start++;
        while (end > start && (s.charAt(end - 1) == ' ' || s.charAt(end - 1) == '\t')) end--;
        return s.substring(start, end);
    }

    private static String randomHex(int bytes) {
        while (true) {
            byte[] raw = new byte[bytes];
            RANDOM.nextBytes(raw);
            StringBuilder b = new StringBuilder();
            for (byte x : raw) b.append(String.format("%02x", x));
            if (!ZEROS.matcher(b).matches()) return b.toString();
        }
    }

    public static String newTraceId() {
        return randomHex(16);
    }

    public static String newSpanId() {
        return randomHex(8);
    }

    public record Fault(String service, String kind, int percent, int millis) {
        public boolean applies(String name, String traceId) {
            return service.equals(name) && bucket(traceId) < percent;
        }
    }

    /** The `fault` entry of a baggage header (fault=service:kind:percent:millis), or null. */
    public static Fault parseFault(String baggage) {
        for (String raw : baggage.split(",")) {
            String item = raw.trim();
            int eq = item.indexOf('=');
            if (eq < 0 || !item.substring(0, eq).equals("fault")) continue;
            String[] parts = item.substring(eq + 1).split(":", -1);
            if (parts.length != 4 || !(parts[1].equals("latency") || parts[1].equals("error"))) return null;
            if (!DIGITS.matcher(parts[2]).matches() || !DIGITS.matcher(parts[3]).matches()) return null;
            if (parts[2].length() > 9 || parts[3].length() > 9) return null;
            int percent = Integer.parseInt(parts[2]);
            if (percent > 100) return null;
            return new Fault(parts[0], parts[1], percent, Integer.parseInt(parts[3]));
        }
        return null;
    }

    /** 0..99 from the last eight hex characters of the trace id; the same in every language. */
    public static int bucket(String traceId) {
        return (int) (Long.parseLong(traceId.substring(24, 32), 16) % 100);
    }

    public static String spanJson(String traceId, String spanId, String parentId, String service, String kind, String peer, long startUs, long endUs, String status) {
        return "{\"trace_id\":\"" + traceId + "\",\"span_id\":\"" + spanId + "\",\"parent_id\":\"" + parentId + "\",\"service\":\"" + service
                + "\",\"kind\":\"" + kind + "\",\"peer\":\"" + peer + "\",\"start_us\":" + startUs + ",\"end_us\":" + endUs + ",\"status\":\"" + status + "\"}";
    }
}
