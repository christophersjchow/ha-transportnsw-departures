"""Format Transport NSW journeys as a departures-card sensor payload."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

DEPARTURES_VERSION = 1

# Map Transport NSW's provider-specific codes onto the card's shared occupancy scale.
_TFNSW_OCCUPANCY_LEVELS = {
    "empty": "empty",
    "many_seats": "low",
    "many_seats_available": "low",
    "few_seats": "moderate",
    "few_seats_available": "moderate",
    "standing_only": "high",
    "standing_room_only": "high",
    "crushed": "very_high",
    "crushed_standing_room_only": "very_high",
    "full": "full",
    "not_accepting_passengers": "full",
    "no_data": "unknown",
    "no_data_available": "unknown",
    "not_boardable": "unknown",
    "unknown": "unknown",
    "unavailable": "unknown",
    "data_delayed": "unknown",
}
_TFNSW_OCCUPANCY_NUMBERS = (
    "empty",
    "low",
    "moderate",
    "high",
    "very_high",
    "full",
    "full",
    "unknown",
    "unknown",
)

# Preserve the occupancy codes understood by departures-card source format v1.
_LEGACY_OCCUPANCY_CODES = {
    "empty": "EMPTY",
    "low": "MANY_SEATS",
    "moderate": "FEW_SEATS",
    "high": "STANDING_ONLY",
    "very_high": "CRUSHED",
    "full": "FULL",
    "unknown": "UNKNOWN",
}

_TRANSPORT_MODE_MAP = {
    "bus": "bus",
    "coach": "bus",
    "ferry": "ferry",
    "light rail": "tram",
    "lightrail": "tram",
    "metro": "metro",
    "school bus": "bus",
    "train": "train",
    "walk": "other",
}


def _as_mapping(value: Any) -> Mapping[str, Any]:
    """Return a mapping value, or an empty mapping for malformed input."""
    return value if isinstance(value, Mapping) else {}


def _normalize_occupancy(value: Any) -> str | None:
    """Map provider occupancy strings and the 0–5 carriage scale to normalized levels."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return (
            _TFNSW_OCCUPANCY_NUMBERS[value]
            if 0 <= value < len(_TFNSW_OCCUPANCY_NUMBERS)
            else "unknown"
        )
    if not isinstance(value, str) or not value.strip():
        return None

    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    if normalized.isdecimal():
        number = int(normalized)
        return (
            _TFNSW_OCCUPANCY_NUMBERS[number]
            if 0 <= number < len(_TFNSW_OCCUPANCY_NUMBERS)
            else "unknown"
        )
    return _TFNSW_OCCUPANCY_LEVELS.get(normalized, "unknown")


def _legacy_occupancy_code(value: Any) -> str | None:
    """Map normalized occupancy to a code understood by source format v1 cards."""
    normalized = (
        value
        if isinstance(value, str) and value in _LEGACY_OCCUPANCY_CODES
        else _normalize_occupancy(value)
    )
    return _LEGACY_OCCUPANCY_CODES.get(normalized) if normalized is not None else None


def _occupancy_breakdown(carriage_detail: Any) -> dict[str, Any] | None:
    """Map Transport NSW's carriage rows into a normalized typed occupancy breakdown."""
    if not isinstance(carriage_detail, list):
        return None

    items: list[dict[str, str]] = []
    for index, raw_carriage in enumerate(carriage_detail):
        carriage = _as_mapping(raw_carriage)
        occupancy = _normalize_occupancy(carriage.get("occupancy"))
        if occupancy is None:
            occupancy = _normalize_occupancy(carriage.get("occupancy_friendly"))
        if occupancy is None:
            continue

        carriage_id = next(
            (
                value
                for key in ("carriage", "name", "position_in_consist", "position")
                if (value := carriage.get(key)) is not None and str(value).strip()
            ),
            str(index + 1),
        )
        label = f"Carriage {carriage_id}"
        items.append({"id": str(carriage_id), "label": label, "occupancy": occupancy})

    if not items:
        return None
    return {"type": "carriage", "label": "Carriages", "items": items}


def _parse_timestamp(value: Any) -> tuple[str, datetime] | None:
    """Parse an ISO 8601 timestamp while preserving its original string."""
    if not isinstance(value, str) or not value:
        return None

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)

    return value, parsed


def _alert_notice(alerts: Any) -> str | None:
    """Turn raw Transport NSW journey alerts into a card notice string."""
    if not isinstance(alerts, list):
        return None

    notices: list[str] = []
    for raw_alert in alerts:
        alert = _as_mapping(raw_alert)
        properties = _as_mapping(alert.get("properties"))
        notice = properties.get("smsText") or properties.get("speechText")
        if isinstance(notice, str) and notice.strip() and notice not in notices:
            notices.append(notice.strip())

    return " · ".join(notices) or None


