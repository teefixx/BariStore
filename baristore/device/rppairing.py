"""RemotePairing client: pair-verify with our saved record, then ask the
device for a TCP tunnel listener. Message shapes and key derivation follow
jkcoxson/idevice (wire version 19, one sequence counter for plain and
encrypted messages, the X25519 secret as TLS-PSK)."""

import base64
import json
import socket

from .. import crypto, srp
from ..log import line as log
from ..pairing import opack, tlv8
from ..pairing.identity import MODEL, HostIdentity, PairingRecord, Peer

WIRE_VERSION = 19
AUTHENTICATION = b"\x02"        # the TLV error of a wrong code (3: wait, 5: too many tries, 6: unavailable, 7: busy)


class NotPaired(Exception):
    """The device no longer knows this host: pair again."""


class VerifyError(Exception):
    pass


class WrongPin(VerifyError):
    """The code typed is not the one the device shows."""


class Stranger(VerifyError):
    """What answered did not prove that it is the paired device: it is told nothing more."""


class Refused(VerifyError):
    """Nothing listens on the RemotePairing service's port any more."""


def frame(envelope):
    body = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode()
    return b"RPPairing" + len(body).to_bytes(2, "big") + body


def handshake():
    """The handshake a host opens with."""
    return {"request": {"_0": {"handshake": {"_0": {
        "hostOptions": {"attemptPairVerify": True}, "wireProtocolVersion": WIRE_VERSION}}}}}


def answers_handshake(reply):
    """Whether `reply` is the device's answer to the handshake (not a host's
    request: our own, come back)."""
    return isinstance(_at(reply, "message", "plain", "_0", "response"), dict)


