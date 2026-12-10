use crate::logging::Logger;
use crate::tls::{connect_direct_ws, connect_fronted_ws, WsStream};
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::net::TcpStream;
use tokio::sync::mpsc;
use tokio::task::JoinHandle;
use tokio_rustls::TlsConnector;

pub const WHITE_SNI_LIST: &[&str] = &["vk.com", "mail.ru", "ya.ru", "yandex.ru", "ok.ru"];
static CF_POOL_CURSOR: AtomicUsize = AtomicUsize::new(0);

/// Plain TCP to DC IPs only starts after this head start for the WebSocket
/// routes. A TCP connect needs no TLS/WS handshake, so it used to win every
/// race even where DPI lets the SYN through and then resets the session.
const DIRECT_TCP_DELAY: Duration = Duration::from_millis(3000);
/// After Telegram closes a direct TCP session without a single byte, skip
/// that address for a while instead of handing it every new connection.
/// Kept per address: one dead IP must not disable the DCs that work.
const DIRECT_TCP_COOLDOWN: Duration = Duration::from_secs(600);
static DIRECT_TCP_BLOCKED: Mutex<BTreeMap<String, u64>> = Mutex::new(BTreeMap::new());

fn now_millis() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_millis() as u64)
        .unwrap_or(0)
}

/// Called by the relay when Telegram closed a direct TCP backend before
/// sending anything.
pub fn mark_direct_tcp_dead(address: &str) {
    DIRECT_TCP_BLOCKED
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .insert(
            address.to_string(),
            now_millis() + DIRECT_TCP_COOLDOWN.as_millis() as u64,
        );
}

fn direct_tcp_allowed(address: &str) -> bool {
    let now = now_millis();
    let mut blocked = DIRECT_TCP_BLOCKED
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    blocked.retain(|_, until| *until > now);
    !blocked.contains_key(address)
}

/// Addresses that accept plain MTProto for exactly this DC. Unlike the
/// fronting IPs in get_dc_ips(), a TCP session to another DC's server gets
/// no answer, which used to look like DPI and pause the route.
pub fn get_dc_tcp_ips(dc: u8) -> &'static [&'static str] {
    match dc {
        1 => &["149.154.175.53", "149.154.175.50"],
        2 => &["149.154.167.51", "149.154.167.50"],
        3 => &["149.154.175.100"],
        4 => &["149.154.167.91", "149.154.167.92"],
        5 => &["149.154.171.5", "91.108.56.130"],
        _ => &[],
    }
}

pub enum BackendStream {
    WebSocket(WsStream),
    Tcp(TcpStream),
}

pub struct BackendConn {
    pub stream: BackendStream,
    pub description: String,
    /// "ip:port" for direct TCP backends.
    pub tcp_address: Option<String>,
}

pub fn get_dc_ips(dc: u8) -> &'static [&'static str] {
    match dc {
        1 => &[
            "149.154.175.50",
            "149.154.175.53",
            "149.154.174.100",
            "149.154.175.209",
            "149.154.167.220",
        ],
        2 => &[
            "149.154.167.50",
            "149.154.167.51",
            "149.154.167.99",
            "149.154.167.220",
        ],
        3 => &[
            "149.154.175.100",
            "149.154.174.100",
            "149.154.175.209",
            "149.154.167.220",
        ],
        4 => &["149.154.167.91", "149.154.167.99", "149.154.167.220"],
        5 => &[
            "91.108.56.130",
            "149.154.171.5",
            "149.154.170.100",
            "149.154.171.237",
            "149.154.170.96",
            "149.154.171.236",
            "149.154.167.220",
        ],
        _ => &[
            "149.154.167.220",
            "149.154.167.99",
            "149.154.175.53",
            "91.108.56.130",
        ],
    }
}

pub fn candidate_hosts(dc: u8, media: bool) -> Vec<String> {
    let names: &[&str] = match (dc, media) {
        (1, false) => &[
            "kws1.web.telegram.org",
            "pluto-1.web.telegram.org",
            "kws1-1.web.telegram.org",
        ],
        (1, true) => &[
            "pluto-1.web.telegram.org",
            "kws1-1.web.telegram.org",
            "kws1.web.telegram.org",
        ],
        (2, false) => &[
            "kws2.web.telegram.org",
            "venus-1.web.telegram.org",
            "kws2-1.web.telegram.org",
        ],
        (2, true) => &[
            "venus-1.web.telegram.org",
            "kws2-1.web.telegram.org",
            "kws2.web.telegram.org",
        ],
        (3, false) => &[
            "kws3.web.telegram.org",
            "aurora-1.web.telegram.org",
            "kws3-1.web.telegram.org",
        ],
        (3, true) => &[
            "aurora-1.web.telegram.org",
            "kws3-1.web.telegram.org",
            "kws3.web.telegram.org",
        ],
        (4, false) => &[
            "kws4.web.telegram.org",
            "vesta-1.web.telegram.org",
            "kws4-1.web.telegram.org",
        ],
        (4, true) => &[
            "vesta-1.web.telegram.org",
            "kws4-1.web.telegram.org",
            "kws4.web.telegram.org",
        ],
        (5, false) => &[
            "kws5.web.telegram.org",
            "flora-1.web.telegram.org",
            "kws5-1.web.telegram.org",
        ],
        (5, true) => &[
            "flora-1.web.telegram.org",
            "kws5-1.web.telegram.org",
            "kws5.web.telegram.org",
        ],
        _ => &["kws2.web.telegram.org"],
    };
    names.iter().map(|name| (*name).to_string()).collect()
}

