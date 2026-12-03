import hashlib
import hmac

from . import config


def sign(value: str) -> str:
    digest = hmac.new(config.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()
    return f"{value}.{digest[:32]}"


def unsign(signed: str | None) -> str | None:
    if not signed or "." not in signed:
        return None
    value, _, signature = signed.rpartition(".")
    expected = hmac.new(config.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(signature, expected):
        return None
    return value
