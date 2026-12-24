"""Pairing by a short code."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.forward import pairing
from custom_components.forward.const import CONF_USER_ID, DOMAIN

from .conftest import Forward, fits


async def account(hass: HomeAssistant) -> list:
    return [
        user for user in await hass.auth.async_get_users() if user.name == "Forward"
    ]


async def hello(forward: Forward) -> dict:
    client = await forward.web()
    answered = await client.get("/api/forward/hello")
    assert answered.status == 200
    return fits("GET /api/forward/hello answer", await answered.json())


async def test_a_code_pairs_once(
    forward: Forward, caplog: pytest.LogCaptureFixture
) -> None:
    code, _ = await forward.show_code()
    assert (await hello(forward))["pairing"] is True
    # Typed in small letters and without its dash, it is the same code.
    status, given = await forward.pair(code.lower().replace("-", " "))
    assert status == 200
    assert given["home"]["name"] == "The Rowans"
    [entry] = forward.hass.config_entries.async_entries(DOMAIN)
    assert entry.state is ConfigEntryState.LOADED
    [user] = await account(forward.hass)
    assert user.system_generated
    assert user.is_admin
    assert entry.data == {CONF_USER_ID: user.id}
    assert await forward.access()
    assert given["sign_in"] not in caplog.text
    # The same code again is given nothing.
    assert await forward.pair(code) == (410, {"error": "no_code"})
    assert len(await account(forward.hass)) == 1
    assert (await hello(forward))["pairing"] is False


async def test_a_wrong_code_is_refused_and_after_a_few_no_code_works(
    forward: Forward,
) -> None:
    code, flow_id = await forward.show_code()
    for _ in range(4):
        assert await forward.pair("2222-2222") == (403, {"error": "wrong_code"})
    assert await forward.pair("2222-2222") == (429, {"error": "too_many_tries"})
    assert await forward.pair(code) == (410, {"error": "no_code"})
    assert await account(forward.hass) == []
    # The window says so, and shows a new code.
    now = await forward.hass.config_entries.flow.async_configure(flow_id)
    assert (now["type"], now["step_id"]) == (FlowResultType.FORM, "tried")
    again = await forward.hass.config_entries.flow.async_configure(flow_id, {})
    assert again["description_placeholders"]["code"] != code
    assert (await forward.pair(again["description_placeholders"]["code"]))[0] == 200


async def test_a_code_runs_out(
    forward: Forward, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pairing, "GOOD_FOR_SECONDS", 0.01)
    code, flow_id = await forward.show_code()
    await forward.hass.async_block_till_done(wait_background_tasks=True)
    assert await forward.pair(code) == (410, {"error": "no_code"})
    now = await forward.hass.config_entries.flow.async_configure(flow_id)
    assert now["step_id"] == "expired"
    assert timedelta(minutes=10).total_seconds() == 600


async def test_with_no_code_shown_there_is_nothing_to_guess(forward: Forward) -> None:
    code, flow_id = await forward.show_code()
    forward.hass.config_entries.flow.async_abort(flow_id)
    await forward.hass.async_block_till_done()
    assert (await hello(forward))["pairing"] is False
    assert await forward.pair(code) == (410, {"error": "no_code"})
    assert await account(forward.hass) == []


async def test_versions_that_cannot_read_each_other_are_said_and_the_code_stays_good(
    forward: Forward,
) -> None:
    code, _ = await forward.show_code()
    assert await forward.pair(code, version=9, reads_from=9) == (
        409,
        {"error": "too_new"},
    )
    assert (await forward.pair(code, version=9, reads_from=1))[0] == 200


async def test_what_is_no_request_is_refused(forward: Forward) -> None:
    await forward.show_code()
    client = await forward.web()
    for body in (
        "[]",
        "{",
        '{"code": 4, "version": VERSION, "reads_from": READS_FROM}',
        "x" * 5000,
    ):
        answered = await client.post("/api/forward/pair", data=body)
        assert answered.status == 400
        assert await answered.json() == {"error": "bad_request"}


async def test_removed_in_home_assistant_the_account_and_its_sign_in_go(
    paired: Forward,
) -> None:
    socket = await paired.connect()
    [entry] = paired.hass.config_entries.async_entries(DOMAIN)
    await paired.hass.config_entries.async_remove(entry.entry_id)
    await paired.hass.async_block_till_done()
    assert await account(paired.hass) == []
    assert await paired.access() is None
    await socket.receive()
    assert socket.closed
    await socket.close()


async def test_connected_already_it_is_not_added_twice(paired: Forward) -> None:
    flow = await paired.hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert flow["type"] is FlowResultType.ABORT


async def test_a_window_gone_before_it_was_done_leaves_no_account(
    forward: Forward,
) -> None:
    forward.window_open = False
    code, flow_id = await forward.show_code()
    assert (await forward.pair(code))[0] == 200
    left = forward.sign_in
    assert len(await account(forward.hass)) == 1
    # Closed, it takes the account with it.
    forward.hass.config_entries.flow.async_abort(flow_id)
    await forward.hass.async_block_till_done()
    assert await account(forward.hass) == []

    # Lost with nothing said, as when Home Assistant is started again, the next code clears what was left.
    await pairing.make_account(forward.hass)
    forward.window_open = True
    code, _ = await forward.show_code()
    assert await account(forward.hass) == []
    assert (await forward.pair(code))[0] == 200
    assert forward.sign_in != left
