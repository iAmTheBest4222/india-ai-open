import pytest

from app.core.exceptions import AppError
from app.schemas.orders import CreateOrderRequest
from app.services.order_service import request_digest
from app.services.order_state import validate_transition


def test_request_digest_is_stable_and_sensitive_to_payload():
    first = CreateOrderRequest(
        restaurant_id="11111111-1111-1111-1111-111111111111",
        items=[{"name": "Soup", "quantity": 2, "unit_price": 4.5}],
        delivery_latitude=1, delivery_longitude=2,
    )
    same = CreateOrderRequest.model_validate(first.model_dump())
    changed = first.model_copy(update={"delivery_latitude": 3})
    assert request_digest(first) == request_digest(same)
    assert request_digest(first) != request_digest(changed)


def test_order_transition_state_machine():
    validate_transition("PLACED", "ACCEPTED")
    validate_transition("READY", "PICKED_UP")
    validate_transition("READY", "CANCELLED")
    with pytest.raises(AppError):
        validate_transition("PLACED", "DELIVERED")
    with pytest.raises(AppError):
        validate_transition("PICKED_UP", "CANCELLED")
