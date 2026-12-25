"""Words said on a speaker or a voice device, in Home Assistant's own voice."""

import asyncio
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.forward import speech

from .conftest import Forward, fits
from .test_home import a_thing, ask

CAN_ANNOUNCE = int(MediaPlayerEntityFeature.MEDIA_ANNOUNCE)


@pytest.fixture
async def speakers(paired: Forward) -> Forward:
    hass = paired.hass
    a_thing(hass, "media_player.study", "Study speaker", exposed=True)
    a_thing(hass, "media_player.hidden", "Hidden speaker", exposed=False)
    a_thing(hass, "assist_satellite.kitchen", "Kitchen voice device", exposed=True)
    a_thing(hass, "light.desk", "Desk lamp", exposed=True)
    hass.config.components.add("tts")
    return paired


async def say(socket: Any, speaker: str, words: str = "Stand-up in 5 minutes.") -> dict:
    return await ask(socket, "forward/say", speaker=speaker, words=words)


def with_a_voice(engine: str | None = "tts.home") -> Any:
    """Stand in for Home Assistant's own voice, whose packages are not installed here."""

    async def made(_hass: HomeAssistant, source: str) -> tuple[str, bytes]:
        if "unspeakable" in source:
            raise HomeAssistantError("The voice is offline.")
        return "mp3", b"" if "silent" in source else b"sound"

    voice = SimpleNamespace(
        async_get_media_source_audio=made,
        async_default_engine=lambda _hass: engine,
        generate_media_source_id=lambda _hass, words, *, cache: (
            f"media-source://tts/{words}?cache={cache}"
        ),
    )
    return patch.dict(sys.modules, {"homeassistant.components.tts": voice})


async def test_words_are_said_on_a_speaker_and_kept_in_no_file(
    speakers: Forward,
) -> None:
    hass: HomeAssistant = speakers.hass
    played = async_mock_service(hass, "media_player", "play_media")
    socket = await speakers.connect()
    with with_a_voice():
        assert (await say(socket, "media_player.study"))["success"]
    [call] = played
    assert call.data["announce"] is True
    assert (
        call.data["media_content_id"]
        == "media-source://tts/Stand-up in 5 minutes.?cache=False"
    )
    assert (await hass.auth.async_get_user(call.context.user_id)).name == "Forward"


async def test_a_voice_device_announces(speakers: Forward) -> None:
    announced = async_mock_service(speakers.hass, "assist_satellite", "announce")
    socket = await speakers.connect()
    with with_a_voice():
        assert (await say(socket, "assist_satellite.kitchen"))["success"]
    # The sound and never the words, which it would keep in a file.
    assert announced[0].data == {
        "entity_id": "assist_satellite.kitchen",
        "media_id": "media-source://tts/Stand-up in 5 minutes.?cache=False",
    }


@pytest.mark.parametrize("speaker", ["media_player.study", "assist_satellite.kitchen"])
async def test_a_voice_that_makes_no_sound_is_said_to_have_failed(
    speakers: Forward, speaker: str
) -> None:
    played = async_mock_service(speakers.hass, "media_player", "play_media")
    announced = async_mock_service(speakers.hass, "assist_satellite", "announce")
    socket = await speakers.connect()
    with with_a_voice():
        for words in ("unspeakable", "silent"):
            assert (await say(socket, speaker, words))["error"]["code"] == "failed"
    assert played == announced == []


async def test_what_cannot_be_said_says_why(speakers: Forward) -> None:
    hass = speakers.hass
    played = async_mock_service(hass, "media_player", "play_media")
    socket = await speakers.connect()

    async def why(speaker: str) -> str:
        answer = await say(socket, speaker)
        return fits("refusal", {"error": answer["error"]["code"]})["error"]

    with with_a_voice():
        assert await why("media_player.hidden") == "not_there"
        assert await why("media_player.none") == "not_there"
        assert await why("light.desk") == "cannot_do"
        # What plays is never ended by it; one that can speak over it does.
        for doing in ("playing", "paused", "buffering"):
            hass.states.async_set("media_player.study", doing)
            assert await why("media_player.study") == "busy"
        assert played == []
        hass.states.async_set(
            "media_player.study", "playing", {"supported_features": CAN_ANNOUNCE}
        )
        assert (await say(socket, "media_player.study"))["success"]
        hass.states.async_set("media_player.study", "unavailable")
        assert await why("media_player.study") == "unavailable"
    hass.states.async_set("media_player.study", "idle")
    with with_a_voice(None):
        assert await why("media_player.study") == "no_voice"


async def test_a_speaker_that_fails_says_so_and_one_still_speaking_is_not_waited_for(
    speakers: Forward, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = speakers.hass
    finished = asyncio.Event()

    async def speaks(call: ServiceCall) -> None:
        if "/fail?" in call.data["media_id"]:
            raise HomeAssistantError("The device is asleep.")
        await finished.wait()

    hass.services.async_register("assist_satellite", "announce", speaks)
    monkeypatch.setattr(speech, "FAILS_WITHIN_SECONDS", 0.05)
    socket = await speakers.connect()
    with with_a_voice():
        answer = await say(socket, "assist_satellite.kitchen", "fail")
        assert answer["error"] == {"code": "failed", "message": "The device is asleep."}
        assert (await say(socket, "assist_satellite.kitchen", "long"))["success"]
    finished.set()
    await hass.async_block_till_done()
