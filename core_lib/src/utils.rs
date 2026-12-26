use std::net::Ipv4Addr;
use std::path::{Path, PathBuf};

use anyhow::anyhow;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use bytes::Bytes;
use hkdf::Hkdf;
use if_addrs::get_if_addrs;
use num_bigint::{BigUint, ToBigInt};
use p256::elliptic_curve::Generate;
use p256::{PublicKey, SecretKey};
use rand::{Rng, RngCore};
use serde::{Deserialize, Serialize};
use sha2::Sha256;
use tokio::io::{AsyncRead, AsyncReadExt};
use ts_rs::TS;

#[derive(Debug, Clone, Deserialize, PartialEq, Serialize, TS)]
#[ts(export)]
#[allow(dead_code)]
pub enum DeviceType {
    Unknown = 0,
    Phone = 1,
    Tablet = 2,
    Laptop = 3,
}

#[allow(dead_code)]
impl DeviceType {
    pub fn from_raw_value(value: u8) -> Self {
        match value {
            0 => DeviceType::Unknown,
            1 => DeviceType::Phone,
            2 => DeviceType::Tablet,
            3 => DeviceType::Laptop,
            _ => DeviceType::Unknown,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize, TS)]
#[ts(export)]
pub struct RemoteDeviceInfo {
    pub name: String,
    pub device_type: DeviceType,
}

impl RemoteDeviceInfo {
    pub fn serialize(&self) -> Vec<u8> {
        // 1 byte: Version(3 bits)|Visibility(1 bit)|Device Type(3 bits)|Reserved(1 bit)
        let mut endpoint_info: Vec<u8> = vec![((self.device_type.clone() as u8) << 1) & 0b111];

        // 16 bytes: unknown random bytes
        endpoint_info.extend((0..16).map(|_| rand::rng().random_range(0..=255)));

        // Device name in UTF-8 prefixed with 1-byte length
        let mut name_chars = self.name.as_bytes().to_vec();
        if name_chars.len() > 255 {
            name_chars.truncate(255);
        }
        endpoint_info.push(name_chars.len() as u8);
        endpoint_info.extend(name_chars);

        endpoint_info
    }
}

pub fn gen_mdns_name(endpoint_id: [u8; 4]) -> String {
    let mut name_b = Vec::new();

    let pcp: [u8; 1] = [0x23];
    name_b.extend_from_slice(&pcp);

    name_b.extend_from_slice(&endpoint_id);

    let service_id: [u8; 3] = [0xFC, 0x9F, 0x5E];
    name_b.extend_from_slice(&service_id);

    let unknown_bytes: [u8; 2] = [0x00, 0x00];
    name_b.extend_from_slice(&unknown_bytes);

    URL_SAFE_NO_PAD.encode(&name_b)
}

/// An advertiser-controlled, short-lived Nearby Connections endpoint hint.
/// Never use it as a verified peer, selected Send route or account identity.
#[derive(Clone, Copy, Eq, PartialEq)]
pub(crate) struct UnverifiedEndpointHint([u8; 4]);

impl std::fmt::Debug for UnverifiedEndpointHint {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("UnverifiedEndpointHint([redacted])")
    }
}

/// Inverse of our own Google-compatible mDNS instance name generator.
/// This only checks the advertising syntax, never authenticates its author.
pub(crate) fn parse_mdns_endpoint_id(fullname: &str) -> Option<UnverifiedEndpointHint> {
    const SUFFIX: &str = "_FC9F5ED42C8A._tcp.local.";
    let (instance, suffix) = fullname.split_once('.')?;
    if !suffix.eq_ignore_ascii_case(SUFFIX) || instance.len() != 14 {
        return None;
    }
    let payload = URL_SAFE_NO_PAD.decode(instance).ok()?;
    if payload.len() != 10
        || payload[0] != 0x23
        || payload[5..8] != [0xFC, 0x9F, 0x5E]
        || payload[8..10] != [0, 0]
        || !payload[1..5].iter().all(u8::is_ascii_alphanumeric)
    {
        return None;
    }
    let endpoint: [u8; 4] = payload[1..5].try_into().ok()?;
    Some(UnverifiedEndpointHint(endpoint))
}

/// RFC 1035 §3.3.14 / RFC 6763 §6.1 maximum length of a single DNS TXT `<character-string>`.
pub const DNS_TXT_MAX_STRING_BYTES: usize = u8::MAX as usize;
/// Length of the `"n="` key-value prefix in the Quick Share mDNS TXT record.
pub const MDNS_TXT_NAME_KEY_PREFIX_BYTES: usize = "n=".len();
/// Maximum unpadded Base64 payload bytes fitting alongside `"n="` in one DNS TXT string.
pub const MDNS_TXT_MAX_BASE64_BYTES: usize =
    DNS_TXT_MAX_STRING_BYTES - MDNS_TXT_NAME_KEY_PREFIX_BYTES;
