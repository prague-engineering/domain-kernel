"""Preserve original file pins and previously stored source records."""

from dataclasses import replace

import pytest

import domain_kernel as dk
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec

# Original version-one record from a direct versioned acquisition.
_ORIGIN = (
    b'{"record":{"fields":{"acquired_at":{"time":"2026-12-10T00:00:00+00:00"},'
    b'"kind":"file","location":"record.md","provider_scope":"ledger",'
    b'"provider_version":"version:v1","reader":"inputs"},"record":"FileOrigin"},"version":1}'
)


def test_listing_pin_is_optional_and_preserves_prior_origin_bytes() -> None:
    direct = RecordCodec.decode(content=_ORIGIN, expected=dk.FileOrigin)
    assert direct.listing_version is None
    assert RecordCodec.encode(value=direct) == _ORIGIN
    guarded = replace(direct, listing_version='etag:"listed"')
    encoded = RecordCodec.encode(value=guarded)
    assert encoded != _ORIGIN
    restored = RecordCodec.decode(content=encoded, expected=dk.FileOrigin)
    assert restored.provider_version == "version:v1"
    assert restored.listing_version == 'etag:"listed"'
    with pytest.raises(ValueError, match="Listing version"):
        _ = replace(direct, listing_version=" ")
    with pytest.raises(ValueError, match="acquired version"):
        _ = replace(guarded, provider_version=None)
