"""Installs a watch app straight onto the paired Apple Watch, as WatchBridge (AdminZachary/WatchBridge, MIT) does. From
the iPhone's copy watchOS refuses a free team's profile (MIInstallerErrorDomain 111, "not allowed to be installed from
this source"). companion_proxy forwards the watch's ports to the iPhone: its lockdown is paired with once (Trust on
the watch), then its streaming_zip_conduit takes the app."""

import base64
import hashlib
import os
import plistlib
import re
import ssl
import struct
import time
import uuid
import zlib

from .. import crypto, der, state
from ..log import line as log
from ..sign import bundle, codesign
from .services import ServiceConn, ServiceError, companion
from .session import OpenError
from .tcp import TcpError

LOCKDOWN_PORT = 62078
ZIP_CONDUIT = "com.apple.streaming_zip_conduit"
CONNECT_SECONDS = 20
TRUST_SECONDS = 120
SILENCE_SECONDS = 180
# The first models (Watch7,x) that run arm64 code, Series 9, Ultra 2 and SE 3, and that run arm64_32, Series 4.
FIRST_ARM64, FIRST_ARM64_32 = 7, 4
# The extra field (times, owner) of every entry, as Xcode's tools send it.
ZIP_EXTRA = bytes.fromhex("55540d0007f3a2ec60f6a2ec60f3a2ec6075780b000104f50100000414000000")


class TooOld(ServiceError):
    """A watch that does not run the code the app has."""


class Tls:
    """TLS as the client over a TcpConn, with the same methods. The watch's certificate is the one it was given when
    it was paired with; as idevice, nothing checks it: the bytes come through the iPhone's own tunnel."""

    def __init__(self, conn, identity):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.load_cert_chain(identity)
        self.conn, self.incoming, self.outgoing = conn, ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.incoming, self.outgoing)
        self._do(self.tls.do_handshake, 30)

    def _do(self, step, timeout):
        while True:
            try:
                out = step()
            except ssl.SSLWantReadError:
                out = None
                wants = True
            else:
                wants = False
            data = self.outgoing.read()
            if data:
                self.conn.write_all(data)
            if not wants:
                return out
            head = self.conn.read_exact(5, timeout)
            self.incoming.write(head + self.conn.read_exact(int.from_bytes(head[3:], "big"), timeout))

    def write_all(self, data):
        for at in range(0, len(data), 16384):
            self._do(lambda: self.tls.write(data[at:at + 16384]), 60)

    def read_exact(self, n, timeout=60):
        out = b""
        while len(out) < n:
            piece = self._do(lambda: self.tls.read(n - len(out)), timeout)
            if not piece:
                raise TcpError("the watch closed the connection")
            out += piece
        return out

    def close(self):
        self.conn.close()


# --- pairing ---------------------------------------------------------------------

def folder():
    """Where the pairing with each watch is kept."""
    return state.path("watches")


def pem(label, body):
    return b"-----BEGIN %s-----\n%s-----END %s-----\n" % (label, base64.encodebytes(body), label)


def certificate(key, public, ca):
    """A certificate of the PKCS#1 key `public`, signed by `key`, with empty names, for ten years."""
    algorithm = der.seq(der.oid("1.2.840.113549.1.1.11"), der.null())
    now = int(time.time())
    constraints = der.seq(der.oid("2.5.29.19"), b"\x01\x01\xff", der.octets(der.seq(b"\x01\x01\xff" if ca else b"")))
    body = der.seq(der.ctx(0, der.integer(2)), der.integer(1), algorithm, der.seq(),
                   der.seq(der.utc_time(now - 86400), der.utc_time(now + 3650 * 86400)), der.seq(),
                   der.seq(der.seq(der.oid("1.2.840.113549.1.1.1"), der.null()), der.bits(public)),
                   der.ctx(3, der.seq(constraints)))
    return pem(b"CERTIFICATE", der.seq(body, algorithm, der.bits(crypto.rsa_sign_sha256(key, body))))


def host_ids(identity):
    """The HostID and SystemBUID that go with a kept identity: made from it, so that one file holds the pairing."""
    return [str(uuid.uuid5(uuid.NAMESPACE_OID, what + hashlib.sha256(identity).hexdigest())).upper()
            for what in ("host", "system")]


def lockdown_value(lockdown, key):
    return lockdown.request({"Label": "BariStore", "Request": "GetValue", "Key": key}).get("Value")