/// Maximum raw binary bytes whose `URL_SAFE_NO_PAD` Base64 encoding fits within `MDNS_TXT_MAX_BASE64_BYTES`.
pub const MDNS_TXT_MAX_RAW_BYTES: usize = (MDNS_TXT_MAX_BASE64_BYTES / 4) * 3;
/// Fixed binary header of the Quick Share mDNS `n=` payload (1 flag + 16 random + 1 length byte).
pub const MDNS_ENDPOINT_INFO_HEADER_BYTES: usize = 1 + 16 + 1;
/// Maximum UTF-8 device-name bytes that fit in a single RFC-valid mDNS TXT `n=` record.
pub const MDNS_MAX_NAME_BYTES: usize = MDNS_TXT_MAX_RAW_BYTES - MDNS_ENDPOINT_INFO_HEADER_BYTES;

const _: () = {
    const fn base64_unpadded_len(raw_bytes: usize) -> usize {
        (raw_bytes / 3) * 4
            + match raw_bytes % 3 {
                0 => 0,
                1 => 2,
                _ => 3,
            }
    }
    assert!(
        MDNS_TXT_NAME_KEY_PREFIX_BYTES + base64_unpadded_len(MDNS_TXT_MAX_RAW_BYTES)
            <= DNS_TXT_MAX_STRING_BYTES
    );
    assert!(
        MDNS_TXT_NAME_KEY_PREFIX_BYTES + base64_unpadded_len(MDNS_TXT_MAX_RAW_BYTES + 1)
            > DNS_TXT_MAX_STRING_BYTES
    );
};

/// Truncate a UTF-8 string to at most `max_bytes` on a valid Unicode scalar boundary.
pub(crate) fn truncate_utf8_prefix(value: &str, max_bytes: usize) -> &str {
    let mut len = value.len().min(max_bytes);
    while !value.is_char_boundary(len) {
        len -= 1;
    }
    &value[..len]
}

pub fn gen_mdns_endpoint_info(device_type: u8, device_name: &str) -> String {
    let mut record = Vec::new();

    // 1 byte: Version(3 bits)|Visibility(1 bit)|Device Type(3 bits)|Reserved(1 bits)
    // Device types: unknown=0, phone=1, tablet=2, laptop=3
    record.push(device_type << 1);

    let unknown_bytes = rand::rng().random::<[u8; 16]>();
    record.extend_from_slice(&unknown_bytes);

    let truncated = truncate_utf8_prefix(device_name, MDNS_MAX_NAME_BYTES);
    let device_name_bytes = truncated.as_bytes();

    record.push(device_name_bytes.len() as u8);
    record.extend_from_slice(device_name_bytes);

    URL_SAFE_NO_PAD.encode(&record)
}

pub fn parse_mdns_endpoint_info(encoded_str: &str) -> Result<(DeviceType, String), anyhow::Error> {
    let decoded_bytes = URL_SAFE_NO_PAD.decode(encoded_str)?;

    // Compact Quick Share records contain only the 17-byte binary prefix.
    if decoded_bytes.len() < 17 {
        return Err(anyhow!(
            "Invalid data length: expected at least 17 bytes, got {}",
            decoded_bytes.len()
        ));
    }

    let device_type = (decoded_bytes[0] >> 1) & 0x7;

    if decoded_bytes.len() == 17 {
        return Ok((DeviceType::from_raw_value(device_type), String::new()));
    }

    // Standard records append a one-byte UTF-8 name length followed by the name.
    let name_length = decoded_bytes[17] as usize;
    let expected_length = 18 + name_length;
    if expected_length > decoded_bytes.len() {
        return Err(anyhow!(
            "Invalid name length: declared {name_length} bytes, payload has {} bytes available",
            decoded_bytes.len().saturating_sub(18)
        ));
    }

    let device_name_bytes = &decoded_bytes[18..expected_length];
    let device_name = String::from_utf8(device_name_bytes.to_vec())?;

    Ok((DeviceType::from_raw_value(device_type), device_name))
}

pub async fn stream_read_exact<S: AsyncRead + Unpin>(
    socket: &mut S,
    buf: &mut [u8],
) -> Result<(), anyhow::Error> {
    match socket.read_exact(buf).await {
        Ok(_) => Ok(()),
        Err(e) => Err(e.into()),
    }
}

pub fn gen_ecdsa_keypair() -> (SecretKey, PublicKey) {
    let secret_key = SecretKey::generate();
    let public_key = secret_key.public_key();

    (secret_key, public_key)
}

pub fn encode_point(unsigned: Bytes) -> Result<Vec<u8>, anyhow::Error> {
    let big_int = BigUint::from_bytes_be(&unsigned)
        .to_bigint()
        .ok_or_else(|| anyhow!("Failed to convert to bigint"))?;

    Ok(big_int.to_signed_bytes_be())
}

