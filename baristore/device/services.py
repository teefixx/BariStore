"""Lockdown-style services reached through RSD ("*.shim.remote"): u32 BE
length + XML plist, opened with the RSDCheckin exchange. On top: AFC,
installation_proxy, house_arrest, misagent and lockdown GetValue."""

import os
import plistlib
import struct
import time
import uuid

from ..log import line as log
from .tcp import TcpError

LOCKDOWN = ("com.apple.mobile.lockdown.remote.trusted", "com.apple.mobile.lockdown.remote.untrusted")
AFC = ("com.apple.afc.shim.remote",)
INSTALL = ("com.apple.mobile.installation_proxy.shim.remote",)
HOUSE_ARREST = ("com.apple.mobile.house_arrest.shim.remote",)
MISAGENT = ("com.apple.misagent.shim.remote",)
COMPANION = ("com.apple.companion_proxy.shim.remote",)


class ServiceError(Exception):
    pass


class InstallUnconfirmed(ServiceError):
    """The install was submitted, but its final reply was lost: iOS may still be at it, reading the package, which
    is left where it is (`clear_staging` once that is known)."""


class ServiceConn:
    def __init__(self, conn):
        self.conn = conn

    @classmethod
    def open(cls, session, names):
        s = cls(session.connect(names))
        try:
            s.send({"Label": "BariStore", "ProtocolVersion": "2", "Request": "RSDCheckin"})
            first = s.recv()
            if first.get("Request") != "RSDCheckin":
                raise ServiceError("unexpected RSDCheckin answer: %r" % first)
            second = s.recv()
            if "Error" in second:
                raise ServiceError("the device refused %s: %r" % (names[0], second["Error"]))
            if second.get("Request") != "StartService":
                raise ServiceError("unexpected StartService answer: %r" % second)
        except BaseException:
            s.close()
            raise
        return s

    def close(self):
        self.conn.close()

    def send(self, value):
        body = plistlib.dumps(value, fmt=plistlib.FMT_XML)
        self.conn.write_all(struct.pack(">I", len(body)) + body)

    def recv(self, timeout=60):
        n = struct.unpack(">I", self.conn.read_exact(4, timeout))[0]
        if n == 0 or n > 64 << 20:
            raise ServiceError("bad plist length %d" % n)
        try:
            d = plistlib.loads(self.conn.read_exact(n, timeout))
        except plistlib.InvalidFileException as e:
            raise ServiceError(str(e)) from e
        if not isinstance(d, dict):
            raise ServiceError("service answered with a non-dictionary")
        return d

    def request(self, value):
        self.send(value)
        return self.recv()


# --- lockdown ------------------------------------------------------------------

def lockdown_value(session, key, **domain):
    """A value lockdown keeps under `key` (`Domain`: which of them), None when it does not say."""
    s = ServiceConn.open(session, LOCKDOWN)
    try:
        return s.request({"Label": "BariStore", "Request": "GetValue", "Key": key, **domain}).get("Value")
    finally:
        s.close()


def developer_mode(session):
    """True/False for Developer Mode, None when the device does not say."""
    v = lockdown_value(session, "DeveloperModeStatus", Domain="com.apple.security.mac.amfi")
    return v if isinstance(v, bool) else None


# --- companion_proxy -------------------------------------------------------------

def companion(session, request):
    """companion_proxy's answer. It answers one request on a connection and closes it (1.6.8-alpha.2, on device)."""
    s = ServiceConn.open(session, COMPANION)
    try:
        return s.request(request)
    finally:
        s.close()


def paired_watches(session):
    """The UDIDs of the Apple Watches paired with this iPhone."""
    reply = companion(session, {"Command": "GetDeviceRegistry"})
    udids = reply.get("PairedDevicesArray")
    if isinstance(udids, list):
        return [u for u in udids if isinstance(u, str) and u]
    if reply.get("Error") == "NoPairedWatches":
        return []
    raise ServiceError("the device did not list its watches: %r" % (reply.get("Error"),))


# --- AFC -----------------------------------------------------------------------

AFC_MAGIC = b"CFA6LPAA"
OP_STATUS, OP_DATA, OP_READ_DIR, OP_REMOVE, OP_MKDIR = 0x01, 0x02, 0x03, 0x08, 0x09
OP_OPEN, OP_OPEN_RESULT, OP_READ, OP_WRITE, OP_SEEK, OP_CLOSE = 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x14
READ, READ_WRITE, WRITE_TRUNCATE = 1, 2, 3


