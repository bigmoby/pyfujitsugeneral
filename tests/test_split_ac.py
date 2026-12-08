"""SplitAC: properties, commands and conversions."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, call

import pytest

from pyfujitsugeneral.const import Capability
from pyfujitsugeneral.exceptions import (
    FGLairGeneralException,
    FGLairMethodException,
    FGLairMethodOrDirectionOutOfRangeException,
    FGLairOperationModeNoneException,
    FGLairTemperatureOutOfRangeException,
    FGLairVanePositionNotSupportedException,
)
from pyfujitsugeneral.splitAC import SplitAC, get_prop_from_json

from .conftest import (
    DSN,
    PROPERTIES,
    REFRESH_UPDATED_AT,
    datapoints,
    properties_payload,
)


def _key(name: str) -> int:
    return PROPERTIES[name][0]


async def _unit(
    fake_client: MagicMock, offset: float = 0.0, **overrides: Any
) -> SplitAC:
    """Return a unit that has read its properties once; the calls are reset."""
    fake_client.async_get_device_properties.return_value = properties_payload(
        **overrides
    )
    unit = SplitAC(DSN, fake_client, "token.txt", offset)
    await unit.async_update_properties()
    fake_client.reset_mock()
    return unit


def _reads(fake_client: MagicMock) -> int:
    return fake_client.async_get_device_properties.await_count


def _writes(fake_client: MagicMock) -> list[Any]:
    return fake_client.async_set_device_property.await_args_list


# --- get_prop_from_json -----------------------------------------------------


@pytest.mark.parametrize("properties", [None, [], (), {}, "text"])
def test_get_prop_from_json_without_properties(properties: Any) -> None:
    """No properties, no property."""
    assert get_prop_from_json("fan_speed", properties) == {}


def test_get_prop_from_json() -> None:
    """A property is returned as its value and key; refresh with its time."""
    payload: list[Any] = ["text", {"other": 1}, *properties_payload()]

    assert get_prop_from_json("fan_speed", payload) == {"value": 2, "key": 10}
    assert get_prop_from_json("refresh", payload) == {
        "value": 0,
        "key": 14,
        "data_updated_at": REFRESH_UPDATED_AT,
    }
    assert get_prop_from_json("missing", payload) == {}


def test_get_prop_from_json_drops_the_other_fields() -> None:
    """Only value and key are kept: direction and timestamps are dropped."""
    payload = [
        {
            "property": {
                "name": "fan_speed",
                "key": 10,
                "value": 2,
                "direction": "input",
                "data_updated_at": "2026-12-08T10:00:00Z",
            }
        }
    ]

    assert get_prop_from_json("fan_speed", payload) == {"value": 2, "key": 10}


def test_get_prop_from_json_malformed_entries() -> None:
    """Entries without a name or that are not objects are skipped."""
    payload: list[Any] = [
        {"property": {"key": 1}},
        {"property": "text"},
        {"property": {"name": "fan_speed", "key": 10, "value": 2}},
    ]

    assert get_prop_from_json("fan_speed", payload) == {"value": 2, "key": 10}


def test_get_prop_from_json_missing_fields() -> None:
    """Only the fields the property has are returned."""
    payload = [
        {"property": {"name": "fan_speed", "key": 10}},
        {"property": {"name": "refresh", "key": 14, "value": 0}},
    ]

    assert get_prop_from_json("fan_speed", payload) == {"key": 10}
    assert get_prop_from_json("refresh", payload) == {"value": 0, "key": 14}


# --- reading the properties -------------------------------------------------


async def test_new_unit_has_no_properties(fake_client: MagicMock) -> None:
    """Before the first read nothing is known and nothing is requested."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    assert unit.get_dsn() == DSN
    assert unit.get_properties() is None
    assert unit.get_fan_speed() == {}
    assert unit.get_operation_mode_desc() == "unknown"
    fake_client.async_get_device_properties.assert_not_awaited()


