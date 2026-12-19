//! The Rust service node, on std::net alone: a small HTTP server and client written by hand.
//!
//!   tracenode-rust parse
//!   tracenode-rust serve name=ledger port=9006 work_ms=1 collector=9000

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use tracenode::{new_span_id, new_trace_id, parse_fault, parse_traceparent, span_json, Context};

struct Config {
    name: String,
    port: String,
    work_ms: u64,
    calls: Vec<(String, String)>,
    collector: String,
    offset_us: i64,
    mode: String,
    percent: u32,
    tracing: bool,
}

fn parse_args(args: &[String]) -> Config {
    let mut c = Config { name: String::new(), port: String::new(), work_ms: 0, calls: vec![], collector: String::new(), offset_us: 0, mode: "propagate".into(), percent: 100, tracing: true };
    for arg in args {
        let Some((key, value)) = arg.split_once('=') else { continue };
        match key {
            "name" => c.name = value.into(),
            "port" => c.port = value.into(),
            "work_ms" => c.work_ms = value.parse().unwrap_or(0),
            "collector" => c.collector = value.into(),
            "offset_ms" => c.offset_us = value.parse::<i64>().unwrap_or(0) * 1000,
            "tracing" => c.tracing = value != "0",
            "sampling" => {
                let (mode, percent) = value.split_once(':').unwrap_or((value, "100"));
                c.mode = mode.into();
                c.percent = percent.parse().unwrap_or(100);
            }
            "calls" => c.calls = value.split(',').filter_map(|item| item.split_once(':')).map(|(n, p)| (n.to_string(), p.to_string())).collect(),
            _ => {}
        }
    }
    c
}

fn now(c: &Config) -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_micros() as i64).unwrap_or(0) + c.offset_us
}

/// One HTTP/1.1 request on a fresh connection; returns the status code, or 0 if anything went wrong.
fn request(port: &str, method: &str, path: &str, headers: &[(String, String)], body: &str, timeout: Duration) -> u16 {
    let attempt = || -> io::Result<u16> {
        let mut stream = TcpStream::connect(format!("127.0.0.1:{port}"))?;
        stream.set_read_timeout(Some(timeout))?;
        stream.set_write_timeout(Some(timeout))?;
        let mut text = format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nContent-Length: {}\r\n", body.len());
        for (k, v) in headers {
            text.push_str(&format!("{k}: {v}\r\n"));
        }
        text.push_str("\r\n");
        text.push_str(body);
        stream.write_all(text.as_bytes())?;
        let mut line = String::new();
        let mut reader = BufReader::new(stream);
        reader.read_line(&mut line)?;
        let mut rest = Vec::new();
        let _ = reader.read_to_end(&mut rest);
        Ok(line.split_whitespace().nth(1).and_then(|s| s.parse().ok()).unwrap_or(0))
    };
    attempt().unwrap_or(0)
}

