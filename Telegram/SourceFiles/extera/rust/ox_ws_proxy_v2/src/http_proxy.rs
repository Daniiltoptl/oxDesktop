use crate::logging::Logger;
use crate::tls::{connect_fronted_http, ProxyError};
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;

const BAD_REQUEST: &[u8] = b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n";
const BAD_GATEWAY: &[u8] = b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n";
const SELF_RESPONSE: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: 13\r\n\r\noxWsProxy OK\n";
const SAFE_SNI: &[&str] = &["vk.com", "mail.ru", "ya.ru", "yandex.ru", "ok.ru"];

pub async fn looks_like_http(stream: &TcpStream) -> bool {
    let mut buf = [0u8; 16];
    match stream.peek(&mut buf).await {
        Ok(n) => [
            b"GET ".as_slice(),
            b"POST ",
            b"HEAD ",
            b"PUT ",
            b"DELETE ",
            b"OPTIONS ",
            b"CONNECT ",
            b"PATCH ",
        ]
        .iter()
        .any(|prefix| prefix.starts_with(&buf[..n]) || buf[..n].starts_with(prefix)),
        Err(_) => false,
    }
}

pub async fn handle(
    mut client: TcpStream,
    peer: SocketAddr,
    port: u16,
    connector: Arc<TlsConnector>,
    logger: Logger,
) {
    let (header, excess) = match read_header(&mut client).await {
        Some(v) => v,
        None => {
            let _ = client.write_all(BAD_REQUEST).await;
            return;
        }
    };
    let mut lines = header.split("\r\n");
    let request = match lines.next().and_then(|line| {
        let mut p = line.split_whitespace();
        Some((p.next()?.to_string(), p.next()?.to_string()))
    }) {
        Some(v) => v,
        None => {
            let _ = client.write_all(BAD_REQUEST).await;
            return;
        }
    };
    let (method, target) = request;
    let raw: Vec<String> = lines
        .filter(|line| !line.is_empty())
        .map(str::to_string)
        .collect();
    let host_header = raw.iter().find_map(|line| {
        let (k, v) = line.split_once(':')?;
        k.trim()
            .eq_ignore_ascii_case("host")
            .then(|| v.trim().to_string())
    });
    if method.eq_ignore_ascii_case("CONNECT") {
        let (host, dest_port) = match host_port(&target, 443) {
            Some(v) => v,
            None => {
                let _ = client.write_all(BAD_REQUEST).await;
                return;
            }
        };
        if is_self(&host, dest_port, port) {
            let _ = client.write_all(BAD_GATEWAY).await;
            return;
        }
        match tokio::time::timeout(
            Duration::from_secs(10),
            TcpStream::connect((host.as_str(), dest_port)),
        )
        .await
        {
            Ok(Ok(mut upstream)) => {
                if client
                    .write_all(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    .await
                    .is_err()
                {
                    return;
                }
                if !excess.is_empty() && upstream.write_all(&excess).await.is_err() {
                    return;
                }
                let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
            }
            _ => {
                let _ = client.write_all(BAD_GATEWAY).await;
                logger
                    .warn(format!("[{peer}] CONNECT failed to {host}:{dest_port}"))
                    .await;
            }
        }
        return;
    }
    let tls_hint = raw.iter().any(|line| {
        line.split_once(':')
            .is_some_and(|(k, v)| k.trim().eq_ignore_ascii_case("x-ox-tls") && v.trim() == "1")
    });
    let parsed = parse_target(&target, host_header.as_deref(), tls_hint);
    let (tls, host, dest_port, path) = match parsed {
        Some(v) => v,
        None => {
            let _ = client.write_all(BAD_REQUEST).await;
            return;
        }
    };
    if is_self(&host, dest_port, port) {
        let _ = client.write_all(SELF_RESPONSE).await;
        return;
    }
    let mut request = format!("{method} {path} HTTP/1.1\r\n");
    let mut has_host = false;
    for line in raw.iter() {
        let key = line.split_once(':').map(|(k, _)| k.trim()).unwrap_or("");
        if key.eq_ignore_ascii_case("connection")
            || key.eq_ignore_ascii_case("proxy-connection")
            || key.eq_ignore_ascii_case("x-ox-tls")
        {
            continue;
        }
        if key.eq_ignore_ascii_case("host") {
            has_host = true;
        }
        request.push_str(line);
        request.push_str("\r\n");
    }
    if !has_host {
        request.push_str(&format!("Host: {host}\r\n"));
    }
    request.push_str("Connection: close\r\n\r\n");
    logger
        .info(format!(
            "[{peer}] HTTP {method} {}://{host}:{dest_port}{path}",
            if tls { "https" } else { "http" }
        ))
        .await;
    if !tls {
        match tokio::time::timeout(
            Duration::from_secs(10),
            TcpStream::connect((host.as_str(), dest_port)),
        )
        .await
        {
            Ok(Ok(mut upstream)) => {
                if upstream.write_all(request.as_bytes()).await.is_ok()
                    && (excess.is_empty() || upstream.write_all(&excess).await.is_ok())
                {
                    let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
                }
            }
            _ => {
                let _ = client.write_all(BAD_GATEWAY).await;
            }
        }
        return;
    }
    let mut names = vec![host.as_str()];
    if !is_github_host(&host) {
        names.extend_from_slice(SAFE_SNI);
    }
    for sni in names {
        let result: Result<tokio_rustls::client::TlsStream<TcpStream>, ProxyError> =
            tokio::time::timeout(
                Duration::from_secs(8),
                connect_fronted_http(&host, dest_port, sni, &connector),
            )
            .await
            .ok()
            .and_then(Result::ok)
            .ok_or_else(|| "TLS connection timeout or certificate validation failed".into());
        if let Ok(mut upstream) = result {
            if upstream.write_all(request.as_bytes()).await.is_err() {
                return;
            }
            if !excess.is_empty() && upstream.write_all(&excess).await.is_err() {
                return;
            }
            let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
            return;
        }
    }
    let _ = client.write_all(BAD_GATEWAY).await;
}

async fn read_header(stream: &mut TcpStream) -> Option<(String, Vec<u8>)> {
    let mut data = Vec::new();
    let mut chunk = [0u8; 4096];
    loop {
        let n = stream.read(&mut chunk).await.ok()?;
        if n == 0 {
            return None;
        }
        data.extend_from_slice(&chunk[..n]);
        if let Some(index) = data.windows(4).position(|w| w == b"\r\n\r\n") {
            let rest = data.split_off(index + 4);
            data.truncate(index);
            return Some((String::from_utf8_lossy(&data).into_owned(), rest));
        }
        if data.len() > 32768 {
            return None;
        }
    }
}

fn host_port(text: &str, default: u16) -> Option<(String, u16)> {
    let text = text.trim();
    if let Some(rest) = text.strip_prefix('[') {
        let end = rest.find(']')?;
        let host = &rest[..end];
        let suffix = &rest[end + 1..];
        let port = if suffix.is_empty() {
            default
        } else {
            suffix.strip_prefix(':')?.parse().ok()?
        };
        return Some((host.to_string(), port));
    }
    if let Some((host, port)) = text.rsplit_once(':') {
        if !host.is_empty() && !host.contains(':') {
            return Some((host.to_string(), port.parse().ok()?));
        }
    }
    (!text.is_empty()).then(|| (text.to_string(), default))
}

fn parse_target(
    target: &str,
    host_header: Option<&str>,
    tls_hint: bool,
) -> Option<(bool, String, u16, String)> {
    for (scheme, tls, default) in [
        ("https://", true, 443u16),
        ("http://", tls_hint, if tls_hint { 443 } else { 80 }),
    ] {
        if let Some(rest) = target.strip_prefix(scheme) {
            let (authority, path) = rest.split_once('/').unwrap_or((rest, ""));
            let (host, port) = host_port(authority, default)?;
            return Some((tls, host, port, format!("/{path}")));
        }
    }
    let (host, port) = host_port(host_header?, if tls_hint { 443 } else { 80 })?;
    Some((
        tls_hint,
        host,
        port,
        if target.starts_with('/') {
            target.to_string()
        } else {
            format!("/{target}")
        },
    ))
}

fn is_self(host: &str, dest_port: u16, listen: u16) -> bool {
    (host.eq_ignore_ascii_case("127.0.0.1") || host.eq_ignore_ascii_case("localhost"))
        && dest_port == listen
}
fn is_github_host(host: &str) -> bool {
    matches!(
        host.to_ascii_lowercase().as_str(),
        "github.com"
            | "api.github.com"
            | "raw.githubusercontent.com"
            | "objects.githubusercontent.com"
            | "githubusercontent.com"
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses_absolute_and_connect_targets() {
        assert_eq!(
            host_port("example.com:8443", 443),
            Some(("example.com".into(), 8443))
        );
        assert_eq!(
            parse_target("https://example.com/a", None, false),
            Some((true, "example.com".into(), 443, "/a".into()))
        );
    }
    #[test]
    fn blocks_proxy_loop() {
        assert!(is_self("localhost", 1443, 1443));
        assert!(!is_self("localhost", 443, 1443));
    }
}
