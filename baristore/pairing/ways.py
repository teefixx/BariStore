"""The ways an announcement gets from a-Shell to this device's own
mDNSResponder.

a-Shell has no multicast entitlement and lists no NSBonjourServices, so what
BariStore does in rootshell (a send to 224.0.0.251:5353) is refused with
EHOSTUNREACH, and so is 255.255.255.255 and IPv6 multicast; DNSServiceRegister
answers NoAuth and a raw socket EPERM. What iOS lets through is a datagram to
the Wi-Fi subnet's broadcast address or to one of this device's own Wi-Fi
addresses, port 5353: mDNSResponder, bound to *:5353, gets it and takes the
records while it has a question of its own open (Settings' Developer Mode
page has one).

These three made "Pair with BariStore" show in Settings and paired at full
speed (owner's iPhone 14, iOS 27.2.1, a-Shell, Wi-Fi and LocalDevVPN on,
2026-11-30); docs/pairing.md § 4 lists the others tried: the same through
sockets bound to 5353 or the Wi-Fi address, connected, or with IP_BOUND_IF,
and the Wi-Fi interface's global IPv6 addresses (all worked, so these three
are enough), 127.0.0.1, ::1 and fe80::1%lo0 (listed, but Settings cannot
reach a host on the loopback interface), and nothing through LocalDevVPN
(10.7.0.1), the cellular or ipsec interfaces, utun or awdl."""

import errno
import socket

from . import mdns

# What BariStore announces through: one name, four independent paths, so
# one that a network refuses does not matter.
WAYS = {
    "uni-wifi": dict(family=4, dest="wifi"),            # unicast to this device's Wi-Fi IPv4 address
    "bound-wifi": dict(family=4, dest="wifi", bind=True),
    "bc-subnet": dict(family=4, dest="subnet"),         # the Wi-Fi subnet's broadcast address
    "uni6": dict(family=6, dest="v6-link"),             # unicast to the Wi-Fi interface's IPv6 link-local address
}


def err_text(e):
    code = getattr(e, "errno", None)
    return ("%s (%s) %s" % (errno.errorcode.get(code, ""), code, getattr(e, "strerror", "") or e)).strip() \
        if code else str(e)


class Net:
    """This device's Wi-Fi as `netinfo.discover()` found it."""

    def __init__(self, info):
        wifi = info.get("wifi") or {}
        self.ip = wifi.get("addr")
        self.broadcast = wifi.get("broadcast")
        self.ifindex = wifi.get("ifindex") or 0
        self.v6 = info.get("v6")


class Way:
    def __init__(self, net, way_id):
        self.net = net
        self.id = way_id
        self.spec = WAYS[way_id]
        self.sock = None
        self.dests = []
        self.sent = 0
        self.failed = 0
        self.last_error = ""

    def destinations(self):
        d, n = self.spec["dest"], self.net
        if d == "wifi":
            return [(n.ip, mdns.PORT)] if n.ip else []
        if d == "subnet":
            return [(n.broadcast, mdns.PORT)] if n.broadcast else []
        return [(n.v6, mdns.PORT, 0, n.ifindex)] if n.v6 and n.ifindex else []

    def open(self):
        """Raises OSError (or ValueError when this network gives the way no
        destination, e.g. no Wi-Fi)."""
        self.dests = self.destinations()
        if not self.dests:
            raise ValueError("no destination on this network")
        s = socket.socket(socket.AF_INET6 if self.spec["family"] == 6 else socket.AF_INET, socket.SOCK_DGRAM)
        self.sock = s
        if self.spec.get("bind"):
            try:
                s.bind((self.net.ip, 0))
            except OSError:
                self.close()
                raise
        if self.spec["dest"] == "subnet":
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                self.close()
                raise

    def send(self, data):
        """To every destination; the first error (text) or None."""
        first = None
        for dest in self.dests:
            try:
                self.sock.sendto(data, dest)
                self.sent += 1
            except OSError as e:
                self.failed += 1
                self.last_error = first = first or err_text(e)
        return first

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
