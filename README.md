# Davis Vantage Pro2 for Home Assistant

Reads a Davis Vantage Pro2 / Pro2 Plus weather station **locally** through a WeatherLink IP data logger
(model 6555 or similar). No cloud account, no WeatherLink subscription.

It speaks the console's documented serial protocol over TCP (port 22222) and is strictly read-only: it
never changes console settings or stored records.

![The Vantage Pro2 device page and its sensors](docs/images/device-sensors.png)

The sensors work with any dashboard. For example, a dashboard built from this integration's entities:

![Current conditions and wind/rain tiles](docs/images/dashboard-now.png)

![History charts for one day: temperature, wind and pressure](docs/images/dashboard-history.png)

## Features

- Current conditions: outside and inside temperature and humidity, dew point, heat index, wind chill, THSW,
  wind speed / direction / gusts, rain rate and accumulations, storm start date, barometric pressure and
  trend, UV, solar radiation, evapotranspiration, forecast, sunrise / sunset, battery status.
- Highs and lows kept by the console, for today (with the time they happened), this month and this year.
- A "console alarm" sensor that lists whichever console alarms are active.
- Averages from the latest archive record, including the prevailing wind direction.
- Radio reception statistics, barometer calibration and console settings (diagnostic entities).
- Everything a Vantage station can carry is supported: up to 7 extra temperature and humidity stations,
  4 soil temperature and moisture, 4 leaf temperature and wetness, UV and solar sensors. Their entities
  are created only when the console reports them, so you only see what your station has.
  Evapotranspiration needs the solar sensor.
- Month and year highs and lows, location and other technical values are disabled by default; enable the
  ones you want on the device page.
- Rain is converted using your rain collector size (0.01 in, 0.2 mm or 0.1 mm per click).
- Unit conversion follows your Home Assistant unit system.

## Installation

Requires Home Assistant 2025.2 or newer (developed and tested on 2026.12).

HACS: add this repository as a custom repository (category **Integration**), install, restart.
Manual: copy `custom_components/vantage_pro2` to your `config/custom_components/` and restart.

## Setup

Settings, Devices & services, Add integration, **Davis Vantage Pro2**, then enter:

| Setting | Meaning |
|---|---|
| Name | Used for the device name (give each station its own name if you have several) |
| Host / Port | The logger's IP address and TCP port (22222 for WeatherLink IP). Any serial-to-network bridge that passes the console's serial protocol also works |
| Rain collector | Bucket size: 0.01 in (US), 0.2 mm or 0.1 mm (metric). Converts the console's tip counts to rainfall |
| Update interval | Seconds between reads (default 30, minimum 10) |

The setup is checked against the console before it is saved.

**Changing things later**
- **Configure** (gear icon): rain collector and update interval.
- **Reconfigure** (three-dot menu): new IP address or port, keeping all entities and history.
- **Download diagnostics**: includes the latest readings; the host address is redacted.

The logger accepts only one connection at a time, so close the WeatherLink app while Home Assistant is polling.
The Vantage Vue uses the same console protocol and should work, but only a Pro2 has been tested.

To publish the data to Weather Underground, pair it with the companion
**Weather Underground PWS Uploader** integration.

## Notes

- Not affiliated with or endorsed by Davis Instruments.

## Development

`python tests/test_protocol.py` runs the protocol tests (recorded packets, CRC, decoding). Pass a logger IP, e.g. `python tests/test_protocol.py 192.168.1.50`, to also test against a real logger.

## License

[MIT](LICENSE)
