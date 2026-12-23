"""Installiert Pakete, die pytest-homeassistant-custom-component nicht mitbringt.

Dessen Testhilfen brauchen die Bluetooth-Pakete genau in der Version, die zum
installierten Home Assistant gehört. Übernommen von SkyRC MC3000.
"""

import json
import pathlib
import subprocess
import sys

import homeassistant

base = pathlib.Path(homeassistant.__file__).parent / "components"
reqs: set[str] = set()
for comp in ("bluetooth", "bluetooth_adapters", "usb", "frontend", "http"):
    manifest = json.loads((base / comp / "manifest.json").read_text())
    reqs.update(manifest.get("requirements", []))
print("Installiere:", " ".join(sorted(reqs)))
subprocess.check_call([sys.executable, "-m", "pip", "install", *sorted(reqs)])
