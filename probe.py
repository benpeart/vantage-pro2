"""Probe a Davis Vantage Pro2 via WeatherLink IP (TCP 22222) using the Davis serial protocol.

Usage: python probe.py <host> [port]
Read-only: only sends wake-up, TEST, VER, NVER, RECEIVERS, LOOP and LOOP2. Never writes config.
"""
import socket
import struct
import sys

ACK = b"\x06"


def crc16(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def recv_n(s, n, timeout=3.0):
    s.settimeout(timeout)
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def wake(s):
    for _ in range(3):
        s.sendall(b"\n")
        try:
            r = recv_n(s, 2, 1.5)
        except socket.timeout:
            continue
        if r == b"\n\r":
            return True
    return False


def line_cmd(s, cmd):
    s.sendall(cmd.encode() + b"\n")
    s.settimeout(2)
    try:
        return s.recv(256)
    except socket.timeout:
        return b""


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def i16(b, o):
    return struct.unpack_from("<h", b, o)[0]


def decode_loop1(p):
    return {
        "bar_trend": struct.unpack_from("<b", p, 3)[0],
        "packet_type": p[4],
        "next_record": u16(p, 5),
        "barometer_inHg": u16(p, 7) / 1000,
        "inside_temp_F": i16(p, 9) / 10,
        "inside_humidity": p[11],
        "outside_temp_F": i16(p, 12) / 10,
        "wind_speed_mph": p[14],
        "wind_avg_10min_mph": p[15],
        "wind_dir_deg": u16(p, 16),
        "outside_humidity": p[33],
        "rain_rate_clicks_hr": u16(p, 41),
        "uv_index": None if p[43] == 255 else p[43] / 10,
        "solar_w_m2": None if u16(p, 44) == 32767 else u16(p, 44),
        "storm_rain_clicks": u16(p, 46),
        "day_rain_clicks": u16(p, 50),
        "month_rain_clicks": u16(p, 52),
        "year_rain_clicks": u16(p, 54),
        "battery_volts": u16(p, 87) * 300 / 512 / 100,
        "forecast_icon": p[89],
        "forecast_rule": p[90],
        "sunrise_hhmm": u16(p, 91),
        "sunset_hhmm": u16(p, 93),
    }


def decode_loop2(p):
    def tf(o):
        v = i16(p, o)
        return None if v in (32767, 255) else v
    return {
        "barometer_inHg": u16(p, 7) / 1000,
        "wind_avg_10min_mph": u16(p, 18) / 10,
        "wind_avg_2min_mph": u16(p, 20) / 10,
        "wind_gust_10min_mph": u16(p, 22) / 10,
        "wind_gust_dir_deg": u16(p, 24),
        "dew_point_F": tf(30),
        "heat_index_F": tf(35),
        "wind_chill_F": tf(37),
        "thsw_F": tf(39),
        "rain_15min_clicks": u16(p, 52),
        "rain_1h_clicks": u16(p, 54),
        "day_et_in": u16(p, 56) / 1000,
        "rain_24h_clicks": u16(p, 58),
        "baro_reduction_method": p[60],  # 0 user offset, 1 altimeter, 2 NOAA
        "baro_user_offset_inHg": i16(p, 61) / 1000,
        "baro_cal_offset_inHg": i16(p, 63) / 1000,
        "baro_raw_inHg": u16(p, 65) / 1000,
        "abs_pressure_inHg": u16(p, 67) / 1000,
        "altimeter_inHg": u16(p, 69) / 1000,
    }


def main():
    host = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 22222
    with socket.create_connection((host, port), timeout=5) as s:
        print("connected", host, port)
        print("wake:", wake(s))
        for c in ("TEST", "VER", "NVER", "RECEIVERS"):
            print(c, "->", line_cmd(s, c))
        for c in ("LOOP 1", "LPS 2 1"):
            s.sendall(c.encode() + b"\n")
            ack = recv_n(s, 1)
            pkt = recv_n(s, 99)
            print(c, "ack:", ack == ACK, "len:", len(pkt), "crc_ok:", crc16(pkt) == 0)
            print("raw:", pkt.hex())
            if c == "LOOP 1" and len(pkt) == 99:
                for k, v in decode_loop1(pkt).items():
                    print(f"  {k}: {v}")
            if c.startswith("LPS") and len(pkt) == 99:
                for k, v in decode_loop2(pkt).items():
                    print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
