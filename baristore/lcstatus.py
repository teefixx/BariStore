"""Read-only AppNest diagnostics. A process snapshot is never permission to stop an app."""
import plistlib
import re
import struct
import uuid
from urllib.parse import unquote, urlsplit

from . import install, lcapps
from .device import jit, services
from .device.xpc import I64, U64, RemoteXpc

CONTROL = "com.apple.coredevice.fileservice.control"
DATA = "com.apple.coredevice.fileservice.data"
ROOT = "LiveContainer/"
MAX_FILE = 2 << 20


def processes(session):
    conn = session.connect((jit.APP_SERVICE,))
    try:
        x = RemoteXpc.connect(conn)
        x.send({
            "CoreDevice.CoreDeviceDDIProtocolVersion": I64(0),
            "CoreDevice.action": {},
            "CoreDevice.coreDeviceVersion": {"originalComponentsCount": I64(2), "components": [629, 3],
                                             "stringValue": "629.3"},
            "CoreDevice.deviceIdentifier": str(uuid.uuid4()),
            "CoreDevice.featureIdentifier": "com.apple.coredevice.feature.listprocesses",
            "CoreDevice.input": {},
            "CoreDevice.invocationIdentifier": str(uuid.uuid4()),
        }, True)
        rows = x.recv()["CoreDevice.output"]["processTokens"]
        if not isinstance(rows, list) or not rows:
            raise ValueError("empty process list")
        return {p["processIdentifier"]: p for p in rows if isinstance(p, dict)
                and isinstance(p.get("processIdentifier"), int) and p["processIdentifier"] > 0}
    finally:
        conn.close()


class Group:
    """CoreDevice group domain. Only directory listings and bounded plist reads."""
    def __init__(self, session, connection, group):
        self.session = session
        self.x = RemoteXpc.connect(connection)
        self.x.send(dict(Cmd="CreateSession", Domain=U64(2), Identifier=group,
                         Session="", User="mobile"), True)
        self.sid = self.x.recv()["NewSessionID"]
        if not self.sid:
            raise ValueError("no group session")

    def folders(self):
        self.x.send(dict(Cmd="RetrieveDirectoryList", MessageUUID=str(uuid.uuid4()),
                         Path=ROOT + "Applications", SessionID=self.sid), True)
        files = self.x.recv()["FileList"]
        if not isinstance(files, list):
            raise ValueError("unexpected directory reply")
        return [name for name in files if isinstance(name, str) and name.endswith(".app")
                and not name.startswith(".") and name.isprintable() and len(name) <= 255
                and "/" not in name and "\\" not in name]

    def plist(self, path):
        self.x.send(dict(Cmd="RetrieveFile", Path=ROOT + path, SessionID=self.sid), True)
        r = self.x.recv()
        header = struct.pack(">4Q", r["Response"], 0, r["NewFileID"], 0)
        data = self.session.connect((DATA,))
        try:
            data.write_all(b"rwb!FILE" + header)
            size = struct.unpack(">I", data.read_exact(40, 8)[36:])[0]
            if not 0 < size <= MAX_FILE:
                raise ValueError("invalid plist size")
            result = plistlib.loads(data.read_exact(size, 8))
            if not isinstance(result, dict):
                raise ValueError("invalid plist")
            return result
        finally:
            data.close()


def guests(group, folders):
    names, unreadable = {}, 0
    for folder in folders[:256]:
        base = "Applications/" + folder + "/"
        try:
            meta = group.plist(base + "LCAppInfo.plist")
            if not lcapps._shown(meta):
                continue
            keys = [meta.get("LCDataUUID")]
            keys.extend(d.get("folderName") for d in meta.get("LCContainers", []) if isinstance(d, dict))
            name = lcapps._entry(folder, group.plist(base + "Info.plist"), meta)["name"]
            if not name.isprintable():
                continue
            for key in keys:
                if isinstance(key, str) and key:
                    names.setdefault(key, set()).add(name[:80])
        except (TimeoutError, ConnectionError):
            raise
        except Exception:
            unreadable += 1
    return names, unreadable + max(0, len(folders) - 256)