def read_exact(sock, n):
    """`n` bytes from `sock`; ConnectionError when the other side closes first."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("the device closed the connection")
        buf += chunk
    return bytes(buf)


def _at(value, *path):
    for p in path:
        if not isinstance(value, dict):
            return None
        value = value.get(p)
    return value


class Control:
    def __init__(self, sock):
        self.sock = sock
        self.sequence = 0
        self.encrypted_sequence = 0
        self.client = self.server = None
        self.psk = b""

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _send_raw(self, message):
        envelope = {"message": message, "originatedBy": "host", "sequenceNumber": self.sequence}
        self.sequence += 1
        try:
            self.sock.sendall(frame(envelope))
        except OSError as e:
            raise VerifyError(str(e)) from e

    def _send_plain(self, value):
        self._send_raw({"plain": {"_0": value}})

    def _recv(self):
        try:
            head = read_exact(self.sock, 11)
            if head[:9] != b"RPPairing":
                raise VerifyError("the device did not answer with RPPairing framing")
            return json.loads(read_exact(self.sock, int.from_bytes(head[9:], "big")))
        except (OSError, ValueError) as e:
            raise VerifyError(str(e)) from e

    def _pairing_data(self, data, new_session, kind="verifyManualPairing", **more):
        self._send_plain({"event": {"_0": {"pairingData": {"_0": {
            "data": base64.b64encode(data).decode(), "kind": kind, "startNewSession": new_session, **more}}}}})

    def _recv_pairing_data(self):
        reply = self._recv()
        while _at(reply, "message", "plain", "_0", "event", "_0", "awaitingUserConsent") is not None:
            reply = self._recv()        # its user is asked first
        data = _at(reply, "message", "plain", "_0", "event", "_0", "pairingData", "_0", "data")
        if not isinstance(data, str):
            raise VerifyError("no pairing data in %s" % json.dumps(reply)[:300])
        try:
            return tlv8.decode(base64.b64decode(data))
        except Exception as e:
            raise VerifyError(str(e)) from e

    @classmethod
    def open(cls, host, port, record, identified=False):
        """Raises NotPaired, Refused (nothing listens there) or VerifyError; with `identified` Stranger for one that
        does not prove it is the paired device."""
        c, _ = cls.dial(host, port)
        try:
            c._verify(record, identified)
        except BaseException:
            c.close()
            raise
        return c

    @classmethod
    def dial(cls, host, port):
        """A connection greeted: (it, what the device says of itself)."""
        try:
            sock = socket.create_connection((host, port), timeout=8)
        except socket.timeout:
            raise VerifyError("%s:%d did not answer (is the loopback VPN connected?)" % (host, port))
        except ConnectionRefusedError:
            raise Refused("%s:%d refused" % (host, port))
        except OSError as e:
            raise VerifyError("%s:%d: %s (is the loopback VPN connected?)" % (host, port, e.strerror or e))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(30)
        c = cls(sock)
        try:
            c._send_plain(handshake())
            reply = c._recv()
        except BaseException:
            c.close()
            raise
        about = _at(reply, "message", "plain", "_0", "response", "_1", "handshake", "_0", "peerDeviceInfo")
        return c, about if isinstance(about, dict) else {}

    @classmethod
    def pair(cls, host, port, name, pin):
        """Pairs with a device that shows a code (an Apple TV on its Remote App and Devices page): pair-setup M1-M6 as
        the controller, the other side of pairing/host.py. `pin(its name)`: the code its user reads there, None to
        stop. The PairingRecord, with an identity made for this device alone; WrongPin for another code. The handshake
        said that pair-verify comes first, and the device waits for it: only once it has refused the new identity does
        it take pair-setup, on the same connection (as pymobiledevice3 and idevice do)."""
        c, about = cls.dial(host, port)
        identity = HostIdentity.generate()
        try:
            try:
                c._verify(PairingRecord(identity, Peer()), False)
            except NotPaired:
                pass
            return c._setup(identity, name, about, pin)
        finally:
            c.close()

    def _setup(self, identity, name, about, pin):
        said = lambda d, k: d[k] if isinstance(d.get(k), str) else ""
        send = lambda new, *entries: self._pairing_data(tlv8.encode(entries), new, "setupManualPairing",
                                                        sendingHost=name)
        send(True, (tlv8.METHOD, b"\x00"), (tlv8.STATE, b"\x01"))
        m2 = self._recv_pairing_data()
        if tlv8.ERROR in m2:
            raise VerifyError("the device did not start pairing: error %s" % m2[tlv8.ERROR].hex())
        if tlv8.SALT not in m2 or tlv8.PUBLIC_KEY not in m2:
            raise VerifyError("the device did not start pairing")
        code = pin(said(about, "name"))
        if code is None:
            raise VerifyError("cancelled")
        client = srp.Client(srp.PAIR_SETUP)
        salt = m2[tlv8.SALT]
        session = client.process(b"Pair-Setup", salt, m2[tlv8.PUBLIC_KEY],
                                 srp.x_with_user(srp.PAIR_SETUP, salt, b"Pair-Setup", code.encode()))
        send(False, (tlv8.STATE, b"\x03"), (tlv8.PUBLIC_KEY, client.public()), (tlv8.PROOF, session.client_proof))
        m4 = self._recv_pairing_data()
        if tlv8.ERROR in m4:
            if m4[tlv8.ERROR] == AUTHENTICATION:
                raise WrongPin()
            raise VerifyError("the device refused the code: error %s" % m4[tlv8.ERROR].hex())
        if not srp.same(m4.get(tlv8.PROOF, b""), session.server_proof):
            raise VerifyError("the device's proof is wrong")
        key = crypto.hkdf_sha512(session.key, b"Pair-Setup-Encrypt-Salt", b"Pair-Setup-Encrypt-Info")
        signed = crypto.hkdf_sha512(session.key, b"Pair-Setup-Controller-Sign-Salt",
                                    b"Pair-Setup-Controller-Sign-Info")
        own, public = identity.identifier.encode(), identity.public_key()
        info = opack.encode({
            "altIRK": identity.alt_irk, "btAddr": "11:22:33:44:55:66", "mac": bytes((0x11, 0x22, 0x33, 0x44, 0x55, 0x66)),
            "remotepairing_serial_number": "AAAAAAAAAAAA", "accountID": identity.identifier, "model": MODEL,
            "name": name})
        inner = tlv8.encode([(tlv8.IDENTIFIER, own), (tlv8.PUBLIC_KEY, public),
                             (tlv8.SIGNATURE, identity.sign(signed + own + public)), (tlv8.INFO, info)])
        send(False, (tlv8.ENCRYPTED_DATA, crypto.chacha_seal(key, b"\0\0\0\0PS-Msg05", inner)), (tlv8.STATE, b"\x05"))
        m6 = self._recv_pairing_data()
        try:
            device = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PS-Msg06", m6[tlv8.ENCRYPTED_DATA]))
        except (KeyError, ValueError) as e:
            raise VerifyError("the device did not finish pairing") from e
        try:
            info = opack.decode(device[tlv8.INFO]) if tlv8.INFO in device else {}
        except ValueError as e:         # paired all the same: only what it says of itself is missing
            log("device: what it says of itself cannot be read: %s" % e)
            info = {}
        info = info if isinstance(info, dict) else {}
        irk = info.get("altIRK")
        return PairingRecord(identity, Peer(
            said(about, "udid") or said(info, "remotepairing_udid"), said(about, "identifier"),
            said(about, "name") or said(info, "name"), said(about, "model") or said(info, "model"),
            irk if isinstance(irk, bytes) else b"", device.get(tlv8.PUBLIC_KEY, b"")))

    def _identified(self, m2, key, record, public, device):
        """Whether M2 is signed by the device of `record`; the log says why when it is not. This device's own answers
        come through the loopback and need no proof; whatever answers on the Wi-Fi does."""
        why = ""
        try:
            inner = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PV-Msg02", m2[tlv8.ENCRYPTED_DATA]))
            if not crypto.ed25519_valid(record.peer.public_key, inner[tlv8.SIGNATURE],
                                        device + inner[tlv8.IDENTIFIER] + public):
                why = "the signature is not the paired device's"
        except KeyError:
            why = "it sent no signature"
        except ValueError:
            why = "its signature cannot be read"
        log("device: its identity: %s" % (why or "proven"))
        return not why

    def _verify(self, record, identified):
        private, public = crypto.x25519_pair()
        self._pairing_data(tlv8.encode([(tlv8.STATE, b"\x01"), (tlv8.PUBLIC_KEY, public)]), True)
        m2 = self._recv_pairing_data()
        if tlv8.ERROR in m2:
            self._refused()
        device = m2.get(tlv8.PUBLIC_KEY)
        if not device or len(device) != 32:
            raise VerifyError("pair-verify M2 without a 32-byte key")
        self.psk = crypto.x25519_shared(private, device)
        key = crypto.hkdf_sha512(self.psk, b"Pair-Verify-Encrypt-Salt", b"Pair-Verify-Encrypt-Info")
        if (identified or record.peer.public_key) and \
                not self._identified(m2, key, record, public, device) and identified:
            raise Stranger()
        identifier = record.host.identifier.encode()
        signature = record.host.sign(public + identifier + device)
        inner = tlv8.encode([(tlv8.IDENTIFIER, identifier), (tlv8.SIGNATURE, signature)])
        sealed = crypto.chacha_seal(key, b"\0\0\0\0PV-Msg03", inner)
        self._pairing_data(tlv8.encode([(tlv8.STATE, b"\x03"), (tlv8.ENCRYPTED_DATA, sealed)]), False)
        m4 = self._recv_pairing_data()
        if tlv8.ERROR in m4:
            self._refused()
        # HKDF without a salt: a zero-filled one of the hash's length.
        self.client = crypto.hkdf_sha512(self.psk, b"\0" * 64, b"ClientEncrypt-main")
        self.server = crypto.hkdf_sha512(self.psk, b"\0" * 64, b"ServerEncrypt-main")

    def _refused(self):
        """The device does not know this host: it is told that pair-verify ended so."""
        try:
            self._send_plain({"event": {"_0": {"pairVerifyFailed": {}}}})
        except VerifyError:
            pass
        raise NotPaired()

    def _encrypted(self, request):
        if self.client is None:
            raise VerifyError("not verified")
        nonce = self.encrypted_sequence.to_bytes(8, "little") + b"\0" * 4
        sealed = crypto.chacha_seal(self.client, nonce, json.dumps(request, separators=(",", ":"),
                                                                   sort_keys=True).encode())
        self._send_raw({"streamEncrypted": {"_0": base64.b64encode(sealed).decode()}})
        reply = self._recv()
        data = _at(reply, "message", "streamEncrypted", "_0")
        if not isinstance(data, str):
            raise VerifyError("no encrypted reply: %s" % json.dumps(reply)[:300])
        try:
            opened = crypto.chacha_open(self.server, nonce, base64.b64decode(data))
        except ValueError:
            raise VerifyError("cannot decrypt the device's reply")
        self.encrypted_sequence += 1
        try:
            value = json.loads(opened)
        except ValueError as e:
            raise VerifyError("the device's reply is not JSON") from e
        answer = _at(value, "response", "_1")
        if answer is None:
            raise VerifyError("the device refused the request: %s" % json.dumps(value)[:300])
        return answer

    def create_tcp_listener(self):
        reply = self._encrypted({"request": {"_0": {"createListener": {
            "key": base64.b64encode(self.psk).decode(), "transportProtocolType": "tcp"}}}})
        port = _at(reply, "createListener", "port")
        try:
            port = int(port)
            if 0 < port < 65536:
                return port
        except (TypeError, ValueError):
            pass
        raise VerifyError("no tunnel port in %s" % json.dumps(reply)[:300])
