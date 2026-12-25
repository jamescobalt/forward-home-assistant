"""One still from a camera, as Forward's User asks for it."""

from __future__ import annotations

import asyncio
from base64 import b64encode
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from .doing import FAILURES, Refused
from .exposure import exposed

CAMERA = "camera"
WIDE = 1280
HIGH = 960
TAKES_AT_MOST_SECONDS = 10
# Larger than this it is not sent: a still is a few hundred kilobytes.
MOST_BYTES = 3_000_000
TYPES = ("image/jpeg", "image/png", "image/webp")


async def still(hass: HomeAssistant, camera: str) -> dict[str, Any]:
    """Fetch what a camera that is exposed to Assist sees now. Nothing of it is stored here."""
    state = hass.states.get(camera)
    if state is None or not exposed(hass, camera):
        raise Refused("not_there")
    if state.domain != CAMERA:
        raise Refused("cannot_do")
    if state.state == STATE_UNAVAILABLE or CAMERA not in hass.config.components:
        raise Refused("unavailable")
    # What a camera needs may not be installed where there is none.
    from homeassistant.components.camera import async_get_image  # noqa: PLC0415

    try:
        async with asyncio.timeout(TAKES_AT_MOST_SECONDS):
            # Home Assistant makes a picture smaller only when it is given both.
            image = await async_get_image(hass, camera, width=WIDE, height=HIGH)
    except TimeoutError as error:
        raise Refused("no_answer") from error
    except FAILURES as error:
        raise Refused("failed", str(error)[:300]) from error
    kind = image.content_type.split(";")[0].strip().lower().replace("/jpg", "/jpeg")
    if kind not in TYPES or not image.content or len(image.content) > MOST_BYTES:
        raise Refused("failed", "The camera gave no picture Forward can show.")
    return {"type": kind, "data": b64encode(image.content).decode()}
