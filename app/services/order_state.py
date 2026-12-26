from app.core.exceptions import AppError


TRANSITIONS: dict[str, set[str]] = {
    "PLACED": {"ACCEPTED", "CANCELLED"},
    "ACCEPTED": {"READY", "CANCELLED"},
    "READY": {"PICKED_UP", "CANCELLED"},
    "PICKED_UP": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def validate_transition(current: str, requested: str) -> None:
    if requested not in TRANSITIONS.get(current, set()):
        raise AppError(409, "ILLEGAL_TRANSITION", f"Cannot transition order from {current} to {requested}.")
