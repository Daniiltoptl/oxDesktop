use aes::Aes256;
use ctr::cipher::{KeyIvInit, StreamCipher};
use ctr::Ctr128BE;
use rand::RngCore;
use sha2::{Digest, Sha256};

pub type Aes256Ctr = Ctr128BE<Aes256>;

pub const PROTO_TAG_ABRIDGED: [u8; 4] = [0xef, 0xef, 0xef, 0xef];
pub const PROTO_TAG_INTERMEDIATE: [u8; 4] = [0xee, 0xee, 0xee, 0xee];
pub const PROTO_TAG_SECURE: [u8; 4] = [0xdd, 0xdd, 0xdd, 0xdd];

const HANDSHAKE_LEN: usize = 64;
const KEY_LEN: usize = 32;
const IV_LEN: usize = 16;
const SKIP_LEN: usize = 8;
const MAX_PACKET_LEN: usize = 16 * 1024 * 1024;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Transport {
    Abridged,
    Intermediate,
    PaddedIntermediate,
}

impl Transport {
    fn from_tag(tag: [u8; 4]) -> Option<Self> {
        match tag {
            PROTO_TAG_ABRIDGED => Some(Self::Abridged),
            PROTO_TAG_INTERMEDIATE => Some(Self::Intermediate),
            PROTO_TAG_SECURE => Some(Self::PaddedIntermediate),
            _ => None,
        }
    }

    pub fn tag(self) -> [u8; 4] {
        match self {
            Self::Abridged => PROTO_TAG_ABRIDGED,
            Self::Intermediate => PROTO_TAG_INTERMEDIATE,
            Self::PaddedIntermediate => PROTO_TAG_SECURE,
        }
    }
}

#[derive(Debug, Eq, PartialEq)]
pub enum HandshakeError {
    InvalidSecretLength,
    UnsupportedTransport([u8; 4]),
}

impl std::fmt::Display for HandshakeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidSecretLength => write!(f, "MTProto proxy secret must be exactly 16 bytes"),
            Self::UnsupportedTransport(tag) => write!(
                f,
                "unsupported MTProto transport tag {:02x}{:02x}{:02x}{:02x}",
                tag[0], tag[1], tag[2], tag[3]
            ),
        }
    }
}

impl std::error::Error for HandshakeError {}

pub struct ClientHandshake {
    pub dc_index: i16,
    pub dc_id: u16,
    pub is_media: bool,
    pub transport: Transport,
    pub decrypt_from_client: Aes256Ctr,
    pub encrypt_to_client: Aes256Ctr,
}

pub fn parse_client_handshake(
    mut handshake: [u8; HANDSHAKE_LEN],
    secret: &[u8],
) -> Result<ClientHandshake, HandshakeError> {
    if secret.len() != 16 {
        return Err(HandshakeError::InvalidSecretLength);
    }

    // Both directions derive their keys from the bytes exactly as received.
    // Keep a copy: the buffer below is decrypted in place to read the tag.
    let raw = handshake;

    let mut dec_hasher = Sha256::new();
    dec_hasher.update(&raw[SKIP_LEN..SKIP_LEN + KEY_LEN]);
    dec_hasher.update(secret);
    let dec_key = dec_hasher.finalize();
    let dec_iv = raw[SKIP_LEN + KEY_LEN..SKIP_LEN + KEY_LEN + IV_LEN].to_vec();
    let mut handshake_decryptor = Aes256Ctr::new_from_slices(&dec_key, &dec_iv)
        .expect("SHA-256 key and 16-byte IV have valid lengths");
    handshake_decryptor.apply_keystream(&mut handshake);

    let tag = [handshake[56], handshake[57], handshake[58], handshake[59]];
    let transport = Transport::from_tag(tag).ok_or(HandshakeError::UnsupportedTransport(tag))?;
    let dc_index = i16::from_le_bytes([handshake[60], handshake[61]]);
    let dc_id = dc_index.unsigned_abs();

    let mut decrypt_from_client = Aes256Ctr::new_from_slices(&dec_key, &dec_iv)
        .expect("SHA-256 key and 16-byte IV have valid lengths");
    decrypt_from_client.apply_keystream(&mut [0_u8; HANDSHAKE_LEN]);

    let mut enc_key_iv = raw[SKIP_LEN..SKIP_LEN + KEY_LEN + IV_LEN].to_vec();
    enc_key_iv.reverse();
    let mut enc_hasher = Sha256::new();
    enc_hasher.update(&enc_key_iv[..KEY_LEN]);
    enc_hasher.update(secret);
    let enc_key = enc_hasher.finalize();
    let enc_iv = &enc_key_iv[KEY_LEN..KEY_LEN + IV_LEN];
    let encrypt_to_client = Aes256Ctr::new_from_slices(&enc_key, enc_iv)
        .expect("SHA-256 key and 16-byte IV have valid lengths");

    Ok(ClientHandshake {
        dc_index,
        dc_id,
        is_media: dc_index < 0,
        transport,
        decrypt_from_client,
        encrypt_to_client,
    })
}

