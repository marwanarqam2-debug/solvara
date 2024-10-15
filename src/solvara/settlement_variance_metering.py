"""Metered-energy recomputation for the settlement variance report.

Intervals are rebuilt from cumulative readings exactly as settlement
creation priced them: the delta ending at a reading belongs to the
period containing that end instant, a reset delta is the new counter
value, estimated/reset/straddling intervals are partial, and energy is
grouped per tariff valid at the interval end before half-up rounding
to cents once per tariff line. Recomputing from today's readings and
tariffs is the point: late readings, tariff edits and hand-edited
settlements all surface as variance against the stored settlement.

An interval with no tariff, or several overlapping tariffs, at its end
is unpriced rather than guessed; its watt-hours are reported so the
reader can see how much of a variance is simply unpriceable today.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from solvara.store import Row
from solvara.units import energy_value_cents

Interval = dict[str, Any]
Bucket = dict[str, Any]

KINDS = ("export", "import")


def build_intervals(meters: list[Row], readings: list[Row]) -> list[Interval]:
    """Priced-kind meter intervals from cumulative readings, batched.

    ``readings`` must cover every reading before the report bound for
    the given meters so each delta has its predecessor; the first
    reading of a meter is a baseline and yields no interval.
    """
    by_meter: dict[int, list[Row]] = defaultdict(list)
    for row in readings:
        by_meter[int(row["meter_id"])].append(row)
    intervals: list[Interval] = []
    for meter in meters:
        previous: Row | None = None
        multiplier = int(meter["multiplier"])
        for row in by_meter.get(int(meter["id"]), []):
            if previous is not None:
                if row["is_reset"]:
                    energy = int(row["cumulative_wh"]) * multiplier
                    partial = True
                else:
                    energy = (int(row["cumulative_wh"]) - int(previous["cumulative_wh"])) * (
                        multiplier
                    )
                    partial = row["quality"] == "estimated" or previous["quality"] == "estimated"
                intervals.append(
                    {
                        "meter": str(meter["code"]),
                        "site": str(meter["site_code"]),
                        "kind": str(meter["kind"]),
                        "starts_at": str(previous["at"]),
                        "ends_at": str(row["at"]),
                        "energy_wh": energy,
                        "partial": partial,
                        "reset": bool(row["is_reset"]),
                    }
                )
            previous = row
    intervals.sort(key=lambda item: (item["site"], item["ends_at"], item["meter"]))
    return intervals


def tariff_index(
    tariffs: list[Row],
) -> tuple[dict[tuple[str, str], list[Row]], list[str]]:
    """Tariffs grouped by (site, kind); invalid validity named apart."""
    grouped: dict[tuple[str, str], list[Row]] = defaultdict(list)
    invalid: list[str] = []
    for row in tariffs:
        if row["valid_to"] and str(row["valid_to"]) <= str(row["valid_from"]):
            invalid.append(str(row["code"]))
            continue
        grouped[(str(row["site_code"]), str(row["kind"]))].append(row)
    return grouped, sorted(invalid)


def price_interval(
    interval: Interval, tariffs: dict[tuple[str, str], list[Row]]
) -> tuple[str | None, int | None, str | None]:
    """Tariff code, price and unpriced reason for one interval end."""
    covering = [
        row
        for row in tariffs.get((interval["site"], interval["kind"]), [])
        if str(row["valid_from"]) <= interval["ends_at"]
        and (not row["valid_to"] or interval["ends_at"] < str(row["valid_to"]))
    ]
    if not covering:
        return None, None, "no_tariff"
    if len(covering) > 1:
        return None, None, "overlapping_tariffs"
    row = covering[0]
    return str(row["code"]), int(row["price_micro_cents_per_kwh"]), None


def empty_bucket() -> Bucket:
    """Zeroed metered-energy accumulator for one scope."""
    return {
        "export_wh": 0,
        "import_wh": 0,
        "export_cents": 0,
        "import_cents": 0,
        "net_cents": 0,
        "gross_cents": 0,
        "rounding_cents": 0,
        "interval_rounded_cents": 0,
        "intervals": 0,
        "partial_intervals": 0,
        "partial_wh": 0,
        "unpriced_wh": 0,
        "unpriced_intervals": 0,
        "no_tariff_wh": 0,
        "overlapping_tariff_wh": 0,
        "negative_intervals": 0,
        "negative_wh": 0,
        "reset_intervals": 0,
        "meters": set(),
        "tariffs": set(),
        "grouped": defaultdict(int),
        "prices": {},
        "tariff_wh": defaultdict(int),
        "tariff_intervals": defaultdict(int),
    }


def add_interval(
    bucket: Bucket,
    interval: Interval,
    tariffs: dict[tuple[str, str], list[Row]],
    *,
    scope_start: str,
    overlapping_tariffs: set[str],
) -> str | None:
    """Fold one interval into a bucket, pricing it at its end tariff.

    ``scope_start`` is the start of the period the bucket describes; an
    interval that began before it straddles the boundary and counts as
    partial, mirroring settlement creation.
    """
    kind = str(interval["kind"])
    energy = int(interval["energy_wh"])
    bucket["intervals"] += 1
    bucket["meters"].add(interval["meter"])
    bucket[f"{kind}_wh"] += energy
    if interval["partial"] or interval["starts_at"] < scope_start:
        bucket["partial_intervals"] += 1
        bucket["partial_wh"] += energy
    if interval["reset"]:
        bucket["reset_intervals"] += 1
    if energy < 0:
        bucket["negative_intervals"] += 1
        bucket["negative_wh"] += energy
    code, price, reason = price_interval(interval, tariffs)
    if code is None or price is None:
        bucket["unpriced_wh"] += energy
        bucket["unpriced_intervals"] += 1
        bucket["no_tariff_wh" if reason == "no_tariff" else "overlapping_tariff_wh"] += energy
        if reason == "overlapping_tariffs":
            overlapping_tariffs.update(
                str(row["code"])
                for row in tariffs.get((interval["site"], kind), [])
                if str(row["valid_from"]) <= interval["ends_at"]
                and (not row["valid_to"] or interval["ends_at"] < str(row["valid_to"]))
            )
        return reason
    bucket["tariffs"].add(code)
    bucket["grouped"][(kind, code)] += energy
    bucket["prices"][(kind, code)] = price
    bucket["tariff_wh"][(kind, code)] += energy
    bucket["tariff_intervals"][(kind, code)] += 1
    cents = energy_value_cents(energy, price)
    bucket["interval_rounded_cents"] += cents if kind == "export" else -cents
    return None


def finish_bucket(bucket: Bucket) -> Bucket:
    """Grouped-per-tariff cents, the settlement-creation rounding."""
    for (kind, code), energy in bucket["grouped"].items():
        bucket[f"{kind}_cents"] += energy_value_cents(energy, bucket["prices"][(kind, code)])
    bucket["net_cents"] = bucket["export_cents"] - bucket["import_cents"]
    bucket["gross_cents"] = bucket["export_cents"] + bucket["import_cents"]
    bucket["rounding_cents"] = bucket["interval_rounded_cents"] - bucket["net_cents"]
    return bucket


def bucket_payload(bucket: Bucket, prefix: str) -> dict[str, Any]:
    """Flatten a finished bucket under a field-name prefix."""
    fields = (
        "export_wh",
        "import_wh",
        "export_cents",
        "import_cents",
        "net_cents",
        "gross_cents",
        "intervals",
        "partial_intervals",
        "partial_wh",
        "unpriced_wh",
        "unpriced_intervals",
        "no_tariff_wh",
        "overlapping_tariff_wh",
        "negative_intervals",
        "negative_wh",
        "reset_intervals",
        "rounding_cents",
    )
    return {f"{prefix}_{field}": bucket[field] for field in fields}
