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


class ReplyError(Exception):
    """Safe to display: no device-supplied strings, file names or identifiers."""


def reason(exc):
    return str(exc) if isinstance(exc, ReplyError) else type(exc).__name__


def check_reply(reply, *fields):
    if not isinstance(reply, dict):
        raise ReplyError("Antwortformat unbekannt")
    error = reply.get("EncodedError", reply.get("Error"))
    if error is not None:
        details = error if isinstance(error, dict) else {}
        code = next((details[k] for k in ("NSCode", "code", "Code", "ErrorCode")
                     if isinstance(details.get(k), int)), None)
        domain = details.get("NSDomain") or details.get("domain") or details.get("Domain")
        desc = str(reply.get("LocalizedDescription") or details.get("NSLocalizedDescription") or error).lower()
        label = "iOS-Fehler"
        if (domain == "NSPOSIXErrorDomain" and code in (1, 13)) or any(
                t in desc for t in ("permission", "denied", "not permitted", "berechtigung", "verweigert")):
            label = "Zugriff verweigert"
        elif (domain == "NSPOSIXErrorDomain" and code == 2) or any(
                t in desc for t in ("no such file", "not found", "doesn’t exist", "nicht gefunden")):
            label = "nicht gefunden"
        if domain in ("NSPOSIXErrorDomain", "NSCocoaErrorDomain", "com.apple.dt.remoteservices.error"):
            label += " " + domain
        raise ReplyError(label + (" %d" % code if code is not None else ""))
    missing = [k for k in fields if k not in reply]
    if missing:
        status = reply.get("Response")
        raise ReplyError("fehlt: " + ", ".join(missing) +
                         ("; Response=%d" % status if isinstance(status, int) else ""))
    return reply


class Group:
    """CoreDevice group domain. Only directory listings and bounded plist reads."""
    def __init__(self, session, connection, group):
        self.session = session
        self.x = RemoteXpc.connect(connection)
        self.mid = 1
        self.sid = self.request("CreateSession", ("NewSessionID",), Domain=U64(2), Identifier=group,
                                Session="", User="mobile")["NewSessionID"]
        if not self.sid:
            raise ReplyError("keine Sitzungs-ID")

    def request(self, command, fields, **args):
        if command != "CreateSession":
            args["SessionID"] = self.sid
        self.x.send(dict(Cmd=command, **args), True, message_id=self.mid)
        self.mid += 2
        return check_reply(self.x.recv(), *fields)

    def listing(self, path):
        files = self.request("RetrieveDirectoryList", ("FileList",), MessageUUID=str(uuid.uuid4()),
                             Path=path)["FileList"]
        if not isinstance(files, list):
            raise ReplyError("ungültige Ordnerliste")
        return files

    def folders(self):
        files = self.listing(ROOT + "Applications")
        return [name for name in files if isinstance(name, str) and name.endswith(".app")
                and not name.startswith(".") and name.isprintable() and len(name) <= 255
                and "/" not in name and "\\" not in name]

    def read_small(self, path):
        # Older devices may lack RetrieveFile. Open existing files read-only.
        def op(name, fields=(), **kw):
            return self.request("FileSystemOperation", fields, OperationType=name, **kw)
        fd = op("OpenFile", ("FileDescriptor",), Path=path, Flags=I64(0), Mode=U64(0))["FileDescriptor"]
        buf = bytearray()
        try:
            while len(buf) <= MAX_FILE:
                part = op("ReadFile", ("FileData",), FileDescriptor=I64(fd), Offset=U64(len(buf)),
                          Length=I64(min(65536, MAX_FILE+1-len(buf))))["FileData"]
                if not isinstance(part, bytes):
                    raise ReplyError("ungültige Dateidaten")
                if not part:
                    return bytes(buf)
                buf.extend(part)
            raise ReplyError("Datei zu groß")
        finally:
            op("CloseFile", FileDescriptor=I64(fd))

    def plist(self, path):
        try:
            r = self.request("RetrieveFile", ("Response", "NewFileID"), Path=ROOT + path)
        except ReplyError as first:
            if str(first).startswith(("Zugriff verweigert", "nicht gefunden")):
                raise
            try:
                raw = self.read_small(ROOT + path)
            except ReplyError as second:
                raise ReplyError("%s / Lesen: %s" % (first, second)) from second
        else:
            raw = self.transfer(r)
        result = plistlib.loads(raw)
        if not isinstance(result, dict):
            raise ReplyError("ungültige plist")
        return result

    def transfer(self, r):
        header = struct.pack(">4Q", r["Response"], 0, r["NewFileID"], 0)
        data = self.session.connect((DATA,))
        try:
            data.write_all(b"rwb!FILE" + header)
            size = struct.unpack(">I", data.read_exact(40, 8)[36:])[0]
            if not 0 < size <= MAX_FILE:
                raise ValueError("invalid plist size")
            return data.read_exact(size, 8)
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
            report.append("App-Gruppe: Sitzung geöffnet")
            try:
                locks = group.plist("containerLock.plist")
                report.append("containerLock.plist: OK")
            except Exception as exc:
                report.append("containerLock.plist: nicht lesbar (%s)" % reason(exc))
            try:
                folders = group.folders()
                names, missing = guests(group, folders)
                report.append("Shared Apps: %d Ordner, %d ungeprüft" % (len(folders), missing))
            except Exception as exc:
                report.append("Shared Apps: unbekannt (%s)" % reason(exc))
                # Distinguish an inaccessible domain from an absent subdirectory.
                for path, expected, label in [(".", "LiveContainer", "Gruppenverzeichnis"),
                                              ("LiveContainer", "Applications", "LiveContainer")]:
                    try:
                        items = group.listing(path)
                    except Exception as err:
                        report.append("%s: %s" % (label, reason(err)))
                        break
                    report.append("%s: lesbar, %s %s" % (label, expected,
                                  "vorhanden" if expected in items else "nicht gelistet"))
                    if expected not in items:
                        break
        finally:
            conn.close()
    except Exception as exc:
        report.append("App-Gruppe: nicht verfügbar (%s)" % reason(exc))
    try:
        running = processes(session)
        mapped = any(p.get("bundleIdentifier") or p.get("executableURL") for p in running.values())
        report.append("Prozessliste: " + ("OK" if mapped else "keine zuordenbaren Prozesse"))
    except Exception as exc:
        report.append("Prozessliste: nicht verfügbar (%s)" % reason(exc))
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
        granted = entry.profile_groups.get(entry.bundle_id)
        if isinstance(granted, list) and group not in granted:
            side = "group.com.SideStore.SideStore." + entry.team
            if side in granted and entry.kind == install.LIVECONTAINER_SIDESTORE:
                group = side
            else:
                lines.append("AppNest %d: erwartete Gruppe fehlt im gespeicherten Profil" % slot)
        groups.setdefault(group, []).append((slot, apps[entry.bundle_id]))
    for group, rows in groups.items():
        lines.extend(inspect_group(session, group, rows))
    return "\n".join(lines) or "Keine von BariStore erfasste AppNest-Installation."
