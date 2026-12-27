"""Remove the Lovelace resource registered by the retired bundled occupancy card."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.lovelace import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_call_later

from .const import URL_BASE

_LOGGER = logging.getLogger(__name__)
_LEGACY_RESOURCE = f"{URL_BASE}/vehicle-occupancy-card.js"


async def async_remove_legacy_occupancy_resource(hass: HomeAssistant) -> None:
    """Remove the old automatically registered card from storage-mode dashboards."""
    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None:
        return

    resource_mode = getattr(lovelace, "resource_mode", getattr(lovelace, "mode", None))
    if resource_mode != "storage":
        return

    async def remove_when_loaded(_now: Any) -> None:
        resources = lovelace.resources
        if not resources.loaded:
            async_call_later(hass, 5, remove_when_loaded)
            return

        for resource in resources.async_items():
            if resource.get("url", "").split("?")[0] == _LEGACY_RESOURCE:
                await resources.async_delete_item(resource["id"])
                _LOGGER.info("Removed retired Lovelace resource %s", _LEGACY_RESOURCE)

    await remove_when_loaded(0)
