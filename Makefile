# `make build` compiles the Go node and collector, the Rust node and the Java node into build/.
.PHONY: build go rust java test experiments report clean

build: go rust java

go:
	mkdir -p build
	cd go && go build -o ../build/tracenode-go ./cmd/tracenode && go build -o ../build/collector ./cmd/collector

rust:
	mkdir -p build
	cd services/rust && cargo build --release
	cp services/rust/target/release/tracenode-rust build/

java:
	mkdir -p build/java
	javac -d build/java services/java/src/tracenode/*.java

test: build
	cd go && go vet ./... && go test ./...
	cd services/rust && cargo test --release
	cd services/typescript && node --test test/*.test.ts
	java -cp build/java tracenode.TraceTest spec
	ruby services/ruby/test/trace_test.rb
	python -m pytest -q

experiments: build
	python experiments/run_all.py

report:
	python scripts/report.py

clean:
	rm -rf build artifacts services/rust/target
