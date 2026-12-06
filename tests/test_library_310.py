"""Cross-check of classic_protocol.py against the gardena-bluetooth 3.1.0 library.

No Home Assistant needed. The library is taken from the environment, or from the
folder named by GARDENA_BLUETOOTH_PATH (a checkout of tag 3.1.0). The test is
skipped when neither is available. Values come from the device diagnostics of
2026-11-25, the same as test_classic_protocol.py.

Run: GARDENA_BLUETOOTH_PATH=/path/to/gardena-bluetooth python3 -m pytest tests/
"""

from datetime import time, timedelta
import importlib.util
import os
from pathlib import Path
import sys
import types

import pytest

_LIB = os.environ.get("GARDENA_BLUETOOTH_PATH")
if _LIB:
    sys.path.insert(0, _LIB)
if importlib.util.find_spec("bleak") is None:
    # The package __init__ only needs bleak.uuids.register_uuids.
    _bleak = types.ModuleType("bleak")
    _uuids = types.ModuleType("bleak.uuids")
    _uuids.register_uuids = lambda *args, **kwargs: None
    _bleak.uuids = _uuids
    sys.modules.update({"bleak": _bleak, "bleak.uuids": _uuids})

try:
    from gardena_bluetooth import const as lib
except ImportError:
    lib = None

pytestmark = pytest.mark.skipif(lib is None, reason="gardena_bluetooth not available")

_PATH = (
    Path(__file__).parent.parent
    / "custom_components/gardena_bluetooth/classic_protocol.py"
)
_SPEC = importlib.util.spec_from_file_location("classic_protocol", _PATH)
cp = importlib.util.module_from_spec(_SPEC)
sys.modules["classic_protocol"] = cp
_SPEC.loader.exec_module(cp)

H = bytes.fromhex
SLOTS = {1: "Schedule_1", 2: "Schedule_2", 3: "Schedule_3"}
FIELDS = {
    1: "start_time",
    2: "duration",
    3: "weekdays",
    4: "valve_link",
    5: "active",
    6: "sensor_link",
}


def _chars(slot: int):
    return getattr(lib, SLOTS[slot])


def test_slot_uuids_match_library():
    for slot in SLOTS:
        service = _chars(slot)
        assert service.uuid == cp.service_uuid(slot)
        for offset, field in FIELDS.items():
            assert getattr(service, field).unique_id == cp.char_uuid(slot, offset)


def test_library_schedule_products_include_water_computer():
    assert lib.ProductType.WATER_COMPUTER in lib.Schedule_1.products
    assert lib.ProductType.WATER_COMPUTER in lib.WateringHistory.products
    assert lib.ProductType.AQUA_CONTOURS not in lib.Schedule_1.products


def test_decode_slot3_like_ours():
    service = _chars(3)
    raw = {
        1: H("647d0000"),
        2: H("3c000000"),
        3: H("7f"),
        4: H("100f"),
        5: H("01"),
        6: H("0000"),
    }
    ours = cp.Schedule.decode(3, raw)
    assert service.start_time.decode(H("647d0000")) == ours.start == time(8, 55)
    assert service.duration.decode(H("3c000000")).total_seconds() == ours.duration
    days = service.weekdays.decode(H("7f"))
    assert len(days) == len(ours.weekdays) == 7
    assert service.active.decode(H("01")) is ours.active
    assert service.valve_link.decode(H("100f")) == 0x0F10
    assert service.sensor_link.decode(H("0000")) == 0


def test_weekday_bits_match_ours():
    service = _chars(1)
    for bit, name in enumerate(cp.WEEKDAYS):
        decoded = service.weekdays.decode(bytes([1 << bit]))
        assert len(decoded) == 1
        mask = cp.mask_from_weekdays([name])
        assert service.weekdays.encode(decoded) == bytes([mask])


def test_encode_matches_ours():
    service = _chars(1)
    for seconds in (0, 1, 32100, 86399):
        value = cp.seconds_to_time(seconds)
        assert service.start_time.encode(value) == cp.encode_u32(seconds)
    for seconds in (1, 60, 86399):
        assert service.duration.encode(timedelta(seconds=seconds)) == cp.encode_u32(
            seconds
        )
    assert service.valve_link.encode(0x0F10) == H("100f")
    assert service.active.encode(True) == b"\x01"


def test_history_like_ours():
    history = lib.WateringHistory
    stamps = H("9b9a066ba0a2066b")
    reasons = H("0200")
    durations = H("030000003c000000")
    ours = cp.decode_history(stamps, reasons, durations, 2)
    lib_stamps = history.timestamp_array.decode(stamps)
    lib_reasons = history.skip_reason.decode(reasons)
    lib_durations = history.watering_duration.decode(durations)
    assert sorted(lib_stamps) == [entry.end for entry in ours]
    assert [int(r) for r in lib_reasons] == [2, 0]
    assert lib_durations == [3, 60]
    assert lib_reasons[0] == lib.WateringHistorySkipReason.MANUAL


def test_skip_reason_codes_match_ours():
    flags = lib.WateringHistorySkipReason
    mapping = {
        flags.SENSOR: "sensor",
        flags.MANUAL: "manual",
        flags.BATTERY: "battery",
        flags.WATERING_PAUSE: "watering_pause",
        flags.VALVE_DETACHED: "valve_detached",
        flags.HARD_FAULT: "hard_fault",
        flags.DRY_RUN: "dry_run",
        flags.TEMPERATURE: "temperature",
    }
    for flag, name in mapping.items():
        assert cp.SKIP_REASONS[int(flag)] == name


def test_activation_reason_enum():
    assert lib.ValveActivationReason.MANUAL == 0
    assert lib.ValveActivationReason.SCHEDULE == 1
    uuid = "98bd0f15-0b0e-421a-84e5-ddbf75dc6de4"
    assert lib.Valve.activation_reason.unique_id == uuid


def test_seasonal_adjust_is_raw_percentage_applied():
    assert lib.DeviceConfiguration.seasonal_adjust.unique_id == cp.SEASONAL_UUID
    assert lib.DeviceConfiguration.seasonal_adjust.decode(b"\x64") == 100
    assert cp.reduction_from_raw(100) == 0
