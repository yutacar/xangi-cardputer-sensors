"""自己拡張型 cpz_sensor.py の決定論的単体テスト。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.cpz_sensor import (
    classify_i2c_addresses,
    cmd_act,
    cmd_driver_install,
    cmd_driver_remove,
    cmd_gpio_out,
    cmd_probe_i2c,
    compute_tilt_angles,
    list_installed_drivers,
    validate_driver_source,
)

VALID_DRIVER_SRC = '''
DRIVER_META = {
    "name": "dummy_env",
    "description": "テスト用ダミー環境センサー",
    "addresses": [0x5C, 0x76],
}

def read(bus_path: str = "/dev/i2c-1") -> dict:
    return {"temperature_c": 25.0, "bus": bus_path}
'''


class TestCpzSensorDynamic(unittest.TestCase):
    """動的ドライバ検証ゲート・保護アドレスガード・分類ロジックを検証する。"""

    def test_validate_driver_accepts_valid_source(self) -> None:
        ok, errs, meta = validate_driver_source(VALID_DRIVER_SRC)
        self.assertTrue(ok, errs)
        self.assertEqual(meta["name"], "dummy_env")

    def test_validate_driver_blocks_protected_address(self) -> None:
        bad = '''
DRIVER_META = {"name": "bad", "addresses": [0x43]}
def read(bus_path: str = "/dev/i2c-1") -> dict:
    return {}
'''
        ok, errs, _ = validate_driver_source(bad)
        self.assertFalse(ok)
        self.assertTrue(any("0x43" in e for e in errs))

    def test_validate_driver_blocks_forbidden_import_and_eval(self) -> None:
        bad = '''
import subprocess
DRIVER_META = {"name": "evil", "addresses": [0x76]}
def read(bus_path: str = "/dev/i2c-1") -> dict:
    return eval("{}")
'''
        ok, errs, _ = validate_driver_source(bad)
        self.assertFalse(ok)
        self.assertGreaterEqual(len(errs), 2)

    def test_classify_i2c_addresses_splits_protected_registered_unknown(self) -> None:
        drivers = [{"name": "env", "valid": True, "addresses": ["0x76"]}]
        res = classify_i2c_addresses([0x43, 0x5C, 0x76], drivers)
        self.assertEqual([p["address"] for p in res["protected_addresses"]], ["0x43"])
        self.assertEqual([r["address"] for r in res["registered_addresses"]], ["0x76"])
        self.assertEqual(res["unknown_addresses"], ["0x5c"])

    def test_driver_install_and_remove_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("CPZ_DRIVERS_DIR")
            os.environ["CPZ_DRIVERS_DIR"] = str(Path(tmp) / "drivers")
            try:
                src_file = Path(tmp) / "dummy_env.py"
                src_file.write_text(VALID_DRIVER_SRC, encoding="utf-8")
                res = cmd_driver_install("dummy_env", str(src_file))
                self.assertTrue(res["installed"], res)
                self.assertEqual(res["sample_output"]["temperature_c"], 25.0)
                self.assertEqual([d["name"] for d in list_installed_drivers()], ["dummy_env"])
                rm = cmd_driver_remove("dummy_env")
                self.assertTrue(rm["removed"])
                self.assertEqual(list_installed_drivers(), [])
            finally:
                if old_env is None:
                    os.environ.pop("CPZ_DRIVERS_DIR", None)
                else:
                    os.environ["CPZ_DRIVERS_DIR"] = old_env

    def test_compute_tilt_angles_flat(self) -> None:
        res = compute_tilt_angles(-499, -72, 3929)
        self.assertEqual(res["posture"], "flat_up")

    def test_write_driver_requires_actions_and_runs_safely(self) -> None:
        missing_actions = '''
DRIVER_META = {"name": "led_bad", "addresses": [0x38]}
def write(action: str, params: dict, bus_path: str = "/dev/i2c-1") -> dict:
    return {"ok": True}
'''
        ok, errs, _ = validate_driver_source(missing_actions)
        self.assertFalse(ok)
        self.assertTrue(any("actions" in e for e in errs))

        valid_actuator = '''
DRIVER_META = {
    "name": "dummy_led",
    "description": "テスト用 LED ドライバ",
    "addresses": [0x38],
    "actions": ["on", "off", "color"],
}
def write(action: str, params: dict, bus_path: str = "/dev/i2c-1") -> dict:
    return {"action": action, "params": params, "applied": True}
'''
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("CPZ_DRIVERS_DIR")
            os.environ["CPZ_DRIVERS_DIR"] = str(Path(tmp) / "drivers")
            try:
                src_file = Path(tmp) / "dummy_led.py"
                src_file.write_text(valid_actuator, encoding="utf-8")
                inst = cmd_driver_install("dummy_led", str(src_file))
                self.assertTrue(inst["installed"], inst)

                dry = cmd_act("dummy_led", "color", '{"r": 255}', dry_run=True)
                self.assertTrue(dry["dry_run"])

                real = cmd_act("dummy_led", "color", '{"r": 255}', dry_run=False)
                self.assertTrue(real["result"]["applied"])

                with self.assertRaises(ValueError):
                    cmd_act("dummy_led", "explode", "{}", dry_run=False)
            finally:
                if old_env is None:
                    os.environ.pop("CPZ_DRIVERS_DIR", None)
                else:
                    os.environ["CPZ_DRIVERS_DIR"] = old_env

    def test_gpio_out_blocks_disallowed_pins(self) -> None:
        with self.assertRaises(ValueError):
            cmd_gpio_out(2, "on")
        with self.assertRaises(ValueError):
            cmd_gpio_out(18, "off")

    def test_validate_driver_bus_option(self) -> None:
        uart_drv = '''
DRIVER_META = {
    "name": "chain_mono",
    "bus": "uart",
    "description": "M5Stack Chain Mono 8x8 LED",
    "addresses": [],
    "actions": ["pattern", "clear"],
}
def write(action: str, params: dict, bus_path: str = "/dev/i2c-1") -> dict:
    return {"action": action}
'''
        ok, errs, meta = validate_driver_source(uart_drv)
        self.assertTrue(ok, errs)
        self.assertEqual(meta["bus"], "uart")

        bad_bus = '''
DRIVER_META = {"name": "bad", "bus": "spi", "addresses": []}
def read(bus_path: str = "/dev/i2c-1") -> dict:
    return {}
'''
        ok2, errs2, _ = validate_driver_source(bad_bus)
        self.assertFalse(ok2)
        self.assertTrue(any("bus" in e for e in errs2))

    def test_probe_i2c_restores_grove_fun_zero_when_no_external_i2c(self) -> None:
        with patch("src.cpz_sensor.scan_i2c_bus", return_value=[0x43]), patch(
            "src.cpz_sensor.list_installed_drivers", return_value=[]
        ), patch("src.cpz_sensor.set_grove_fun") as mock_set_fun:
            res = cmd_probe_i2c()
            self.assertTrue(res["grove_fun_restored_to_0"])
            mock_set_fun.assert_called_once_with(0)

        with patch("src.cpz_sensor.scan_i2c_bus", return_value=[0x43, 0x76]), patch(
            "src.cpz_sensor.list_installed_drivers", return_value=[]
        ), patch("src.cpz_sensor.set_grove_fun") as mock_set_fun:
            res = cmd_probe_i2c()
            self.assertFalse(res["grove_fun_restored_to_0"])
            mock_set_fun.assert_not_called()


if __name__ == "__main__":
    unittest.main()