def _departure_id(
    journey: Mapping[str, Any],
    *,
    origin_stop_id: Any,
    line: str,
    headsign: str,
    scheduled: str,
) -> str:
    """Build a stable identifier for one service departure."""
    trip_id = journey.get("origin_gtfs_trip_id") or journey.get(
        "origin_real_time_trip_id"
    )
    if not isinstance(trip_id, (str, int)) or not str(trip_id):
        trip_id = (
            f"{origin_stop_id or 'unknown'}:{line or 'unknown'}:{headsign or 'unknown'}"
        )

    return f"tfnsw:{trip_id}:{scheduled}"


def build_departures_payload(
    journeys: Sequence[Any] | None,
    *,
    origin_name: str,
    destination_name: str,
    attribution: str,
    journey_display_name: str | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Return the next departure timestamp and backwards-compatible card attributes.

    Each row represents the first service leg of a destination-filtered journey.
    The configured journey display name overrides the resolved origin stop name.
    The card's headsign is the journey destination because the source API does
    not expose a first-leg headsign separately.
    """
    rows: list[tuple[datetime, dict[str, Any]]] = []
    seen_departure_ids: set[str] = set()
    resolved_stop_name = ""

    for raw_journey in journeys or ():
        journey = _as_mapping(raw_journey)
        origin = _as_mapping(journey.get("origin_detail"))
        destination = _as_mapping(journey.get("destination_detail"))
        transport = _as_mapping(journey.get("origin_transport_detail"))
        journey_stop_name = origin.get("name")
        if (
            not resolved_stop_name
            and isinstance(journey_stop_name, str)
            and journey_stop_name.strip()
        ):
            resolved_stop_name = journey_stop_name

        estimated_raw = origin.get("departure_time")
        scheduled_raw = origin.get("departure_time_planned") or estimated_raw
        estimated_raw = estimated_raw or scheduled_raw
        scheduled = _parse_timestamp(scheduled_raw)
        estimated = _parse_timestamp(estimated_raw)
        if scheduled is None or estimated is None:
            continue

        line_value = transport.get("line_name_short") or transport.get("line_name")
        line = line_value if isinstance(line_value, str) else str(line_value or "")
        transport_type = transport.get("type")
        mode_key = (
            str(transport_type).strip().casefold() if transport_type is not None else ""
        )
        delay_seconds = int((estimated[1] - scheduled[1]).total_seconds())
        headsign = str(destination.get("name") or destination_name)
        departure_id = _departure_id(
            journey,
            origin_stop_id=origin.get("stop_id"),
            line=line,
            headsign=headsign,
            scheduled=scheduled[0],
        )
        if departure_id in seen_departure_ids:
            continue
        seen_departure_ids.add(departure_id)

        departure = {
            "id": departure_id,
            "line": line,
            "mode": _TRANSPORT_MODE_MAP.get(mode_key, "other"),
            "headsign": headsign,
            "scheduled": scheduled[0],
            "estimated": estimated[0],
            "realtime": delay_seconds != 0,
            "delay": delay_seconds,
        }
        occupancy = _normalize_occupancy(transport.get("occupancy"))
        if occupancy is None:
            occupancy = _normalize_occupancy(transport.get("occupancy_friendly"))
        legacy_occupancy = _legacy_occupancy_code(occupancy)
        if occupancy is not None and legacy_occupancy is not None:
            departure["occupancy"] = legacy_occupancy
            departure["occupancy_level"] = occupancy

        if mode_key in {"train", "metro"}:
            breakdown = _occupancy_breakdown(transport.get("carriage_detail"))
            if breakdown is not None:
                departure["occupancy_breakdowns"] = [breakdown]
                departure["occupancy_detail"] = [
                    {
                        "carriage": item["id"],
                        "occupancy": _LEGACY_OCCUPANCY_CODES[item["occupancy"]],
                    }
                    for item in breakdown["items"]
                ]

        notice = _alert_notice(journey.get("alerts"))
        if notice:
            departure["notice"] = notice

        rows.append((estimated[1], departure))

    rows.sort(key=lambda row: row[0])
    departures = [departure for _, departure in rows]
    state = departures[0]["estimated"] if departures else None

    configured_name = (
        journey_display_name.strip() if isinstance(journey_display_name, str) else ""
    )
    attributes = {
        "departures_version": DEPARTURES_VERSION,
        "stop_name": configured_name or resolved_stop_name or origin_name,
        "departures": departures,
        "attribution": attribution,
    }
    if departures:
        # Keep the next service's normalized occupancy available at the sensor level.
        next_departure = departures[0]
        if "occupancy_level" in next_departure:
            attributes["occupancy"] = next_departure["occupancy_level"]
        if "occupancy_breakdowns" in next_departure:
            attributes["occupancy_breakdowns"] = next_departure["occupancy_breakdowns"]

    return state, attributes