async def test_update_properties(fake_client: MagicMock) -> None:
    """One request reads every property of the unit."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    properties = await unit.async_update_properties()

    assert properties == properties_payload()
    fake_client.async_get_device_properties.assert_awaited_once_with(DSN)
    assert unit.get_device_name() == {"value": "Living Room", "key": 1}
    assert unit.get_device_capability() == {"value": 1033, "key": 2}
    assert unit.get_af_vertical_swing() == {"value": 0, "key": 3}
    assert unit.get_af_vertical_direction() == {"value": 2, "key": 4}
    assert unit.get_af_vertical_num_dir() == {"value": 4, "key": 5}
    assert unit.get_af_horizontal_swing() == {"value": 0, "key": 6}
    assert unit.get_af_horizontal_direction() == {"value": 3, "key": 7}
    assert unit.get_af_horizontal_num_dir() == {"value": 5, "key": 8}
    assert unit.get_economy_mode() == {"value": 0, "key": 9}
    assert unit.get_fan_speed() == {"value": 2, "key": 10}
    assert unit.get_powerful_mode() == {"value": 0, "key": 11}
    assert unit.get_min_heat() == {"value": 0, "key": 12}
    assert unit.get_outdoor_low_noise() == {"value": 0, "key": 13}
    assert unit.get_refresh() == {
        "value": 0,
        "key": 14,
        "data_updated_at": REFRESH_UPDATED_AT,
    }
    assert unit.get_operation_mode() == {"value": 6, "key": 15}
    assert unit.get_adjust_temperature() == {"value": 220, "key": 16}
    assert unit.get_display_temperature() == {"value": 7150, "key": 17}
    assert unit.get_outdoor_temperature() == {"value": 5850, "key": 18}
    assert unit.get_op_status() == {"value": 0, "key": 19}


async def test_value_helpers(fake_client: MagicMock) -> None:
    """The helpers return the bare values, None without the property."""
    unit = await _unit(fake_client, economy_mode=1, powerful_mode=1, min_heat=1)

    assert unit.get_swing_vertical_value() == 0
    assert unit.get_swing_horizontal_value() == 0
    assert unit.get_swing_vertical_num_dir_value() == 4
    assert unit.get_swing_horizontal_num_dir_value() == 5
    assert unit.get_economy_mode_value() == 1
    assert unit.get_powerful_mode_value() == 1
    assert unit.get_min_heat_value() == 1

    bare = SplitAC(DSN, fake_client, "token.txt", 0.0)
    assert bare.get_swing_vertical_value() is None
    assert bare.get_swing_horizontal_value() is None
    assert bare.get_swing_vertical_num_dir_value() is None
    assert bare.get_swing_horizontal_num_dir_value() is None
    assert bare.get_economy_mode_value() is None
    assert bare.get_powerful_mode_value() is None
    assert bare.get_min_heat_value() is None


# --- writing a property -----------------------------------------------------

# setter, property, value
SETTERS = [
    ("async_set_operation_mode", "operation_mode", 3),
    ("async_set_display_temperature", "display_temperature", 7000),
    ("async_set_outdoor_temperature", "outdoor_temperature", 5000),
    ("async_set_adjust_temperature", "adjust_temperature", 230),
    ("async_set_outdoor_low_noise", "outdoor_low_noise", 1),
    ("async_set_powerful_mode", "powerful_mode", 1),
    ("async_set_fan_speed", "fan_speed", 4),
    ("async_set_min_heat", "min_heat", 1),
    ("async_set_economy_mode", "economy_mode", 1),
    ("async_set_af_horizontal_swing", "af_horizontal_swing", 1),
    ("async_set_af_vertical_swing", "af_vertical_swing", 1),
]


def _raw_value(unit: SplitAC, name: str) -> Any:
    [value] = [
        item["property"]["value"]
        for item in unit.get_properties()
        if item["property"]["name"] == name
    ]
    return value


@pytest.mark.parametrize(("setter", "name", "value"), SETTERS)
async def test_write_keeps_the_value_without_reading(
    fake_client: MagicMock, setter: str, name: str, value: int
) -> None:
    """A write keeps the written value; the properties are not read again.

    The value changes both in the property and in the properties list.
    """
    unit = await _unit(fake_client)
    getter = getattr(unit, "get_" + name)

    await getattr(unit, setter)(value)

    assert _writes(fake_client) == [call(_key(name), value)]
    assert _reads(fake_client) == 0
    assert getter() == {"value": value, "key": _key(name)}
    assert _raw_value(unit, name) == value


async def test_write_leaves_the_other_properties(fake_client: MagicMock) -> None:
    """Only the written property changes; the stored answer is not modified."""
    unit = await _unit(fake_client)
    before = unit.get_properties()

    await unit.async_set_fan_speed(4)

    assert before == properties_payload()
    assert unit.get_properties() == properties_payload(fan_speed=4)


async def test_failed_write_keeps_the_old_value(fake_client: MagicMock) -> None:
    """If the write fails, nothing changes and the error is raised."""
    unit = await _unit(fake_client)
    fake_client.async_set_device_property.side_effect = FGLairGeneralException("x")

    with pytest.raises(FGLairGeneralException):
        await unit.async_set_fan_speed(4)

    assert unit.get_fan_speed() == {"value": 2, "key": _key("fan_speed")}
    assert unit.get_properties() == properties_payload()


async def test_write_before_the_properties_list(fake_client: MagicMock) -> None:
    """A property set by hand can be written without a properties list."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)
    unit._fan_speed = {"value": 2, "key": 10}

    await unit.async_set_fan_speed(4)

    assert unit.get_fan_speed() == {"value": 4, "key": 10}
    assert unit.get_properties() is None