def matches(token, app):
    """Positive evidence only. All three copies may use the same executable name."""
    bid = token.get("bundleIdentifier")
    if bid:
        return bid == app["CFBundleIdentifier"]
    url = token.get("executableURL")
    if isinstance(url, dict):
        url = url.get("relative")
    if not isinstance(url, str) or not app.get("Path"):
        return False
    path = unquote(urlsplit(url).path).removeprefix("/private")
    folder = app["Path"].rstrip("/").removeprefix("/private")
    return bool(folder) and path.rsplit("/", 1)[0] == folder


def occupancy(slot, app, running, locks, names):
    scheme = "livecontainer" + (str(slot) if slot != 1 else "")
    found = []
    for key, record in locks.items():
        if not isinstance(record, dict) or record.get("runningLC") not in (scheme, scheme + ".liveprocess"):
            continue
        token = record.get("auditToken57")
        if not isinstance(token, int) or token <= 0 or token >> 32 not in running:
            continue
        if record["runningLC"] != scheme:
            found.append("Multitasking (unbestätigt)")
            continue
        if not matches(running[token >> 32], app) or locks.get(scheme) != token:
            continue
        choices = names.get(key, set())
        found.append(next(iter(choices)) if len(choices) == 1 else "Gast unbekannt")
    if len(found) == 1:
        return "Hinweis: " + found[0]
    if found:
        return "mehrere Einträge, Belegung unbekannt"
    if any(matches(p, app) for p in running.values()):
        return "Prozess aktiv, Gast unbekannt"
    return "installiert, Belegung unbekannt"


def inspect_group(session, group_id, rows):
    report, locks, names, running = [], {}, {}, {}
    if hasattr(session, "services") and isinstance(session.services, dict):
        for service, label in ((CONTROL, "Dateidienst"), (DATA, "Datentransfer"), (jit.APP_SERVICE, "App-Dienst")):
            if service not in session.services:
                report.append(label + ": nicht angeboten")
    try:
        conn = session.connect((CONTROL,))
        try:
            group = Group(session, conn, group_id)
            report.append("App-Gruppe: OK")
            try:
                locks = group.plist("containerLock.plist")
                report.append("containerLock.plist: OK")
            except Exception as exc:
                report.append("containerLock.plist: nicht lesbar (%s)" % type(exc).__name__)
            try:
                folders = group.folders()
                names, missing = guests(group, folders)
                report.append("Shared Apps: %d Ordner, %d ungeprüft" % (len(folders), missing))
            except Exception as exc:
                report.append("Shared Apps: unbekannt (%s)" % type(exc).__name__)
        finally:
            conn.close()
    except Exception as exc:
        report.append("App-Gruppe: nicht verfügbar (%s)" % type(exc).__name__)
    try:
        running = processes(session)
        mapped = any(p.get("bundleIdentifier") or p.get("executableURL") for p in running.values())
        report.append("Prozessliste: " + ("OK" if mapped else "keine zuordenbaren Prozesse"))
    except Exception as exc:
        report.append("Prozessliste: nicht verfügbar (%s)" % type(exc).__name__)
    for slot, app in sorted(rows, key=lambda r: r[0]):
        report.append("AppNest %d: %s" % (slot, occupancy(slot, app, running, locks, names)))
    return report


def report(session):
    apps = {a["CFBundleIdentifier"]: a for a in services.installed_apps(session) if a.get("CFBundleIdentifier")}
    groups, lines = {}, []
    for entry in install.installed():
        slot = entry.appnest_instance()
        if not slot:
            continue
        if entry.bundle_id not in apps:
            lines.append("AppNest %d: auf Gerät nicht gefunden" % slot)
            continue
        if not re.fullmatch(r"[a-zA-Z0-9]+", entry.team or ""):
            lines.append("AppNest %d: installiert, Team unbekannt" % slot)
            continue
        group = "group.com.kdt.livecontainer." + entry.team
        groups.setdefault(group, []).append((slot, apps[entry.bundle_id]))
    for group, rows in groups.items():
        lines.extend(inspect_group(session, group, rows))
    return "\n".join(lines) or "Keine von BariStore erfasste AppNest-Installation."
