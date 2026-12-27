"""Tests for the charging energy sensors."""

from datetime import timedelta
from functools import partial
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.const import CONF_API_KEY, STATE_UNKNOWN
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.teslafi.const import DOMAIN
from custom_components.teslafi.model import TeslaFiVehicle
from custom_components.teslafi.sensor import HomeChargingData

VIN = "5YJ3E1EA7KF000000"
HOME = {"latitude": "46.05", "longitude": "14.5"}
AWAY = {"latitude": "45.55", "longitude": "13.73"}
ADDED_ID = "sensor.test_car_energy_added"
HOME_ID = "sensor.test_car_home_charging_energy"
POWER_ID = "sensor.test_car_home_charging_power"


class FakeCar:
    """Drives the integration with fake TeslaFi API responses."""

    def __init__(self, hass) -> None:
        self.hass = hass
        self.entry = MockConfigEntry(
            domain=DOMAIN, version=3, unique_id=VIN, data={CONF_API_KEY: "test"}
        )
        self.data = {
            "vin": VIN,
            "display_name": "Test Car",
            "carState": "Idling",
            "charging_state": "Disconnected",
            "charge_energy_added": "20.0",
            **HOME,
        }

    async def current_data(self, *_) -> TeslaFiVehicle:
        return TeslaFiVehicle(dict(self.data))

    async def setup(self, **data) -> None:
        self.data.update(data)
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()

    async def poll(self, added=None, state=None, **data) -> None:
        if added is not None:
            data["charge_energy_added"] = added
        if state is not None:
            data["charging_state"] = state
        self.data.update(data)
        coordinator = self.hass.data[DOMAIN][self.entry.entry_id]["coordinator"]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        await self.hass.async_block_till_done()

    def value(self, entity_id: str) -> float:
        return float(self.hass.states.get(entity_id).state)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Override the global fixture: the recorder must be set up before hass."""
    yield


@pytest.fixture
async def car(hass):
    """A car parked and unplugged at home, before the integration is set up."""
    hass.config.latitude = float(HOME["latitude"])
    hass.config.longitude = float(HOME["longitude"])
    assert await async_setup_component(hass, "zone", {})
    assert await async_setup_component(hass, "sensor", {})
    # Pin the entity ids: the default naming scheme depends on the HA version
    registry = er.async_get(hass)
    for key, entity_id in (
        ("charge_energy_added", ADDED_ID),
        ("_home_charging_energy", HOME_ID),
        ("_home_charging_power", POWER_ID),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{VIN}-{key}",
            suggested_object_id=entity_id.removeprefix("sensor."),
        )
    fake = FakeCar(hass)
    client = "custom_components.teslafi.coordinator.TeslaFiClient"
    with (
        patch(f"{client}.current_data", fake.current_data),
        patch(f"{client}.last_good", fake.current_data),
    ):
        yield fake


def test_home_charging_data():
    data = HomeChargingData()
    data.update(20.0, count=True)
    assert data.total == 0  # origin of the first value is unknown
    data.update(21.5, count=True)
    assert data.total == 1.5
    data.update(21.4, count=True)  # small dip is not a new session
    data.update(21.5, count=True)
    assert data.total == 1.5
    data.update(2.0, count=True)  # new session
    assert data.total == 3.5
    data.update(5.0, count=False)
    data.update(6.0, count=True)
    assert data.total == 4.5


async def test_available_while_unplugged(hass, car):
    await car.setup()
    assert car.value(ADDED_ID) == 20
    assert car.value(HOME_ID) == 0
    for entity_id in (ADDED_ID, HOME_ID):
        attributes = hass.states.get(entity_id).attributes
        assert attributes["state_class"] == "total_increasing"
        assert attributes["device_class"] == "energy"
        assert attributes["unit_of_measurement"] == "kWh"
        assert "last_reset" not in attributes


async def test_empty_energy_value(hass, car):
    await car.setup(charge_energy_added="")
    assert hass.states.get(ADDED_ID).state == STATE_UNKNOWN
    assert car.value(HOME_ID) == 0


async def test_home_charging(car):
    await car.setup()
    await car.poll("0.5", "Charging")
    await car.poll("10", "Charging")
    assert car.value(HOME_ID) == 10
    # Stopping and resuming gets a new charge number, but the counter carries on
    await car.poll("10", "Stopped", chargeNumber="1")
    await car.poll("12", "Charging", chargeNumber="2")
    assert car.value(HOME_ID) == 12
    # The last bit of energy is first seen after unplugging
    await car.poll("12.4", "Disconnected")
    assert car.value(HOME_ID) == 12.4
    await car.poll("3", "Charging")
    assert car.value(HOME_ID) == 15.4


async def test_away_charging_not_counted(car):
    await car.setup()
    await car.poll("5", "Charging")
    await car.poll(state="Disconnected", **AWAY)
    await car.poll("1", "Charging")
    await car.poll("40", "Charging")
    assert car.value(ADDED_ID) == 40
    await car.poll(state="Disconnected", **HOME)
    await car.poll(state="Charging")  # counter still has the old value
    assert car.value(HOME_ID) == 5
    await car.poll("2", "Charging")
    assert car.value(HOME_ID) == 7


async def test_home_charging_power(hass, car):
    """Power is only reported while charging at home, and 0 otherwise."""
    await car.setup(
        charger_voltage="228.161998",
        charger_actual_current="13.0000001",
        charger_phases="1",
        charger_power="3.000",
    )
    attributes = hass.states.get(POWER_ID).attributes
    assert attributes["state_class"] == "measurement"
    assert attributes["device_class"] == "power"
    assert attributes["unit_of_measurement"] == "W"

    assert car.value(POWER_ID) == 0  # unplugged
    await car.poll(state="Charging")
    assert car.value(POWER_ID) == pytest.approx(2966.1)
    await car.poll(state="Complete")
    assert car.value(POWER_ID) == 0
    await car.poll(state="Charging", **AWAY)
    assert car.value(POWER_ID) == 0
    await car.poll(**HOME)
    assert car.value(POWER_ID) == pytest.approx(2966.1)
    await car.poll(carState="Sleeping")
    assert car.value(POWER_ID) == 0


async def test_home_charging_power_unknown_location(hass, car):
    await car.setup(
        latitude="",
        longitude="",
        charging_state="Charging",
        charger_power="3",
    )
    assert hass.states.get(POWER_ID).state == STATE_UNKNOWN
    await car.poll(state="Stopped")
    assert car.value(POWER_ID) == 0


async def test_unknown_location_is_deferred(car):
    await car.setup(latitude="", longitude="")
    assert car.value(HOME_ID) == 0
    await car.poll("20", **HOME)
    await car.poll("3", "Charging")
    assert car.value(HOME_ID) == 3


async def test_restore_after_restart(hass, car):
    mock_restore_cache_with_extra_data(
        hass, [(State(HOME_ID, "100"), {"total": 100.0, "last_added": 8.0})]
    )
    # Charging went on while Home Assistant was down
    await car.setup(charging_state="Charging", charge_energy_added="11")
    assert car.value(HOME_ID) == 103


async def test_restart_after_away_charging(hass, car):
    mock_restore_cache_with_extra_data(
        hass, [(State(HOME_ID, "100"), {"total": 100.0, "last_added": 8.0})]
    )
    # Charged elsewhere while Home Assistant was down, then came back
    await car.setup(charge_energy_added="40")
    assert car.value(HOME_ID) == 100


async def test_restart_persists_total(hass, car):
    """The total survives an actual unload and reload."""
    await car.setup()
    await car.poll("6", "Charging")
    assert await hass.config_entries.async_reload(car.entry.entry_id)
    await hass.async_block_till_done()
    assert car.value(HOME_ID) == 6
    await car.poll("7", "Charging")
    assert car.value(HOME_ID) == 7


async def test_statistics(hass, car, freezer):
    """The recorder generates correct statistics, starting while unplugged."""
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start += timedelta(hours=1)

    async def compile_period(index: int) -> None:
        period = start + timedelta(minutes=5 * index)
        freezer.move_to(period + timedelta(minutes=5))
        await async_wait_recording_done(hass)
        do_adhoc_statistics(hass, start=period)
        await async_wait_recording_done(hass)

    freezer.move_to(start + timedelta(seconds=10))
    await car.setup()
    await compile_period(0)

    # This is what the Energy dashboard checks for "Statistics not defined"
    metadata = await get_instance(hass).async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={ADDED_ID, HOME_ID, POWER_ID})
    )
    assert ADDED_ID in metadata
    assert HOME_ID in metadata
    assert POWER_ID in metadata
    assert metadata[ADDED_ID][1]["has_sum"]
    assert metadata[HOME_ID][1]["has_sum"]

    # Home session, stopped and resumed
    await car.poll("4", "Charging", chargeNumber="1")
    await compile_period(1)
    await car.poll("6", "Charging", chargeNumber="2")
    await compile_period(2)
    # Session elsewhere
    await car.poll(state="Disconnected", **AWAY)
    await car.poll("3", "Charging", chargeNumber="3")
    await compile_period(3)

    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        None,
        {ADDED_ID, HOME_ID},
        "5minute",
        None,
        {"sum"},
    )
    assert [s["sum"] for s in stats[ADDED_ID]] == [0, 4, 6, 9]
    assert [s["sum"] for s in stats[HOME_ID]] == [0, 4, 6, 6]