pub fn cf_relay_host(dc: u8, domain: &str) -> String {
    format!("kws{dc}.{domain}")
}

pub fn decode_cf_domains() -> Vec<String> {
    const ENCODED: &[&str] = &[
        "virkgj.com",
        "vmmzovy.com",
        "mkuosckvso.com",
        "zaewayzmplad.com",
        "twdmbzcm.com",
        "awzwsldi.com",
        "clngqrflngqin.com",
        "tjacxbqtj.com",
        "bxaxtxmrw.com",
        "dmohrsgmohcrwb.com",
        "vwbmtmoi.com",
        "khgrre.com",
        "ulihssf.com",
        "tmhqsdqmfpmk.com",
        "xwuwoqbm.com",
        "orgcnunpj.com",
        "zhkuldz.com",
        "zypoljnslxa.com",
        "efabnxaowuzs.com",
        "zaftuzsftqdq.com",
    ];
    ENCODED
        .iter()
        .map(|domain| {
            let Some(prefix) = domain.strip_suffix(".com") else {
                return (*domain).to_string();
            };
            let shift = (prefix.chars().filter(|ch| ch.is_ascii_alphabetic()).count() % 26) as u8;
            let mut result = String::with_capacity(domain.len());
            for ch in prefix.bytes() {
                if ch.is_ascii_lowercase() {
                    result.push((b'a' + (ch - b'a' + 26 - shift) % 26) as char);
                } else if ch.is_ascii_uppercase() {
                    result.push((b'A' + (ch - b'A' + 26 - shift) % 26) as char);
                } else {
                    result.push(ch as char);
                }
            }
            result.push_str(".co.uk");
            result
        })
        .collect()
}

type BackendErrors = Arc<Mutex<BTreeMap<&'static str, (usize, String)>>>;

fn record_error(errors: &BackendErrors, route: &'static str, message: impl Into<String>) {
    let mut errors = errors
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let entry = errors.entry(route).or_insert_with(|| (0, String::new()));
    entry.0 += 1;
    entry.1 = message.into().chars().take(320).collect();
}