class Afc:
    def __init__(self, service):
        self.s, self.packet = service, 0

    @classmethod
    def open(cls, session):
        return cls(ServiceConn.open(session, AFC))

    def close(self):
        self.s.close()

    def _op(self, op, header_payload, data=b""):
        this = 40 + len(header_payload)
        self.s.conn.write_all(AFC_MAGIC + struct.pack("<QQQQ", this + len(data), this, self.packet, op)
                              + header_payload + data)
        self.packet += 1
        head = self.s.conn.read_exact(40)
        if head[:8] != AFC_MAGIC:
            raise ServiceError("bad AFC reply")
        entire, _, _, rop = struct.unpack_from("<QQQQ", head, 8)
        if not 40 <= entire <= 64 << 20:
            raise ServiceError("bad AFC length %d" % entire)
        body = self.s.conn.read_exact(entire - 40) if entire > 40 else b""
        if rop == OP_STATUS:
            code = struct.unpack_from("<Q", body)[0] if len(body) >= 8 else 0
            if code:
                raise ServiceError("AFC error %d (operation 0x%X)" % (code, op))
            return b""
        if rop in (OP_DATA, OP_OPEN_RESULT):
            return body
        raise ServiceError("unexpected AFC reply 0x%X" % rop)

    @staticmethod
    def _path(p):
        return p.encode() + b"\0"

    def mkdir(self, path):
        self._op(OP_MKDIR, self._path(path))

    def read_dir(self, path):
        """The names in a folder, without . and .."""
        body = self._op(OP_READ_DIR, self._path(path))
        return [n for n in body.decode("utf-8", "replace").split("\0") if n and n not in (".", "..")]

    def remove(self, path):
        self._op(OP_REMOVE, self._path(path))

    def _fopen(self, path, mode):
        body = self._op(OP_OPEN, struct.pack("<Q", mode) + self._path(path))
        if len(body) < 8:
            raise ServiceError("AFC open without handle")
        return struct.unpack_from("<Q", body)[0]

    def _fclose(self, handle):
        self._op(OP_CLOSE, struct.pack("<Q", handle))

    def _seek(self, handle, at):
        """`at` bytes from the file's start (whence 0)."""
        if at:
            self._op(OP_SEEK, struct.pack("<QQq", handle, 0, at))

    def write_file(self, path, f, total, progress=lambda done, total: None, at=None):
        """Writes `total` bytes from the file object `f` to `path`, 1 MiB per
        write, as libimobiledevice's afcclient and idevice use (each write is
        a round trip to the device). `at`: into the file as it is, from there."""
        handle = self._fopen(path, WRITE_TRUNCATE if at is None else READ_WRITE)
        sent = 0
        try:
            self._seek(handle, at)
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self._op(OP_WRITE, struct.pack("<Q", handle), chunk)
                sent += len(chunk)
                progress(sent, total)
        except BaseException:
            try:
                self._fclose(handle)
            except Exception:
                pass
            raise
        self._fclose(handle)

    def read_file(self, path, limit, at=0):
        """At most `limit` bytes of `path`, from `at` on."""
        handle = self._fopen(path, READ)
        out = bytearray()
        try:
            self._seek(handle, at)
            while len(out) < limit:
                block = self._op(OP_READ, struct.pack("<QQ", handle, min(256 * 1024, limit - len(out))))
                if not block:
                    break
                out += block
        finally:
            try:
                self._fclose(handle)
            except Exception:
                pass
        return bytes(out)


# --- installation_proxy -----------------------------------------------------------

STAGING = "/PublicStaging"


def clear_staging(session):
    """Deletes the packages BariStore left in the device's staging folder: the one just installed, and those of an
    install a-Shell was closed in the middle of, which took their whole size for good."""
    try:
        afc = Afc.open(session)
        try:
            for name in afc.read_dir(STAGING):
                if name.startswith("baristore-") and name.endswith(".ipa"):
                    afc.remove(STAGING + "/" + name)
        finally:
            afc.close()
    except Exception as e:
        log("install: staging folder not cleared: %s" % e)


