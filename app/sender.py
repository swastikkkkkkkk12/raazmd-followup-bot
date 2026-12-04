"""Mock WhatsApp sender. Nothing leaves the machine; deliver() only fails when the
demo fail switch is on (POST /api/admin/send-fail-toggle)."""

_fail = False  # in memory; resets on restart
RETRIES = 1  # one retry after the first failed attempt


class SendFailed(Exception):
    pass


def fail_switch_on() -> bool:
    return _fail


def set_fail_switch(on: bool) -> None:
    global _fail
    _fail = on


def deliver(phone_masked: str, body: str) -> None:
    """Hand a message to the (mock) WhatsApp API."""
    if _fail:
        raise SendFailed("simulated sender failure")


def deliver_with_retry(phone_masked: str, body: str) -> int:
    """Try once, retry RETRIES times. Returns attempts used; raises SendFailed if all fail."""
    for attempt in range(1, RETRIES + 2):
        try:
            deliver(phone_masked, body)
            return attempt
        except SendFailed:
            if attempt == RETRIES + 1:
                raise
    raise AssertionError("unreachable")