pub struct RelayHandshake {
    pub bytes: [u8; HANDSHAKE_LEN],
    pub encrypt_to_server: Aes256Ctr,
    pub decrypt_from_server: Aes256Ctr,
}

pub fn generate_relay_handshake(transport: Transport, dc_index: i16) -> RelayHandshake {
    let mut rng = rand::thread_rng();
    let mut random = [0_u8; HANDSHAKE_LEN];

    loop {
        rng.fill_bytes(&mut random);
        let header = &random[..4];
        if random[0] == 0xef
            || header == b"HEAD"
            || header == b"POST"
            || header == b"GET "
            || header == &PROTO_TAG_INTERMEDIATE
            || header == &PROTO_TAG_SECURE
            || header == [0x16, 0x03, 0x01, 0x02]
            || header == b"OPTI"
            || &random[4..8] == [0, 0, 0, 0]
        {
            continue;
        }
        break;
    }

    let key = random[SKIP_LEN..SKIP_LEN + KEY_LEN].to_vec();
    let iv = random[SKIP_LEN + KEY_LEN..SKIP_LEN + KEY_LEN + IV_LEN].to_vec();
    let mut encrypt_to_server = Aes256Ctr::new_from_slices(&key, &iv)
        .expect("32-byte key and 16-byte IV have valid lengths");
    let mut decrypt_key_iv = random[SKIP_LEN..SKIP_LEN + KEY_LEN + IV_LEN].to_vec();
    decrypt_key_iv.reverse();
    let mut decrypt_from_server =
        Aes256Ctr::new_from_slices(&decrypt_key_iv[..KEY_LEN], &decrypt_key_iv[KEY_LEN..])
            .expect("32-byte key and 16-byte IV have valid lengths");

    // Consume the outgoing cipher's 64-byte obfuscation header. Incoming data
    // starts at its own stream offset and must not consume this header.
    let mut encrypted_header = random;
    encrypt_to_server.apply_keystream(&mut encrypted_header);
    let keystream_tail: [u8; 8] =
        std::array::from_fn(|i| encrypted_header[56 + i] ^ random[56 + i]);
    let dc_bytes = dc_index.to_le_bytes();
    let mut suffix_random = [0_u8; 2];
    rng.fill_bytes(&mut suffix_random);
    let clear_tail = [
        transport.tag()[0],
        transport.tag()[1],
        transport.tag()[2],
        transport.tag()[3],
        dc_bytes[0],
        dc_bytes[1],
        suffix_random[0],
        suffix_random[1],
    ];
    let mut bytes = random;
    for i in 0..8 {
        bytes[56 + i] = clear_tail[i] ^ keystream_tail[i];
    }

    RelayHandshake {
        bytes,
        encrypt_to_server,
        decrypt_from_server,
    }
}

pub struct MsgSplitter {
    transport: Transport,
    encrypted: Vec<u8>,
    decrypted: Vec<u8>,
    disabled: bool,
}

enum FrameLength {
    Complete(usize),
    Incomplete,
    Disable,
}

impl MsgSplitter {
    pub fn new(transport: Transport) -> Self {
        Self {
            transport,
            encrypted: Vec::new(),
            decrypted: Vec::new(),
            disabled: false,
        }
    }

