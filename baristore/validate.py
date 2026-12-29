"""Checks shared by install.sh and the in-app updater. Never import the staged package."""

import json
import os
import re

REQUIRED = """
certs/AppleRootCA.cer certs/AppleRootCAG3.cer certs/AppleWWDRCAG2.cer certs/AppleWWDRCAG3.cer
certs/AppleWWDRCAG4.cer certs/AppleWWDRCAG5.cer certs/AppleWWDRCAG6.cer
__init__.py accounts.py app.py apple/__init__.py apple/anisette.py apple/gsa.py apple/portal.py ashell.py awake.py bridge.py
changes.json command.py crypto.py der.py device/__init__.py device/jit.py device/jsjit.py device/mounter.py device/rppairing.py
device/services.py device/session.py device/tcp.py device/tls_psk.py device/watch.py device/xpc.py doctor.py enterprise.py
held.py home.py http.py icon.png icons.py install.py lang/ar.json lang/es.json lang/fr.json lang/it.json lang/ja.json lang/nl.json
lang/pt.json lang/ru.json lang/tr.json lang/vi.json lang/zh-Hant.json lang/zh.json launcher.py lcapps.py links.py log.py
logo.png main.py page/base.css page/boot.js page/core.js page/dialogs.js page/index.html page/links.js
page/mine.js page/nav.js page/options.js page/screens.css page/setup.js page/sources.js page/store.js
pairing/__init__.py pairing/announcer.py pairing/flow.py pairing/host.py pairing/identity.py pairing/mdns.py
pairing/netinfo.py pairing/opack.py pairing/siphash.py pairing/tlv8.py pairing/ways.py png.py sign/__init__.py
sign/bundle.py sign/codesign.py sign/p12.py sign/zipwriter.py srp.py state.py store.py texts.py
devices.py modules.py package.py programs.py page/modules.js update.py web.py validate.py
""".split()


def check(package):
    for name in REQUIRED:
        path = os.path.join(package, name)
        if not os.path.isfile(path) or (not name.endswith("__init__.py") and not os.path.getsize(path)):
            raise ValueError("Missing file: " + name)
    for root, _, names in os.walk(package):
        for name in names:
            if not name.endswith((".py", ".json")):
                continue
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                if name.endswith(".py"):
                    compile(f.read(), path, "exec", dont_inherit=True)
                elif not isinstance(json.load(f), dict):
                    raise ValueError("Invalid catalog: " + name)
    with open(os.path.join(package, "__init__.py"), encoding="utf-8") as f:
        if not re.search(r'^VERSION = "[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z]+\.[0-9]+)?"', f.read(), re.M):
            raise ValueError("Missing version")
    with open(os.path.join(package, "page", "index.html"), encoding="utf-8") as f:
        page = f.read()
    for name in REQUIRED:
        if name.endswith((".js", ".css")) and name not in page:
            raise ValueError("Missing page reference: " + name)


if __name__ == "__main__":
    check(os.path.dirname(os.path.abspath(__file__)))
