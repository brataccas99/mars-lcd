"""Read CPU package temperature from a local Libre Hardware Monitor feed."""

from http.client import HTTPConnection, HTTPException
import json
import re


CPU_IDENTIFIERS = {"intelcpu", "amdcpu", "genericcpu", "armcpu"}
PACKAGE_LABELS = {"cpu package", "core (tctl/tdie)", "cpu (tctl/tdie)", "cpu tctl/tdie", "cpu (tdie)"}
TEMPERATURE = re.compile(r"\s*([-+]?\d+(?:[.,]\d+)?)\s*°?\s*([CF])\s*", re.IGNORECASE)
MAX_SENSOR_RESPONSE = 1_000_000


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
    connection = HTTPConnection("127.0.0.1", 8085, timeout=0.4)
    try:
        connection.request("GET", "/data.json", headers={"Host": "localhost:8085"})
        with connection.getresponse() as response:
            if response.status != 200:
                return None
            body = response.read(MAX_SENSOR_RESPONSE + 1)
            if len(body) > MAX_SENSOR_RESPONSE:
                return None
        return cpu_package_temperature(json.loads(body))
    except (OSError, HTTPException, ValueError, UnicodeError, RecursionError):
        return None
    finally:
        connection.close()
