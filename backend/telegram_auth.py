
import hashlib
import hmac
import json
import re
import time

from urllib.parse import parse_qsl


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age: int = 86400
) -> dict:
    """
    Verify Telegram Mini App initData.

    Returns:
        Telegram user dictionary.

    Raises:
        ValueError: If authentication data is invalid.
    """

    if not isinstance(init_data, str) or not init_data:
        raise ValueError("Missing authentication data")

    if not isinstance(bot_token, str) or not bot_token:
        raise ValueError("Missing bot token")

    if len(init_data) > 8192:
        raise ValueError("Authentication data too long")

    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=100
        )
    except (ValueError, UnicodeError):
        raise ValueError("Malformed authentication data") from None

    data = dict(pairs)

    if len(data) != len(pairs):
        raise ValueError("Duplicate authentication fields")

    received_hash = data.pop("hash", "")

    if not re.fullmatch(r"[0-9a-fA-F]{64}", received_hash):
        raise ValueError("Invalid authentication hash")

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
        received_hash.lower(),
        expected_hash
    ):
        raise ValueError("Invalid Telegram signature")

    try:
        auth_date = int(data["auth_date"])
    except (KeyError, ValueError, TypeError):
        raise ValueError("Invalid authentication date") from None

    now = int(time.time())

    if auth_date <= 0 or auth_date > now + 60:
        raise ValueError("Invalid authentication time")

    if now - auth_date > max_age:
        raise ValueError("Authentication expired")

    try:
        user = json.loads(data.get("user", "{}"))
    except (json.JSONDecodeError, TypeError):
        raise ValueError("Invalid Telegram user data") from None

    if not isinstance(user, dict):
        raise ValueError("Invalid Telegram user")

    user_id = user.get("id")

    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Missing or invalid Telegram user ID")

    return user