def pair(lockdown, device_key, ask_trust):
    """Pairs with the watch, which asks its wearer to trust (`ask_trust` says so). What to keep: our key and
    certificate, as PEM."""
    lines = device_key.decode().split("-----")
    if len(lines) != 5 or lines[1] != "BEGIN RSA PUBLIC KEY":
        raise ServiceError("the watch's key is of an unknown kind")
    key = crypto.rsa_generate()
    ours = certificate(key, crypto.rsa_public_pkcs1(key), True)
    identity = pem(b"PRIVATE KEY", crypto.rsa_to_der(key)) + ours
    host, system = host_ids(identity)
    record = {"DevicePublicKey": device_key, "DeviceCertificate": certificate(key, base64.b64decode(lines[2]), False),
              "HostCertificate": ours, "RootCertificate": ours, "HostID": host, "SystemBUID": system}
    address = lockdown_value(lockdown, "WiFiAddress")
    if address:
        record["WiFiMACAddress"] = address
    log("watch: asking to be trusted")
    ask_trust()
    end = time.monotonic() + TRUST_SECONDS
    while True:
        error = lockdown.request({"Label": "BariStore", "Request": "Pair", "HostName": "BariStore",
                                  "PairRecord": record, "ProtocolVersion": "2",
                                  "PairingOptions": {"ExtendedPairingErrors": True}}).get("Error")
        if not error:
            log("watch: paired")
            return identity
        if error != "PairingDialogResponsePending" or time.monotonic() > end:
            raise ServiceError("the watch did not pair: %s" % error)
        time.sleep(1)


# --- the connection --------------------------------------------------------------

class Forward:
    """A port of the watch, reached at a port of the iPhone while this is entered."""

    def __init__(self, session, port, service, wifi=False):
        self.session, self.port, self.service, self.wifi = session, port, service, wifi

    def __enter__(self):
        reply = companion(self.session, {"Command": "StartForwardingServicePort", "GizmoRemotePortNumber": self.port,
                                         "IsServiceLowPriority": False, "PreferWifi": self.wifi,
                                         "ForwardedServiceName": self.service})
        self.local = reply.get("CompanionProxyServicePort")
        if not isinstance(self.local, int):
            raise ServiceError("the iPhone did not forward %s: %r" % (self.service, reply.get("Error")))
        return self

    def __exit__(self, *_):
        try:
            companion(self.session, {"Command": "StopForwardingServicePort", "GizmoRemotePortNumber": self.port})
        except (ServiceError, OpenError, OSError) as e:
            log("watch: forwarding not stopped: %s" % e)

    def connect(self):
        """The iPhone may take a moment to listen on the port."""
        end = time.monotonic() + CONNECT_SECONDS
        while True:
            try:
                return self.session.tunnel.stack.connect(self.local)
            except TcpError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.2)


def open_lockdown(forward, ask_trust, oldest):
    """(the watch's lockdown in a session, the file of our identity). Pairs when it was not yet, or no longer is, with
    a watch of the model `oldest` or newer."""
    for again in (False, True):
        lockdown = ServiceConn(forward.connect())
        try:
            device_key = lockdown_value(lockdown, "DevicePublicKey")
            model = re.match(r"Watch(\d+),", str(lockdown_value(lockdown, "ProductType") or ""))
            if model and int(model[1]) < oldest:
                raise TooOld("Watch%s does not run this app: Watch%d or newer" % (model[1], oldest))
            if not isinstance(device_key, bytes):
                raise ServiceError("the watch did not say its key")
            kept = os.path.join(folder(), hashlib.sha256(device_key).hexdigest()[:16] + ".pem")
            if again or not os.path.exists(kept):
                state.write_private(kept, pair(lockdown, device_key, ask_trust))
            with open(kept, "rb") as f:
                host, system = host_ids(f.read())
            reply = lockdown.request({"Label": "BariStore", "Request": "StartSession", "HostID": host,
                                      "SystemBUID": system})
            if reply.get("EnableSessionSSL") is True:
                lockdown.conn = Tls(lockdown.conn, kept)
                return lockdown, kept
            log("watch: no session: %s" % reply.get("Error"))
        except BaseException:
            lockdown.close()
            raise
        lockdown.close()
    raise ServiceError("the watch did not start a session: %s" % reply.get("Error"))


# --- the app ---------------------------------------------------------------------

def entry_header(name, data=b""):
    name = name.encode()
    return struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0xBDEF, 0x52EC, zlib.crc32(data), len(data), len(data),
                       len(name), len(ZIP_EXTRA)) + name + ZIP_EXTRA


