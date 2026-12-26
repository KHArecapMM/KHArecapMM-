import hashlib
import hmac
import json
import time

from urllib.parse import parse_qsl


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age: int = 3600
) -> dict:

    if not init_data or not bot_token:
        raise ValueError(
            "Missing authentication data"
        )

    if len(init_data) > 8192:
        raise ValueError(
            "Authentication data too long"
        )

    pairs = parse_qsl(
        init_data,
        keep_blank_values=True,
        strict_parsing=True
    )

    data = dict(pairs)

    if len(data) != len(pairs):
        raise ValueError(
            "Duplicate authentication fields"
        )

    received_hash = data.pop("hash", "")

    if len(received_hash) != 64:
        raise ValueError(
            "Invalid authentication hash"
        )

    check_string = "\n".join(
        f"{key}={value}"
        for key, value in sorted(data.items())
    )

    secret_key = hmac.new(
        b"WebAppData",
        bot_token.encode("utf-8"),
        hashlib.sha256
    ).digest()

    expected_hash = hmac.new(
        secret_key,
        check_string.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(
        received_hash,
        expected_hash
    ):
        raise ValueError(
            "Invalid Telegram signature"
        )

    try:
        auth_date = int(data["auth_date"])

    except (KeyError, ValueError, TypeError):
        raise ValueError(
            "Invalid authentication date"
        ) from None

    now = int(time.time())

    if auth_date > now + 60:
        raise ValueError(
            "Invalid authentication time"
        )

    if now - auth_date > max_age:
        raise ValueError(
            "Authentication expired"
        )

    try:
        user = json.loads(
            data.get("user", "{}")
        )

    except json.JSONDecodeError:
        raise ValueError(
            "Invalid Telegram user data"
        ) from None

    if not isinstance(user, dict):
        raise ValueError(
            "Invalid Telegram user"
        )

    if not isinstance(user.get("id"), int):
        raise ValueError(
            "Missing Telegram user ID"
        )

    return user
