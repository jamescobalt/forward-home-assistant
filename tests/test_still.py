"""One still from a camera, as Forward's User asks for it."""

from base64 import b64decode
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.forward import still

from .conftest import Forward, fits
from .test_home import a_thing, ask


@pytest.fixture
async def cameras(paired: Forward) -> Forward:
    hass = paired.hass
    a_thing(hass, "camera.door", "Front door camera", exposed=True)
    a_thing(hass, "camera.nursery", "Nursery camera", exposed=False)
    a_thing(hass, "light.desk", "Desk lamp", exposed=True)
    hass.config.components.add("camera")
    return paired


def seeing(kind: str = "image/jpg", content: bytes = b"a picture") -> Any:
    """Stand in for Home Assistant's cameras, whose packages may not be installed."""

    async def got(_hass: HomeAssistant, camera: str, *, width: int, height: int) -> Any:
        assert camera == "camera.door"
        assert (width, height) == (still.WIDE, still.HIGH)
        if not content:
            raise HomeAssistantError("Unable to get image")
        return SimpleNamespace(content_type=kind, content=content)

    module = SimpleNamespace(async_get_image=got)
    return patch.dict(sys.modules, {"homeassistant.components.camera": module})


async def look(socket: Any, camera: str = "camera.door") -> dict:
    return await ask(socket, "forward/still", camera=camera)


async def test_a_still_of_an_exposed_camera_is_given(cameras: Forward) -> None:
    socket = await cameras.connect()
    with seeing():
        answer = await look(socket)
        assert answer["success"]
        fits("forward/still answer", answer["result"])
        assert answer["result"]["type"] == "image/jpeg"
        assert b64decode(answer["result"]["data"]) == b"a picture"
        # One not exposed reads as one that is not there, and a lamp sees nothing.
        for thing, why in (
            ("camera.nursery", "not_there"),
            ("camera.none", "not_there"),
            ("light.desk", "cannot_do"),
        ):
            assert (await look(socket, thing))["error"]["code"] == why


async def test_a_camera_that_gives_nothing_fit_to_show_is_said(
    cameras: Forward,
) -> None:
    socket = await cameras.connect()
    for bad in (
        seeing(content=b""),
        seeing(kind="text/html"),
        seeing(content=b"x" * (still.MOST_BYTES + 1)),
    ):
        with bad:
            assert (await look(socket))["error"]["code"] == "failed"
    cameras.hass.states.async_set("camera.door", "unavailable")
    with seeing():
        assert (await look(socket))["error"]["code"] == "unavailable"