@pytest.mark.parametrize(
    ("setter", "name", "swing"),
    [
        (
            "async_set_af_vertical_direction",
            "af_vertical_direction",
            "af_vertical_swing",
        ),
        (
            "async_set_af_horizontal_direction",
            "af_horizontal_direction",
            "af_horizontal_swing",
        ),
    ],
)
async def test_write_direction_turns_swing_off(
    fake_client: MagicMock, setter: str, name: str, swing: str
) -> None:
    """A louver direction also turns its swing off: two writes, no read."""
    unit = await _unit(fake_client, **{swing: 1})

    await getattr(unit, setter)(2)

    assert _writes(fake_client) == [call(_key(name), 2), call(_key(swing), 0)]
    assert _reads(fake_client) == 0
    assert _raw_value(unit, name) == 2
    assert _raw_value(unit, swing) == 0


async def test_write_refresh_does_not_read(fake_client: MagicMock) -> None:
    """Asking the unit to report writes refresh and changes nothing else."""
    unit = await _unit(fake_client)

    await unit.async_set_refresh(1)

    assert _writes(fake_client) == [call(_key("refresh"), 1)]
    assert _reads(fake_client) == 0
    assert unit.get_properties() == properties_payload()


ALL_SETTERS = [setter for setter, _, _ in SETTERS] + [
    "async_set_refresh",
    "async_set_af_vertical_direction",
    "async_set_af_horizontal_direction",
]


