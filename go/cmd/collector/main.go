// collector receives spans from the service nodes, groups them into traces and keeps or drops whole traces.
//
//	collector port=9000 out=spans.ndjson mode=tail idle_ms=300 slow_ms=50 keep_percent=5 max_traces=50000
//
// POST /v1/spans   one JSON span per line
// POST /flush      decide every buffered trace now
// GET  /stats      counters as JSON
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func main() {
	port, out := "9000", "spans.ndjson"
	policy := Policy{Mode: "all", Idle: 300 * time.Millisecond}
	for _, arg := range os.Args[1:] {
		key, value, _ := strings.Cut(arg, "=")
		n, _ := strconv.Atoi(value)
		switch key {
		case "port":
			port = value
		case "out":
			out = value
		case "mode":
			policy.Mode = value
		case "idle_ms":
			policy.Idle = time.Duration(n) * time.Millisecond
		case "slow_ms":
			policy.SlowUS = int64(n) * 1000
		case "keep_percent":
			policy.KeepPercent = n
		case "max_traces":
			policy.MaxTraces = n
		default:
			fmt.Fprintln(os.Stderr, "unknown argument:", arg)
			os.Exit(2)
		}
	}
	if policy.Mode != "all" && policy.Mode != "tail" {
		fmt.Fprintln(os.Stderr, "mode must be all or tail")
		os.Exit(2)
	}
	file, err := os.Create(out)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	store := NewStore(policy, file, time.Now)

	go func() {
		for range time.Tick(20 * time.Millisecond) {
			store.Sweep()
		}
	}()

	mux := http.NewServeMux()
	mux.HandleFunc("/v1/spans", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		fmt.Fprintf(w, "%d\n", store.AddBatch(http.MaxBytesReader(w, r.Body, 16<<20)))
	})
	mux.HandleFunc("/flush", func(w http.ResponseWriter, r *http.Request) {
		store.Flush()
		_ = file.Sync()
		_, _ = io.WriteString(w, "ok\n")
	})
	mux.HandleFunc("/stats", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(store.Stats())
	})
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) { _, _ = io.WriteString(w, "ok") })

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	go func() {
		<-stop
		store.Flush()
		_ = file.Close()
		os.Exit(0)
	}()
	if err := http.ListenAndServe("127.0.0.1:"+port, mux); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
