"""Constants for the Davis Vantage Pro2 integration."""

DOMAIN = "vantage_pro2"

CONF_RAIN_COLLECTOR = "rain_collector"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_NAME = "Vantage Pro2"
DEFAULT_PORT = 22222
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 3600

# Rain collector click size, in inches.
RAIN_COLLECTORS = {
    "0.01in": 0.01,
    "0.2mm": 0.2 / 25.4,
    "0.1mm": 0.1 / 25.4,
}
RAIN_COLLECTOR_LABELS = {
    "0.01in": "0.01 in per click (US standard)",
    "0.2mm": "0.2 mm per click (metric)",
    "0.1mm": "0.1 mm per click (metric, high resolution)",
}
DEFAULT_RAIN_COLLECTOR = "0.01in"

# Settings the integration keeps in step with Home Assistant unless overridden.
CONF_AUTO_TIME = "auto_time"
CONF_AUTO_LOCATION = "auto_location"
CONF_DST_MODE = "dst_mode"