@pytest.mark.parametrize("setter", ALL_SETTERS)
async def test_write_without_the_property(
    fake_client: MagicMock, setter: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A property the unit does not have is not written: only a warning."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    await getattr(unit, setter)(1)

    fake_client.async_set_device_property.assert_not_awaited()
    assert "key not available" in caplog.text


@pytest.mark.parametrize("setter", ALL_SETTERS)
async def test_setter_with_a_wrong_argument(
    fake_client: MagicMock, setter: str
) -> None:
    """A setter takes a properties list (to store) or a number (to write)."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)
    expected = (
        FGLairMethodOrDirectionOutOfRangeException
        if "direction" in setter
        else FGLairMethodException
    )

    with pytest.raises(expected):
        await getattr(unit, setter)("text")


@pytest.mark.parametrize(
    "setter",
    [
        "async_set_display_temperature",
        "async_set_outdoor_temperature",
        "async_set_adjust_temperature",
    ],
)
async def test_temperature_setters_accept_floats(
    fake_client: MagicMock, setter: str
) -> None:
    """The temperature setters write floats too."""
    unit = await _unit(fake_client)

    await getattr(unit, setter)(22.5)

    assert _writes(fake_client)[0].args[1] == 22.5


# --- commands ---------------------------------------------------------------


async def test_turn_on_uses_the_last_mode(fake_client: MagicMock) -> None:
    """Turning on restores the last mode other than off from the history."""
    unit = await _unit(fake_client, operation_mode=0)
    fake_client.async_get_device_property.return_value = datapoints(3, 6, 0, 0)

    await unit.async_turnOn()

    fake_client.async_get_device_property.assert_awaited_once_with(
        _key("operation_mode")
    )
    assert _writes(fake_client) == [call(_key("operation_mode"), 6)]
    assert _reads(fake_client) == 0
    assert unit.get_operation_mode_desc() == "heat"


async def test_turn_on_without_history_uses_auto(fake_client: MagicMock) -> None:
    """Without a mode other than off in the history the unit goes to auto."""
    unit = await _unit(fake_client, operation_mode=0)
    fake_client.async_get_device_property.return_value = datapoints(0, 0)

    await unit.async_turnOn()

    assert _writes(fake_client) == [call(_key("operation_mode"), 2)]


async def test_turn_on_without_the_mode(
    fake_client: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A unit without the operation mode is not turned on: only a warning."""
    unit = await _unit(fake_client, operation_mode=None)

    await unit.async_turnOn()

    fake_client.async_get_device_property.assert_not_awaited()
    fake_client.async_set_device_property.assert_not_awaited()
    assert "operation mode key not available" in caplog.text


async def test_turn_off(fake_client: MagicMock) -> None:
    """Turning off writes mode 0, without reading the properties."""
    unit = await _unit(fake_client)

    await unit.async_turnOff()

    assert _writes(fake_client) == [call(_key("operation_mode"), 0)]
    assert _reads(fake_client) == 0
    assert unit.get_operation_mode_desc() == "off"


@pytest.mark.parametrize(
    ("command", "name", "value"),
    [
        ("async_economy_mode_on", "economy_mode", 1),
        ("async_economy_mode_off", "economy_mode", 0),
        ("async_powerful_mode_on", "powerful_mode", 1),
        ("async_powerful_mode_off", "powerful_mode", 0),
        ("async_min_heat_mode_on", "min_heat", 1),
        ("async_min_heat_mode_off", "min_heat", 0),
        ("async_vertical_swing_on", "af_vertical_swing", 1),
        ("async_vertical_swing_off", "af_vertical_swing", 0),
        ("async_horizontal_swing_on", "af_horizontal_swing", 1),
        ("async_horizontal_swing_off", "af_horizontal_swing", 0),
        ("async_fan_speed_quiet", "fan_speed", 0),
        ("async_fan_speed_low", "fan_speed", 1),
        ("async_fan_speed_medium", "fan_speed", 2),
        ("async_fan_speed_high", "fan_speed", 3),
        ("async_fan_speed_auto", "fan_speed", 4),
    ],
)
async def test_simple_commands(
    fake_client: MagicMock, command: str, name: str, value: int
) -> None:
    """Each command writes one property."""
    unit = await _unit(fake_client)

    await getattr(unit, command)()

    assert _writes(fake_client) == [call(_key(name), value)]


@pytest.mark.parametrize(
    ("speed", "value"),
    [("quiet", 0), ("Low", 1), ("MEDIUM", 2), ("high", 3), ("auto", 4)],
)
async def test_change_fan_speed(fake_client: MagicMock, speed: str, value: int) -> None:
    """Fan speeds by name, in any case."""
    unit = await _unit(fake_client)

    await unit.async_changeFanSpeed(speed)

    assert _writes(fake_client) == [call(_key("fan_speed"), value)]


async def test_change_fan_speed_unknown(fake_client: MagicMock) -> None:
    """An unknown fan speed is ignored."""
    unit = await _unit(fake_client)

    await unit.async_changeFanSpeed("turbo")

    fake_client.async_set_device_property.assert_not_awaited()


@pytest.mark.parametrize(
    ("temperature", "written"),
    [(22, 220), (22.5, 225), (16, 160), (32, 320), (220, 220), (160.0, 160.0)],
)
async def test_change_temperature(
    fake_client: MagicMock, temperature: float, written: float
) -> None:
    """Degrees are written in tenths; values from 160 are already tenths."""
    unit = await _unit(fake_client)

    await unit.async_change_temperature(temperature)

    assert _writes(fake_client) == [call(_key("adjust_temperature"), written)]


@pytest.mark.parametrize("temperature", [15, 15.9, 33, 321])
async def test_change_temperature_out_of_range(
    fake_client: MagicMock, temperature: float
) -> None:
    """Only 16 to 32 degrees."""
    unit = await _unit(fake_client)

    with pytest.raises(FGLairTemperatureOutOfRangeException):
        await unit.async_change_temperature(temperature)


async def test_change_temperature_not_a_number(fake_client: MagicMock) -> None:
    """A temperature must be a number."""
    unit = await _unit(fake_client)

    with pytest.raises(FGLairMethodException):
        await unit.async_change_temperature("22")  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize(
    ("mode", "written"),
    [
        ("off", 0),
        ("auto", 2),
        ("cool", 3),
        ("dry", 4),
        ("fan_only", 5),
        ("heat", 6),
        (3, 3),
    ],
)
async def test_change_operation_mode(
    fake_client: MagicMock, mode: str | int, written: int
) -> None:
    """Modes by name or by number."""
    unit = await _unit(fake_client)

    await unit.async_change_operation_mode(mode)

    assert _writes(fake_client) == [call(_key("operation_mode"), written)]


async def test_change_operation_mode_none(fake_client: MagicMock) -> None:
    """A mode is required."""
    unit = await _unit(fake_client)

    with pytest.raises(FGLairOperationModeNoneException):
        await unit.async_change_operation_mode(None)


async def test_change_operation_mode_unknown(fake_client: MagicMock) -> None:
    """An unknown mode name is refused without writing."""
    unit = await _unit(fake_client)

    with pytest.raises(FGLairMethodException):
        await unit.async_change_operation_mode("turbo")
    fake_client.async_set_device_property.assert_not_awaited()


@pytest.mark.parametrize(
    ("value", "desc"),
    [
        (0, "off"),
        (1, "unknown"),
        (2, "auto"),
        (3, "cool"),
        (4, "dry"),
        (5, "fan_only"),
        (6, "heat"),
        (7, "unknown"),
    ],
)
async def test_operation_mode_desc(
    fake_client: MagicMock, value: int, desc: str
) -> None:
    """The mode of the unit by name."""
    unit = await _unit(fake_client, operation_mode=value)

    assert unit.get_operation_mode_desc() == desc


# --- fan speed and swing ----------------------------------------------------


@pytest.mark.parametrize(
    ("value", "desc"),
    [
        (0, "Quiet"),
        (1, "Low"),
        (2, "Medium"),
        (3, "High"),
        (4, "Auto"),
        (5, "Low"),
        (7, "High"),
        (9, "Auto"),
    ],
)
async def test_fan_speed_desc(fake_client: MagicMock, value: int, desc: str) -> None:
    """Fan speeds by name, including undocumented values of some units."""
    unit = await _unit(fake_client, fan_speed=value)

    assert unit.get_fan_speed_desc() == desc


@pytest.mark.parametrize("value", [6, None])
async def test_fan_speed_desc_unknown(fake_client: MagicMock, value: Any) -> None:
    """An unknown or missing fan speed has no name."""
    unit = await _unit(fake_client, fan_speed=value)

    assert unit.get_fan_speed_desc() is None


@pytest.mark.parametrize(
    ("vertical", "horizontal", "supported"),
    [
        (None, None, "None"),
        (2, None, "Vertical"),
        (None, 3, "Horizontal"),
        (2, 3, "Both"),
    ],
)
async def test_swing_modes_supported(
    fake_client: MagicMock, vertical: Any, horizontal: Any, supported: str
) -> None:
    """The louvers a unit has, from their direction properties."""
    unit = await _unit(
        fake_client, af_vertical_direction=vertical, af_horizontal_direction=horizontal
    )

    assert unit.get_swing_modes_supported() == supported


@pytest.mark.parametrize(
    ("num_dir", "positions"),
    [(4, [1, 2, 3, 4]), (0, []), (-1, []), ("4", []), (None, [])],
)
async def test_vane_positions(
    fake_client: MagicMock, num_dir: Any, positions: list[int]
) -> None:
    """The positions of each louver, from its number of directions."""
    unit = await _unit(
        fake_client, af_vertical_num_dir=num_dir, af_horizontal_num_dir=num_dir
    )

    assert unit.vane_vertical_positions() == positions
    assert unit.vane_horizontal_positions() == positions


async def test_vane_current_position(fake_client: MagicMock) -> None:
    """The current position of each louver, -1 if unknown."""
    unit = await _unit(fake_client)
    assert unit.vane_vertical() == 2
    assert unit.vane_horizontal() == 3

    bare = SplitAC(DSN, fake_client, "token.txt", 0.0)
    assert bare.vane_vertical() == -1
    assert bare.vane_horizontal() == -1


async def test_vane_vertical_when_reading_fails(fake_client: MagicMock) -> None:
    """Any error while reading the vertical position gives -1."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)
    unit.get_af_vertical_direction = MagicMock(side_effect=RuntimeError)

    assert unit.vane_vertical() == -1


@pytest.mark.parametrize(
    ("method", "swing", "direction"),
    [
        (
            "async_set_vane_vertical_position",
            "af_vertical_swing",
            "af_vertical_direction",
        ),
        (
            "async_set_vane_horizontal_position",
            "af_horizontal_swing",
            "af_horizontal_direction",
        ),
    ],
)
async def test_set_vane_position(
    fake_client: MagicMock, method: str, swing: str, direction: str
) -> None:
    """A position turns the swing off, then sets the direction.

    That is three writes (the direction turns the swing off again), no read.
    """
    unit = await _unit(fake_client)

    await getattr(unit, method)(1)

    assert _writes(fake_client) == [
        call(_key(swing), 0),
        call(_key(direction), 1),
        call(_key(swing), 0),
    ]
    assert _reads(fake_client) == 0


@pytest.mark.parametrize(
    "method", ["async_set_vane_vertical_position", "async_set_vane_horizontal_position"]
)
@pytest.mark.parametrize("position", [0, 6])
async def test_set_vane_position_out_of_range(
    fake_client: MagicMock, method: str, position: int
) -> None:
    """Only the positions the louver has."""
    unit = await _unit(fake_client)

    with pytest.raises(FGLairVanePositionNotSupportedException):
        await getattr(unit, method)(position)


@pytest.mark.parametrize(
    "method", ["async_set_vane_vertical_position", "async_set_vane_horizontal_position"]
)
async def test_set_vane_position_without_positions(
    fake_client: MagicMock, method: str
) -> None:
    """A louver without its number of positions takes no position."""
    unit = await _unit(
        fake_client, af_vertical_num_dir=None, af_horizontal_num_dir=None
    )

    with pytest.raises(FGLairVanePositionNotSupportedException):
        await getattr(unit, method)(1)
    fake_client.async_set_device_property.assert_not_awaited()


# --- capabilities -----------------------------------------------------------


async def test_capabilities(fake_client: MagicMock) -> None:
    """The capabilities of a unit, from its bitmask."""
    unit = await _unit(fake_client)

    capabilities = unit.capabilities()

    assert set(capabilities) == {capability.name for capability in Capability}
    assert {name for name, active in capabilities.items() if active} == {
        "OP_COOL",
        "OP_HEAT",
        "SWING_VERTICAL",
    }
    assert unit.has_capability(Capability.OP_HEAT)
    assert not unit.has_capability(Capability.OP_DRY)


@pytest.mark.parametrize("value", [None, 0, -1, "1033"])
async def test_capabilities_unknown(
    fake_client: MagicMock, value: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Without a valid bitmask no capability, and an error in the log."""
    unit = await _unit(fake_client, device_capabilities=value)

    assert unit.capabilities() == {}
    assert not unit.has_capability(Capability.OP_HEAT)
    assert "ERROR" in [record.levelname for record in caplog.records]


# --- temperatures and status ------------------------------------------------


async def test_display_temperature_degree(fake_client: MagicMock) -> None:
    """The room temperature: (raw - 5000) / 100, minus the offset."""
    assert (
        await (await _unit(fake_client)).async_get_display_temperature_degree() == 21.5
    )
    unit = await _unit(fake_client, offset=1.5)
    assert await unit.async_get_display_temperature_degree() == 20.0


async def test_display_temperature_not_available(fake_client: MagicMock) -> None:
    """65535 means not available: the last valid value of the history is used."""
    unit = await _unit(fake_client, display_temperature=65535)
    fake_client.async_get_device_property.return_value = datapoints(7000, 7200, 65535)

    assert await unit.async_get_display_temperature_degree() == 22.0
    fake_client.async_get_device_property.assert_awaited_once_with(
        _key("display_temperature")
    )


async def test_display_temperature_never_available(fake_client: MagicMock) -> None:
    """Without a valid value in the history there is no room temperature."""
    unit = await _unit(fake_client, display_temperature=65535)
    fake_client.async_get_device_property.return_value = datapoints(65535, "65535")

    assert await unit.async_get_display_temperature_degree() is None


async def test_display_temperature_missing(fake_client: MagicMock) -> None:
    """No property, no temperature."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    assert await unit.async_get_display_temperature_degree() is None


async def test_adjust_temperature_degree(fake_client: MagicMock) -> None:
    """The target temperature: raw / 10, without the offset."""
    unit = await _unit(fake_client, offset=1.5)

    assert await unit.async_get_adjust_temperature_degree() == 22.0


async def test_adjust_temperature_not_available(fake_client: MagicMock) -> None:
    """65535 means not available: the last valid value of the history is used."""
    unit = await _unit(fake_client, adjust_temperature=65535)
    fake_client.async_get_device_property.return_value = datapoints(200, 230, 65535)

    assert await unit.async_get_adjust_temperature_degree() == 23.0


async def test_adjust_temperature_never_available(fake_client: MagicMock) -> None:
    """Without a valid value in the history there is no target temperature."""
    unit = await _unit(fake_client, adjust_temperature=65535)
    fake_client.async_get_device_property.return_value = datapoints(65535)

    assert await unit.async_get_adjust_temperature_degree() is None


async def test_adjust_temperature_missing(fake_client: MagicMock) -> None:
    """No property, no target temperature."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    assert await unit.async_get_adjust_temperature_degree() is None


@pytest.mark.parametrize(
    ("raw", "degrees"),
    [
        (5850, 8.5),
        (5000, 0.0),
        (4500, -5.0),
        (5000.0, 0.0),
        (0, None),
        (65535, None),
        (True, None),
        ("5850", None),
    ],
)
async def test_outdoor_temperature_degree(
    fake_client: MagicMock, raw: Any, degrees: float | None
) -> None:
    """(raw - 5000) / 100; 0 and 65535 mean not measured."""
    unit = await _unit(fake_client, outdoor_temperature=raw)

    assert unit.get_outdoor_temperature_degree() == degrees


async def test_outdoor_temperature_missing(fake_client: MagicMock) -> None:
    """No property, no outdoor temperature."""
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)

    assert unit.get_outdoor_temperature_degree() is None


