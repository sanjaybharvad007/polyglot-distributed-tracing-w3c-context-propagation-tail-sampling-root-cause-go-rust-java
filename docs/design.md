# Design

## Why arguments and not a configuration file

Every node takes `key=value` arguments. A shared JSON topology file would have been tidier, and it would
have required a JSON reader in Java and Rust, which have none in their standard libraries. The nodes use
nothing outside their standard libraries, so that the comparison between languages is a comparison of the
languages and not of six dependency choices.

## The nodes

| Language | HTTP server | HTTP client | Random ids |
|---|---|---|---|
| Go | `net/http` | `net/http` | `crypto/rand` |
| Python | `http.server`, one thread per request | `http.client` | `secrets` |
| Java | `com.sun.net.httpserver` with a cached thread pool | `java.net.http` | `SecureRandom` |
| TypeScript | `node:http` | `node:http` | `node:crypto` |
| Rust | written here on `TcpListener`, one thread per connection | written here on `TcpStream` | `/dev/urandom` |
| Ruby | written here on `TCPServer`, one thread per connection | `net/http` | `SecureRandom` |

Rust and Ruby have no HTTP server in their standard libraries; theirs are short and
handle exactly what this system sends: a request line, headers, no body, `Connection: close`.

### Exporting after the reply

A node sends its spans to the collector only after it has answered its caller, so the caller never waits
for the collector. Go and Python hand the export to another thread; Node does it in the callback that
fires when the reply has been written; Java, Rust and Ruby do it on the handler thread after closing the
reply. A collector that is down costs a node nothing but a refused connection.