pub fn normalize_p256_coordinate(raw: &[u8]) -> Result<[u8; 32], anyhow::Error> {
    if raw.is_empty() {
        return Err(anyhow!("P-256 coordinate is empty"));
    }

    let unsigned = if raw.len() == 33 {
        if raw[0] != 0 {
            return Err(anyhow!(
                "P-256 coordinate has an invalid 33-byte signed representation"
            ));
        }
        &raw[1..]
    } else if raw.len() <= 32 {
        raw
    } else {
        return Err(anyhow!("P-256 coordinate is too long: {} bytes", raw.len()));
    };

    let mut normalized = [0_u8; 32];
    let offset = 32 - unsigned.len();
    normalized[offset..].copy_from_slice(unsigned);
    Ok(normalized)
}

pub fn hkdf_extract_expand(
    salt: &[u8],
    input: &[u8],
    info: &[u8],
    output_len: usize,
) -> Result<Vec<u8>, anyhow::Error> {
    let hkdf = Hkdf::<Sha256>::new(Some(salt), input);
    let mut okm = vec![0u8; output_len];
    hkdf.expand(info, &mut okm)
        .map_err(|e| anyhow!("HKDF expand failed: {}", e))?;
    Ok(okm)
}

pub fn to_four_digit_string(bytes: &Vec<u8>) -> String {
    let k_hash_modulo = 9973;
    let k_hash_base_multiplier = 31;

    let mut hash = 0;
    let mut multiplier = 1;
    for &byte in bytes {
        let byte = byte as i8 as i32;
        hash = (hash + byte * multiplier) % k_hash_modulo;
        multiplier = (multiplier * k_hash_base_multiplier) % k_hash_modulo;
    }

    format!("{:04}", hash.abs())
}

pub fn gen_random(size: usize) -> Vec<u8> {
    let mut data = vec![0; size];
    rand::rng().fill_bytes(&mut data);

    data
}

pub fn get_download_dir() -> PathBuf {
    if let Some(user_dirs) = directories::UserDirs::new() {
        if let Some(dd) = user_dirs.download_dir() {
            return dd.to_path_buf();
        }

        return user_dirs.home_dir().to_path_buf();
    }

    Path::new("/").to_path_buf()
}

#[cfg(any(test, all(feature = "experimental", target_os = "linux")))]
fn is_virtual_interface(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    [
        "docker",
        "veth",
        "br-",
        "virbr",
        "tun",
        "tap",
        "wg",
        "tailscale",
        "warp",
    ]
    .iter()
    .any(|prefix| name.starts_with(prefix))
}

/// Pick a LAN IPv4 suitable for advertising a Wi-Fi bandwidth-upgrade endpoint.
///
/// Virtual/tunnel interfaces are intentionally ignored so a VPN, Docker bridge,
/// or WireGuard-style adapter is not advertised to a nearby Android device.
#[cfg(any(test, all(feature = "experimental", target_os = "linux")))]
fn select_lan_ipv4<I>(interfaces: I) -> Option<[u8; 4]>
where
    I: IntoIterator<Item = (String, std::net::IpAddr)>,
{
    let mut fallback = None;

    for (name, address) in interfaces {
        if is_virtual_interface(&name) {
            continue;
        }

        let std::net::IpAddr::V4(ip) = address else {
            continue;
        };
        // BWU advertises a TCP unicast destination, never an unspecified,
        // multicast, or limited-broadcast address.
        if ip.is_loopback()
            || ip.is_link_local()
            || ip.is_unspecified()
            || ip.is_multicast()
            || ip.is_broadcast()
        {
            continue;
        }

        if ip.is_private() {
            return Some(ip.octets());
        }

        fallback.get_or_insert(ip.octets());
    }

    fallback
}

/// Return the system host name without accepting invalid UTF-8.
pub fn system_hostname() -> std::io::Result<String> {
    hostname_to_utf8(hostname::get()?)
}

fn hostname_to_utf8(value: std::ffi::OsString) -> std::io::Result<String> {
    value.into_string().map_err(|_| {
        std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "Host name is not valid UTF-8",
        )
    })
}

#[cfg(all(feature = "experimental", target_os = "linux"))]
pub fn local_lan_ipv4() -> Option<[u8; 4]> {
    let interfaces = get_if_addrs().ok()?;
    select_lan_ipv4(interfaces.into_iter().map(|interface| {
        let address = interface.ip();
        (interface.name, address)
    }))
}

