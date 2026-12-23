"""Another device on the Wi-Fi, on 127.0.0.x: an Apple TV that shows a code, or an iPad. It answers who is there (as
mDNSResponder does), pairs, proves who it is and opens the tunnel as the device's RemotePairing service does; what is
behind the tunnel is `installed`, for the fake services of tests/test_devices.py. It counts who connects to it."""

import base64
import json
import socket
import struct
import threading

import helpers
from baristore import crypto
from baristore.device import rppairing, session
from baristore.pairing import host, identity, mdns, tlv8

WIFI = {"iface": "lo", "addr": "127.0.0.1", "mask": "255.255.255.0", "broadcast": "", "ifindex": 1}
MANUAL = "_remotepairing-manual-pairing._tcp.local"


class Device:
    def __init__(self, ip, name, udid, product, version, code=""):
        self.ip, self.name, self.udid, self.code = ip, name, udid, code
        self.properties = {"UniqueDeviceID": udid, "ProductType": product, "OSVersion": version}
        self.identity = identity.HostIdentity.generate()
        self.known = []             # the public keys of the hosts it paired with
        self.installed = {}         # identifier: what installation_proxy says of it
        self.asked = 0              # connections to its pairing service
        self.shown = 0              # codes it has shown
        self.identified = True      # False: it answers as it should, but proves nothing
        self.cut = False            # True: it closes each connection as it comes
        self.refuses = b""          # the error it answers a new pairing with, instead of a code
        self.sockets = []

    def start(self, ip=None):
        """On the network, at `ip` when it has moved."""
        self.ip = ip or self.ip
        self.server = socket.create_server((self.ip, 0))
        self.port = self.server.getsockname()[1]
        self.mdns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.mdns.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.mdns.bind((self.ip, mdns.PORT))
        for run in (self._pairing, self._names):
            threading.Thread(target=run, args=(self.server, self.mdns), daemon=True).start()
        return self

    def stop(self):
        """Off, or gone from the network."""
        helpers.stop(self.server)
        helpers.stop(self.mdns)
        for s in self.sockets:
            s.close()
        self.sockets = []

    def _names(self, _, sock):
        while True:
            try:
                packet, who = sock.recvfrom(9000)
            except OSError:
                return
            for owner, _, _ in mdns.parse(packet)[1] if packet else []:
                for service in (session.SERVICE, *([MANUAL] if self.code else [])):
                    if owner == service or owner.endswith("." + service):
                        answer = mdns.Announcement(service, "aa-%s" % self.identity.identifier, "x.local", [self.ip],
                                                   self.port, [("name", self.name)]).packet(120)
                        try:
                            sock.sendto(answer, who)
                        except OSError:
                            return

    def _pairing(self, server, _):
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            self.asked += 1
            self.sockets.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            if not self.cut:
                self._talk(conn)
        except (OSError, rppairing.VerifyError, host.PairError, EOFError):
            pass                    # the other side left, or typed another code
        finally:
            conn.close()

    # The frames are PairableHost's; what is said is the device's.
    def _talk(self, conn):
        at = host.PairableHost(conn, self.identity, self.name)
        at.recv()
        at.send({"response": {"_1": {"handshake": {"_0": {"peerDeviceInfo": {
            "name": self.name, "udid": self.udid, "identifier": self.identity.identifier,
            "model": self.properties["ProductType"]}}}}}})
        asked = at.recv()["event"]["_0"]["pairingData"]["_0"]
        if asked["kind"] != "verifyManualPairing":
            return              # it was told that pair-verify comes first
        m1 = tlv8.decode(base64.b64decode(asked["data"]))
        private, public = crypto.x25519_pair()
        secret = crypto.x25519_shared(private, m1[tlv8.PUBLIC_KEY])
        key = crypto.hkdf_sha512(secret, b"Pair-Verify-Encrypt-Salt", b"Pair-Verify-Encrypt-Info")
        own = self.identity.identifier.encode()
        signer = self.identity if self.identified else identity.HostIdentity.generate()
        inner = tlv8.encode([(tlv8.IDENTIFIER, own),
                             (tlv8.SIGNATURE, signer.sign(public + own + m1[tlv8.PUBLIC_KEY]))])

        def tlv(*entries):
            at.send({"event": {"_0": {"pairingData": {"_0": {
                "data": base64.b64encode(tlv8.encode(entries)).decode(), "kind": "verifyManualPairing"}}}}})
        tlv((tlv8.STATE, b"\x02"), (tlv8.PUBLIC_KEY, public),
            (tlv8.ENCRYPTED_DATA, crypto.chacha_seal(key, b"\0\0\0\0PV-Msg02", inner)))
        m3 = tlv8.decode(base64.b64decode(at.recv()["event"]["_0"]["pairingData"]["_0"]["data"]))
        said = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PV-Msg03", m3[tlv8.ENCRYPTED_DATA]))
        if not any(crypto.ed25519_valid(k, said[tlv8.SIGNATURE], m1[tlv8.PUBLIC_KEY] + said[tlv8.IDENTIFIER] + public)
                   for k in self.known):
            tlv((tlv8.STATE, b"\x04"), (tlv8.ERROR, b"\x02"))
            return self._pair(at)
        tlv((tlv8.STATE, b"\x04"))
        rppairing.read_exact(conn, int.from_bytes(rppairing.read_exact(conn, 11)[9:], "big"))      # createListener
        tunnel = socket.create_server((self.ip, 0))
        answer = {"response": {"_1": {"createListener": {"port": tunnel.getsockname()[1]}}}}
        server = crypto.hkdf_sha512(secret, b"\0" * 64, b"ServerEncrypt-main")
        body = json.dumps({"message": {"streamEncrypted": {"_0": base64.b64encode(crypto.chacha_seal(
            server, bytes(12), json.dumps(answer).encode())).decode()}}, "originatedBy": "device",
            "sequenceNumber": 3}).encode()
        conn.sendall(b"RPPairing" + struct.pack(">H", len(body)) + body)
        raw, _ = tunnel.accept()
        tunnel.close()
        self.sockets.append(raw)
        head = rppairing.read_exact(raw, 10)
        rppairing.read_exact(raw, int.from_bytes(head[8:], "big"))
        # Which device this is, for the fake of what is behind the tunnel.
        reply = json.dumps({"clientParameters": {"address": "fd00::2", "mtu": 1280}, "serverAddress": "fd00::1",
                            "serverRSDPort": 1}).encode()
        raw.sendall(b"CDTunnel" + struct.pack(">H", len(reply)) + reply)
        while raw.recv(4096):
            pass

    def _pair(self, at):
        """A host it does not know, once that host has said so too: the code, on the same connection."""
        if "pairVerifyFailed" not in at.recv()["event"]["_0"]:
            return
        asked = at.recv()["event"]["_0"]["pairingData"]["_0"]
        if self.refuses:
            return at.send_tlv([(tlv8.STATE, b"\x02"), (tlv8.ERROR, self.refuses)])
        if asked["kind"] == "setupManualPairing" and asked["startNewSession"] and self.code:
            self.shown += 1
            self.known.append(at.pair_setup(self.code).public_key)


class Plain:
    """TLS-PSK is test_device.py's: here its records go as they are (Python before 3.13 has no server for them)."""

    def __init__(self, sock):
        self.sock = sock

    def read(self):
        try:
            data = self.sock.recv(65536)
        except OSError as e:
            raise session.tls_psk.TlsError(str(e)) from e
        if not data:
            raise session.tls_psk.TlsError("the connection closed")
        return data

    def write(self, data):
        try:
            self.sock.sendall(data)
        except OSError as e:
            raise session.tls_psk.TlsError(str(e)) from e
