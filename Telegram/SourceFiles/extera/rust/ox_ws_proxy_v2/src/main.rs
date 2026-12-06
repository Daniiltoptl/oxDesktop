mod config;
mod http_proxy;
mod logging;
mod protocol;
mod relay;
mod routing;
mod server;
mod tls;
mod watchdog;

#[tokio::main]
async fn main() {
    if let Err(error) = server::run().await {
        eprintln!("oxWsProxy: {error}");
        std::process::exit(1);
    }
}
