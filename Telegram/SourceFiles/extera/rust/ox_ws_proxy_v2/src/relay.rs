use crate::logging::Logger;
use crate::protocol::{generate_relay_handshake, ClientHandshake, MsgSplitter};
use crate::routing::{BackendConn, BackendStream};
use crate::tls::WsStream;
use ctr::cipher::StreamCipher;
use futures_util::{SinkExt, StreamExt};
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::Mutex;
use tokio_tungstenite::tungstenite::Message;

pub async fn relay(
    client: TcpStream,
    peer: SocketAddr,
    mut handshake: ClientHandshake,
    backend: BackendConn,
    logger: Logger,
) {
    let dc_index = handshake.dc_index;
    let dc_id = handshake.dc_id;
    let relay = generate_relay_handshake(handshake.transport, dc_index);
    let mut to_server = relay.encrypt_to_server;
    let mut from_server = relay.decrypt_from_server;
    let _ = client.set_nodelay(true);
    let (mut client_read, mut client_write) = client.into_split();
    let mut up_bytes = 0u64;
    let mut down_bytes = 0u64;
    match backend.stream {
        BackendStream::Tcp(mut tcp) => {
            if tcp.write_all(&relay.bytes).await.is_err() {
                return;
            }
            let (mut tcp_read, mut tcp_write) = tcp.into_split();
            let (up, down) = tokio::select! {
                up = async {
                    let mut transferred = 0u64;
                    let mut buf = vec![0u8; 64 * 1024];
                    loop { let n = match client_read.read(&mut buf).await { Ok(0) | Err(_) => break, Ok(n) => n };
                        transferred += n as u64;
                        let mut clear = buf[..n].to_vec(); handshake.decrypt_from_client.apply_keystream(&mut clear);
                        to_server.apply_keystream(&mut clear); if tcp_write.write_all(&clear).await.is_err() { break; }
                    }
                    transferred
                } => (up, 0),
                down = async {
                    let mut transferred = 0u64;
                    let mut buf = vec![0u8; 64 * 1024];
                    loop { let n = match tcp_read.read(&mut buf).await { Ok(0) | Err(_) => break, Ok(n) => n };
                        transferred += n as u64;
                        let mut clear = buf[..n].to_vec(); from_server.apply_keystream(&mut clear);
                        handshake.encrypt_to_client.apply_keystream(&mut clear); if client_write.write_all(&clear).await.is_err() { break; }
                    }
                    transferred
                } => (0, down),
            };
            up_bytes = up;
            down_bytes = down;
        }
        BackendStream::WebSocket(ws) => {
            ws_relay(
                ws,
                &mut client_read,
                &mut client_write,
                &mut handshake,
                relay.bytes,
                to_server,
                from_server,
                &mut up_bytes,
                &mut down_bytes,
            )
            .await;
        }
    }
    logger.info(format!("[{peer}] DC{dc_id} stream closed ({up_bytes} bytes up, {down_bytes} bytes down; index {dc_index})")).await;
}

async fn ws_relay(
    mut ws: WsStream,
    client_read: &mut tokio::net::tcp::OwnedReadHalf,
    client_write: &mut tokio::net::tcp::OwnedWriteHalf,
    handshake: &mut ClientHandshake,
    init: [u8; 64],
    mut to_server: crate::protocol::Aes256Ctr,
    mut from_server: crate::protocol::Aes256Ctr,
    up_bytes: &mut u64,
    down_bytes: &mut u64,
) {
    if ws
        .send(Message::Binary(init.to_vec().into()))
        .await
        .is_err()
    {
        return;
    }
    let (sink, mut source) = ws.split();
    let sink = Arc::new(Mutex::new(sink));
    let mut splitter = MsgSplitter::new(handshake.transport);
    let upload = async {
        let mut buf = vec![0u8; 64 * 1024];
        let mut pulse = tokio::time::interval(Duration::from_secs(25));
        pulse.tick().await;
        loop {
            let res = tokio::select! { r = client_read.read(&mut buf) => r, _ = pulse.tick() => {
                if sink.lock().await.send(Message::Ping(Vec::new().into())).await.is_err() { break; }
                continue;
            }};
            let n = match res {
                Ok(0) | Err(_) => break,
                Ok(n) => n,
            };
            *up_bytes += n as u64;
            let mut clear = buf[..n].to_vec();
            handshake.decrypt_from_client.apply_keystream(&mut clear);
            let mut encrypted = clear.clone();
            to_server.apply_keystream(&mut encrypted);
            for part in splitter.split(&encrypted, &clear) {
                if sink
                    .lock()
                    .await
                    .send(Message::Binary(part.into()))
                    .await
                    .is_err()
                {
                    return;
                }
            }
        }
        for tail in splitter.flush() {
            let _ = sink.lock().await.send(Message::Binary(tail.into())).await;
        }
    };
    let download = async {
        while let Some(result) = source.next().await {
            let msg = match result {
                Ok(m) => m,
                Err(_) => break,
            };
            match msg {
                Message::Binary(bytes) => {
                    *down_bytes += bytes.len() as u64;
                    let mut clear = bytes.to_vec();
                    from_server.apply_keystream(&mut clear);
                    handshake.encrypt_to_client.apply_keystream(&mut clear);
                    if client_write.write_all(&clear).await.is_err() {
                        break;
                    }
                }
                Message::Ping(bytes) => {
                    if sink.lock().await.send(Message::Pong(bytes)).await.is_err() {
                        break;
                    }
                }
                Message::Close(_) => break,
                _ => {}
            }
        }
    };
    tokio::select! { _ = upload => {}, _ = download => {} }
}
