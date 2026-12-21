"""Read CPU package temperature from a local Libre Hardware Monitor feed."""

from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import json
import re


CPU_IDENTIFIERS = {"intelcpu", "amdcpu", "genericcpu", "armcpu"}
PACKAGE_LABELS = {"cpu package", "core (tctl/tdie)", "cpu (tctl/tdie)", "cpu tctl/tdie", "cpu (tdie)"}
TEMPERATURE = re.compile(r"\s*([-+]?\d+(?:[.,]\d+)?)\s*°?\s*([CF])\s*", re.IGNORECASE)
MAX_SENSOR_RESPONSE = 1_000_000


@dataclass(frozen=True)
class CPUReading:
    celsius: float | None
    detail: str


def cpu_package_temperature(tree):
    readings = []
    nodes = [tree]
    while nodes:
        node = nodes.pop()
        if not isinstance(node, dict):
            continue
        children = node.get("Children")
        if isinstance(children, list):
            nodes.extend(children)
        label = node.get("Text")
        identifier = node.get("SensorId")
        if not isinstance(label, str) or label.strip().casefold() not in PACKAGE_LABELS:
            continue
        if not isinstance(identifier, str):
            continue
        parts = identifier.strip("/").lower().split("/")
        if len(parts) < 4 or parts[0] not in CPU_IDENTIFIERS or parts[-2] != "temperature":
            continue
        raw = node.get("RawValue")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = raw
        else:
            match = TEMPERATURE.fullmatch(str(node.get("Value", "")))
            if match is None:
                continue
            value = float(match[1].replace(",", "."))
            if match[2].upper() == "F":
                value = (value - 32) * 5 / 9
        if -40 <= value <= 150:
            readings.append(value)
    return max(readings, default=None)


def read_cpu_temperature():
    for host in ("127.0.0.1:8085", "localhost:8085"):
        connection = HTTPConnection("127.0.0.1", 8085, timeout=0.4)
        try:
            connection.request("GET", "/data.json", headers={"Host": host})
            with connection.getresponse() as response:
                # HTTP.sys can require the Host header to match the configured prefix.
                if response.status in (400, 404) and host.startswith("127.0.0.1"):
                    continue
                if response.status != 200:
                    return CPUReading(None, f"Sensor server HTTP {response.status}")
                body = response.read(MAX_SENSOR_RESPONSE + 1)
                if len(body) > MAX_SENSOR_RESPONSE:
                    return CPUReading(None, "Sensor response too large")
            celsius = cpu_package_temperature(json.loads(body))
            return CPUReading(celsius, "CPU package" if celsius is not None else "CPU package sensor missing")
        except (OSError, HTTPException):
            return CPUReading(None, "Sensor server offline")
        except (ValueError, RecursionError):
            return CPUReading(None, "Invalid sensor response")
        finally:
            connection.close()
