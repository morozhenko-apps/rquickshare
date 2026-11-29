//! Independent fixed-vector and malformed-input fixtures for both real handlers.
use p256::SecretKey;

use super::InnerState;
use crate::securemessage::{EcP256PublicKey, GenericPublicKey, PublicKeyType};

pub(super) const INVALID_CASES: &[&str] = &[
    "missing-point",
    "empty-x",
    "empty-y",
    "oversized-x",
    "oversized-y",
    "invalid-signed-x",
    "invalid-signed-y",
    "off-curve",
    "missing-private-key",
    "missing-client-init",
    "missing-server-init",
];

pub(super) fn configure(state: &mut InnerState, case: &str) -> GenericPublicKey {
    let mut scalar = [0_u8; 32];
    scalar[31] = 1;
    // Exercise finalization from an explicitly uninitialized encryption state.
    state.encryption_done = false;
    state.private_key = Some(SecretKey::from_slice(&scalar).unwrap());
    state.client_init_msg_data = Some(b"client-fixture".to_vec());
    state.server_init_data = Some(b"server-fixture".to_vec());
    // Uncompressed coordinates of 2G, independently generated with OpenSSL.
    let x = "7cf27b188d034f7e8a52380304b51ac3c08969e277f21b35a60b48fc47669978";
    let y = "07775510db8ed040293d9ac69f7430dbba7dade63ce982299e04b79d227873d1";
    let mut point = EcP256PublicKey {
        x: hex::decode(x).unwrap(),
        y: hex::decode(y).unwrap(),
    };
    match case {
        "valid" => {}
        "signed" => {
            point.x.insert(0, 0);
            point.y.insert(0, 0);
        }
        "missing-point" => {
            return GenericPublicKey {
                r#type: PublicKeyType::EcP256.into(),
                ..Default::default()
            };
        }
        "empty-x" => point.x.clear(),
        "empty-y" => point.y.clear(),
        "oversized-x" => point.x = vec![0; 34],
        "oversized-y" => point.y = vec![0; 34],
        "invalid-signed-x" => point.x = vec![1; 33],
        "invalid-signed-y" => point.y = vec![1; 33],
        "off-curve" => {
            point.x = vec![0; 32];
            point.y = vec![0; 32];
        }
        "missing-private-key" => state.private_key = None,
        "missing-client-init" => state.client_init_msg_data = None,
        "missing-server-init" => state.server_init_data = None,
        _ => panic!("Unknown fixture case"),
    }
    GenericPublicKey {
        r#type: PublicKeyType::EcP256.into(),
        ec_p256_public_key: Some(point),
        ..Default::default()
    }
}

pub(super) fn assert_keys(state: &InnerState, inbound: bool) {
    // Reference values use independently computed ECDH, SHA-256 and RFC5869 HKDF.
    let client = (
        "3ecaaa0323eb1927cd3eb4a3fe32f1383d8b773a908a5de0685aea1ac334f7b5",
        "d1eb80ab8bf62c83b7bc95488859c9c42fa8d027093f93b51f71ca4fc4e29312",
    );
    let server = (
        "76ce7fec64e37e39329b57af3bba1b89de17cdfe1dc64cc44a316bb9f54e09c7",
        "947ead270f651b4e934173d597dac410e649e6b4e99e3801b9112f6ab1214e0d",
    );
    let (receive, send) = if inbound {
        (client, server)
    } else {
        (server, client)
    };
    assert!(state.encryption_done);
    assert_eq!(state.pin_code.as_deref(), Some("1019"));
    assert_eq!(hex::encode(state.decrypt_key.as_ref().unwrap()), receive.0);
    assert_eq!(
        hex::encode(state.recv_hmac_key.as_ref().unwrap()),
        receive.1
    );
    assert_eq!(hex::encode(state.encrypt_key.as_ref().unwrap()), send.0);
    assert_eq!(hex::encode(state.send_hmac_key.as_ref().unwrap()), send.1);
}

pub(super) fn assert_uninitialized(state: &InnerState) {
    assert!(!state.encryption_done);
    assert!(state.pin_code.is_none());
    assert!(state.decrypt_key.is_none());
    assert!(state.recv_hmac_key.is_none());
    assert!(state.encrypt_key.is_none());
    assert!(state.send_hmac_key.is_none());
}
