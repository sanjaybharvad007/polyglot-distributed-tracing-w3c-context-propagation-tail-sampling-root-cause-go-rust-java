# Specification

Six programs in six languages implement this document. They share no code. What keeps them compatible is
this text, the vectors in `traceparent_vectors.txt`, and the differential test that runs all six on the
same generated input.

## 1. Trace context

A request carries its trace in the `traceparent` header, as defined by the W3C Trace Context
recommendation:

```text
00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01
│  │                                │                └ flags, 2 hex digits; bit 0 = sampled
│  │                                └ id of the caller's span, 16 hex digits
│  └ trace id, 32 hex digits
└ version
```

### Parsing

1. Remove spaces (0x20) and horizontal tabs (0x09) from both ends. Remove nothing else.
2. The result must be at least 55 bytes long.
3. Bytes 0-1 are the version, bytes 3-34 the trace id, bytes 36-51 the span id, bytes 53-54 the flags.
   Bytes 2, 35 and 52 must be `-`.
4. Version, trace id, span id and flags consist only of `0`-`9` and `a`-`f`. Upper case is invalid.
5. Version `ff` is invalid. A trace id or span id of all zeros is invalid.
6. If the version is `00`, the length must be exactly 55.
7. For any other version, either the length is 55 or byte 55 is `-`; whatever follows is ignored.

Step 1 is where independent implementations drift apart: every language has a convenient "trim" function
and no two of them remove the same set of characters. See finding 1 in the README.

### What a service does with it

- A valid header: the service's server span gets the header's trace id and, as parent, the header's span id.
- No header, or an invalid one: the service starts a new trace with flags `01`. Its server span has no parent.
- For each call it makes, the service creates a client span and sends
  `00-<trace id>-<client span id>-<flags>`. Flags are passed on unchanged.
