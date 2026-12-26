import hashlib
import hmac
import time

from app.core.exceptions import AppError


def verify_signature(raw_body: bytes, signature: str, secret: str, tolerance_seconds: int, now: int | None = None) -> None:
    try:
        parts = dict(piece.split("=", 1) for piece in signature.split(","))
        timestamp = int(parts["t"])
        supplied = parts["v1"]
    except (ValueError, KeyError):
        raise AppError(401, "INVALID_SIGNATURE", "Payment signature is invalid.")
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > tolerance_seconds:
        raise AppError(401, "SIGNATURE_EXPIRED", "Payment signature timestamp is outside the allowed tolerance.")
    signed = str(timestamp).encode() + b"." + raw_body
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise AppError(401, "INVALID_SIGNATURE", "Payment signature is invalid.")