fn respond(stream: &mut TcpStream, code: u16, body: &str) {
    let reason = if code == 200 { "OK" } else if code == 404 { "Not Found" } else { "Internal Server Error" };
    let _ = stream.write_all(format!("HTTP/1.1 {code} {reason}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).as_bytes());
    let _ = stream.flush();
    let _ = stream.shutdown(std::net::Shutdown::Write);
}

fn handle(mut stream: TcpStream, c: &Config) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(10)));
    let mut reader = BufReader::new(match stream.try_clone() {
        Ok(s) => s,
        Err(_) => return,
    });
    let mut first = String::new();
    if reader.read_line(&mut first).is_err() {
        return;
    }
    let path = first.split_whitespace().nth(1).unwrap_or("").to_string();
    let (mut traceparent, mut baggage) = (String::new(), String::new());
    loop {
        let mut line = String::new();
        match reader.read_line(&mut line) {
            Ok(0) | Err(_) => break,
            Ok(_) => {}
        }
        let line = line.trim_end_matches(['\r', '\n']);
        if line.is_empty() {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            match name.to_ascii_lowercase().as_str() {
                "traceparent" => traceparent = value.to_string(),
                "baggage" => baggage = value.trim().to_string(),
                _ => {}
            }
        }
    }
    if path == "/health" {
        return respond(&mut stream, 200, "ok");
    }
    if path != "/work" {
        return respond(&mut stream, 404, "not found");
    }
    let parent = parse_traceparent(&traceparent);
    let (trace_id, parent_id, flags) = match &parent {
        Some(p) => (p.trace_id.clone(), p.span_id.clone(), p.flags.clone()),
        None => (new_trace_id(), String::new(), "01".to_string()),
    };
    let server_id = new_span_id();
    let start = now(c);
    let mut sampled = u8::from_str_radix(&flags, 16).map(|v| v & 1 == 1).unwrap_or(false);
    if c.mode == "independent" {
        sampled = u32::from_str_radix(&server_id[..8], 16).unwrap_or(0) % 100 < c.percent;
    }
    let fault = parse_fault(&baggage);
    let hit = fault.as_ref().map(|f| f.applies(&c.name, &trace_id)).unwrap_or(false);
    let extra = match &fault {
        Some(f) if hit && f.kind == "latency" => f.millis,
        _ => 0,
    };
    thread::sleep(Duration::from_millis(c.work_ms + extra));
    let mut status = "ok";
    let mut spans = Vec::new();
    if hit && fault.as_ref().map(|f| f.kind == "error").unwrap_or(false) {
        status = "error";
    } else {
        for (peer, port) in &c.calls {
            let client_id = new_span_id();
            let client_start = now(c);
            let mut headers = Vec::new();
            if c.tracing {
                headers.push(("traceparent".to_string(), Context { trace_id: trace_id.clone(), span_id: client_id.clone(), flags: flags.clone() }.format()));
            }
            if !baggage.is_empty() {
                headers.push(("baggage".to_string(), baggage.clone()));
            }
            let code = request(port, "GET", "/work", &headers, "", Duration::from_secs(10));
            let client_status = if code == 200 { "ok" } else { "error" };
            if client_status == "error" {
                status = "error";
            }
            spans.push(span_json(&trace_id, &client_id, &server_id, &c.name, "client", peer, client_start, now(c), client_status));
        }
    }
    spans.push(span_json(&trace_id, &server_id, &parent_id, &c.name, "server", "", start, now(c), status));
    respond(&mut stream, if status == "ok" { 200 } else { 500 }, status);
    if c.tracing && sampled && !c.collector.is_empty() {
        let body: String = spans.iter().map(|s| format!("{s}\n")).collect();
        request(&c.collector, "POST", "/v1/spans", &[("Content-Type".to_string(), "application/x-ndjson".to_string())], &body, Duration::from_secs(2));
    }
}

fn parse_loop() {
    let mut input = Vec::new();
    io::stdin().read_to_end(&mut input).expect("cannot read stdin");
    let text = String::from_utf8_lossy(&input);
    let mut lines: Vec<&str> = text.split('\n').collect();
    lines.pop();
    let mut out = String::new();
    for line in lines {
        match parse_traceparent(line) {
            Some(c) => out.push_str(&format!("ok {} {} {}\n", c.trace_id, c.span_id, c.flags)),
            None => out.push_str("invalid\n"),
        }
    }
    io::stdout().write_all(out.as_bytes()).expect("cannot write stdout");
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("parse") => parse_loop(),
        Some("serve") => {
            let config = Arc::new(parse_args(&args[1..]));
            let listener = TcpListener::bind(format!("127.0.0.1:{}", config.port)).expect("cannot listen");
            for stream in listener.incoming().flatten() {
                let config = Arc::clone(&config);
                thread::spawn(move || handle(stream, &config));
            }
        }
        _ => {
            eprintln!("usage: tracenode-rust parse | tracenode-rust serve name=... port=... [...]");
            std::process::exit(2);
        }
    }
}
