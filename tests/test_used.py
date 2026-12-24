"""What people at home changed themselves, told apart from what automations and Forward did."""

from datetime import timedelta
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.forward.const import CONF_USER_ID, DOMAIN

from .conftest import Forward, fits
from .test_home import a_thing
from .test_moments import ask


async def test_only_what_a_person_did_is_a_use(
    recorder_mock: Any, hass: HomeAssistant, paired: Forward
) -> None:
    for entity_id in ("light.hall", "light.desk", "switch.heater", "light.secret"):
        a_thing(hass, entity_id, entity_id, exposed=entity_id != "light.secret")
    a_thing(hass, "scene.off", "Downstairs off", exposed=True)
    hass.states.async_set("scene.off", "unknown")
    a_thing(hass, "climate.hall", "Hall", exposed=True)

    def heat(target: float, now: float, context: Context | None = None) -> None:
        said = {"temperature": target, "current_temperature": now}
        hass.states.async_set("climate.hall", "heat", said, context=context)

    heat(19, 18)
    socket = await paired.connect()
    since = (dt_util.utcnow() - timedelta(minutes=5)).isoformat()

    # A wall switch, which nobody is named for, and somebody in the app.
    hass.states.async_set("light.hall", "off")
    [entry] = hass.config_entries.async_entries(DOMAIN)
    forward_user = entry.data[CONF_USER_ID]
    someone = await hass.auth.async_create_user("Robin")
    hass.states.async_set("switch.heater", "off", context=Context(user_id=someone.id))
    # An automation by the clock, whose mark it shares, and one that something else set off.
    by_the_clock = Context()
    hass.states.async_set("automation.dusk", "on", {"current": 1}, context=by_the_clock)
    hass.states.async_set("light.desk", "off", context=by_the_clock)
    hass.states.async_set(
        "light.desk", "on", context=Context(parent_id="01JZZZZZZZZZZZZZZZZZZZZZZZ")
    )
    # A scene is one use, and not one of each thing in it.
    scene = Context(user_id=someone.id)
    hass.states.async_set("scene.off", dt_util.utcnow().isoformat(), context=scene)
    hass.states.async_set("light.desk", "off", context=scene)
    # It getting warmer is nobody's doing; it being set is.
    heat(19, 18.5)
    heat(21, 18.5)
    # Its mode alone changing is not its target being set.
    said = {"temperature": 21, "current_temperature": 18.5}
    hass.states.async_set("climate.hall", "off", said)
    # Forward's own, what is not exposed, and a thing coming back.
    hass.states.async_set("light.hall", "on", context=Context(user_id=forward_user))
    hass.states.async_set("light.secret", "off")
    hass.states.async_set("switch.heater", "unavailable")
    hass.states.async_set("switch.heater", "off")
    await async_wait_recording_done(hass)

    answer = await ask(socket, "forward/home/used", since=since)
    uses = fits("forward/home/used answer", answer["result"])["uses"]
    assert [(each["id"], each["state"], each.get("target")) for each in uses] == [
        ("climate.hall", "heat", 19),
        ("light.hall", "off", None),
        ("switch.heater", "off", None),
        ("scene.off", "run", None),
        ("climate.hall", "heat", 21),
        ("climate.hall", "off", None),
    ]


async def test_what_ends_later_is_whoever_began_it(
    recorder_mock: Any, hass: HomeAssistant, paired: Forward
) -> None:
    for entity_id in ("cover.blinds", "cover.shade", "button.restart", "light.hall"):
        a_thing(hass, entity_id, entity_id, exposed=True)
    for entity_id in ("cover.blinds", "cover.shade"):
        hass.states.async_set(entity_id, "open")
    hass.states.async_set("button.restart", "2027-03-01T03:00:00+00:00")
    socket = await paired.connect()
    since = (dt_util.utcnow() - timedelta(minutes=5)).isoformat()

    # An automation closes the blinds, which say they are closed some time after in a mark of their own.
    dusk = Context()
    hass.states.async_set("automation.dusk", "on", {"current": 1}, context=dusk)
    hass.states.async_set("cover.blinds", "closing", context=dusk)
    hass.states.async_set("cover.blinds", "closed")
    # Somebody closes the shade.
    hass.states.async_set("cover.shade", "closing")
    hass.states.async_set("cover.shade", "closed")
    # A light an automation switched settles a moment after.
    hass.states.async_set("light.hall", "off", context=dusk)
    hass.states.async_set("light.hall", "on")
    # A button that is lost and comes back was not pressed; one pressed was.
    hass.states.async_set("button.restart", "unavailable")
    hass.states.async_set("button.restart", "2027-03-01T03:00:00+00:00")
    hass.states.async_set("button.restart", "2027-03-02T09:00:00+00:00")
    await async_wait_recording_done(hass)

    answer = await ask(socket, "forward/home/used", since=since)
    uses = [(each["id"], each["state"]) for each in answer["result"]["uses"]]
    assert [each for each in uses if each[1] not in ("run", "open")] == [
        ("cover.shade", "closed")
    ]
    assert uses.count(("button.restart", "run")) == 2


async def test_with_no_history_there_are_no_uses(paired: Forward) -> None:
    socket = await paired.connect()
    answer = await ask(socket, "forward/home/used", since="2027-03-01T12:00:00+00:00")
    assert answer["error"]["code"] == "no_history"
