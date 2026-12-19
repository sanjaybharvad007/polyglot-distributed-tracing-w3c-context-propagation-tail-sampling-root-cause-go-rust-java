//! Trace context, baggage faults and span encoding: the Rust implementation of spec/SPEC.md.

use std::fs::File;
use std::io::Read;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Context {
    pub trace_id: String,
    pub span_id: String,
    pub flags: String,
}

fn is_lower_hex(s: &[u8]) -> bool {
    s.iter().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

fn all_zero(s: &[u8]) -> bool {
    s.iter().all(|&c| c == b'0')
}

/// The context in a traceparent header value, or None if it is not valid.
pub fn parse_traceparent(header: &str) -> Option<Context> {
    let h = header.trim_matches(|c| c == ' ' || c == '\t').as_bytes(); // str::trim() removes all Unicode whitespace
    if h.len() < 55 || h[2] != b'-' || h[35] != b'-' || h[52] != b'-' {
        return None;
    }
    let (version, trace_id, span_id, flags) = (&h[0..2], &h[3..35], &h[36..52], &h[53..55]);
    if !is_lower_hex(version) || !is_lower_hex(trace_id) || !is_lower_hex(span_id) || !is_lower_hex(flags) {
        return None;
    }
    if version == b"ff" || all_zero(trace_id) || all_zero(span_id) {
        return None;
    }
    if version == b"00" && h.len() != 55 {
        return None;
    }
    if h.len() > 55 && h[55] != b'-' {
        return None;
    }
    let text = |b: &[u8]| String::from_utf8_lossy(b).into_owned();
    Some(Context { trace_id: text(trace_id), span_id: text(span_id), flags: text(flags) })
}

impl Context {
    pub fn format(&self) -> String {
        format!("00-{}-{}-{}", self.trace_id, self.span_id, self.flags)
    }

    pub fn sampled(&self) -> bool {
        u8::from_str_radix(&self.flags, 16).map(|v| v & 1 == 1).unwrap_or(false)
    }
}

/// Random lowercase hex from the operating system; never all zeros.
pub fn random_hex(bytes: usize) -> String {
    loop {
        let mut raw = vec![0u8; bytes];
        File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut raw)).expect("cannot read /dev/urandom");
        let text: String = raw.iter().map(|b| format!("{b:02x}")).collect();
        if !all_zero(text.as_bytes()) {
            return text;
        }
    }
}

pub fn new_trace_id() -> String {
    random_hex(16)
}

