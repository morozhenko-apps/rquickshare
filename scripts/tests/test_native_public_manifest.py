"""Discover the exact vendored conformance suite without a local PYTHONPATH."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_release_manifest_conformance import PublicReleaseManifestTests

__all__ = ["PublicReleaseManifestTests"]
