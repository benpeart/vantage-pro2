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
- Console settings can be changed from the device page (see [Console settings](#console-settings)).
- Rain is converted using your rain collector size (0.01 in, 0.2 mm or 0.1 mm per click).
- Unit conversion follows your Home Assistant unit system.

## Installation

Requires Home Assistant 2025.4 or newer (developed and tested on 2026.12).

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

## Console settings

The device page has a **Configuration** section for the console itself.

Two switches, both **on** by default, keep the console in step with Home Assistant:

| Switch | What it keeps right |
|---|---|
| Set clock from Home Assistant | The clock (corrected when more than 30 seconds out, never within 3 minutes of midnight) and the time zone |
| Set location from Home Assistant | Latitude and longitude (the console stores tenths of a degree), and elevation if it is more than 100 ft out and you have no barometer offset |

**Daylight saving time** is *Automatic* by default: in American and European time zones the console switches by itself, elsewhere it follows Home Assistant. Choose *On* or *Off* to hold it.

Setting the clock, UTC offset, latitude, longitude or elevation by hand turns the matching switch off, so your value stays.

Also available: wind direction correction, temperature and humidity corrections, the console's display units and clock and date format, rain collector size, the month the rain year starts, and the backlight.

Changing the elevation recalibrates the barometer; an offset you have set is put back. Settings that erase stored data or can cut off the sensors are deliberately left out: archive interval, the clear commands, transmitter IDs and baud rate.

## Notes

- Not affiliated with or endorsed by Davis Instruments.

## Development

`python -m unittest discover -s tests` runs everything: decoding of recorded packets, a fake console, value checks, and (when Home Assistant is installed, as in CI) the sensor definitions and unit conversion. Set `VANTAGE_HOST` to also test against a real logger.

To check what a real station is reporting:

```
python tests/check_station.py 192.168.1.50 --airports KAAA,KBBB
```

It flags impossible or contradictory readings and, with `--airports` (ICAO codes near the station), compares the last two days with their weather reports. That comparison finds faults the console cannot see itself, such as a wind vane pointing backwards. Add `--since "2026-01-31 18:00"` after a fix to ignore older records. The logger takes one connection at a time, so a busy Home Assistant can make a read fail; run it again.

## License

[MIT](LICENSE)
