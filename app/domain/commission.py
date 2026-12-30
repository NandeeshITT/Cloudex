"""Commission arithmetic. Integers only: paise and basis points, never floats."""


def calculate_commission(subtotal_paise: int, commission_bps: int) -> int:
    """floor(subtotal x rate / 10000). 1000 bps = 10%. Rounded down, in the admin's favour."""
    if subtotal_paise < 0 or not 0 <= commission_bps <= 10_000:
        raise ValueError("subtotal must be >= 0 and the rate between 0 and 10000 bps")
    return subtotal_paise * commission_bps // 10_000
