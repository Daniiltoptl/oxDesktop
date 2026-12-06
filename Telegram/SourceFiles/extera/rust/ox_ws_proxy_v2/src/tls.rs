use rustls::pki_types::ServerName;
use rustls::RootCertStore;
use std::error::Error;
use std::sync::Arc;
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::http::HeaderValue;
use tokio_tungstenite::WebSocketStream;
use tokio_tungstenite::{client_async, connect_async, MaybeTlsStream};

pub type WsStream = WebSocketStream<MaybeTlsStream<TcpStream>>;
pub type ProxyError = Box<dyn Error + Send + Sync>;

pub fn create_verified_connector() -> TlsConnector {
    let roots = RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let config = rustls::ClientConfig::builder()
        .with_root_certificates(roots)
        .with_no_client_auth();
    TlsConnector::from(Arc::new(config))
}

pub async fn connect_direct_ws(host: &str, path_and_query: &str) -> Result<WsStream, ProxyError> {
    let uri = format!("wss://{host}{path_and_query}");
    let mut request = uri.into_client_request()?;
    request
        .headers_mut()
        .insert("Sec-WebSocket-Protocol", HeaderValue::from_static("binary"));
    let (stream, _) = connect_async(request).await?;
    Ok(stream)
}

pub async fn connect_fronted_ws(
    dc_ip: &str,
    target_host: &str,
    sni: &str,
    connector: &TlsConnector,
) -> Result<WsStream, ProxyError> {
    let tcp = TcpStream::connect((dc_ip, 443)).await?;
    let _ = tcp.set_nodelay(true);
    let server_name = ServerName::try_from(sni.to_owned())?;
    // Validate the certificate chain and hostname against the SNI. The target
    // HTTP Host header can differ for domain-fronted routes; TLS identity cannot.
    let tls = connector.connect(server_name, tcp).await?;
    let stream = MaybeTlsStream::Rustls(tls);
    let uri = format!("wss://{target_host}/apiws");
    let mut request = uri.into_client_request()?;
    request
        .headers_mut()
        .insert("Host", HeaderValue::from_str(target_host)?);
    request
        .headers_mut()
        .insert("Sec-WebSocket-Protocol", HeaderValue::from_static("binary"));
    let (stream, _) = client_async(request, stream).await?;
    Ok(stream)
}

pub async fn connect_fronted_http(
    host: &str,
    port: u16,
    sni: &str,
    connector: &TlsConnector,
) -> Result<tokio_rustls::client::TlsStream<TcpStream>, ProxyError> {
    let tcp = TcpStream::connect((host, port)).await?;
    let _ = tcp.set_nodelay(true);
    let server_name = ServerName::try_from(sni.to_owned())?;
    Ok(connector.connect(server_name, tcp).await?)
}
