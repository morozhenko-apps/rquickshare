use std::path::PathBuf;

use rquickshare_desktop::preview::Decoder;
use tokio_util::sync::CancellationToken;

const PNG: &[u8] = include_bytes!("../assets/preview-fixture.png");

#[tokio::test]
async fn given_actual_sandbox_helper_when_decoding_fixture_then_exact_rgba_is_verified() {
    // Cargo supplies the executable built for this exact integration target.
    let helper = PathBuf::from(env!("CARGO_BIN_EXE_rquickshare-preview-helper"));
    let decoder = Decoder::new(helper);
    // Act
    let image = decoder
        .decode(PNG.to_vec(), CancellationToken::new())
        .await
        .expect("real Bubblewrap/Glycin decoder must start; do not disable sandbox to pass");
    // Assert
    assert_eq!((image.width, image.height), (2, 1));
    assert_eq!(image.rgba, [255, 0, 0, 255, 0, 0, 255, 127]);
    let jpeg = decoder
        .decode(
            include_bytes!("../assets/preview-fixture.jpg").to_vec(),
            CancellationToken::new(),
        )
        .await
        .unwrap();
    assert_eq!((jpeg.width, jpeg.height), (2, 1));
    assert_eq!(jpeg.rgba.len(), 8);
    // JPEG is lossy; bound decoded color error while checking order and alpha exactly.
    for (actual, expected) in jpeg.rgba.iter().zip([255_u8, 0, 0, 255, 0, 0, 255, 255]) {
        assert!(actual.abs_diff(expected) <= 2);
    }
    assert_eq!(jpeg.rgba[3], 255);
    assert_eq!(jpeg.rgba[7], 255);
}
