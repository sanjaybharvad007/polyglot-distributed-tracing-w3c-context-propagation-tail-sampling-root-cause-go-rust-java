// tracenode is the Go service node described in spec/SPEC.md.
//
//	tracenode parse                      read header values from stdin, print one verdict per line
//	tracenode serve name=gateway port=9001 work_ms=1 calls=orders:9002 collector=9000
package main

import (
	"bufio"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	"polytrace/trace"
)

type call struct {
	name string
	port string
}

type config struct {
	name            string
	port            string
	workMS          int
	calls           []call
	collector       string
	offsetUS        int64
	sampleMode      string // "propagate" or "independent"
	samplePercent   int
	tracing         bool
	client          *http.Client
	collectorClient *http.Client
}

func parseArgs(args []string) config {
	c := config{sampleMode: "propagate", samplePercent: 100, tracing: true}
	for _, arg := range args {
		key, value, _ := strings.Cut(arg, "=")
		switch key {
		case "name":
			c.name = value
		case "port":
			c.port = value
		case "work_ms":
			c.workMS, _ = strconv.Atoi(value)
		case "calls":
			for _, item := range strings.Split(value, ",") {
				if name, port, ok := strings.Cut(item, ":"); ok {
					c.calls = append(c.calls, call{name, port})
				}
			}
		case "collector":
			c.collector = value
		case "offset_ms":
			ms, _ := strconv.Atoi(value)
			c.offsetUS = int64(ms) * 1000
		case "sampling":
			mode, percent, _ := strings.Cut(value, ":")
			c.sampleMode = mode
			c.samplePercent, _ = strconv.Atoi(percent)
		case "tracing":
			c.tracing = value != "0"
		}
	}
	c.client = &http.Client{Timeout: 10 * time.Second}
	c.collectorClient = &http.Client{Timeout: 2 * time.Second}
	return c
}

func (c *config) now() int64 { return time.Now().UnixMicro() + c.offsetUS }

func (c *config) work(w http.ResponseWriter, r *http.Request) {
	parent, ok := trace.ParseTraceparent(r.Header.Get("traceparent"))
	ctx := trace.Context{TraceID: parent.TraceID, Flags: parent.Flags}
	parentID := parent.SpanID
	if !ok {
		ctx, parentID = trace.Context{TraceID: trace.NewTraceID(), Flags: "01"}, ""
	}
	baggage := r.Header.Get("baggage")
	server := trace.Span{TraceID: ctx.TraceID, SpanID: trace.NewSpanID(), ParentID: parentID, Service: c.name, Kind: "server", Status: "ok", StartUS: c.now()}
	sampled := ctx.Sampled()
	if c.sampleMode == "independent" {
		v, _ := strconv.ParseUint(server.SpanID[:8], 16, 32)
		sampled = int(v%100) < c.samplePercent
	}
	spans := []trace.Span{}

	fault, hasFault := trace.ParseFault(baggage)
	hit := hasFault && fault.Applies(c.name, ctx.TraceID)
	sleep := c.workMS
	if hit && fault.Kind == "latency" {
		sleep += fault.Millis
	}
	time.Sleep(time.Duration(sleep) * time.Millisecond)

	if hit && fault.Kind == "error" {
		server.Status = "error"
	} else {
		for _, down := range c.calls {
			client := trace.Span{TraceID: ctx.TraceID, SpanID: trace.NewSpanID(), ParentID: server.SpanID, Service: c.name, Kind: "client", Peer: down.name, Status: "ok", StartUS: c.now()}
			req, _ := http.NewRequest(http.MethodGet, "http://127.0.0.1:"+down.port+"/work", nil)
			if c.tracing {
				req.Header.Set("traceparent", trace.Context{TraceID: ctx.TraceID, SpanID: client.SpanID, Flags: ctx.Flags}.Format())
			}
			if baggage != "" {
				req.Header.Set("baggage", baggage)
			}
			resp, err := c.client.Do(req)
			if err != nil {
				client.Status = "error"
			} else {
				_, _ = io.Copy(io.Discard, resp.Body)
				resp.Body.Close()
				if resp.StatusCode != http.StatusOK {
					client.Status = "error"
				}
			}
			client.EndUS = c.now()
			if client.Status == "error" {
				server.Status = "error"
			}
			spans = append(spans, client)
		}
	}
	server.EndUS = c.now()
	spans = append(spans, server)

	if server.Status == "ok" {
		w.WriteHeader(http.StatusOK)
		_, _ = io.WriteString(w, "ok")
	} else {
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = io.WriteString(w, "error")
	}
	if f, ok := w.(http.Flusher); ok {
		f.Flush()
	}
	if c.tracing && sampled && c.collector != "" {
		go c.export(spans) // after the response: the caller does not wait for the collector
	}
}

func (c *config) export(spans []trace.Span) {
	var b strings.Builder
	for _, s := range spans {
		b.WriteString(s.JSON())
		b.WriteByte('\n')
	}
	resp, err := c.collectorClient.Post("http://127.0.0.1:"+c.collector+"/v1/spans", "application/x-ndjson", strings.NewReader(b.String()))
	if err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
	}
}

func parseLoop() {
	in := bufio.NewReaderSize(os.Stdin, 1<<20)
	out := bufio.NewWriter(os.Stdout)
	defer out.Flush()
	for {
		line, err := in.ReadString('\n')
		if len(line) > 0 || err == nil {
			line = strings.TrimSuffix(line, "\n")
			if ctx, ok := trace.ParseTraceparent(line); ok {
				fmt.Fprintf(out, "ok %s %s %s\n", ctx.TraceID, ctx.SpanID, ctx.Flags)
			} else {
				fmt.Fprintln(out, "invalid")
			}
		}
		if err != nil {
			return
		}
	}
}

func main() {
	if len(os.Args) >= 2 && os.Args[1] == "parse" {
		parseLoop()
		return
	}
	if len(os.Args) < 3 || os.Args[1] != "serve" {
		fmt.Fprintln(os.Stderr, "usage: tracenode parse | tracenode serve name=... port=... [work_ms=N calls=a:port,b:port collector=PORT offset_ms=N sampling=mode:percent tracing=0|1]")
		os.Exit(2)
	}
	c := parseArgs(os.Args[2:])
	mux := http.NewServeMux()
	mux.HandleFunc("/work", c.work)
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) { _, _ = io.WriteString(w, "ok") })
	if err := http.ListenAndServe("127.0.0.1:"+c.port, mux); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
