# MyOmen

Linux control centre for the **HP OMEN 15-dh1xxx (board 8746)**: fans, power modes, CPU power limit, 4-zone keyboard and speaker tuning, in one small window and a command line.

[![License: MIT](https://img.shields.io/badge/app-MIT-blue)](LICENSE) [![Driver: GPL-2.0](https://img.shields.io/badge/driver-GPL--2.0-blue)](driver/LICENSE.md) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white) ![PySide6](https://img.shields.io/badge/UI-PySide6-41CD52?logo=qt&logoColor=white)

<img src="docs/screenshot.png" width="380" alt="MyOmen window: temperatures, fan speeds, power modes and keyboard colours">

## Why

On this board the stock `hp-wmi` driver reports 0 RPM on both fans, offers no power modes and has no keyboard colours. I traced each problem through the laptop's own firmware tables, patched the driver, then built the app on top of it.

| | Stock `hp-wmi` | With the patched driver |
|---|---|---|
| Power modes | missing | Cool, Balanced, Performance |
| Fan speed | always 0 | real RPM |
| Keyboard RGB | none | 4 zones |

How each fix works is in [driver/INSTALL.md](driver/INSTALL.md).

## What it does

- **Live readings:** CPU and GPU temperature and power, both fan speeds, battery
- **Cooling:** automatic or maximum fans, and a thermal guard that trims CPU power when it runs hot
- **CPU power limit:** 25, 35 or 45 W
- **Keyboard:** colour presets, a colour per zone, brightness, and a real off
- **Speakers:** a PipeWire limiter and equaliser
- **Sleep:** settings come back after suspend

## Supported hardware

Only board **8746** is tested, on Ubuntu 24.04 and later. Check yours with:

```bash
cat /sys/class/dmi/id/board_name
```

The driver changes apply only when the board is 8746. Other OMEN models are untested.

## Install

```bash
git clone https://github.com/hajhamouddev/myomen-linux
cd myomen-linux
sudo bash driver/install-8746.sh   # patched driver, through DKMS
sudo ./install.sh                  # the app
```

With Secure Boot on, the driver installer asks you to choose a one-time password. Reboot, pick **Enroll MOK** on the blue screen and type it there. The driver can't load before that.

Then, with the charger plugged in, check that everything works: `sudo bash driver/verify-8746.sh`.

## Remove

```bash
sudo ./uninstall.sh                          # the app
sudo bash driver/install-8746.sh --remove    # back to the stock driver
```

## Use

```bash
myomen                             # open the window
myomen --tray                      # start hidden in the panel
myomen status                      # everything the laptop is doing now
myomen power performance
myomen fan max
myomen light --layout ice
```

## Tests

```bash
python3 -m pytest tests
```

Run them on a machine you don't mind changing: with the driver loaded they set the real fans, keyboard colours and CPU limit. `test_lighting_and_audio` also needs a running PipeWire session.

## Licence

The app is [MIT](LICENSE) © 2026 Ahmad Haj Hamoud. The `driver/` folder is [GPL-2.0](driver/LICENSE.md), like the Linux kernel it patches. Icons are from [Lucide](gui/omensense/icons/lucide/LICENSE) (ISC).

Not affiliated with or endorsed by HP. OMEN is a trademark of HP Inc.
