// Package trace is the Go implementation of spec/SPEC.md: trace context, baggage faults and span encoding.
package trace

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"strconv"
	"strings"
)

// Context is what a traceparent header carries.
type Context struct {
	TraceID string // 32 lowercase hex characters
	SpanID  string // 16 lowercase hex characters
	Flags   string // 2 lowercase hex characters
}

func isLowerHex(s string) bool {
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

func allZero(s string) bool { return strings.Trim(s, "0") == "" }

// ParseTraceparent returns the context in a traceparent header value, or false if it is not valid.
func ParseTraceparent(header string) (Context, bool) {
	h := strings.Trim(header, " \t") // only the two characters HTTP allows around a header value
	if len(h) < 55 {
		return Context{}, false
	}
	version, traceID, spanID, flags := h[0:2], h[3:35], h[36:52], h[53:55]
	if h[2] != '-' || h[35] != '-' || h[52] != '-' {
		return Context{}, false
	}
	if !isLowerHex(version) || !isLowerHex(traceID) || !isLowerHex(spanID) || !isLowerHex(flags) {
		return Context{}, false
	}
	if version == "ff" || allZero(traceID) || allZero(spanID) {
		return Context{}, false
	}
	if version == "00" && len(h) != 55 {
		return Context{}, false
	}
	if len(h) > 55 && h[55] != '-' {
		return Context{}, false
	}
	return Context{traceID, spanID, flags}, true
}

// Format writes a version-00 traceparent header value.
func (c Context) Format() string { return "00-" + c.TraceID + "-" + c.SpanID + "-" + c.Flags }

// Sampled reports whether the sampled bit of the flags is set.
func (c Context) Sampled() bool {
	v, _ := strconv.ParseUint(c.Flags, 16, 8)
	return v&1 == 1
}

func randomHex(bytes int) string {
	for {
		b := make([]byte, bytes)
		if _, err := rand.Read(b); err != nil {
			panic(err)
		}
		if s := hex.EncodeToString(b); !allZero(s) {
			return s
		}
	}
}

func NewTraceID() string { return randomHex(16) }
func NewSpanID() string  { return randomHex(8) }

// Fault is an instruction carried in the baggage header: make one service slow or failing for a share of traces.
type Fault struct {
	Service string
	Kind    string // "latency" or "error"
	Percent int
	Millis  int
}

// ParseFault reads the `fault` entry of a baggage header: fault=service:kind:percent:millis.
func ParseFault(baggage string) (Fault, bool) {
	for _, item := range strings.Split(baggage, ",") {
		key, value, found := strings.Cut(strings.TrimSpace(item), "=")
		if !found || key != "fault" {
			continue
		}
		parts := strings.Split(value, ":")
		if len(parts) != 4 || (parts[1] != "latency" && parts[1] != "error") {
			return Fault{}, false
		}
		percent, err1 := strconv.Atoi(parts[2])
		millis, err2 := strconv.Atoi(parts[3])
		if err1 != nil || err2 != nil || percent < 0 || percent > 100 || millis < 0 {
			return Fault{}, false
		}
		return Fault{parts[0], parts[1], percent, millis}, true
	}
	return Fault{}, false
}

// Bucket maps a trace id to 0..99 from its last eight hex characters. Every language computes the same
// value, so every service agrees on which traces a fault or a sampling rate applies to.
func Bucket(traceID string) int {
	v, _ := strconv.ParseUint(traceID[24:32], 16, 32)
	return int(v % 100)
}

// Applies reports whether the fault hits this service for this trace.
func (f Fault) Applies(service, traceID string) bool {
	return f.Service == service && Bucket(traceID) < f.Percent
}

// Span is one timed operation.
type Span struct {
	TraceID  string
	SpanID   string
	ParentID string // empty for the root
	Service  string
	Kind     string // "server" or "client"
	Peer     string // for client spans: the service called
	StartUS  int64  // microseconds since 1970
	EndUS    int64
	Status   string // "ok" or "error"
}

// JSON encodes a span as one line. Every value is an identifier or a number, so nothing needs escaping.
func (s Span) JSON() string {
	return fmt.Sprintf(`{"trace_id":"%s","span_id":"%s","parent_id":"%s","service":"%s","kind":"%s","peer":"%s","start_us":%d,"end_us":%d,"status":"%s"}`,
		s.TraceID, s.SpanID, s.ParentID, s.Service, s.Kind, s.Peer, s.StartUS, s.EndUS, s.Status)
}