pub fn is_not_self_ip(ip_address: &Ipv4Addr) -> bool {
    if let Ok(if_addrs) = get_if_addrs() {
        for if_addr in if_addrs {
            if if_addr.ip() == *ip_address {
                return false;
            }
        }
    }

    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn given_valid_host_names_when_converted_then_exact_utf8_is_preserved() {
        for name in ["", "desktop", "device.local", "dispositivo-ação", "端末"] {
            assert_eq!(hostname_to_utf8(name.into()).unwrap(), name);
        }
    }

    #[cfg(unix)]
    #[test]
    fn given_invalid_utf8_host_name_when_converted_then_invalid_data_is_returned() {
        use std::os::unix::ffi::OsStringExt;

        let input = std::ffi::OsString::from_vec(vec![0xff]);
        assert_eq!(
            hostname_to_utf8(input).unwrap_err().kind(),
            std::io::ErrorKind::InvalidData
        );
    }

    fn encoded_endpoint(device_type: DeviceType, suffix: &[u8]) -> String {
        let mut payload = vec![(device_type as u8) << 1];
        payload.extend_from_slice(&[0_u8; 16]);
        payload.extend_from_slice(suffix);
        URL_SAFE_NO_PAD.encode(payload)
    }

    fn fullname(id: [u8; 4]) -> String {
        format!("{}._FC9F5ED42C8A._tcp.local.", gen_mdns_name(id))
    }

    #[test]
    fn given_genuine_google_mdns_instances_when_decoded_then_only_temporary_endpoint_hint_matches()
    {
        for id in [*b"A1b2", *b"9876", *b"aBcD", *b"Z0Z9"] {
            let hint = parse_mdns_endpoint_id(&fullname(id)).expect("valid instance");
            assert_eq!(hint, UnverifiedEndpointHint(id));
            assert_eq!(format!("{hint:?}"), "UnverifiedEndpointHint([redacted])");
        }
        // Equal display names are not evidence, and distinct short-lived IDs
        // never become a shared verified-device key.
        assert_ne!(
            parse_mdns_endpoint_id(&fullname(*b"AAAA")),
            parse_mdns_endpoint_id(&fullname(*b"BBBB"))
        );
        // DNS service type comparison may ignore ASCII case, but the
        // base64 instance must remain byte-exact and case-sensitive.
        let mixed = format!("{}._fc9f5ed42c8a._TCP.LOCAL.", gen_mdns_name(*b"Ax9Z"));
        assert_eq!(
            parse_mdns_endpoint_id(&mixed),
            Some(UnverifiedEndpointHint(*b"Ax9Z"))
        );
    }

    #[test]
    fn given_malformed_mdns_advertiser_claims_when_decoded_then_none_can_become_a_hint() {
        let valid = fullname(*b"AB12");
        let instance = gen_mdns_name(*b"AB12");
        for malformed in [
            "".to_owned(),
            "AB12".to_owned(),
            "notbase64._FC9F5ED42C8A._tcp.local.".to_owned(),
            format!("{instance}._unrelated._tcp.local."),
            format!("{instance}._FC9F5ED42C8A._udp.local."),
            format!("{instance}._FC9F5ED42C8A._tcp.local.evil."),
            format!("other.{valid}"),
            format!("{instance}=._FC9F5ED42C8A._tcp.local."),
            format!("%{instance}._FC9F5ED42C8A._tcp.local."),
            format!("{}._FC9F5ED42C8A._tcp.local.", gen_mdns_name(*b"A+12")),
        ] {
            assert!(
                parse_mdns_endpoint_id(&malformed).is_none(),
                "accepted invalid instance syntax"
            );
        }
        for (offset, replacement) in [
            (0, 0x22_u8),
            (5, 0x00_u8),
            (6, 0xFF_u8),
            (7, 0x5F_u8),
            (8, 0x01_u8),
            (9, 0x01_u8),
            (2, 0x00_u8),
        ] {
            let mut wire = URL_SAFE_NO_PAD.decode(&instance).unwrap();
            wire[offset] = replacement;
            let wrong = format!("{}._FC9F5ED42C8A._tcp.local.", URL_SAFE_NO_PAD.encode(wire));
            assert!(parse_mdns_endpoint_id(&wrong).is_none());
        }
        for length in [0_usize, 1, 4, 9, 11, 32] {
            let wrong = format!(
                "{}._FC9F5ED42C8A._tcp.local.",
                URL_SAFE_NO_PAD.encode(vec![0x23; length])
            );
            assert!(parse_mdns_endpoint_id(&wrong).is_none());
        }
    }

    #[test]
    fn test_gen_and_parse_mdns_info() {
        let device_name = "a_device_name";
        let device_type = DeviceType::Laptop;

        let info = gen_mdns_endpoint_info(device_type.clone() as u8, device_name);
        let parse_info = parse_mdns_endpoint_info(&info).unwrap();

        assert_eq!(parse_info.1, device_name);
        assert_eq!(parse_info.0, device_type);
    }

    #[test]
    fn test_gen_mdns_info_truncates_multibyte_name_on_utf8_boundary() {
        // Arrange
        let input = "é".repeat(200);
        let expected_chars = MDNS_MAX_NAME_BYTES / "é".len();

        // Act
        let info = gen_mdns_endpoint_info(DeviceType::Laptop as u8, &input);
        let (device_type, device_name) = parse_mdns_endpoint_info(&info).unwrap();

        // Assert
        assert_eq!(device_type, DeviceType::Laptop);
        assert!(MDNS_TXT_NAME_KEY_PREFIX_BYTES + info.len() <= DNS_TXT_MAX_STRING_BYTES);
        assert_eq!(device_name.len(), expected_chars * "é".len());
        assert_eq!(device_name, "é".repeat(expected_chars));
    }

    #[test]
    fn given_boundary_lengths_and_unicode_classes_when_encoding_mdns_txt_then_rfc1035_limit_and_utf8_hold(
    ) {
        // Arrange: test 170, 171, 172, 237, and 255 byte targets across ASCII, Cyrillic, CJK, emoji, and mixed Unicode.
        let targets = [
            MDNS_MAX_NAME_BYTES - 1,
            MDNS_MAX_NAME_BYTES,
            MDNS_MAX_NAME_BYTES + 1,
            crate::identity::MAX_NAME_BYTES,
            DNS_TXT_MAX_STRING_BYTES,
        ];
        let mut inputs = Vec::new();
        for target in targets {
            inputs.push("a".repeat(target));
            inputs.push("Д".repeat(target.div_ceil("Д".len())));
            inputs.push("漢".repeat(target.div_ceil("漢".len())));
            inputs.push("🧩".repeat(target.div_ceil("🧩".len())));
            let mixed_unit = "AД漢🧩";
            inputs.push(mixed_unit.repeat(target.div_ceil(mixed_unit.len())));
        }

        // Act / Assert
        for input in inputs {
            let expected = truncate_utf8_prefix(&input, MDNS_MAX_NAME_BYTES);
            let encoded = gen_mdns_endpoint_info(DeviceType::Phone as u8, &input);
            assert!(
                MDNS_TXT_NAME_KEY_PREFIX_BYTES + encoded.len() <= DNS_TXT_MAX_STRING_BYTES,
                "TXT length {} exceeded RFC 1035 limit for input bytes={}",
                MDNS_TXT_NAME_KEY_PREFIX_BYTES + encoded.len(),
                input.len()
            );
            assert!(URL_SAFE_NO_PAD.decode(&encoded).is_ok());
            let (kind, decoded) = parse_mdns_endpoint_info(&encoded).unwrap();
            assert_eq!(kind, DeviceType::Phone);
            assert_eq!(decoded, expected);
            assert!(decoded.len() <= MDNS_MAX_NAME_BYTES);
        }
    }

    #[test]
    fn test_parse_compact_17_byte_mdns_info() {
        let info = encoded_endpoint(DeviceType::Phone, &[]);
        let parse_info = parse_mdns_endpoint_info(&info).unwrap();

        assert_eq!(parse_info.0, DeviceType::Phone);
        assert_eq!(parse_info.1, "");
    }

    #[test]
    fn test_parse_standard_mdns_info_with_empty_name() {
        let info = encoded_endpoint(DeviceType::Tablet, &[0]);
        let parse_info = parse_mdns_endpoint_info(&info).unwrap();

        assert_eq!(parse_info.0, DeviceType::Tablet);
        assert_eq!(parse_info.1, "");
    }

    #[test]
    fn test_parse_mdns_info_rejects_payload_shorter_than_prefix() {
        let info = URL_SAFE_NO_PAD.encode([0_u8; 16]);
        let err = parse_mdns_endpoint_info(&info).unwrap_err();

        assert!(err.to_string().contains("expected at least 17 bytes"));
    }

    #[test]
    fn test_parse_mdns_info_rejects_truncated_name() {
        let info = encoded_endpoint(DeviceType::Laptop, &[5, b'a']);
        let err = parse_mdns_endpoint_info(&info).unwrap_err();

        assert!(err.to_string().contains("declared 5 bytes"));
    }

    #[test]
    fn test_parse_mdns_info_rejects_invalid_base64() {
        assert!(parse_mdns_endpoint_info("%%%not-base64%%%").is_err());
    }

    #[test]
    fn test_parse_mdns_info_rejects_invalid_utf8_name() {
        let info = encoded_endpoint(DeviceType::Laptop, &[1, 0xff]);

        assert!(parse_mdns_endpoint_info(&info).is_err());
    }

    #[test]
    fn given_remote_mdns_txt_prefix_and_device_bits_when_parsed_then_only_complete_endpoint_data_is_admitted(
    ) {
        // Arrange: a genuine compact TXT prefix with no length/name suffix.
        let mut compact = vec![(DeviceType::Laptop as u8) << 1];
        compact.extend_from_slice(&[0_u8; 16]);

        // Act/Assert: every prefix shorter than 17 bytes is rejected,
        // including the zero-byte and one-byte boundary cases.
        for bytes in 0..17 {
            let encoded = URL_SAFE_NO_PAD.encode(&compact[..bytes]);
            assert!(
                parse_mdns_endpoint_info(&encoded).is_err(),
                "accepted an incomplete {bytes}-byte mDNS identity"
            );
        }

        let decoded = parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&compact)).unwrap();
        assert_eq!(decoded, (DeviceType::Laptop, String::new()));

        let mut empty_name = compact.clone();
        empty_name.push(0);
        let decoded = parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&empty_name)).unwrap();
        assert_eq!(decoded, (DeviceType::Laptop, String::new()));

        // The length field is present, but its declared name is absent.
        let mut missing_name = compact;
        missing_name.push(1);
        assert!(parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&missing_name)).is_err());
        missing_name.push(b'x');
        let decoded = parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&missing_name)).unwrap();
        assert_eq!(decoded, (DeviceType::Laptop, "x".into()));

        // Reserved bits and unsupported device types cannot bypass the
        // production three-bit type normalization.
        for raw in [0_u8, 2, 4, 6, 8, 14, 16, u8::MAX] {
            let mut txt = vec![raw];
            txt.extend_from_slice(&[0_u8; 16]);
            let parsed = parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(txt)).unwrap();
            assert_eq!(
                parsed,
                (DeviceType::from_raw_value((raw >> 1) & 7), String::new()),
                "incorrect type normalization from raw header {raw}"
            );
        }
    }

    #[test]
    fn given_remote_mdns_txt_name_boundaries_when_decoded_then_truncation_and_invalid_utf8_are_rejected(
    ) {
        // Arrange: remote TXT records may contain up to 255 UTF-8 name bytes,
        // independently of our own stricter local device-name budget.
        let names = [
            String::new(),
            "x".into(),
            "x".repeat(254),
            "x".repeat(255),
            "é".repeat(127),
            format!("{}x", "é".repeat(127)),
            "🧩".repeat(63),
        ];

        for name in names {
            let mut txt = vec![(DeviceType::Phone as u8) << 1];
            txt.extend_from_slice(&[0_u8; 16]);
            txt.push(name.len() as u8);
            txt.extend_from_slice(name.as_bytes());

            // Act/Assert: exact declared boundaries must decode the full name.
            let parsed = parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&txt)).unwrap();
            assert_eq!(parsed, (DeviceType::Phone, name.clone()));

            // Removing the last byte must never accept a partial name.
            if !name.is_empty() {
                txt.pop();
                assert!(
                    parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(&txt)).is_err(),
                    "accepted truncated name declared as {} bytes",
                    name.len()
                );
            }
        }

        for bytes in [
            vec![0xff_u8],
            vec![0xc3],
            vec![0x80],
            vec![0xc0, 0xaf],
            vec![0xed, 0xa0, 0x80],
        ] {
            let mut txt = vec![(DeviceType::Phone as u8) << 1];
            txt.extend_from_slice(&[0_u8; 16]);
            txt.push(bytes.len() as u8);
            txt.extend(bytes);
            assert!(
                parse_mdns_endpoint_info(&URL_SAFE_NO_PAD.encode(txt)).is_err(),
                "accepted invalid UTF-8 in mDNS TXT identity"
            );
        }
    }

    #[test]
    fn p256_migration_matches_independent_ecdh_vector() {
        use p256::ecdh::diffie_hellman;
        use sha2::Digest;

        let mut scalar_a = [0_u8; 32];
        let mut scalar_b = [0_u8; 32];
        scalar_a[31] = 1;
        scalar_b[31] = 2;

        let a = SecretKey::from_slice(&scalar_a).unwrap();
        let b = SecretKey::from_slice(&scalar_b).unwrap();

        let ab = diffie_hellman(a.to_nonzero_scalar(), b.public_key().as_affine());
        let ba = diffie_hellman(b.to_nonzero_scalar(), a.public_key().as_affine());

        assert_eq!(ab.raw_secret_bytes(), ba.raw_secret_bytes());
        assert_eq!(ab.raw_secret_bytes().len(), 32);

        assert_eq!(
            hex::encode(ab.raw_secret_bytes()),
            "7cf27b188d034f7e8a52380304b51ac3c08969e277f21b35a60b48fc47669978"
        );

        assert_eq!(
            hex::encode(Sha256::digest(&ab.raw_secret_bytes()[..])),
            "23775201799b2234a18e8071e409cec80d42632fe77534180afdc533c9b76f81"
        );
    }

    #[test]
    fn p256_migration_generated_keys_preserve_wire_coordinates() {
        use p256::elliptic_curve::sec1::{FromSec1Point, ToSec1Point};
        use p256::Sec1Point;

        let mut seen = std::collections::HashSet::new();
        for _ in 0..16 {
            let (secret, public) = gen_ecdsa_keypair();
            assert_eq!(secret.public_key(), public);

            let point = public.to_sec1_point(false);
            let bytes = point.as_bytes();

            assert_eq!(bytes.len(), 65);
            assert_eq!(bytes[0], 0x04);
            assert!(seen.insert(bytes.to_vec()), "Generated key was reused");

            let x = encode_point(Bytes::copy_from_slice(&bytes[1..33])).unwrap();

            let y = encode_point(Bytes::copy_from_slice(&bytes[33..65])).unwrap();

            let mut reconstructed = vec![0x04];
            reconstructed.extend_from_slice(&normalize_p256_coordinate(&x).unwrap());
            reconstructed.extend_from_slice(&normalize_p256_coordinate(&y).unwrap());

            assert_eq!(reconstructed.as_slice(), bytes);

            let decoded = Sec1Point::from_bytes(&reconstructed).unwrap();

            let restored = Option::<PublicKey>::from(PublicKey::from_sec1_point(&decoded)).unwrap();

            assert_eq!(restored, public);
        }
    }

    #[test]
    fn p256_migration_rejects_invalid_public_points() {
        use p256::elliptic_curve::sec1::FromSec1Point;
        use p256::Sec1Point;

        let mut off_curve = [0_u8; 65];
        off_curve[0] = 0x04;

        let point = Sec1Point::from_bytes(&off_curve).unwrap();

        assert!(Option::<PublicKey>::from(PublicKey::from_sec1_point(&point),).is_none());

        let identity = Sec1Point::from_bytes([0x00]).unwrap();

        assert!(Option::<PublicKey>::from(PublicKey::from_sec1_point(&identity),).is_none());

        assert!(Sec1Point::from_bytes([0x04; 64]).is_err());
    }

    #[test]
    fn test_normalize_p256_coordinate_left_pads_short_values() {
        let normalized = normalize_p256_coordinate(&[0x12, 0x34]).unwrap();

        assert_eq!(&normalized[..30], &[0_u8; 30]);
        assert_eq!(&normalized[30..], &[0x12, 0x34]);
    }

    #[test]
    fn test_normalize_p256_coordinate_accepts_signed_33_byte_values() {
        let mut raw = vec![0_u8];
        raw.extend([0x80_u8; 32]);

        let normalized = normalize_p256_coordinate(&raw).unwrap();

        assert_eq!(normalized, [0x80_u8; 32]);
    }

    #[test]
    fn test_normalize_p256_coordinate_rejects_invalid_lengths() {
        assert!(normalize_p256_coordinate(&[]).is_err());
        assert!(normalize_p256_coordinate(&[1_u8; 33]).is_err());
        assert!(normalize_p256_coordinate(&[0_u8; 34]).is_err());
    }

    #[test]
    fn virtual_interface_filter_rejects_tunnels() {
        for name in [
            "docker0",
            "veth1234",
            "br-abcd",
            "virbr0",
            "tun0",
            "tap0",
            "wg0",
            "tailscale0",
            "warp0",
        ] {
            assert!(
                is_virtual_interface(name),
                "{name} should be treated as virtual"
            );
        }

        for name in ["wlan0", "wlp3s0", "eth0", "enp4s0"] {
            assert!(
                !is_virtual_interface(name),
                "{name} should be eligible for LAN selection"
            );
        }
    }

    #[test]
    fn virtual_interface_filter_is_case_insensitive() {
        for name in ["Docker0", "Wg0", "TAILSCALE0", "Warp0"] {
            assert!(is_virtual_interface(name));
        }
    }

    #[test]
    fn given_special_non_unicast_ipv4_when_selecting_then_no_tcp_destination_is_advertised() {
        let unusable = [
            "0.0.0.0",
            "224.0.0.0",
            "224.0.0.1",
            "239.255.255.255",
            "255.255.255.255",
        ];
        for address in unusable {
            let parsed = address.parse::<std::net::IpAddr>().unwrap();
            assert_eq!(
                select_lan_ipv4([("wlan0".to_owned(), parsed)]),
                None,
                "address={address}"
            );
        }

        assert_eq!(
            select_lan_ipv4(
                unusable
                    .iter()
                    .map(|ip| ("wlan0".to_owned(), ip.parse().unwrap()))
            ),
            None,
            "no special address may be treated as a fallback"
        );
    }

    #[test]
    fn given_special_ipv4_before_or_after_eligible_fallback_when_selecting_then_valid_unicast_wins()
    {
        for special in [
            "0.0.0.0",
            "224.0.0.0",
            "224.0.0.1",
            "239.255.255.255",
            "255.255.255.255",
        ] {
            let invalid = special.parse::<std::net::IpAddr>().unwrap();
            let public = "203.0.113.10".parse::<std::net::IpAddr>().unwrap();
            let later = "198.51.100.20".parse::<std::net::IpAddr>().unwrap();
            for addresses in [[invalid, public, later], [public, invalid, later]] {
                assert_eq!(
                    select_lan_ipv4(addresses.into_iter().map(|ip| ("eth0".to_owned(), ip))),
                    Some([203, 0, 113, 10]),
                    "special={special}, order={addresses:?}"
                );
            }
        }
    }

    #[test]
    fn given_invalid_ipv4_and_private_lan_when_selecting_then_private_preference_is_preserved() {
        let selected = select_lan_ipv4([
            ("eth0".to_owned(), "224.1.2.3".parse().unwrap()),
            ("eth1".to_owned(), "198.51.100.9".parse().unwrap()),
            ("wlan0".to_owned(), "192.168.42.7".parse().unwrap()),
            ("eth2".to_owned(), "255.255.255.255".parse().unwrap()),
            ("eth3".to_owned(), "10.0.0.7".parse().unwrap()),
        ]);
        assert_eq!(selected, Some([192, 168, 42, 7]));
    }

    #[test]
    fn given_each_rfc1918_lan_class_when_public_precedes_private_then_private_endpoint_wins() {
        // Arrange: the phone must see the physical LAN, not an earlier WAN IP.
        for private in [
            "10.0.0.1",
            "10.255.255.254",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.0.1",
            "192.168.255.254",
        ] {
            let expected = private.parse::<std::net::Ipv4Addr>().unwrap().octets();
            let selected = select_lan_ipv4([
                ("eth0".into(), "203.0.113.10".parse().unwrap()),
                ("wlan0".into(), private.parse().unwrap()),
                ("eth1".into(), "198.51.100.20".parse().unwrap()),
            ]);
            assert_eq!(selected, Some(expected), "private={private}");
        }
    }

    #[test]
    fn given_reordered_lan_candidates_when_selecting_then_first_eligible_private_or_public_wins() {
        // Arrange: the fallback may be seen before or after a private address.
        let cases = [
            (
                vec![
                    ("eth0", "203.0.113.10"),
                    ("wlan0", "192.168.1.20"),
                    ("eth1", "10.1.2.3"),
                ],
                [192, 168, 1, 20],
            ),
            (
                vec![
                    ("wlan0", "10.1.2.3"),
                    ("eth0", "203.0.113.10"),
                    ("eth1", "192.168.1.20"),
                ],
                [10, 1, 2, 3],
            ),
            (
                vec![("eth0", "203.0.113.10"), ("eth1", "198.51.100.20")],
                [203, 0, 113, 10],
            ),
            (
                vec![("eth1", "198.51.100.20"), ("eth0", "203.0.113.10")],
                [198, 51, 100, 20],
            ),
        ];

        for (interfaces, expected) in cases {
            let selected =
                select_lan_ipv4(interfaces.iter().map(|(name, ip)| {
                    ((*name).to_owned(), ip.parse::<std::net::IpAddr>().unwrap())
                }));
            assert_eq!(selected, Some(expected), "interfaces={interfaces:?}");
        }
        assert_eq!(select_lan_ipv4(Vec::new()), None);
    }

    #[test]
    fn given_virtual_or_unroutable_lan_candidates_when_selecting_then_no_tunnel_is_advertised() {
        // Arrange: even a private IP on a known tunnel must lose to physical WAN.
        for virtual_name in [
            "docker0",
            "VETH1234",
            "br-1234",
            "virbr0",
            "TUN0",
            "tap2",
            "WG0",
            "TAILSCALE0",
            "warp0",
        ] {
            let selected = select_lan_ipv4([
                (virtual_name.to_owned(), "10.1.2.3".parse().unwrap()),
                ("eth0".to_owned(), "203.0.113.10".parse().unwrap()),
            ]);
            assert_eq!(selected, Some([203, 0, 113, 10]), "{virtual_name}");
        }

        // Act/Assert: no public fallback should be fabricated from IPv6,
        // link-local, loopback or only virtual IPv4 interfaces.
        let invalid = [
            ("lo".to_owned(), "127.0.0.1".parse().unwrap()),
            ("eth0".to_owned(), "169.254.1.1".parse().unwrap()),
            ("wlan0".to_owned(), "2001:db8::2".parse().unwrap()),
            ("docker0".to_owned(), "172.17.0.1".parse().unwrap()),
            ("wg0".to_owned(), "10.1.2.3".parse().unwrap()),
        ];
        assert_eq!(select_lan_ipv4(invalid), None);
    }

    #[test]
    fn lan_selector_prefers_private_physical_ipv4() {
        let selected = select_lan_ipv4([
            (
                "docker0".to_owned(),
                "172.17.0.1".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "eth0".to_owned(),
                "203.0.113.10".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "wlan0".to_owned(),
                "192.168.1.25".parse::<std::net::IpAddr>().unwrap(),
            ),
        ]);

        assert_eq!(selected, Some([192, 168, 1, 25]));
    }

    #[test]
    fn lan_selector_uses_first_public_ipv4_as_fallback() {
        let selected = select_lan_ipv4([
            (
                "eth0".to_owned(),
                "203.0.113.10".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "eth1".to_owned(),
                "198.51.100.20".parse::<std::net::IpAddr>().unwrap(),
            ),
        ]);

        assert_eq!(selected, Some([203, 0, 113, 10]));
    }

    #[test]
    fn lan_selector_ignores_ipv6_loopback_link_local_and_tunnels() {
        let selected = select_lan_ipv4([
            (
                "lo".to_owned(),
                "127.0.0.1".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "eth0".to_owned(),
                "169.254.10.20".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "wlan0".to_owned(),
                "2001:db8::1".parse::<std::net::IpAddr>().unwrap(),
            ),
            (
                "wg0".to_owned(),
                "10.0.0.5".parse::<std::net::IpAddr>().unwrap(),
            ),
        ]);

        assert_eq!(selected, None);
    }
}
