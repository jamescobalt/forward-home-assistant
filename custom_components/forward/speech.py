"""Say Forward's words in the home, in Home Assistant's own voice."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from contextlib import suppress
from typing import Any

from homeassistant.components.media_player import (
    ATTR_MEDIA_ANNOUNCE,
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Context, HomeAssistant, State, callback

from .doing import FAILURES, Refused
from .exposure import exposed

SATELLITE = "assist_satellite"
# The most said at once.
LONGEST = 1000
# A speaker that has not failed by now is saying it: some answer only once they have finished.
FAILS_WITHIN_SECONDS = 5
# A voice that has not made the sound by now is too late to be of use.
MADE_WITHIN_SECONDS = 8
# What a speaker that cannot speak over it would lose: what plays, and what is paused to go on with.
HOLDS_SOMETHING = (
    MediaPlayerState.PLAYING,
    MediaPlayerState.PAUSED,
    MediaPlayerState.BUFFERING,
)


async def say(hass: HomeAssistant, context: Context, speaker: str, words: str) -> None:
    """Say words on one speaker or voice device that is exposed to Assist."""
    state = hass.states.get(speaker)
    if state is None or not exposed(hass, speaker):
        raise Refused("not_there")
    if state.state == STATE_UNAVAILABLE:
        raise Refused("unavailable")
    if state.domain not in (SATELLITE, MEDIA_PLAYER):
        raise Refused("cannot_do")
    if state.domain == MEDIA_PLAYER and _would_stop_what_plays(state):
        raise Refused("busy")
    voice = await _made(hass, words)
    if state.domain == SATELLITE:
        # Given the sound and not the words, which it would write to a file, and show on its screen if it has one.
        service, how = "announce", {"media_id": voice}
    else:
        service = "play_media"
        how = {
            ATTR_MEDIA_CONTENT_ID: voice,
            ATTR_MEDIA_CONTENT_TYPE: MediaType.MUSIC,
            ATTR_MEDIA_ANNOUNCE: True,
        }
    await _begun(
        hass,
        hass.services.async_call(
            state.domain,
            service,
            {ATTR_ENTITY_ID: speaker, **how},
            blocking=True,
            context=context,
        ),
    )


async def _made(hass: HomeAssistant, words: str) -> str:
    """Have the words spoken into memory, and give where. They may name a Task, so no file is kept of them."""
    # With no voice set up there is nothing to say it in, and what a voice needs may not be installed.
    if "tts" not in hass.config.components:
        raise Refused("no_voice")
    from homeassistant.components import tts  # noqa: PLC0415

    if tts.async_default_engine(hass) is None:
        raise Refused("no_voice")
    voice = tts.generate_media_source_id(hass, words, cache=False)
    # Made before it is played: a speaker asks for the sound later, and would say nothing with no word of why.
    try:
        async with asyncio.timeout(MADE_WITHIN_SECONDS):
            _, sound = await tts.async_get_media_source_audio(hass, voice)
    except TimeoutError as error:
        raise Refused("no_answer") from error
    except FAILURES as error:
        raise Refused("failed", str(error)[:300]) from error
    if not sound:
        raise Refused("failed", "The voice gave no sound.")
    return voice


@callback
def _would_stop_what_plays(state: State) -> bool:
    """Say whether speaking there would end what is playing, since it cannot speak over it."""
    return (
        state.state in HOLDS_SOMETHING
        and not int(state.attributes.get(ATTR_SUPPORTED_FEATURES) or 0)
        & MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    )


async def _begun(hass: HomeAssistant, saying: Coroutine[Any, Any, Any]) -> None:
    """Wait to hear whether it failed, and no longer than that."""

    async def said() -> str | None:
        try:
            await saying
        except FAILURES as error:
            return str(error)[:300] or "It did not work."
        return None

    task = hass.async_create_task(said())
    problem = None
    with suppress(TimeoutError):
        async with asyncio.timeout(FAILS_WITHIN_SECONDS):
            problem = await asyncio.shield(task)
    if problem:
        raise Refused("failed", problem)
