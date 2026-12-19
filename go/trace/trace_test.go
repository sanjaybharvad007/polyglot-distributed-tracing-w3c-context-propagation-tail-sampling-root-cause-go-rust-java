package trace

import (
	"bufio"
	"encoding/hex"
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// The shared vectors: every language runs the same file. Each line is `ok|invalid <header as hex bytes> # why`.
func TestSharedVectors(t *testing.T) {
	file, err := os.Open("../../spec/traceparent_vectors.txt")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	n := 0
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		fields := strings.Fields(scanner.Text())
		if len(fields) < 2 || strings.HasPrefix(fields[0], "#") {
			continue
		}
		if fields[1] == "-" { // the empty header
			fields[1] = ""
		}
		raw, err := hex.DecodeString(fields[1])
		if err != nil {
			t.Fatalf("bad vector %q", scanner.Text())
		}
		_, ok := ParseTraceparent(string(raw))
		if ok != (fields[0] == "ok") {
			t.Errorf("%q: got valid=%v, vector says %s", raw, ok, fields[0])
		}
		n++
	}
	if n < 40 {
		t.Fatalf("only %d vectors read", n)
	}
}

func TestParseReturnsTheFields(t *testing.T) {
	ctx, ok := ParseTraceparent("  00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01\t")
	if !ok || ctx.TraceID != "0af7651916cd43dd8448eb211c80319c" || ctx.SpanID != "b7ad6b7169203331" || ctx.Flags != "01" {
		t.Fatalf("%+v %v", ctx, ok)
	}
	if ctx.Format() != "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01" {
		t.Fatal(ctx.Format())
	}
	if again, ok := ParseTraceparent(ctx.Format()); !ok || again != ctx {
		t.Fatal("format then parse should give the same context")
	}
}

func TestSampledBit(t *testing.T) {
	for flags, want := range map[string]bool{"00": false, "01": true, "02": false, "03": true, "ff": true, "fe": false} {
		if got := (Context{Flags: flags}).Sampled(); got != want {
			t.Errorf("flags %s: sampled=%v", flags, got)
		}
	}
}

func TestNewIDs(t *testing.T) {
	seen := map[string]bool{}
	for i := 0; i < 1000; i++ {
		tr, sp := NewTraceID(), NewSpanID()
		if len(tr) != 32 || len(sp) != 16 || !isLowerHex(tr) || !isLowerHex(sp) || seen[tr] || seen[sp] {
			t.Fatalf("bad or repeated id: %s %s", tr, sp)
		}
		seen[tr], seen[sp] = true, true
		if _, ok := ParseTraceparent(Context{tr, sp, "01"}.Format()); !ok {
			t.Fatal("a generated context must parse")
		}
	}
}

func TestParseFault(t *testing.T) {
	f, ok := ParseFault("user=alice, fault=pricing:latency:20:40 ,other=1")
	if !ok || f != (Fault{"pricing", "latency", 20, 40}) {
		t.Fatalf("%+v %v", f, ok)
	}
	for _, bad := range []string{"", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0", "fault=pricing:error:-1:0", "fault=pricing:error:x:0", "fault"} {
		if _, ok := ParseFault(bad); ok {
			t.Errorf("accepted %q", bad)
		}
	}
}

func TestBucketAndApplies(t *testing.T) {
	id := "0af7651916cd43dd8448eb21000000c7" // 0xc7 = 199 -> bucket 99
	if Bucket(id) != 99 || Bucket("0af7651916cd43dd8448eb2100000064") != 0 {
		t.Fatal("bucket")
	}
	f := Fault{"pricing", "error", 100, 0}
	if !f.Applies("pricing", id) || f.Applies("orders", id) || (Fault{"pricing", "error", 99, 0}).Applies("pricing", id) {
		t.Fatal("applies")
	}
}

func TestSpanJSONIsValidJSON(t *testing.T) {
	s := Span{"0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331", "", "orders", "client", "pricing", 1700000000000001, 1700000000000900, "error"}
	var back map[string]any
	if err := json.Unmarshal([]byte(s.JSON()), &back); err != nil {
		t.Fatal(err)
	}
	if back["trace_id"] != s.TraceID || back["parent_id"] != "" || back["peer"] != "pricing" || back["status"] != "error" || back["end_us"].(float64) != 1700000000000900 {
		t.Fatalf("%v", back)
	}
}