    /// Split a decrypted MTProto stream into frames while preserving the exact
    /// encrypted bytes. Unknown, empty, or oversized framing disables splitting
    /// and forwards buffered data unchanged instead of buffering indefinitely.
    pub fn split(&mut self, encrypted: &[u8], decrypted: &[u8]) -> Vec<Vec<u8>> {
        if encrypted.is_empty() {
            return Vec::new();
        }
        if self.disabled {
            return vec![encrypted.to_vec()];
        }
        if encrypted.len() != decrypted.len() {
            self.disabled = true;
            let mut pending = std::mem::take(&mut self.encrypted);
            pending.extend_from_slice(encrypted);
            self.decrypted.clear();
            return vec![pending];
        }

        self.encrypted.extend_from_slice(encrypted);
        self.decrypted.extend_from_slice(decrypted);
        if self.encrypted.len() > MAX_PACKET_LEN + 4 {
            self.disabled = true;
            self.decrypted.clear();
            return vec![std::mem::take(&mut self.encrypted)];
        }

        let mut frames = Vec::new();
        let mut offset = 0;
        while offset < self.encrypted.len() {
            let available = self.encrypted.len() - offset;
            match self.frame_length(offset, available) {
                FrameLength::Incomplete => break,
                FrameLength::Disable => {
                    frames.push(self.encrypted[offset..].to_vec());
                    self.disabled = true;
                    offset = self.encrypted.len();
                    break;
                }
                FrameLength::Complete(length) => {
                    frames.push(self.encrypted[offset..offset + length].to_vec());
                    offset += length;
                }
            }
        }

        if offset != 0 {
            self.encrypted.drain(..offset);
            self.decrypted.drain(..offset);
        }
        frames
    }

    /// Emit the incomplete stream tail once when the client closes.
    pub fn flush(&mut self) -> Vec<Vec<u8>> {
        if self.encrypted.is_empty() {
            return Vec::new();
        }
        self.decrypted.clear();
        vec![std::mem::take(&mut self.encrypted)]
    }

    fn frame_length(&self, offset: usize, available: usize) -> FrameLength {
        match self.transport {
            Transport::Abridged => self.abridged_frame_length(offset, available),
            Transport::Intermediate | Transport::PaddedIntermediate => {
                self.intermediate_frame_length(offset, available)
            }
        }
    }

    fn abridged_frame_length(&self, offset: usize, available: usize) -> FrameLength {
        if available == 0 {
            return FrameLength::Incomplete;
        }
        let first = self.decrypted[offset];
        let (header_len, payload_len) = if first == 0x7f || first == 0xff {
            if available < 4 {
                return FrameLength::Incomplete;
            }
            let length = u32::from_le_bytes([
                self.decrypted[offset + 1],
                self.decrypted[offset + 2],
                self.decrypted[offset + 3],
                0,
            ]) as usize;
            (4, length.saturating_mul(4))
        } else {
            (1, ((first & 0x7f) as usize).saturating_mul(4))
        };
        self.checked_frame_length(header_len, payload_len, available)
    }

    fn intermediate_frame_length(&self, offset: usize, available: usize) -> FrameLength {
        if available < 4 {
            return FrameLength::Incomplete;
        }
        let payload_len = (u32::from_le_bytes([
            self.decrypted[offset],
            self.decrypted[offset + 1],
            self.decrypted[offset + 2],
            self.decrypted[offset + 3],
        ]) & 0x7fff_ffff) as usize;
        self.checked_frame_length(4, payload_len, available)
    }

