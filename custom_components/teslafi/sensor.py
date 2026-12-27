"""Sensors"""

from dataclasses import asdict, dataclass
from typing import Any, override

from homeassistant.components import zone
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfLength,
    UnitOfPower,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity

from .base import TeslaFiEntity, TeslaFiSensorEntityDescription
from .const import DOMAIN, SHIFTER_STATES
from .coordinator import TeslaFiCoordinator
from .model import TeslaFiTirePressure, TeslaFiVehicle
from .util import _float_or_none


def _is_home(car: TeslaFiVehicle, hass: HomeAssistant) -> bool | None:
    """Whether the car is in the home zone, or None if unknown."""
    latitude = _float_or_none(car.get("latitude"))
    longitude = _float_or_none(car.get("longitude"))
    home = hass.states.get(zone.ENTITY_ID_HOME)
    if latitude is None or longitude is None or home is None:
        return None
    return zone.in_zone(home, latitude, longitude)


def _home_charging_power(car: TeslaFiVehicle, hass: HomeAssistant) -> float | None:
    """Charging power in Watts while at home, otherwise 0. None if unknown."""
    if not (power := car.charging_power):
        return power
    if (is_home := _is_home(car, hass)) is None:
        return None
    return round(power, 1) if is_home else 0.0


SENSORS = [
    # region Generic car info
    TeslaFiSensorEntityDescription(
        key="odometer",
        name="Odometer",
        icon="mdi:counter",
        suggested_display_precision=1,
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    TeslaFiSensorEntityDescription(
        key="carState",
        name="Car State",
        icon="mdi:car",
        device_class=SensorDeviceClass.ENUM,
        options=["sleeping", "idling", "sentry", "charging", "driving"],
        translation_key="car_state",
        icons={
            "sleeping": "mdi:sleep",
            "idling": "mdi:car",
            "sentry": "mdi:shield-car",
            "charging": "mdi:ev-station",
            "driving": "mdi:steering",
        },
        value=lambda d, h: d.car_state,
    ),
    TeslaFiSensorEntityDescription(
        key="speed",
        name="Speed",
        icon="mdi:speedometer",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.MILES_PER_HOUR,
        available=lambda u, d, h: u and d.is_in_gear,
    ),
    TeslaFiSensorEntityDescription(
        key="shift_state",
        name="Shift State",
        icon="mdi:car-shift-pattern",
        translation_key="shift_state",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=list(SHIFTER_STATES.values()),
        value=lambda d, h: d.shift_state,
        available=lambda u, d, h: u and d.car_state == "driving",
    ),
    # endregion
    # region Battery
    TeslaFiSensorEntityDescription(
        key="battery_level",
        name="Battery",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    TeslaFiSensorEntityDescription(
        key="battery_range",
        name="Battery Range",
        icon="mdi:map-marker-distance",
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILES,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # endregion
    # region Charging
    TeslaFiSensorEntityDescription(
        key="time_to_full_charge",
        name="Charge Time Remaining",
        native_unit_of_measurement=UnitOfTime.HOURS,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        available=lambda u, d, h: u and d.is_charging,
    ),
    TeslaFiSensorEntityDescription(
        key="charger_voltage",
        name="Charger Voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        available=lambda u, d, h: u and d.is_plugged_in,
    ),
    TeslaFiSensorEntityDescription(
        key="charger_actual_current",
        name="Charger Current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        available=lambda u, d, h: u and d.is_plugged_in,
        value=lambda d, h: d.charger_current,
    ),
    TeslaFiSensorEntityDescription(
        key="charge_energy_added",
        name="Energy added",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENERGY,
        entity_registry_visible_default=False,
        # Restarts from 0 on each plug-in, which TOTAL_INCREASING detects by itself.
        # Stays available while unplugged, so that statistics exist at all times.
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda d, h: d.charge_energy_added,
    ),
    TeslaFiSensorEntityDescription(
        # NOTE: this field is kW as an integer, so its value is not very useful.
        # Apparent Power will be more accurate.
        key="charger_power",
        name="Charger Power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        available=lambda u, d, h: u and d.is_plugged_in,
    ),
    TeslaFiSensorEntityDescription(
        # This is a synthetic entity with actual calculation of apparent power.
        key="_apparent_power",
        name="Charger Apparent Power",
        device_class=SensorDeviceClass.APPARENT_POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d, h: d.charger_voltage * d.charger_current,
        available=lambda u, d, h: u and d.is_plugged_in,
    ),
    TeslaFiSensorEntityDescription(
        # Always available, so that the Energy dashboard can use it at all times.
        key="_home_charging_power",
        name="Home Charging Power",
        icon="mdi:home-lightning-bolt",
        suggested_display_precision=0,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value=_home_charging_power,
    ),
    TeslaFiSensorEntityDescription(
        key="_charger_level",
        name="Charger Level",
        device_class=SensorDeviceClass.ENUM,
        icon="mdi:ev-station",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        options=["level-1", "level-2", "level-3"],
        translation_key="charger_level",
        value=lambda d, h: d.charger_level,
        available=lambda u, d, h: u and d.is_charging,
    ),
    # endregion
    # region Climate
    TeslaFiSensorEntityDescription(
        key="inside_temp",
        name="Cabin Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    TeslaFiSensorEntityDescription(
        key="outside_temp",
        name="Outside Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    # ... climate.py
    # endregion
    # region TPMS
    TeslaFiSensorEntityDescription(
        key="tpms_front_left",
        name="TPMS Front Left",
        icon="mdi:car-tire-alert",
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPressure.PSI,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        fix_unit=lambda d, h: TeslaFiTirePressure.convert_unit(d.tpms.unit),
        value=lambda d, h: d.tpms.front_left,
        available=lambda u, d, h: u and d.tpms.front_left,
    ),
    TeslaFiSensorEntityDescription(
        key="tpms_front_right",
        name="TPMS Front Right",
        icon="mdi:car-tire-alert",
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPressure.PSI,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        fix_unit=lambda d, h: TeslaFiTirePressure.convert_unit(d.tpms.unit),
        value=lambda d, h: d.tpms.front_right,
        available=lambda u, d, h: u and d.tpms.front_right,
    ),
    TeslaFiSensorEntityDescription(
        key="tpms_rear_left",
        name="TPMS Rear Left",
        icon="mdi:car-tire-alert",
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPressure.PSI,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        fix_unit=lambda d, h: TeslaFiTirePressure.convert_unit(d.tpms.unit),
        value=lambda d, h: d.tpms.rear_left,
        available=lambda u, d, h: u and d.tpms.rear_left,
    ),
    TeslaFiSensorEntityDescription(
        key="tpms_rear_right",
        name="TPMS Rear Right",
        icon="mdi:car-tire-alert",
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPressure.PSI,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        fix_unit=lambda d, h: TeslaFiTirePressure.convert_unit(d.tpms.unit),
        value=lambda d, h: d.tpms.rear_right,
        available=lambda u, d, h: u and d.tpms.rear_right,
    ),
    # endregion
    # region TeslaFi API Counts
        TeslaFiSensorEntityDescription(
        key="commands",
        name="API Commands",
        icon="mdi:counter",
        entity_category=EntityCategory.DIAGNOSTIC,
        unit_of_measurement="commands",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
    ),
        TeslaFiSensorEntityDescription(
        key="wakes",
        name="API Wakes",
        icon="mdi:counter",
        entity_category=EntityCategory.DIAGNOSTIC,
        unit_of_measurement="wakes",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
    ),
    # endregion
]

HOME_CHARGING_ENERGY = TeslaFiSensorEntityDescription(
    key="_home_charging_energy",
    name="Home Charging Energy",
    icon="mdi:home-lightning-bolt",
    suggested_display_precision=2,
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
)


class TeslaFiSensor(TeslaFiEntity[TeslaFiSensorEntityDescription], SensorEntity):
    """Base TeslaFi Sensor"""

    def _handle_coordinator_update(self) -> None:
        self._attr_native_value = self._get_value()
        if self.entity_description.fix_unit and (
            fixed := self.entity_description.fix_unit(self.coordinator.data, self.hass)
        ):
            self._attr_native_unit_of_measurement = fixed

        return super()._handle_coordinator_update()

    @property
    @override
    def icon(self) -> str | None:
        upstream = super().icon
        if self.entity_description.icons:
            return self.entity_description.icons.get(self.state, upstream)
        return upstream


@dataclass
class HomeChargingData(ExtraStoredData):
    """Running total of the energy added at home."""

    total: float = 0.0
    """Energy added at home, in kWh."""
    last_added: float | None = None
    """The `charge_energy_added` value that has already been accounted for."""

    @override
    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def update(self, added: float, count: bool) -> None:
        """Account for a new `charge_energy_added` value.

        :param added: The new value
        :param count: Whether the increase belongs in the total
        """
        if self.last_added is None:
            # First value ever seen: no way to know where that energy came from
            self.last_added = added
            return

        if added < 0.9 * self.last_added:
            # New charge session. Same threshold as Home Assistant's own
            # TOTAL_INCREASING reset detection.
            increase = added
        elif added > self.last_added:
            increase = added - self.last_added
        else:
            # Unchanged, or a small dip: keep the high mark to not count it twice
            return

        self.last_added = added
        if count:
            self.total = round(self.total + increase, 3)


class TeslaFiHomeChargingSensor(
    TeslaFiEntity[TeslaFiSensorEntityDescription], RestoreEntity, SensorEntity
):
    """Lifetime total of the energy added while plugged in at home."""

    def __init__(self, coordinator: TeslaFiCoordinator) -> None:
        super().__init__(coordinator, HOME_CHARGING_ENERGY)
        self._data = HomeChargingData()
        self._was_plugged_in_at_home = False

    @property
    @override
    def native_value(self) -> float:
        return self._data.total

    @property
    @override
    def extra_restore_state_data(self) -> HomeChargingData:
        return self._data

    @override
    async def async_added_to_hass(self) -> None:
        # Restore before subscribing to coordinator updates
        if stored := await self.async_get_last_extra_data():
            self._data = HomeChargingData(**stored.as_dict())
        await super().async_added_to_hass()

    @override
    def _handle_coordinator_update(self) -> None:
        added = self.car.charge_energy_added
        is_home = _is_home(self.car, self.hass)
        # While the location is unknown, leave the energy to a later update
        if added is not None and is_home is not None:
            plugged_in_at_home = is_home and bool(self.car.is_plugged_in)
            # The last bit of energy may only show up after unplugging
            self._data.update(
                added,
                count=plugged_in_at_home or (is_home and self._was_plugged_in_at_home),
            )
            self._was_plugged_in_at_home = plugged_in_at_home
        super()._handle_coordinator_update()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up from config entry"""
    coordinator: TeslaFiCoordinator
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    entities: list[SensorEntity] = [TeslaFiHomeChargingSensor(coordinator)]
    entities.extend(
        [TeslaFiSensor(coordinator, description) for description in SENSORS]
    )
    async_add_entities(entities)
