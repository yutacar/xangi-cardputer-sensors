#!/usr/bin/env python3
"""M5Stack CardputerZero 用の自己拡張型センサー読み取り CLI（Python 3 標準ライブラリのみ）。"""

from __future__ import annotations

import argparse
import ast
import fcntl
import glob
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

I2C_SLAVE = 0x0703
DEFAULT_I2C_BUS = "/dev/i2c-1"
DEFAULT_DRIVERS_DIR = Path.home() / ".config" / "cpz-sensors" / "drivers"

# 本体・Cap 制御チップなど、ドライバやプローブからの誤操作を防ぐ保護 I2C アドレス
PROTECTED_I2C_ADDRS: dict[int, str] = {
    0x43: "Cap LoRa-1262 IO Expander (PI4IOE5V6408)",
    0x4F: "Internal M5IOE1 Controller",
}

# 動的ドライバ内で使用を禁止する危険モジュール・関数（読み取り専用サンドボックス）
FORBIDDEN_IMPORTS = {
    "subprocess",
    "shutil",
    "socket",
    "urllib",
    "http",
    "ftplib",
    "smtplib",
    "ctypes.util",
    "pty",
    "multiprocessing",
}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen"}
ALLOWED_GPIO_OUT_PINS = {14, 15}
VALID_DRIVER_BUSES = {"i2c", "uart", "gpio"}
VALID_DRIVER_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
BUILTIN_TARGETS = {"all", "imu", "mag", "gpio", "system"}


def get_drivers_dir() -> Path:
    """動的ドライバの格納ディレクトリを返す。"""
    override = os.environ.get("CPZ_DRIVERS_DIR")
    return Path(override) if override else DEFAULT_DRIVERS_DIR


def read_text_file(path: str) -> str | None:
    """テキストファイルを読み込み、失敗時は None を返す。"""
    try:
        with open(path, "r", encoding="utf-8") as fp:
            return fp.read().strip()
    except OSError:
        return None


def set_grove_fun(mode: int) -> bool:
    """CardputerZero の側面 Grove モード（0=UART/GPIO, 1=I2C）を切り替える。"""
    path = "/sys/class/leds/grove_fun/brightness"
    target = "1" if mode else "0"
    current = read_text_file(path)
    if (mode and current in ("1", "255")) or (not mode and current == "0"):
        return True
    try:
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(f"{target}\n")
        time.sleep(0.05)
        return True
    except OSError:
        return False


def apply_bus_mode(bus: str) -> bool:
    """ドライバの bus 種別（i2c / uart / gpio）に応じて grove_fun を自動切替する。"""
    return set_grove_fun(1 if bus == "i2c" else 0)


def scan_i2c_bus(bus_path: str = DEFAULT_I2C_BUS) -> list[int]:
    """I2C バスをスキャンして応答した 7-bit アドレス一覧を返す。"""
    set_grove_fun(1)
    found: list[int] = []
    fd = os.open(bus_path, os.O_RDWR)
    try:
        for addr in range(0x08, 0x78):
            try:
                fcntl.ioctl(fd, I2C_SLAVE, addr)
                os.read(fd, 1)
                found.append(addr)
            except OSError:
                pass
    finally:
        os.close(fd)
    return found