def send_app(conn, name, files):
    """Streams the app `name` ("X.app"), `files` its [(path in it, bytes)], and waits until watchOS installed it."""
    conn.send({"InstallOptionsDictionary": {"DisableDeltaTransfer": 1, "IsUserInitiated": 1, "PreferWifi": 1,
                                            "InstallDeltaTypeKey": "InstallDeltaTypeSparseIPAFiles",
                                            "PackageType": "Customer"},
               "InstallTransferredDirectory": 1, "MediaSubdir": "PublicStaging/%s.ipa" % name,
               "UserInitiatedTransfer": 0})
    # The file mode is 0100644 as a signed 16-bit number.
    meta = plistlib.dumps({"StandardDirectoryPerms": 0o40755, "StandardFilePerms": 0o100644 - 65536,
                           "RecordCount": len(files) + 2, "TotalUncompressedBytes": sum(len(d) for _, d in files),
                           "Version": 2})
    raw = conn.conn
    raw.write_all(entry_header("META-INF/"))
    raw.write_all(entry_header("META-INF/com.apple.ZipMetadata.plist", meta) + meta)
    for path, data in files:
        raw.write_all(entry_header("Payload/%s/%s" % (name, path), data) + data)
    raw.write_all(b"PK\x01\x02")
    last = None
    while True:
        reply = conn.recv(SILENCE_SECONDS)
        if reply.get("Status") == "DataComplete":
            return
        step = reply.get("InstallProgressDict")
        if not isinstance(step, dict):
            raise ServiceError("unexpected answer of the watch: %r" % reply)
        if step.get("Error"):
            raise ServiceError("%s: %s" % (step["Error"], step.get("ErrorDescription") or "no description"))
        if step.get("Status") != last:
            last = step.get("Status")
            log("watch: %s" % last)


def watch_apps(ipa):
    """[(the folder's name, [(path in it, bytes)])] of the watch apps in an IPA."""
    apps = {}
    with bundle.archive(ipa) as z:
        for path in sorted(z.namelist()):
            parts = path.split("/", 4)
            if len(parts) == 5 and parts[0] == "Payload" and parts[2] == "Watch" and parts[3].endswith(".app") and \
                    parts[4] and not path.endswith("/"):
                apps.setdefault(parts[3], []).append((parts[4], z.read(path)))
    return list(apps.items())


def oldest_model(files):
    """The first model that runs a watch app: Series 4 where its own program has arm64_32 code, else Series 9."""
    for path, data in files:
        if "/" not in path and codesign.is_macho(data) and (codesign.is_arm64_32(data) or data[:4] == b"\xca\xfe\xba\xbe" and
                                                            any(s[0] == codesign.CPU_ARM64_32 for s in codesign.fat_slices(data))):
            return FIRST_ARM64_32
    return FIRST_ARM64


def install(session, ipa, ask_trust, installing):
    """Installs the watch apps of the signed IPA on the paired Apple Watch. `ask_trust` is called when the watch asks
    its wearer, `installing` once it is connected to."""
    apps = watch_apps(ipa)
    if not apps:
        return
    with Forward(session, LOCKDOWN_PORT, "com.apple.mobile.lockdownd") as forward:
        lockdown, identity = open_lockdown(forward, ask_trust, max(oldest_model(files) for _, files in apps))
        try:
            installing()
            for name, files in apps:
                log("watch: sending an app of %d files" % len(files))
                for left in range(6, -1, -1):
                    try:
                        send_once(session, lockdown, identity, name, files)
                        break
                    except ServiceError as e:
                        # The iPhone may be installing its own copy at the same time.
                        if not left or not ("IXErrorDomain Code=48" in str(e) or "coordinated install" in str(e)):
                            raise
                        log("watch: busy with another install; trying again")
                        time.sleep(2)
                log("watch: installed")
        finally:
            lockdown.close()


def send_once(session, lockdown, identity, name, files):
    service = lockdown.request({"Request": "StartService", "Service": ZIP_CONDUIT})
    if not isinstance(service.get("Port"), int):
        raise ServiceError("the watch did not start its installer: %s" % service.get("Error"))
    with Forward(session, service["Port"], ZIP_CONDUIT, wifi=True) as forward:
        raw = forward.connect()
        try:
            conn = ServiceConn(Tls(raw, identity) if service.get("EnableServiceSSL") else raw)
            send_app(conn, name, files)
        finally:
            raw.close()