pub async fn race_backend_connection(
    dc: u8,
    ips: &'static [&'static str],
    hosts: &[String],
    cf_domains: Arc<Vec<String>>,
    connector: Arc<TlsConnector>,
    logger: &Logger,
    peer: SocketAddr,
) -> Option<BackendConn> {
    if hosts.is_empty() {
        return None;
    }
    let (tx, mut rx) = mpsc::channel::<BackendConn>(1);
    let errors = Arc::new(Mutex::new(BTreeMap::new()));
    let mut tasks: Vec<JoinHandle<()>> = Vec::new();

    for host in hosts {
        let host = host.clone();
        let tx = tx.clone();
        let errors = errors.clone();
        tasks.push(tokio::spawn(async move {
            match tokio::time::timeout(Duration::from_secs(5), connect_direct_ws(&host, "/apiws"))
                .await
            {
                Ok(Ok(stream)) => {
                    let _ = tx
                        .send(BackendConn {
                            stream: BackendStream::WebSocket(stream),
                            description: format!("direct WSS {host}"),
                            tcp_address: None,
                        })
                        .await;
                }
                Ok(Err(error)) => record_error(&errors, "direct-wss", format!("{host}: {error}")),
                Err(_) => record_error(&errors, "direct-wss", format!("{host}: timeout")),
            }
        }));
    }

    for (ip_index, ip) in ips.iter().copied().enumerate() {
        for (sni_index, sni) in WHITE_SNI_LIST.iter().copied().enumerate() {
            let host = hosts[(ip_index + sni_index) % hosts.len()].clone();
            let ip = ip.to_string();
            let sni = sni.to_string();
            let connector = connector.clone();
            let tx = tx.clone();
            let errors = errors.clone();
            tasks.push(tokio::spawn(async move {
                match tokio::time::timeout(
                    Duration::from_secs(5),
                    connect_fronted_ws(&ip, &host, &sni, &connector),
                )
                .await
                {
                    Ok(Ok(stream)) => {
                        let _ = tx
                            .send(BackendConn {
                                stream: BackendStream::WebSocket(stream),
                                description: format!("fronted WSS {ip} via {sni}"),
                                tcp_address: None,
                            })
                            .await;
                    }
                    Ok(Err(error)) => record_error(
                        &errors,
                        "fronted-wss",
                        format!("ip={ip} host={host} sni={sni}: {error}"),
                    ),
                    Err(_) => record_error(
                        &errors,
                        "fronted-wss",
                        format!("ip={ip} sni={sni}: timeout"),
                    ),
                }
            }));
        }
    }

    if !cf_domains.is_empty() {
        let start = CF_POOL_CURSOR.fetch_add(1, Ordering::Relaxed) % cf_domains.len();
        for (index, domain) in cf_domains.iter().enumerate() {
            // The relay workers live on kws{dc}.<domain>; the bare domains
            // have no DNS records, and a query string is rejected with 414.
            let domain = cf_relay_host(dc, domain);
            let tx = tx.clone();
            let errors = errors.clone();
            let delay = (index + start) as u64 * 40;
            tasks.push(tokio::spawn(async move {
                tokio::time::sleep(Duration::from_millis(delay)).await;
                // Same request as direct WSS: the relay answers 404 without
                // the "binary" subprotocol header.
                match tokio::time::timeout(
                    Duration::from_millis(6500),
                    connect_direct_ws(&domain, "/apiws"),
                )
                .await
                {
                    Ok(Ok(stream)) => {
                        let _ = tx
                            .send(BackendConn {
                                stream: BackendStream::WebSocket(stream),
                                description: format!("Cloudflare WSS {domain}"),
                                tcp_address: None,
                            })
                            .await;
                    }
                    Ok(Err(error)) => record_error(&errors, "cf-wss", format!("{domain}: {error}")),
                    Err(_) => record_error(&errors, "cf-wss", format!("{domain}: timeout")),
                }
            }));
        }
    }

    for ip in get_dc_tcp_ips(dc).iter().copied() {
        for port in [443_u16, 80, 5222] {
            let address = format!("{ip}:{port}");
            if !direct_tcp_allowed(&address) {
                record_error(
                    &errors,
                    "direct-tcp",
                    format!("{address}: skipped, recently closed with no data"),
                );
                continue;
            }
            let tx = tx.clone();
            let errors = errors.clone();
            tasks.push(tokio::spawn(async move {
                tokio::time::sleep(DIRECT_TCP_DELAY).await;
                match tokio::time::timeout(
                    Duration::from_millis(4500),
                    TcpStream::connect(&address),
                )
                .await
                {
                    Ok(Ok(stream)) => {
                        let _ = tx
                            .send(BackendConn {
                                stream: BackendStream::Tcp(stream),
                                description: format!("direct MTProto TCP {address}"),
                                tcp_address: Some(address.clone()),
                            })
                            .await;
                    }
                    Ok(Err(error)) => {
                        record_error(&errors, "direct-tcp", format!("{address}: {error}"))
                    }
                    Err(_) => record_error(&errors, "direct-tcp", format!("{address}: timeout")),
                }
            }));
        }
    }
    drop(tx);

    let result = tokio::time::timeout(Duration::from_secs(12), rx.recv())
        .await
        .ok()
        .flatten();
    for task in tasks {
        task.abort();
    }
    if let Some(backend) = result {
        logger
            .info(format!(
                "[{peer}] connected via {} to DC{dc}",
                backend.description
            ))
            .await;
        return Some(backend);
    }
    let failures: Vec<_> = errors
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .iter()
        .map(|(route, (count, sample))| (*route, *count, sample.clone()))
        .collect();
    for (route, count, sample) in failures {
        logger
            .warn(format!(
                "[{peer}] DC{dc} route={route} failures={count} last={sample}"
            ))
            .await;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tcp_ips_belong_to_their_dc() {
        assert!(get_dc_tcp_ips(3).iter().all(|ip| *ip != "149.154.167.220"));
        assert!(get_dc_tcp_ips(9).is_empty());
        for dc in 1..=5 {
            assert!(!get_dc_tcp_ips(dc).is_empty());
        }
    }

    #[test]
    fn dead_tcp_address_is_skipped_alone() {
        mark_direct_tcp_dead("192.0.2.1:443");
        assert!(!direct_tcp_allowed("192.0.2.1:443"));
        assert!(direct_tcp_allowed("192.0.2.1:80"));
    }

    #[test]
    fn cf_relay_uses_dc_subdomain() {
        assert_eq!(cf_relay_host(2, "example.co.uk"), "kws2.example.co.uk");
    }

    #[test]
    fn cf_pool_decodes_to_co_uk() {
        let domains = decode_cf_domains();
        assert!(!domains.is_empty());
        assert!(domains.iter().all(|d| d.ends_with(".co.uk")));
    }
}