@pytest.mark.parametrize(
    ("value", "desc"),
    [(0, "Normal"), (16777216, "Defrost"), (3, "Unknown 3"), (None, None)],
)
async def test_op_status_desc(
    fake_client: MagicMock, value: Any, desc: str | None
) -> None:
    """The operation status by name."""
    unit = await _unit(fake_client, op_status=value)

    assert unit.get_op_status_desc() == desc


async def test_property_history(fake_client: MagicMock) -> None:
    """The history of a property comes from the client."""
    unit = await _unit(fake_client)
    fake_client.async_get_device_property.return_value = datapoints(1, 2)

    assert await unit._async_get_device_property_history(15) == datapoints(1, 2)


# --- last report ------------------------------------------------------------


def _stamped(name: str, direction: str | None, stamp: str | None) -> dict[str, Any]:
    prop: dict[str, Any] = {"name": name, "key": 1, "value": 0}
    if direction is not None:
        prop["direction"] = direction
    if stamp is not None:
        prop["data_updated_at"] = stamp
    return {"property": prop}


def _with_properties(fake_client: MagicMock, properties: Any) -> SplitAC:
    unit = SplitAC(DSN, fake_client, "token.txt", 0.0)
    unit.set_properties(properties)
    return unit


def test_last_report_counts_only_output_properties(fake_client: MagicMock) -> None:
    """The newest time of the properties the unit writes; inputs do not count."""
    unit = _with_properties(
        fake_client,
        [
            _stamped("display_temperature", "output", "2026-12-08T10:00:00Z"),
            _stamped("op_status", "output", "2026-12-08T09:00:00Z"),
            _stamped("refresh", "input", "2026-12-08T11:00:00Z"),
            _stamped("fan_speed", "output", None),
            _stamped("adjust_temperature", "output", "not a time"),
            _stamped("device_name", "output", "2026-12-08T12:00:00"),  # no zone
            "text",
            {"other": 1},
        ],
    )

    assert unit.get_last_report() == datetime(2026, 12, 8, 10, tzinfo=UTC)


def test_last_report_without_directions(fake_client: MagicMock) -> None:
    """An answer without directions counts all properties."""
    unit = _with_properties(
        fake_client,
        [
            _stamped("display_temperature", None, "2026-12-08T10:00:00Z"),
            _stamped("refresh", None, "2026-12-08T11:00:00+00:00"),
        ],
    )

    assert unit.get_last_report() == datetime(2026, 12, 8, 11, tzinfo=UTC)


@pytest.mark.parametrize(
    "properties",
    [None, [], [_stamped("refresh", "input", "2026-12-08T11:00:00Z")]],
)
def test_last_report_unknown(fake_client: MagicMock, properties: Any) -> None:
    """No output property with a time, no last report."""
    assert _with_properties(fake_client, properties).get_last_report() is None
