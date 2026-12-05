# xangi-cardputer-sensors

[English](./README.md) | [日本語](./README.ja.md) | **中文**

面向 **M5Stack CardputerZero** 的 **自扩展 M5Stack 传感器与执行器 CLI（`cpz-sensor`）** 及 **主机 `xangi` 引导技能**。

接入任意未知的 M5Stack Grove / Cap 单元（I2C、UART/Chain 或 GPIO），只需对 `xangi` 说「我接了一个新传感器」，`xangi` 就会自动完成总线探测 → 简短确认 → 生成轻量 Python 驱动 → 安全与实机验证门控 → 持久化安装，并立刻读取传感器数据或控制外设。

> 相关仓库：
> - 设备端聊天应用：[`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero)
> - 主机端 xangi 插件：[`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin)

## 主要功能

1. **零依赖、无常驻进程的轻量 CLI（`src/cpz_sensor.py`）**
   - 仅依赖 Python 3 标准库，完全不修改聊天主程序，保持高稳定性。
   - 内置支持板载 6 轴 IMU（`bmi270`）、磁力计（`bmm150`）、系统状态（`m5ioe1`）及 Grove/Cap 数字 GPIO（`GPIO14`/`GPIO15`）。
   - 根据 `DRIVER_META["bus"]`（`"i2c"` / `"uart"` / `"gpio"`）自动切换 `grove_fun` 模式。
2. **动态插件驱动（`~/.config/cpz-sensors/drivers/*.py`）**
   - `cpz-sensor driver install` 内置 AST 静态安全检查 + 实机运行测试门控。
   - 自动拦截危险模块/调用（`subprocess`、`socket`、`eval` 等）以及受保护的 I2C 地址（`0x43` Cap LoRa-1262、`0x4F` M5IOE1）。
3. **安全的输出 / 执行器控制**
   - `cpz-sensor act <driver> <action> --params '<json>' [--dry-run]`：仅允许执行 `DRIVER_META["actions"]` 白名单内的动作。
   - `cpz-sensor gpio-out <14|15> <on|off>`：严格限制仅可操作 `GPIO14`/`GPIO15`，保护主板引脚。
4. **交互式 `xangi` 引导技能（`skill/SKILL.md`）**
   - 已在实机端到端验证：**Unit ENV**（I2C：DHT12 + BMP280 温湿度气压）、**Unit ANGLE**（GPIO 高低电平读取与 ADC 限制说明）、**M5Stack Chain Mono**（UART 8×8 点阵 LED 显示与回读校验）。

## 快速开始

### 1. 一键部署到 CardputerZero 与 `xangi` 主机

```bash
CPZ_TARGET=pi@<cardputer-ip> HOST_TARGET=<user>@<xangi-host> ./scripts/deploy.sh
```

### 2. 配置主机到 CardputerZero 的免密 SSH（仅首次）

在 `xangi` 主机上执行：
```bash
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
ssh-copy-id pi@<cardputer-ip>
```

### 3. 在 CardputerZero 上向 `xangi` 发出指令

- 「我接了一个新传感器，帮我配置读取并告诉我当前数值」
- 「我接了一个新的 Chain 模块，检查一下并在点阵屏上显示笑脸」
- 「告诉我当前的温度、湿度、气压和机身倾角」

## 多设备（添加第 2 台及以上）与 IP 自动追踪

配合 [`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero) 与 [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin) 使用时，即使 DHCP 导致 IP 变化，主机也能自动识别并追踪多台 CardputerZero：

1. **（可选）为第 2 台设备命名**：在第 2 台设备的 `xangi-cardputer-zero/.env` 中设置自定义 ID（省略时自动基于 `/etc/machine-id` 生成固定的 `cpz-<8hex>`）：
   ```bash
   CPZ_DEVICE_ID=cpz-living
   CPZ_SSH_USER=pi
   ```
2. **向第 2 台设备部署 `cpz-sensor` 并一次性配置主机 SSH 密钥**：
   ```bash
   CPZ_TARGET=pi@<第2台设备IP> ./scripts/deploy.sh
   # 在 xangi 主机上对第 2 台设备执行一次：
   ssh-copy-id pi@<第2台设备IP>
   ```
3. **从第 2 台设备向 `xangi` 发送一次消息**：主机网桥会自动更新 `~/.config/xangi-cpz-devices.json`（所有设备的最新 IP）与 `~/.config/xangi-cpz-sensor.env`（最近活跃设备）。
4. **指定设备或对比多台设备**：可直接对 `xangi` 说「读取 `cpz-living` 的温度」或「对比所有 CardputerZero 的传感器数据」。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## 许可证

[MIT License](./LICENSE)