    fn checked_frame_length(
        &self,
        header_len: usize,
        payload_len: usize,
        available: usize,
    ) -> FrameLength {
        if payload_len == 0 || payload_len > MAX_PACKET_LEN {
            return FrameLength::Disable;
        }
        let Some(total) = header_len.checked_add(payload_len) else {
            return FrameLength::Disable;
        };
        if total > MAX_PACKET_LEN + 4 {
            FrameLength::Disable
        } else if available < total {
            FrameLength::Incomplete
        } else {
            FrameLength::Complete(total)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ctr::cipher::StreamCipher;

    fn intermediate(payload: &[u8], quick_ack: bool) -> Vec<u8> {
        let mut header = (payload.len() as u32).to_le_bytes();
        if quick_ack {
            header[3] |= 0x80;
        }
        [header.as_slice(), payload].concat()
    }

    fn abridged(payload: &[u8], quick_ack: bool) -> Vec<u8> {
        assert_eq!(payload.len() % 4, 0);
        let words = payload.len() / 4;
        let ack = if quick_ack { 0x80 } else { 0 };
        if words < 0x7f {
            vec![(words as u8) | ack]
                .into_iter()
                .chain(payload.iter().copied())
                .collect()
        } else {
            let length = (words as u32).to_le_bytes();
            let first = if quick_ack { 0xff } else { 0x7f };
            vec![first, length[0], length[1], length[2]]
                .into_iter()
                .chain(payload.iter().copied())
                .collect()
        }
    }

    fn split_stream(
        transport: Transport,
        packets: &[Vec<u8>],
        chunk_sizes: &[usize],
    ) -> (Vec<u8>, Vec<Vec<u8>>) {
        let plain: Vec<u8> = packets.concat();
        let mut encryptor = Aes256Ctr::new_from_slices(&[7_u8; 32], &[9_u8; 16]).unwrap();
        let mut encrypted = plain.clone();
        encryptor.apply_keystream(&mut encrypted);
        let mut splitter = MsgSplitter::new(transport);
        let mut output = Vec::new();
        let mut offset = 0;
        for &size in chunk_sizes {
            if offset == encrypted.len() {
                break;
            }
            let end = (offset + size).min(encrypted.len());
            output.extend(splitter.split(&encrypted[offset..end], &plain[offset..end]));
            offset = end;
        }
        if offset < encrypted.len() {
            output.extend(splitter.split(&encrypted[offset..], &plain[offset..]));
        }
        (encrypted, output)
    }

    #[test]
    fn abridged_intermediate_and_padded_frames_roundtrip() {
        let abridged_packets = vec![
            abridged(b"a\0\0\0", false),
            abridged(b"b\0\0\0b\0\0\0b\0\0\0b\0\0\0", true),
        ];
        let (encrypted, output) = split_stream(Transport::Abridged, &abridged_packets, &[1024]);
        assert_eq!(output.concat(), encrypted);
        assert_eq!(output.len(), 2);

        let packets = vec![
            intermediate(b"hello123", false),
            intermediate(b"world123", true),
        ];
        for transport in [Transport::Intermediate, Transport::PaddedIntermediate] {
            let (encrypted, output) = split_stream(transport, &packets, &[1024]);
            assert_eq!(output.concat(), encrypted);
            assert_eq!(output.len(), 2);
        }
    }

    #[test]
    fn partial_headers_and_payloads_wait_for_the_rest() {
        let packet = intermediate(b"a payload split across chunks", true);
        let plain = packet.clone();
        let mut cipher = packet.clone();
        let mut enc = Aes256Ctr::new_from_slices(&[3_u8; 32], &[4_u8; 16]).unwrap();
        enc.apply_keystream(&mut cipher);
        let mut splitter = MsgSplitter::new(Transport::Intermediate);
        for i in 0..cipher.len() - 1 {
            assert!(splitter
                .split(&cipher[i..i + 1], &plain[i..i + 1])
                .is_empty());
        }
        let out = splitter.split(&cipher[cipher.len() - 1..], &plain[plain.len() - 1..]);
        assert_eq!(out, vec![cipher]);
    }

    #[test]
    fn arbitrary_chunking_preserves_extended_and_quick_ack_frames() {
        let large = vec![b'x'; 512 * 4];
        let packets = vec![abridged(&large, true), abridged(b"tail", false)];
        let (encrypted, output) =
            split_stream(Transport::Abridged, &packets, &[1, 2, 1, 17, 200, 3, 512]);
        assert_eq!(output.concat(), encrypted);
        assert_eq!(output.len(), 2);
    }

    #[test]
    fn zero_length_frame_disables_splitting_without_losing_bytes() {
        let plain = [0_u8, 0, 0, 0, b't', b'a', b'i', b'l'];
        let mut encrypted = plain;
        let mut enc = Aes256Ctr::new_from_slices(&[5_u8; 32], &[6_u8; 16]).unwrap();
        enc.apply_keystream(&mut encrypted);
        let mut splitter = MsgSplitter::new(Transport::Intermediate);
        assert_eq!(splitter.split(&encrypted, &plain), vec![encrypted.to_vec()]);
        assert_eq!(splitter.split(b"raw", b"raw"), vec![b"raw".to_vec()]);
    }

    #[test]
    fn flush_returns_incomplete_tail_exactly_once() {
        let plain = intermediate(b"incomplete payload", false);
        let mut encrypted = plain.clone();
        let mut enc = Aes256Ctr::new_from_slices(&[11_u8; 32], &[12_u8; 16]).unwrap();
        enc.apply_keystream(&mut encrypted);
        let mut splitter = MsgSplitter::new(Transport::Intermediate);
        assert!(splitter.split(&encrypted[..6], &plain[..6]).is_empty());
        assert_eq!(splitter.flush(), vec![encrypted[..6].to_vec()]);
        assert!(splitter.flush().is_empty());
    }

    #[test]
    fn invalid_handshake_secret_and_transport_are_rejected() {
        assert!(matches!(
            parse_client_handshake([0_u8; HANDSHAKE_LEN], &[0_u8; 15]),
            Err(HandshakeError::InvalidSecretLength)
        ));
    }

    /// Build the 64-byte obfuscated prefix exactly like tdesktop's
    /// TcpConnection::prepareConnectionStartPrefix and return it together with
    /// the client's own send/receive ciphers.
    fn tdesktop_client_prefix(
        secret: &[u8; 16],
        tag: [u8; 4],
        dc: i16,
    ) -> ([u8; HANDSHAKE_LEN], Aes256Ctr, Aes256Ctr) {
        let mut nonce = [0_u8; HANDSHAKE_LEN];
        for (i, byte) in nonce.iter_mut().enumerate() {
            *byte = (i as u8).wrapping_mul(37).wrapping_add(11);
        }
        let key = |source: &[u8]| -> Vec<u8> {
            let mut hasher = Sha256::new();
            hasher.update(source);
            hasher.update(secret);
            hasher.finalize().to_vec()
        };
        let mut send = Aes256Ctr::new_from_slices(
            &key(&nonce[SKIP_LEN..SKIP_LEN + KEY_LEN]),
            &nonce[SKIP_LEN + KEY_LEN..SKIP_LEN + KEY_LEN + IV_LEN],
        )
        .unwrap();
        let mut reversed = nonce[SKIP_LEN..SKIP_LEN + KEY_LEN + IV_LEN].to_vec();
        reversed.reverse();
        let receive =
            Aes256Ctr::new_from_slices(&key(&reversed[..KEY_LEN]), &reversed[KEY_LEN..]).unwrap();

        nonce[56..60].copy_from_slice(&tag);
        nonce[60..62].copy_from_slice(&dc.to_le_bytes());
        let mut encrypted = nonce;
        send.apply_keystream(&mut encrypted);
        let mut prefix = nonce;
        prefix[56..].copy_from_slice(&encrypted[56..]);
        (prefix, send, receive)
    }

    #[test]
    fn real_tdesktop_handshake_is_accepted_in_both_directions() {
        let secret = [0x5a_u8; 16];
        for (tag, transport, dc) in [
            (PROTO_TAG_SECURE, Transport::PaddedIntermediate, 2_i16),
            (PROTO_TAG_INTERMEDIATE, Transport::Intermediate, -4_i16),
            (PROTO_TAG_ABRIDGED, Transport::Abridged, 5_i16),
        ] {
            let (prefix, mut client_send, mut client_receive) =
                tdesktop_client_prefix(&secret, tag, dc);
            let mut parsed = parse_client_handshake(prefix, &secret).expect("accepted");
            assert_eq!(parsed.transport, transport);
            assert_eq!(parsed.dc_index, dc);

            // Client -> proxy: the stream continues right after the prefix.
            let mut upload = *b"client payload!!";
            client_send.apply_keystream(&mut upload);
            parsed.decrypt_from_client.apply_keystream(&mut upload);
            assert_eq!(&upload, b"client payload!!");

            // Proxy -> client: must be readable with the client's receive key.
            let mut download = *b"server response!";
            parsed.encrypt_to_client.apply_keystream(&mut download);
            client_receive.apply_keystream(&mut download);
            assert_eq!(&download, b"server response!");
        }
    }

    #[test]
    fn wrong_secret_reports_unsupported_transport() {
        let (prefix, _, _) = tdesktop_client_prefix(&[1_u8; 16], PROTO_TAG_SECURE, 2);
        assert!(matches!(
            parse_client_handshake(prefix, &[2_u8; 16]),
            Err(HandshakeError::UnsupportedTransport(_))
        ));
    }

    #[test]
    fn relay_handshake_keeps_protocol_and_dc_in_encrypted_tail() {
        for (transport, dc) in [
            (Transport::Abridged, 2_i16),
            (Transport::Intermediate, -4_i16),
            (Transport::PaddedIntermediate, 5_i16),
        ] {
            let relay = generate_relay_handshake(transport, dc);
            let key = &relay.bytes[SKIP_LEN..SKIP_LEN + KEY_LEN];
            let iv = &relay.bytes[SKIP_LEN + KEY_LEN..SKIP_LEN + KEY_LEN + IV_LEN];
            let mut decoded = relay.bytes;
            Aes256Ctr::new_from_slices(key, iv)
                .unwrap()
                .apply_keystream(&mut decoded);
            assert_eq!(&decoded[56..60], &transport.tag());
            assert_eq!(i16::from_le_bytes([decoded[60], decoded[61]]), dc);
        }
    }
}
