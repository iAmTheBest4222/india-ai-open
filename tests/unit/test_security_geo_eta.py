from uuid import uuid4

from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.services.eta_service import calculate_eta_minutes
from app.services.payment_service import verify_signature
from app.utils.geo import haversine_km
import hashlib
import hmac


def test_password_hash_and_jwt_round_trip():
    from app.core.config import get_settings
    get_settings().jwt_secret = "unit-test-jwt-secret-with-32-characters"
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert verify_password("correct horse battery staple", hashed)
    assert not verify_password("wrong password", hashed)
    user_id = uuid4()
    claims = decode_access_token(create_access_token(user_id, "customer"))
    assert claims["sub"] == str(user_id)
    assert claims["role"] == "customer"


def test_haversine_distance_and_eta_are_bounded():
    assert 110 < haversine_km(0, 0, 0, 1) < 112
    assert calculate_eta_minutes(None, None, 0, 0, "PICKED_UP") is None
    assert 1 <= calculate_eta_minutes(28.61, 77.20, 28.62, 77.21, "PICKED_UP") <= 240


def test_payment_signature_validation():
    raw = b'{"id":"evt","type":"payment.succeeded"}'
    secret, timestamp = "test-secret", 1730000000
    digest = hmac.new(secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256).hexdigest()
    verify_signature(raw, f"t={timestamp},v1={digest}", secret, 300, now=timestamp)


def test_payment_signature_rejects_forgery_and_old_timestamp():
    raw = b"{}"
    import pytest
    from app.core.exceptions import AppError
    with pytest.raises(AppError):
        verify_signature(raw, "t=10,v1=bad", "s", 30, now=100)