pub fn new_span_id() -> String {
    random_hex(8)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Fault {
    pub service: String,
    pub kind: String,
    pub percent: u32,
    pub millis: u64,
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.len() <= 9 && s.bytes().all(|c| c.is_ascii_digit())
}

/// The `fault` entry of a baggage header (fault=service:kind:percent:millis), or None.
pub fn parse_fault(baggage: &str) -> Option<Fault> {
    for item in baggage.split(',') {
        let Some((key, value)) = item.trim().split_once('=') else { continue };
        if key != "fault" {
            continue;
        }
        let parts: Vec<&str> = value.split(':').collect();
        if parts.len() != 4 || !(parts[1] == "latency" || parts[1] == "error") || !digits(parts[2]) || !digits(parts[3]) {
            return None;
        }
        let percent: u32 = parts[2].parse().ok()?;
        if percent > 100 {
            return None;
        }
        return Some(Fault { service: parts[0].to_string(), kind: parts[1].to_string(), percent, millis: parts[3].parse().ok()? });
    }
    None
}

/// 0..99 from the last eight hex characters of the trace id; the same in every language.
pub fn bucket(trace_id: &str) -> u32 {
    u32::from_str_radix(&trace_id[24..32], 16).unwrap_or(0) % 100
}

impl Fault {
    pub fn applies(&self, service: &str, trace_id: &str) -> bool {
        self.service == service && bucket(trace_id) < self.percent
    }
}

#[allow(clippy::too_many_arguments)]
pub fn span_json(trace_id: &str, span_id: &str, parent_id: &str, service: &str, kind: &str, peer: &str, start_us: i64, end_us: i64, status: &str) -> String {
    format!(
        "{{\"trace_id\":\"{trace_id}\",\"span_id\":\"{span_id}\",\"parent_id\":\"{parent_id}\",\"service\":\"{service}\",\"kind\":\"{kind}\",\"peer\":\"{peer}\",\"start_us\":{start_us},\"end_us\":{end_us},\"status\":\"{status}\"}}"
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    const T: &str = "0af7651916cd43dd8448eb211c80319c";
    const S: &str = "b7ad6b7169203331";

    fn unhex(s: &str) -> Vec<u8> {
        (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap()).collect()
    }

    #[test]
    fn shared_vectors() {
        let text = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../spec/traceparent_vectors.txt")).unwrap();
        let mut n = 0;
        for line in text.lines() {
            let fields: Vec<&str> = line.split(' ').collect();
            if fields.len() < 2 || fields[0].starts_with('#') {
                continue;
            }
            let header = if fields[1] == "-" { String::new() } else { String::from_utf8(unhex(fields[1])).unwrap() };
            assert_eq!(parse_traceparent(&header).is_some(), fields[0] == "ok", "{header:?} should be {}", fields[0]);
            n += 1;
        }
        assert!(n >= 40, "only {n} vectors read");
    }

    #[test]
    fn parse_returns_the_fields_and_format_inverts_it() {
        let ctx = parse_traceparent(&format!("  00-{T}-{S}-01\t")).unwrap();
        assert_eq!(ctx, Context { trace_id: T.into(), span_id: S.into(), flags: "01".into() });
        assert_eq!(ctx.format(), format!("00-{T}-{S}-01"));
        assert_eq!(parse_traceparent(&ctx.format()), Some(ctx));
    }

    #[test]
    fn multi_byte_characters_never_cause_a_panic() {
        // Slicing by byte offsets must not land inside a character.
        for header in ["é".repeat(40), format!("00-{T}-{S}-0é"), format!("0é-{T}-{S}-01"), "日本語".repeat(20)] {
            assert_eq!(parse_traceparent(&header), None);
        }
    }

    #[test]
    fn sampled_bit() {
        let got: Vec<bool> = ["00", "01", "02", "03", "ff", "fe"].iter().map(|f| Context { trace_id: T.into(), span_id: S.into(), flags: f.to_string() }.sampled()).collect();
        assert_eq!(got, [false, true, false, true, true, false]);
    }

    #[test]
    fn generated_ids_are_valid_and_distinct() {
        let mut seen = std::collections::HashSet::new();
        for _ in 0..1000 {
            let (tr, sp) = (new_trace_id(), new_span_id());
            assert!(tr.len() == 32 && sp.len() == 16 && is_lower_hex(tr.as_bytes()) && is_lower_hex(sp.as_bytes()));
            assert!(parse_traceparent(&Context { trace_id: tr.clone(), span_id: sp.clone(), flags: "01".into() }.format()).is_some());
            assert!(seen.insert(tr) && seen.insert(sp));
        }
    }

    #[test]
    fn fault_in_baggage() {
        assert_eq!(parse_fault("user=alice, fault=pricing:latency:20:40 ,other=1"), Some(Fault { service: "pricing".into(), kind: "latency".into(), percent: 20, millis: 40 }));
        for bad in ["", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0", "fault=pricing:error:-1:0", "fault=pricing:error:x:0", "fault"] {
            assert_eq!(parse_fault(bad), None, "{bad}");
        }
    }

    #[test]
    fn bucket_is_the_last_eight_hex_characters_modulo_100() {
        let id = "0af7651916cd43dd8448eb21000000c7";
        assert_eq!(bucket(id), 99);
        assert_eq!(bucket("0af7651916cd43dd8448eb2100000064"), 0);
        assert_eq!(bucket("0af7651916cd43dd8448eb21ffffffff"), (4294967295u64 % 100) as u32);
        let f = Fault { service: "pricing".into(), kind: "error".into(), percent: 100, millis: 0 };
        assert!(f.applies("pricing", id) && !f.applies("orders", id));
        assert!(!Fault { percent: 99, ..f }.applies("pricing", id));
    }

    #[test]
    fn span_json_has_the_fields_in_order() {
        let line = span_json(T, S, "", "orders", "client", "pricing", 1700000000000001, 1700000000000900, "error");
        assert_eq!(line, format!("{{\"trace_id\":\"{T}\",\"span_id\":\"{S}\",\"parent_id\":\"\",\"service\":\"orders\",\"kind\":\"client\",\"peer\":\"pricing\",\"start_us\":1700000000000001,\"end_us\":1700000000000900,\"status\":\"error\"}}"));
    }
}