def install(session, ipa, progress, licence=None):
    """Uploads the IPA at `ipa` (read from the file a piece at a time) to
    /PublicStaging and installs it as a developer package; with `licence` as
    the App Store's app it is (install.store_licence)."""
    clear_staging(session)
    remote = STAGING + "/baristore-%s.ipa" % uuid.uuid4().hex[:12]
    started = time.monotonic()
    size = os.path.getsize(ipa)
    afc = Afc.open(session)
    try:
        try:
            afc.mkdir(STAGING)
        except ServiceError:
            pass
        def sent(done, total):
            if done >= total:
                progress("Preparing", None)
            else:
                progress("Sending", done * 100 // total)

        with open(ipa, "rb") as f:
            afc.write_file(remote, f, size, sent)
    finally:
        afc.close()
    secs = max(time.monotonic() - started, 0.001)
    log("install: sent %d MB in %.1f s (%.1f MB/s)" % (size // 1000000, secs, size / 1e6 / secs))
    unconfirmed = False
    try:
        s = ServiceConn.open(session, INSTALL)
        try:
            s.send({"Command": "Install", "ClientOptions": {"PackageType": "Developer"} if licence is None else licence,
                    "PackagePath": remote})
            progress("Installing", None)
            highest, phase = 0, ""
            last_status = ""
            log("install: sent the install request to iOS; waiting for a reply")
            while True:
                try:
                    reply = s.recv(timeout=300)
                except (TcpError, TimeoutError) as e:
                    unconfirmed = True
                    log("install: lost installation_proxy reply after %.1f s: %s" % (time.monotonic() - started, e))
                    raise InstallUnconfirmed("Could not confirm installation. Check the device before retrying.") from e
                if "Error" in reply:
                    raise ServiceError("install failed: %s %s" % (reply.get("Error") or "error",
                                                                   reply.get("ErrorDescription") or ""))
                status = reply.get("Status") or ""
                if status != last_status and isinstance(status, str) and status.isascii() and status.isalpha():
                    log("install: iOS %s after %.1f s" % (status[:64], time.monotonic() - started))
                    last_status = status
                if status == "Complete":
                    if highest < 100:
                        progress("Finishing", None)
                    return
                # iOS may omit the percentage, repeat it or restart it at a
                # new substep. Never turn an absent measurement into zero.
                pct = reply.get("PercentComplete")
                previous = highest
                if type(pct) is int and highest < pct <= 100:
                    highest = pct
                if highest == 100:
                    if previous < 100:
                        progress("Finishing", None)
                    continue
                stage = {"ExtractingPackage": "Extracting", "InspectingPackage": "Verifying",
                         "VerifyingApplication": "Verifying", "VerifyingPackage": "Verifying",
                         "InstallingApplication": "Installing", "RegisteringApplication": "Registering",
                         "PostflightingApplication": "Registering"}.get(status, phase)
                if stage != phase or highest != previous:
                    phase = stage
                    progress(phase or "Installing", highest or None)
        finally:
            s.close()
    finally:
        if not unconfirmed:
            clear_staging(session)


def uninstall(session, bundle_id):
    s = ServiceConn.open(session, INSTALL)
    try:
        s.send({"Command": "Uninstall", "ApplicationIdentifier": bundle_id})
        while True:
            reply = s.recv(timeout=120)
            if "Error" in reply:
                raise ServiceError("uninstall failed: %r" % reply["Error"])
            if reply.get("Status") == "Complete":
                return
    finally:
        s.close()


def install_profile(session, profile):
    """Installs a provisioning profile (misagent, as idevice's MIT client and
    AltServer/SideStore's refresh use it): an installed app signed with a
    certificate the profile lists runs until the new profile expires."""
    s = ServiceConn.open(session, MISAGENT)
    try:
        reply = s.request({"MessageType": "Install", "Profile": profile, "ProfileType": "Provisioning"})
    finally:
        s.close()
    status = reply.get("Status")
    if status != 0:
        raise ServiceError("the device refused the profile (status %r)" % (status,))


def remove_profile(session, ident):
    """Removes the provisioning profile whose UUID is `ident`."""
    s = ServiceConn.open(session, MISAGENT)
    try:
        reply = s.request({"MessageType": "Remove", "ProfileID": ident, "ProfileType": "Provisioning"})
    finally:
        s.close()
    if reply.get("Status") != 0:
        raise ServiceError("the device kept the profile (status %r)" % (reply.get("Status"),))


def installed_profiles(session):
    """Every provisioning profile on the device, whoever installed it."""
    s = ServiceConn.open(session, MISAGENT)
    try:
        reply = s.request({"MessageType": "CopyAll", "ProfileType": "Provisioning"})
    finally:
        s.close()
    if reply.get("Status") != 0 or not isinstance(reply.get("Payload"), list):
        raise ServiceError("the device did not list its profiles (status %r)" % (reply.get("Status"),))
    return [p for p in reply["Payload"] if isinstance(p, bytes)]


def installed_apps(session, *more):
    """User apps: bundle id, names, version, signer, and the keys of Info.plist `more` names."""
    s = ServiceConn.open(session, INSTALL)
    try:
        s.send({"Command": "Browse", "ClientOptions": {"ApplicationType": "User", "ReturnAttributes": [
            "CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName", "CFBundleShortVersionString",
            "CFBundleVersion", "SignerIdentity", "ProfileValidated", "Path", *more]}})
        apps = []
        while True:
            reply = s.recv()
            listed = reply.get("CurrentList")
            if isinstance(listed, list):
                apps += [a for a in listed if isinstance(a, dict)]
            if "Error" in reply:
                raise ServiceError("listing apps failed: %r" % reply["Error"])
            if reply.get("Status") == "Complete":
                return apps
    finally:
        s.close()


# --- house_arrest ------------------------------------------------------------------

def app_container(session, bundle_id, documents_only):
    """AFC rooted in an app's container (VendContainer) or Documents (VendDocuments)."""
    s = ServiceConn.open(session, HOUSE_ARREST)
    try:
        reply = s.request({"Command": "VendDocuments" if documents_only else "VendContainer",
                           "Identifier": bundle_id})
        if "Error" in reply:
            raise ServiceError("cannot open the container of %s: %r" % (bundle_id, reply["Error"]))
    except BaseException:
        s.close()
        raise
    return Afc(s)
