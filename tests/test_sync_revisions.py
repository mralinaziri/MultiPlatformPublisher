"""K-074: the hash the engine sends so the cloud can tell who is behind."""

from __future__ import annotations

from mpp.hybrid.service import HybridService


def test_the_hash_ignores_key_order_and_whitespace():
    a = [{"code": "p1", "price_toman": 1000, "name": "ماهانه"}]
    b = [{"name": "ماهانه", "price_toman": 1000, "code": "p1"}]
    assert HybridService._payload_hash(a) == HybridService._payload_hash(b)


def test_a_price_change_changes_the_hash():
    a = [{"code": "p1", "price_toman": 1000}]
    b = [{"code": "p1", "price_toman": 1200}]
    assert HybridService._payload_hash(a) != HybridService._payload_hash(b)


def test_the_same_value_always_hashes_the_same():
    value = {"card_number": "6037", "configured": True}
    first = HybridService._payload_hash(value)
    assert first == HybridService._payload_hash(dict(value))
    assert len(first) == 64