def validate_driver_source(source: str) -> tuple[bool, list[str], dict[str, Any]]:
    """動的ドライバのソースコードを AST で静的検証し、安全かつ規約準拠か判定する。"""
    errors: list[str] = []
    meta: dict[str, Any] = {}
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, [f"構文エラー: {exc}"], meta

    has_read_func = False
    has_write_func = False
    has_meta = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if alias.name in FORBIDDEN_IMPORTS or root_mod in FORBIDDEN_IMPORTS:
                    errors.append(f"禁止モジュールの import: {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_mod = node.module.split(".")[0]
            if node.module in FORBIDDEN_IMPORTS or root_mod in FORBIDDEN_IMPORTS:
                errors.append(f"禁止モジュールの import: {node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                errors.append(f"禁止関数の呼び出し: {node.func.id}")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in FORBIDDEN_CALLS:
                errors.append(f"禁止メソッドの呼び出し: {node.func.attr}")

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "read":
            has_read_func = True
        elif isinstance(node, ast.FunctionDef) and node.name == "write":
            has_write_func = True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "DRIVER_META":
                    has_meta = True
                    try:
                        val = ast.literal_eval(node.value)
                        if isinstance(val, dict):
                            meta = val
                        else:
                            errors.append("DRIVER_META は dict リテラルである必要があります")
                    except Exception as exc:
                        errors.append(f"DRIVER_META の評価に失敗しました: {exc}")

    if not has_read_func and not has_write_func:
        errors.append("必須関数 `def read(...)` または `def write(...)` が定義されていません")
    if not has_meta:
        errors.append("必須定数 `DRIVER_META = {...}` が定義されていません")

    bus = meta.get("bus", "i2c")
    if bus not in VALID_DRIVER_BUSES:
        errors.append(f"DRIVER_META['bus'] は {sorted(VALID_DRIVER_BUSES)} のいずれかで指定してください")

    actions = meta.get("actions", [])
    if actions and (not isinstance(actions, list) or not all(isinstance(a, str) for a in actions)):
        errors.append("DRIVER_META['actions'] は str のリストで指定してください")
    if has_write_func and not actions:
        errors.append("write() を持つドライバは DRIVER_META['actions'] に許可アクション一覧を明記してください")

    addresses = meta.get("addresses", [])
    if addresses:
        if not isinstance(addresses, list) or not all(isinstance(a, int) for a in addresses):
            errors.append("DRIVER_META['addresses'] は int のリストで指定してください")
        else:
            for addr in addresses:
                if addr in PROTECTED_I2C_ADDRS:
                    errors.append(
                        f"保護アドレス 0x{addr:02x} ({PROTECTED_I2C_ADDRS[addr]}) はドライバ対象にできません"
                    )

    return len(errors) == 0, errors, meta


def load_driver_module(path: Path) -> Any:
    """検証済みドライバファイルを動的ロードする。"""
    spec = importlib.util.spec_from_file_location(f"cpz_driver_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"ドライバをロードできません: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def list_installed_drivers() -> list[dict[str, Any]]:
    """インストール済みの動的ドライバ一覧を返す。"""
    drivers_dir = get_drivers_dir()
    if not drivers_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(drivers_dir.glob("*.py")):
        source = read_text_file(str(path)) or ""
        ok, errs, meta = validate_driver_source(source)
        items.append({
            "name": path.stem,
            "path": str(path),
            "valid": ok,
            "bus": meta.get("bus", "i2c"),
            "description": meta.get("description", ""),
            "addresses": [f"0x{a:02x}" for a in meta.get("addresses", []) if isinstance(a, int)],
            "actions": meta.get("actions", []),
            "errors": errs,
        })
    return items


def run_driver_by_name(name: str, bus_path: str = DEFAULT_I2C_BUS) -> dict[str, Any]:
    """登録済みドライバを名前指定で安全に実行する。"""
    path = get_drivers_dir() / f"{name}.py"
    if not path.is_file():
        raise FileNotFoundError(f"ドライバ '{name}' は未登録です")
    source = path.read_text(encoding="utf-8")
    ok, errs, meta = validate_driver_source(source)
    if not ok:
        raise ValueError(f"ドライバ '{name}' の検証に失敗しました: {errs}")
    apply_bus_mode(meta.get("bus", "i2c"))
    mod = load_driver_module(path)
    data = mod.read(bus_path)
    if not isinstance(data, dict):
        raise ValueError(f"ドライバ '{name}' の戻り値が dict ではありません")
    return data


def compute_tilt_angles(ax: float, ay: float, az: float) -> dict[str, Any]:
    """加速度 raw 値から Roll / Pitch 角度（度）と簡易姿勢ラベルを算出する。"""
    roll = round(math.degrees(math.atan2(ay, az)), 1)
    pitch = round(math.degrees(math.atan2(-ax, math.sqrt(ay * ay + az * az))), 1)
    if abs(roll) < 20 and abs(pitch) < 20 and az > 0:
        posture = "flat_up"
    elif az < -2000:
        posture = "flat_down"
    elif pitch > 25:
        posture = "tilted_back"
    elif pitch < -25:
        posture = "tilted_forward"
    elif roll > 25:
        posture = "tilted_right"
    elif roll < -25:
        posture = "tilted_left"
    else:
        posture = "tilted"
    return {"roll_deg": roll, "pitch_deg": pitch, "posture": posture}


def find_iio_device(target_name: str) -> str | None:
    """IIO デバイス名（bmi270 / bmm150 / m5ioe1）に一致する sysfs パスを返す。"""
    for dev in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        if read_text_file(os.path.join(dev, "name")) == target_name:
            return dev
    return None


def read_imu() -> dict[str, Any]:
    """内蔵 6 軸 IMU（bmi270）から加速度・傾きを読み取る。"""
    dev = find_iio_device("bmi270")
    if not dev:
        return {"error": "bmi270 not found"}
    ax_s = read_text_file(os.path.join(dev, "in_accel_x_raw"))
    ay_s = read_text_file(os.path.join(dev, "in_accel_y_raw"))
    az_s = read_text_file(os.path.join(dev, "in_accel_z_raw"))
    if ax_s is None or ay_s is None or az_s is None:
        return {"error": "failed to read bmi270 accel"}
    ax, ay, az = float(ax_s), float(ay_s), float(az_s)
    return {
        "chip": "bmi270",
        "accel_raw": {"x": int(ax), "y": int(ay), "z": int(az)},
        **compute_tilt_angles(ax, ay, az),
    }


def read_mag() -> dict[str, Any]:
    """内蔵地磁気センサー（bmm150）から 3 軸磁気と簡易方位角を読み取る。"""
    dev = find_iio_device("bmm150")
    if not dev:
        return {"error": "bmm150 not found"}
    mx_s = read_text_file(os.path.join(dev, "in_magn_x_raw"))
    my_s = read_text_file(os.path.join(dev, "in_magn_y_raw"))
    mz_s = read_text_file(os.path.join(dev, "in_magn_z_raw"))
    if mx_s is None or my_s is None or mz_s is None:
        return {"error": "failed to read bmm150"}
    mx, my, mz = float(mx_s), float(my_s), float(mz_s)
    heading = round((math.degrees(math.atan2(my, mx)) + 360.0) % 360.0, 1)
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    compass = dirs[int(((heading + 22.5) % 360) // 45)]
    return {
        "chip": "bmm150",
        "mag_raw": {"x": int(mx), "y": int(my), "z": int(mz)},
        "heading_deg": heading,
        "compass": compass,
    }


def read_system_status() -> dict[str, Any]:
    """内蔵 m5ioe1 と Grove / ExtPort の給電状態を読み取る。"""
    dev = find_iio_device("m5ioe1")
    iio_vals: dict[str, str] = {}
    if dev:
        for path in sorted(glob.glob(os.path.join(dev, "in_*_raw"))):
            val = read_text_file(path)
            if val is not None:
                iio_vals[os.path.basename(path)] = val
    return {
        "m5ioe1": iio_vals,
        "grove_5v_out": read_text_file("/sys/class/leds/grove_5v_out/brightness"),
        "ext_5v_out": read_text_file("/sys/class/leds/ext_5v_out/brightness"),
        "grove_fun": read_text_file("/sys/class/leds/grove_fun/brightness"),
    }


def read_gpio_pins(pins: tuple[int, ...] = (14, 15)) -> dict[str, Any]:
    """GPIO14 / GPIO15 の現在のデジタル入力状態を読み取る。"""
    result: dict[str, Any] = {}
    for pin in pins:
        try:
            out = subprocess.check_output(["pinctrl", "get", str(pin)], text=True).strip()
            level = "lo" if "| lo" in out else ("hi" if "| hi" in out else "unknown")
            result[f"gpio{pin}"] = {"level": level, "raw": out}
        except Exception as exc:
            result[f"gpio{pin}"] = {"error": str(exc)}
    return result


def classify_i2c_addresses(
    found_addrs: list[int],
    drivers: list[dict[str, Any]],
) -> dict[str, Any]:
    """検出された I2C アドレスを保護・登録済み・未知の 3 区分へ分類する。"""
    registered_map: dict[str, list[str]] = {}
    for drv in drivers:
        if not drv.get("valid"):
            continue
        for addr_hex in drv.get("addresses", []):
            registered_map.setdefault(addr_hex, []).append(drv["name"])

    protected: list[dict[str, str]] = []
    registered: list[dict[str, Any]] = []
    unknown: list[str] = []

    for addr in sorted(set(found_addrs)):
        addr_hex = f"0x{addr:02x}"
        if addr in PROTECTED_I2C_ADDRS:
            protected.append({"address": addr_hex, "reason": PROTECTED_I2C_ADDRS[addr]})
        elif addr_hex in registered_map:
            registered.append({"address": addr_hex, "drivers": registered_map[addr_hex]})
        else:
            unknown.append(addr_hex)

    return {
        "protected_addresses": protected,
        "registered_addresses": registered,
        "unknown_addresses": unknown,
    }


def cmd_probe_i2c() -> dict[str, Any]:
    """I2C バスを安全にスキャンし、外部 I2C 機器が無ければ grove_fun=0 へ戻して内蔵バスを保護する。"""
    addrs = scan_i2c_bus()
    drivers = list_installed_drivers()
    classified = classify_i2c_addresses(addrs, drivers)

    # 外部 I2C 機器（保護アドレス以外）が 1 つも見つからない場合、非 I2C センサーによる
    # 内蔵 i2c-1 バス（RTC / マイク ES8389 / キーボード）のロックを防ぐため自動で grove_fun=0 へ戻す
    has_external_i2c = bool(classified["unknown_addresses"] or classified["registered_addresses"])
    restored_to_0 = False
    if not has_external_i2c:
        set_grove_fun(0)
        restored_to_0 = True

    iio_devices: dict[str, str] = {}
    for dev in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        name = read_text_file(os.path.join(dev, "name"))
        if name:
            iio_devices[os.path.basename(dev)] = name
    return {
        "i2c_bus": DEFAULT_I2C_BUS,
        "grove_5v_out": read_text_file("/sys/class/leds/grove_5v_out/brightness"),
        "ext_5v_out": read_text_file("/sys/class/leds/ext_5v_out/brightness"),
        "grove_fun_restored_to_0": restored_to_0,
        "all_addresses": [f"0x{a:02x}" for a in addrs],
        **classified,
        "installed_drivers": [d["name"] for d in drivers if d["valid"]],
        "internal_iio": iio_devices,
        "note": (
            "外部 I2C 機器が未検出のため内蔵 i2c-1 バス保護で grove_fun=0 へ戻しました。"
            if restored_to_0
            else "一部のセンサー（DHT12 等）は直前のスキャンから約 2 秒空けて読むと安定します。"
        ),
    }


def cmd_probe_reg(addr_str: str, reg_str: str, length: int, delay: float) -> dict[str, Any]:
    """指定された I2C アドレス・レジスタを読み取り専用でダンプする。"""
    addr = int(addr_str, 0)
    reg = int(reg_str, 0)
    if addr in PROTECTED_I2C_ADDRS:
        raise ValueError(f"保護アドレス 0x{addr:02x} ({PROTECTED_I2C_ADDRS[addr]}) はプローブ対象外です")
    if not (1 <= length <= 32):
        raise ValueError("読み取り長は 1〜32 バイトの範囲で指定してください")

    set_grove_fun(1)
    if delay > 0:
        time.sleep(min(delay, 5.0))
    fd = os.open(DEFAULT_I2C_BUS, os.O_RDWR)
    try:
        fcntl.ioctl(fd, I2C_SLAVE, addr)
        os.write(fd, bytes([reg]))
        raw = os.read(fd, length)
    finally:
        os.close(fd)
    return {
        "address": f"0x{addr:02x}",
        "register": f"0x{reg:02x}",
        "length": length,
        "hex": [f"0x{b:02x}" for b in raw],
        "dec": list(raw),
    }


def cmd_probe_gpio(seconds: float) -> dict[str, Any]:
    """指定秒数のあいだ GPIO14 / GPIO15 の変化を監視し、終了後に元のモードへ戻す。"""
    prev_fun = read_text_file("/sys/class/leds/grove_fun/brightness")
    set_grove_fun(0)
    samples: list[dict[str, Any]] = []
    changed: set[str] = set()
    try:
        subprocess.run(["pinctrl", "set", "14", "ip", "pn"], check=False)
        subprocess.run(["pinctrl", "set", "15", "ip", "pn"], check=False)
        steps = max(2, min(int(seconds / 0.5), 16))
        first = read_gpio_pins()
        samples.append(first)
        for _ in range(steps - 1):
            time.sleep(0.5)
            cur = read_gpio_pins()
            samples.append(cur)
            for pin in ("gpio14", "gpio15"):
                if cur.get(pin, {}).get("level") != first.get(pin, {}).get("level"):
                    changed.add(pin)
    finally:
        if prev_fun in ("1", "255"):
            set_grove_fun(1)
    return {
        "changed_pins": sorted(changed),
        "first": samples[0],
        "last": samples[-1],
        "sample_count": len(samples),
    }


def cmd_driver_test(file_path: str) -> dict[str, Any]:
    """ドライバファイルの静的検証＋実機実行テストゲートを行う。"""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"ファイルが見つかりません: {path}")
    source = path.read_text(encoding="utf-8")
    ok, errs, meta = validate_driver_source(source)
    if not ok:
        return {"passed": False, "stage": "static_validation", "errors": errs}
    apply_bus_mode(meta.get("bus", "i2c"))
    try:
        mod = load_driver_module(path)
        if hasattr(mod, "read"):
            output = mod.read(DEFAULT_I2C_BUS)
            if not isinstance(output, dict):
                return {"passed": False, "stage": "runtime", "errors": ["read() の戻り値が dict ではありません"]}
            json.dumps(output, ensure_ascii=False)
            return {"passed": True, "meta": meta, "sample_output": output}
        # 出力専用ドライバはテスト時に物理出力せず、write() 関数と actions 定義のみ検証する
        if callable(getattr(mod, "write", None)):
            return {"passed": True, "meta": meta, "sample_output": {"write_only": True, "actions": meta.get("actions", [])}}
        return {"passed": False, "stage": "runtime", "errors": ["read() も write() も呼び出し可能ではありません"]}
    except Exception as exc:
        return {"passed": False, "stage": "runtime", "errors": [str(exc)]}


def cmd_act(name: str, action: str, params_json: str, dry_run: bool = False) -> dict[str, Any]:
    """登録済みドライバの write(action, params) を検証付きで実行する。"""
    if not VALID_DRIVER_NAME_RE.match(name):
        raise ValueError(f"ドライバ名が不正です: {name}")
    path = get_drivers_dir() / f"{name}.py"
    if not path.is_file():
        raise FileNotFoundError(f"ドライバ '{name}' は未登録です")
    source = path.read_text(encoding="utf-8")
    ok, errs, meta = validate_driver_source(source)
    if not ok:
        raise ValueError(f"ドライバ '{name}' の検証に失敗しました: {errs}")
    allowed_actions = meta.get("actions", [])
    if action not in allowed_actions:
        raise ValueError(f"アクション '{action}' は未許可です（許可一覧: {allowed_actions}）")
    try:
        params = json.loads(params_json) if params_json else {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"params の JSON 解析に失敗しました: {exc}") from exc
    if not isinstance(params, dict):
        raise ValueError("params は JSON オブジェクトである必要があります")
    if dry_run:
        return {"dry_run": True, "driver": name, "action": action, "params": params, "allowed": True}
    apply_bus_mode(meta.get("bus", "i2c"))
    mod = load_driver_module(path)
    if not callable(getattr(mod, "write", None)):
        raise ValueError(f"ドライバ '{name}' に write() が定義されていません")
    result = mod.write(action, params, DEFAULT_I2C_BUS)
    if not isinstance(result, dict):
        raise ValueError(f"ドライバ '{name}' の write() 戻り値が dict ではありません")
    return {"driver": name, "action": action, "result": result}


def cmd_gpio_out(pin: int, state: str) -> dict[str, Any]:
    """許可された Grove/Cap GPIO（14/15 のみ）へデジタル出力を行う。"""
    if pin not in ALLOWED_GPIO_OUT_PINS:
        raise ValueError(f"GPIO{pin} は出力禁止です（許可ピン: {sorted(ALLOWED_GPIO_OUT_PINS)}）")
    if state not in ("on", "off"):
        raise ValueError("state は 'on' または 'off' を指定してください")
    set_grove_fun(0)
    level_flag = "dh" if state == "on" else "dl"
    subprocess.run(["pinctrl", "set", str(pin), "op", level_flag], check=True)
    out = subprocess.check_output(["pinctrl", "get", str(pin)], text=True).strip()
    return {"pin": f"gpio{pin}", "state": state, "raw": out}


def cmd_driver_install(name: str, file_path: str) -> dict[str, Any]:
    """検証ゲートを通過したドライバのみを永続ディレクトリへインストールする。"""
    if not VALID_DRIVER_NAME_RE.match(name) or name in BUILTIN_TARGETS:
        raise ValueError(f"ドライバ名 '{name}' は使用できません（英小文字始まり、組み込み名不可）")
    test_res = cmd_driver_test(file_path)
    if not test_res.get("passed"):
        return {"installed": False, **test_res}
    drivers_dir = get_drivers_dir()
    drivers_dir.mkdir(parents=True, exist_ok=True)
    dest = drivers_dir / f"{name}.py"
    dest.write_text(Path(file_path).read_text(encoding="utf-8"), encoding="utf-8")
    return {"installed": True, "name": name, "path": str(dest), "sample_output": test_res["sample_output"]}


def cmd_driver_remove(name: str) -> dict[str, Any]:
    """登録済みドライバを削除する。"""
    if not VALID_DRIVER_NAME_RE.match(name):
        raise ValueError(f"ドライバ名が不正です: {name}")
    dest = get_drivers_dir() / f"{name}.py"
    if not dest.is_file():
        return {"removed": False, "reason": f"ドライバ '{name}' は存在しません"}
    dest.unlink()
    return {"removed": True, "name": name}


def cmd_read(target: str) -> dict[str, Any]:
    """指定ターゲット（組み込みまたは登録済みドライバ）のセンサー値を読み取る。"""
    if target == "imu":
        return {"imu": read_imu()}
    if target == "mag":
        return {"mag": read_mag()}
    if target == "gpio":
        return {"gpio": read_gpio_pins()}
    if target == "system":
        return {"system": read_system_status()}
    if target == "all":
        payload: dict[str, Any] = {
            "imu": read_imu(),
            "mag": read_mag(),
            "gpio": read_gpio_pins(),
            "system": read_system_status(),
            "drivers": {},
        }
        for drv in list_installed_drivers():
            if not drv["valid"]:
                payload["drivers"][drv["name"]] = {"error": drv["errors"]}
                continue
            try:
                payload["drivers"][drv["name"]] = run_driver_by_name(drv["name"])
            except Exception as exc:
                payload["drivers"][drv["name"]] = {"error": str(exc)}
        return payload
    return {target: run_driver_by_name(target)}


def main(argv: list[str] | None = None) -> int:
    """CLI エントリポイント。"""
    parser = argparse.ArgumentParser(description="CardputerZero 自己拡張型 M5Stack センサー CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", help="I2C スキャン＆保護/登録済み/未知アドレス分類（probe i2c のエイリアス）")

    read_p = sub.add_parser("read", help="内蔵センサーまたは登録済みドライバの値を読み取る")
    read_p.add_argument("target", nargs="?", default="all", help="all / imu / mag / gpio / system / <driver_name>")

    probe_p = sub.add_parser("probe", help="未知センサー探索用の安全な読み取りコマンド")
    probe_sub = probe_p.add_subparsers(dest="probe_cmd", required=True)
    probe_sub.add_parser("i2c", help="I2C バススキャンとアドレス分類")
    reg_p = probe_sub.add_parser("reg", help="指定 I2C アドレスのレジスタを読み取り専用ダンプ")
    reg_p.add_argument("address", help="I2C アドレス（例: 0x76）")
    reg_p.add_argument("register", help="開始レジスタ（例: 0xD0）")
    reg_p.add_argument("length", type=int, help="読み取りバイト数（1〜32）")
    reg_p.add_argument("--delay", type=float, default=0.0, help="読み取り前の待機秒数（最大 5.0）")
    gpio_p = probe_sub.add_parser("gpio", help="GPIO14 / GPIO15 の変化監視")
    gpio_p.add_argument("--seconds", type=float, default=3.0, help="監視秒数")

    drv_p = sub.add_parser("driver", help="動的センサードライバの管理・検証")
    drv_sub = drv_p.add_subparsers(dest="driver_cmd", required=True)
    drv_sub.add_parser("list", help="登録済みドライバ一覧")
    test_p = drv_sub.add_parser("test", help="ドライバの静的検証＋実機テストゲート")
    test_p.add_argument("file", help="ドライバ Python ファイルのパス")
    inst_p = drv_sub.add_parser("install", help="検証ゲート通過後にドライバを永続登録")
    inst_p.add_argument("name", help="ドライバ名（例: env, tof, dlight）")
    inst_p.add_argument("file", help="ドライバ Python ファイルのパス")
    rm_p = drv_sub.add_parser("remove", help="登録済みドライバを削除")
    rm_p.add_argument("name", help="削除するドライバ名")

    act_p = sub.add_parser("act", help="登録済みドライバの出力アクションを実行（検証・許可リスト付き）")
    act_p.add_argument("name", help="ドライバ名")
    act_p.add_argument("action", help="実行アクション名（DRIVER_META['actions'] 内のみ許可）")
    act_p.add_argument("--params", default="{}", help="JSON 形式のパラメータ（例: '{\"r\":255,\"g\":0,\"b\":0}'）")
    act_p.add_argument("--dry-run", action="store_true", help="物理出力を行わず検証のみ実行")

    gpio_out_p = sub.add_parser("gpio-out", help="Grove/Cap GPIO（14/15 のみ）へデジタル出力（リレー・LED等）")
    gpio_out_p.add_argument("pin", type=int, help="GPIO 番号（14 または 15 のみ許可）")
    gpio_out_p.add_argument("state", choices=["on", "off"], help="出力状態（on / off）")

    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            payload = cmd_probe_i2c()
        elif args.command == "read":
            payload = cmd_read(args.target)
        elif args.command == "act":
            payload = cmd_act(args.name, args.action, args.params, args.dry_run)
        elif args.command == "gpio-out":
            payload = cmd_gpio_out(args.pin, args.state)
        elif args.command == "probe":
            if args.probe_cmd == "i2c":
                payload = cmd_probe_i2c()
            elif args.probe_cmd == "reg":
                payload = cmd_probe_reg(args.address, args.register, args.length, args.delay)
            else:
                payload = cmd_probe_gpio(args.seconds)
        else:
            if args.driver_cmd == "list":
                payload = {"drivers": list_installed_drivers()}
            elif args.driver_cmd == "test":
                payload = cmd_driver_test(args.file)
            elif args.driver_cmd == "install":
                payload = cmd_driver_install(args.name, args.file)
            else:
                payload = cmd_driver_remove(args.name)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
