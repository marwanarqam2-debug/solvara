"""Exact unit arithmetic.

Money is USD cents (integers). Energy is watt-hours (integers) and power
is watts (integers). Decimal input is parsed exactly; fractional cents,
fractional watt-hours, and non-finite values are refused, never rounded
silently. Ratios are basis points (1 bp = 0.01%) computed with integer
arithmetic and explicit half-up rounding where a ratio is reported.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from decimal import Overflow as DecimalOverflow

from solvara.errors import ValidationError


def _parse_decimal(text: str, field: str) -> Decimal:
    stripped = text.strip()
    if not stripped:
        raise ValidationError(f"{field} must not be blank", code="blank_value")
    if "_" in stripped or not stripped.isascii():
        # Decimal alone would read "1_000" and non-ASCII digits as a
        # number; bulk integer cells already refuse those spellings,
        # and a decimal cell or CLI amount is plain ASCII decimal or
        # it is refused the same way, never read as a different sum.
        raise ValidationError(f"{field} is not a number: {text!r}", code="not_a_number")
    try:
        value = Decimal(stripped)
    except InvalidOperation:
        raise ValidationError(f"{field} is not a number: {text!r}", code="not_a_number") from None
    if not value.is_finite():
        raise ValidationError(f"{field} must be finite: {text!r}", code="not_finite")
    return value


# Stored integers are SQLite int64; refuse magnitudes beyond that
# before converting, so inputs like 1e100000 fail as validation
# errors instead of crashing integer conversion or the database.
MAX_STORED_INT = 9_223_372_036_854_775_807


def _scaled_int(text: str, field: str, scale: int, unit: str) -> int:
    value = _parse_decimal(text, field)
    # The default Decimal context rounds at 28 significant digits,
    # which would silently drop a fractional tail past that point
    # (``1.000...0001`` reading as exactly one). Scale under a
    # context wide enough for every digit the operator supplied,
    # plus the scale factor, so the fractional check stays exact.
    with localcontext() as context:
        context.prec = max(28, len(value.as_tuple().digits) + 10)
        try:
            scaled = value * scale
        except DecimalOverflow:
            # Exponent past the decimal context ceiling (1e999999):
            # the magnitude check below never runs, so refuse here
            # with the same out_of_range every oversize input gets
            # instead of leaking a raw decimal.Overflow traceback.
            raise ValidationError(
                f"{field} is out of range: {text!r}", code="out_of_range"
            ) from None
    if scaled.copy_abs() > MAX_STORED_INT:
        raise ValidationError(f"{field} is out of range: {text!r}", code="out_of_range")
    if scaled != scaled.to_integral_value():
        raise ValidationError(
            f"{field} has fractional {unit} and cannot be stored exactly: {text!r}",
            code="fractional_unit",
        )
    return int(scaled)


def parse_money_cents(text: str, field: str = "amount") -> int:
    """Parse a USD amount such as ``12.34`` into integer cents."""
    return _scaled_int(text, field, 100, "cents")


def parse_energy_wh(text: str, field: str = "energy_kwh") -> int:
    """Parse kilowatt-hours such as ``1.250`` into integer watt-hours."""
    return _scaled_int(text, field, 1000, "watt-hours")


def parse_power_w(text: str, field: str = "power_kw") -> int:
    """Parse kilowatts such as ``499.5`` into integer watts."""
    return _scaled_int(text, field, 1000, "watts")


def parse_price_cents_per_kwh(text: str, field: str = "price") -> int:
    """Parse a price in USD per kWh into micro-cents per kWh, exactly.

    Settlement arithmetic multiplies watt-hours by this integer and divides
    once, so no float ever touches money.
    """
    return _scaled_int(text, field, 100_000_000, "micro-cents per kWh")


def _format_scaled(value: int, scale: int, digits: int) -> str:
    sign = "-" if value < 0 else ""
    whole, frac = divmod(abs(value), scale)
    return f"{sign}{whole}.{frac:0{digits}d}"


def format_cents(cents: int) -> str:
    return _format_scaled(cents, 100, 2)


def format_kwh(wh: int) -> str:
    return _format_scaled(wh, 1000, 3)


def format_kw(watts: int) -> str:
    return _format_scaled(watts, 1000, 3)


def half_up_div(numerator: int, denominator: int) -> int:
    """Integer division rounding half away from zero; denominator > 0.

    The one rounding rule for reported ratios and projections, so no
    module invents its own variant. A non-positive denominator is
    refused like ``ceil_div``/``exact_cents`` refuse theirs, instead
    of a raw ZeroDivisionError or a silently sign-flipped quotient.
    """
    if denominator <= 0:
        raise ValidationError("half-up denominator must be positive", code="bad_denominator")
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def ceil_div(numerator: int, denominator: int) -> int:
    """Ceiling division for positive denominators (payback, reorder)."""
    if denominator <= 0:
        raise ValidationError("ceil-div denominator must be positive", code="bad_denominator")
    return -(-numerator // denominator)


def ratio_bp(numerator: int, denominator: int) -> int | None:
    """Ratio in basis points, half-up; None when the denominator is zero."""
    if denominator == 0:
        return None
    if denominator < 0:
        raise ValidationError("ratio denominator must not be negative", code="negative_ratio")
    return half_up_div(numerator * 10_000, denominator)


def limit_result(minimum: bool, measured: int, limit: int) -> str:
    """Pass/fail against a limit in its judged direction.

    Exactly at the limit passes either way: the limit is the
    boundary of the safe envelope, not beyond it. The DRI and
    gigafactory safety registers each carried this body verbatim
    over their own kind direction; only the direction differs.
    """
    if minimum:
        return "pass" if measured >= limit else "fail"
    return "pass" if measured <= limit else "fail"


def limit_margin_bp(minimum: bool, measured: int, limit: int) -> int | None:
    """Signed headroom to the limit, bp of the limit.

    Positive is inside the safe envelope, negative beyond it,
    whichever direction the check is judged in.
    """
    if minimum:
        return ratio_bp(measured - limit, limit)
    return ratio_bp(limit - measured, limit)


def format_bp(bp: int | None) -> str:
    if bp is None:
        return "n/a"
    sign = "-" if bp < 0 else ""
    whole, frac = divmod(abs(bp), 100)
    return f"{sign}{whole}.{frac:02d}%"


def mean_int(values: list[int]) -> int | None:
    """Half-up mean of integer values; None when there are none.

    The one averaging rule for milli-unit samples and report figures,
    so no module re-derives sum-over-count with its own rounding.
    """
    return half_up_div(sum(values), len(values)) if values else None


def median_int(values: list[int]) -> int | None:
    """Median of integer values, half-up for even counts.

    The one median rule for report duration/age figures, so no
    report module re-derives ordering and midpoint rounding.
    """
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return half_up_div(ordered[middle - 1] + ordered[middle], 2)


def optional_bp(value: int | None, field: str, *, code: str = "percent_out_of_range") -> int | None:
    """``require_bp`` for an optional quantity; None passes through."""
    return require_bp(value, field, code=code) if value is not None else None


def require_threshold_bp(value: int, field: str = "threshold") -> int:
    """A deviation threshold in 1..10000 bp; zero would flag everything."""
    if not 0 < value <= 10_000:
        raise ValidationError(f"{field} must be 1..10000 bp", code="bad_threshold")
    return value


def require_non_negative(value: int, field: str) -> int:
    if value < 0:
        raise ValidationError(f"{field} must not be negative", code="negative_value")
    return value


def require_positive(value: int, field: str) -> int:
    if value <= 0:
        raise ValidationError(f"{field} must be positive", code="non_positive_value")
    return value


def energy_value_cents(wh: int, micro_cents_per_kwh: int) -> int:
    """Value of ``wh`` watt-hours at a price, half-up to whole cents."""
    # wh/1000 kWh * micro_cents/1e6 cents = wh*micro / 1e9 cents.
    return half_up_div(wh * micro_cents_per_kwh, 1_000_000_000)


def parse_percent_bp(text: str, field: str = "percent") -> int:
    """Parse a percentage such as ``87.5`` into basis points, exactly."""
    return _scaled_int(text, field, 100, "basis points")


def parse_milliunits(text: str, field: str = "value") -> int:
    """Parse a decimal quantity into integer milli-units, exactly."""
    return _scaled_int(text, field, 1000, "milli-units")


def format_milliunits(milli: int) -> str:
    return _format_scaled(milli, 1000, 3)


def parse_tenths(text: str, field: str = "value") -> int:
    """Parse a one-decimal quantity (dB(A), bearing degrees) exactly.

    Sound levels and bearings are recorded to a tenth; a second
    decimal is fractional tenths and is refused, never rounded, so a
    43.55 dB reading cannot silently become 43.5 or 43.6 against a
    limit.
    """
    return _scaled_int(text, field, 10, "tenths")


def format_tenths(tenths: int) -> str:
    return _format_scaled(tenths, 10, 1)


def escalation_bp(
    current_milli: int,
    base_milli: int,
    cap_bp: int | None,
    floor_bp: int | None,
) -> tuple[int, int, bool, bool]:
    """Raw and cap/floor-applied index movement in basis points."""
    if cap_bp is not None and floor_bp is not None and floor_bp > cap_bp:
        # Applying cap then floor would land above the cap with
        # both flags set; an inverted band is unusable input.
        raise ValidationError("escalation floor must not exceed cap", code="bad_escalation_band")
    raw_bp = ratio_bp(current_milli - base_milli, base_milli)
    if raw_bp is None:  # base_milli is positive by schema CHECK
        raise ValidationError("index base must be positive", code="non_positive_value")
    applied, capped, floored = raw_bp, False, False
    if cap_bp is not None and applied > cap_bp:
        applied, capped = cap_bp, True
    if floor_bp is not None and applied < floor_bp:
        applied, floored = floor_bp, True
    return raw_bp, applied, capped, floored


def escalated_cents(base_cents: int, applied_bp: int) -> int:
    """A cent amount moved by an applied escalation, half-up."""
    return half_up_div(base_cents * (10_000 + applied_bp), 10_000)


def require_bp(
    value: int,
    field: str,
    *,
    code: str = "percent_out_of_range",
    message: str | None = None,
    positive: bool = False,
) -> int:
    """A basis-point share: 0..10000, or 1..10000 when ``positive``."""
    low = 1 if positive else 0
    if not low <= value <= 10_000:
        raise ValidationError(message or f"{field} must be between 0% and 100%", code=code)
    return value


def clamp_int(value: int, floor: int, cap: int) -> tuple[int, bool, bool]:
    """Clamp ``value`` into [floor, cap]; report which bound bound.

    An inverted band has no value inside it; refusing beats
    silently returning the floor for every input.
    """
    if floor > cap:
        raise ValidationError("clamp floor must not exceed cap", code="bad_clamp_band")
    if value < floor:
        return floor, True, False
    if value > cap:
        return cap, False, True
    return value, False, False


def exact_cents(numerator: int, denominator: int, field: str = "amount") -> int:
    """Whole cents from an exact rational; fractional cents refused.

    Trading and PPA money is never rounded silently: a numerator that
    does not divide exactly is unusable input, not a rounding choice.
    """
    if denominator <= 0:
        raise ValidationError("exact-cents denominator must be positive", code="bad_denominator")
    if numerator % denominator != 0:
        raise ValidationError(
            f"{field} is not a whole number of cents and cannot be settled exactly",
            code="fractional_cents",
        )
    return numerator // denominator


def format_price_micro(micro_cents_per_kwh: int) -> str:
    """USD per kWh from micro-cents, exact, trailing zeros trimmed."""
    text = _format_scaled(micro_cents_per_kwh, 100_000_000, 8)
    return text.rstrip("0").rstrip(".") if "." in text else text


def parse_optional_money_cents(text: str | None, field: str = "amount") -> int | None:
    """Parse an optional USD amount; blank means not supplied."""
    return parse_money_cents(text, field) if text else None


def parse_mass_grams(text: str, field: str = "mass_kg") -> int:
    """Parse kilograms such as ``1250.500`` into integer grams, exactly.

    A milli-kilogram is a gram, so mass shares the milli-unit scale;
    fractional grams are refused, never rounded.
    """
    return _scaled_int(text, field, 1000, "grams")


def format_kg(grams: int) -> str:
    """Kilograms from integer grams, three exact decimal places."""
    return _format_scaled(grams, 1000, 3)


def parse_tonnes_grams(text: str, field: str = "mass_tonnes") -> int:
    """Parse tonnes such as ``1250.500`` into integer grams, exactly.

    A milli-tonne is a kilogram, so six decimal places are exact
    grams; fractional grams are refused, never rounded.
    """
    return _scaled_int(text, field, 1_000_000, "grams")


def format_tonnes(grams: int) -> str:
    """Tonnes from integer grams, six exact decimal places."""
    return _format_scaled(grams, 1_000_000, 6)


def mass_value_cents(grams: int, cents_per_tonne: int) -> int:
    """Value of ``grams`` at a per-tonne price, half-up to whole cents.

    One tonne is 1,000,000 grams; the single division is the only
    rounding, through ``half_up_div`` like every reported figure.
    """
    return half_up_div(grams * cents_per_tonne, 1_000_000)
