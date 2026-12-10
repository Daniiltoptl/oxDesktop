use crate::config::Config;
use crate::http_proxy;
use crate::logging::Logger;
use crate::protocol::parse_client_handshake;
use crate::relay;
use crate::routing::{candidate_hosts, decode_cf_domains, get_dc_ips, race_backend_connection};
use crate::tls::create_verified_connector;
use crate::watchdog;
use std::net::SocketAddr;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Arc;
use tokio::io::AsyncReadExt;
use tokio::net::{TcpListener, TcpStream};
use tokio_rustls::TlsConnector;

/// Connections in a row for which every route failed. Reset by any success.
static FAILED_IN_ROW: AtomicU32 = AtomicU32::new(0);

/// After this many total failures in a row the log gets a plain hint.
const FAILURE_HINT_AFTER: u32 = 3;
const FAILURE_HINT_EVERY: u32 = 50;

pub async fn run() -> Result<(), Box<dyn std::error::Error>> {
    let config = Config::parse(std::env::args().skip(1))
        .map_err(|error| format!("invalid arguments: {error}"))?;
    if let Some(pid) = config.parent_pid {
        watchdog::start_watchdog(pid);
    }
    let logger = Logger::new(config.log_file.clone());
    let connector = Arc::new(create_verified_connector());
    let cf_domains = Arc::new(decode_cf_domains());
    let listener = TcpListener::bind(SocketAddr::from(([127, 0, 0, 1], config.port))).await?;
    logger
        .info(format!("listening on 127.0.0.1:{}", config.port))
        .await;
    let secret = Arc::new(config.secret);
    loop {
        let (socket, peer) = listener.accept().await?;
        let secret = secret.clone();
        let connector = connector.clone();
        let cf_domains = cf_domains.clone();
        let logger = logger.clone();
        let port = config.port;
        tokio::spawn(async move {
            handle_client(socket, peer, port, secret, connector, cf_domains, logger).await;
        });
    }
}

async fn handle_client(
    mut client: TcpStream,
    peer: SocketAddr,
    port: u16,
    secret: Arc<Vec<u8>>,
    connector: Arc<TlsConnector>,
    cf_domains: Arc<Vec<String>>,
    logger: Logger,
) {
    let mut peek = [0u8; 16];
    let n = match client.peek(&mut peek).await {
        Ok(n) if n > 0 => n,
        _ => return,
    };
    if http_prefix(&peek[..n]) {
        if n < 8 && (b"CONNECT ".starts_with(&peek[..n]) || b"GET ".starts_with(&peek[..n])) {
            tokio::time::sleep(std::time::Duration::from_millis(15)).await;
        }
        if http_proxy::looks_like_http(&client).await {
            http_proxy::handle(client, peer, port, connector, logger).await;
            return;
        }
    }
    let mut raw = [0u8; 64];
    if client.read_exact(&mut raw).await.is_err() {
        return;
    }
    let handshake = match parse_client_handshake(raw, &secret) {
        Ok(value) => value,
        Err(error) => {
            logger
                .warn(format!("[{peer}] rejected MTProto handshake: {error}"))
                .await;
            return;
        }
    };
    let dc_abs = handshake.dc_index.unsigned_abs();
    let dc = if (1..=5).contains(&dc_abs) {
        dc_abs as u8
    } else {
        2
    };
    let hosts = candidate_hosts(dc, handshake.is_media);
    let backend = race_backend_connection(
        dc,
        get_dc_ips(dc),
        &hosts,
        cf_domains,
        connector,
        &logger,
        peer,
    )
    .await;
    match backend {
        Some(backend) => {
            FAILED_IN_ROW.store(0, Ordering::Relaxed);
            relay::relay(client, peer, handshake, backend, logger).await
        }
        None => {
            logger
                .warn(format!("[{peer}] no route available for DC{dc}"))
                .await;
            let failed = FAILED_IN_ROW.fetch_add(1, Ordering::Relaxed) + 1;
            if failed == FAILURE_HINT_AFTER
                || (failed > FAILURE_HINT_AFTER && failed % FAILURE_HINT_EVERY == 0)
            {
                logger
                    .warn(format!(
                        "{failed} connections in a row failed on every route, \
                         including direct TCP to Telegram. The network blocks \
                         this process: check the firewall / antivirus rules for \
                         ox_ws_proxy.exe or a VPN that only covers some apps, \
                         or turn the built-in proxy off."
                    ))
                    .await;
            }
        }
    }
}

fn http_prefix(bytes: &[u8]) -> bool {
    [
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
    .any(|prefix| prefix.starts_with(bytes) || bytes.starts_with(prefix))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn recognizes_supported_http_methods_only() {
        assert!(http_prefix(b"CONNECT "));
        assert!(http_prefix(b"GE"));
        assert!(!http_prefix(b"\xef\xef\xef\xef"));
    }
}
