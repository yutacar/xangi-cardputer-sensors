# xangi-cardputer-sensors

**English** | [日本語](./README.ja.md) | [中文](./README.zh.md)

Self-extending **M5Stack sensor & actuator CLI (`cpz-sensor`)** and **xangi onboarding skill** for **M5Stack CardputerZero**.

Plug in an unknown M5Stack Grove / Cap unit (I2C, UART/Chain, or GPIO) and tell `xangi` *"I connected a new sensor"* — `xangi` probes the bus, asks a quick confirmation, generates a minimal Python driver, runs a deterministic safety & runtime test gate, installs it persistently, and immediately reads or controls the hardware.

> Companion repositories:
> - Device chat app: [`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero)
> - Host xangi plugin: [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin)

## Features

1. **Zero-Dependency Device CLI (`src/cpz_sensor.py`)**
   - Runs on Python 3 standard library only — no daemon, no virtualenv, no impact on the chat app.
   - Built-in support for onboard sensors: 6-axis IMU (`bmi270`), magnetometer (`bmm150`), system status (`m5ioe1`), and Grove/Cap digital GPIO (`GPIO14`/`GPIO15`).
   - Automatic `grove_fun` bus switching (`"bus": "i2c" | "uart" | "gpio"` in `DRIVER_META`).
2. **Dynamic Plugin Drivers (`~/.config/cpz-sensors/drivers/*.py`)**
   - Verified with an AST static check + runtime gate (`cpz-sensor driver install <name> <file>`).
   - Blocks dangerous imports/calls (`subprocess`, `socket`, `eval`, `exec`, etc.) and protects onboard/Cap I2C addresses (`0x43` Cap LoRa-1262, `0x4F` M5IOE1).
3. **Safe Output / Actuator Control**
   - `cpz-sensor act <driver> <action> --params '<json>' [--dry-run]`: enforces `DRIVER_META["actions"]` allowlist.
   - `cpz-sensor gpio-out <14|15> <on|off>`: restricts digital output strictly to Grove/Cap pins (`GPIO14`/`GPIO15`).
4. **Interactive `xangi` Onboarding Skill (`skill/SKILL.md`)**
   - Verified end-to-end on real hardware with **Unit ENV** (I2C: DHT12 + BMP280), **Unit ANGLE** (GPIO Hi/Lo + ADC constraint guidance), and **M5Stack Chain Mono** (UART 8×8 LED matrix control & readback verification).

## Quick Start

### 1. Deploy to CardputerZero & Host `xangi`

```bash
CPZ_TARGET=pi@<cardputer-ip> HOST_TARGET=<user>@<xangi-host> ./scripts/deploy.sh
```

### 2. Enable Passwordless SSH (Host → CardputerZero, one-time)

On your `xangi` host:
```bash
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
ssh-copy-id pi@<cardputer-ip>
```

### 3. Talk to `xangi` from CardputerZero

- *"I connected a new sensor, make it readable and tell me the current values."*
- *"I connected a new Chain module, check it and draw a smile on the LED matrix."*
- *"Read the current temperature, humidity, pressure, and board tilt."*

## Multi-Device Setup & Automatic IP Tracking

When using [`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero) + [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin), multiple CardputerZero units are automatically tracked even if their DHCP IP addresses change:

1. **(Optional) Name each device** in its `xangi-cardputer-zero/.env` (if omitted, a stable `cpz-<8hex>` ID is auto-generated from `/etc/machine-id`):
   ```bash
   CPZ_DEVICE_ID=cpz-living
   CPZ_SSH_USER=pi
   ```
2. **Deploy `cpz-sensor` to the 2nd CardputerZero** and copy the host SSH key once:
   ```bash
   CPZ_TARGET=pi@<2nd-cardputer-ip> ./scripts/deploy.sh
   # On the xangi host (one-time per device):
   ssh-copy-id pi@<2nd-cardputer-ip>
   ```
3. **Talk once from the 2nd device**: the host bridge automatically updates `~/.config/xangi-cpz-devices.json` (all devices) and `~/.config/xangi-cpz-sensor.env` (most recently active device).
4. **Query specific or all devices**: ask `xangi` *"Read the temperature from `cpz-living`"* or *"Compare temperatures across all CardputerZero units."*

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT License](./LICENSE)
