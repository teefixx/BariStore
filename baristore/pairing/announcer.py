"""One pairing: announce BariStore as a pairable host, wait for the device to
tap "Pair with BariStore", run pair-setup, save the pairing file.

What every rule here is for (each one was a failure on the owner's iPhone
before it was a rule; PAIRING.md tells the whole story):

* A fresh host identity for every pairing. The device keeps the identity it
  paired with; one it already holds is not listed again, or its entry opens
  pair-verify, which a pairable host does not answer: "tapping does nothing".
* TTL 120 s, sent every second for the first 30 s and every 3 s after.
  mDNSResponder takes a response that did not come as a multicast only while
  a question of its own is open (Settings' Developer Mode page asks while it
  is shown), so the entry appears within a second of the page asking; and an
  entry left behind when a-Shell is stopped dies within two minutes.
* Goodbyes (TTL 0) through every way when it ends, and at the next start for
  whatever the last one left announced (`live.json`), so no entry points at a
  closed port.
* The code is made when the device sends pair-setup M1 (after the tap), as
  BariStore always did; a wrong code means a new one at the next try.
* a-Shell must keep running while Settings is in front: that is the page's
  job (Picture in Picture, docs/pairing.md § 9). A second that took much
  longer than a second was a suspension: iOS took the sockets with it (every
  send EPIPE from then on, and a listener no tap reaches: issue 95), so all
  are opened again, the listener at its port, and the fast sends start anew.
"""

import json
import os
import random
import select
import socket
import struct
import threading
import time

from . import host, identity, mdns, netinfo, ways

FAST_FOR = 30.0
SUSPENDED = 3.5         # a turn of the loop that took longer: a-Shell was suspended
TTL = 120
INTERVAL = 3.0
SERVICE = identity.SERVICE_TYPE + ".local"


def new_code():
    return "%06d" % random.SystemRandom().randrange(1000000)


def listen(port=None):
    """A TCP listener on every address (IPv6 dual-stack when there is IPv6),
    on `port` while it is free, else on a random one from 49200 to 61199."""
    last = None
    for port in [port] * bool(port) + [random.randint(49200, 61199) for _ in range(30)]:
        for family in (socket.AF_INET6, socket.AF_INET):
            s = None
            try:
                s = socket.socket(family, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                    s.bind(("::", port))
                else:
                    s.bind(("0.0.0.0", port))
                s.listen(4)
                s.setblocking(False)
                return s
            except OSError as e:
                last = e
                if s is not None:
                    s.close()
    raise OSError("cannot listen: %s" % ways.err_text(last))


class Announcer:
    """state: starting → announcing → connected → code → paired, or failed /
    stopped; "suspended" is told in between and is no state. Callbacks: on_state(state, text), on_log(text)."""

    def __init__(self, data_dir, name="BariStore", on_state=None, on_log=None, net_info=None):
        self.dir = data_dir
        self.name = name
        self.on_state = on_state or (lambda state, text: None)
        self.log = on_log or (lambda text: None)
        self.info = net_info
        self.state = "starting"
        self.code = ""
        self.tries = 0
        self.peer = None
        self.record = None
        self.error = ""
        self.ways = []
        self.listener = None
        self.ann = None
        self.stop_flag = threading.Event()
        self.thread = None
        self.started = 0.0

    def _set(self, state, text=""):
        self.state = state
        self.on_state(state, text)

    # -- start ----------------------------------------------------------------------

    def start(self):
        os.makedirs(self.dir, exist_ok=True)
        self.sweep()
        info = self.info or netinfo.discover()
        net = ways.Net(info)
        if not net.ip:
            self.error = "no Wi-Fi IPv4 address: join Wi-Fi"
            self._set("failed", self.error)
            return False
        for wid in ways.WAYS:
            w = ways.Way(net, wid)
            try:
                w.open()
                self.ways.append(w)
            except (OSError, ValueError) as e:
                self.log("way %s not used: %s" % (wid, ways.err_text(e) if isinstance(e, OSError) else e))
        if not self.ways:
            self.error = "no way to announce on this network"
            self._set("failed", self.error)
            return False
        try:
            self.listener = listen()
        except OSError as e:
            self.log(str(e))
            for w in self.ways:
                w.close()
            self.error = "Pairing could not start: no port is free."
            self._set("failed", self.error)
            return False
        self.identity = identity.HostIdentity.generate()
        port = self.listener.getsockname()[1]
        label = "baristore-%s.local" % self.identity.identifier.lower().replace("-", "")[:8]
        self.ann = mdns.Announcement(SERVICE, self.identity.identifier, label, [net.ip], port,
                                     self.identity.txt(self.name))
        self._remember()
        self.network = self._network(net)
        self.started = self.fast_since = time.time()
        self.log("announcing “%s” on port %d through %s; A %s, TTL %d s" % (
            self.name, port, ", ".join(w.id for w in self.ways), netinfo.shown(net.ip), TTL))
        self._set("announcing")
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return True

    # -- the loop ---------------------------------------------------------------------

    def _send(self, ttl):
        packet = self.ann.packet(ttl)
        for w in self.ways:
            err = w.send(packet)
            if err and w.failed == 1:
                self.log("way %s: %s" % (w.id, err))

    @staticmethod
    def _network(net):
        return net.ip, net.broadcast, net.v6, net.ifindex

    def _rebind(self, renew=False):
        """Keep the listening port and pairing identity when DHCP or Wi-Fi changes. `renew`: every socket anew,
        whatever the network. Whether that was done."""
        net = ways.Net(self.info or netinfo.discover())
        moved = self._network(net) != self.network
        if not net.ip or not (moved or renew):
            return False
        fresh = []
        for wid in ways.WAYS:
            w = ways.Way(net, wid)
            try:
                w.open()
                fresh.append(w)
            except (OSError, ValueError):
                w.close()
        if not fresh:
            return False
        if moved:
            self._send(0)
        for w in self.ways:
            w.close()
        self.network, self.ways = self._network(net), fresh
        self.ann.addresses = [net.ip]
        if renew:
            self.listener.close()
            self.listener = listen(self.ann.port)
            self.ann.port = self.listener.getsockname()[1]
        self._remember()
        self.log("%s, announcing on %s, port %d" % ("Wi-Fi changed" if moved else "sockets opened again",
                                                    netinfo.shown(net.ip), self.ann.port))
        return True

    def _loop(self):
        due, last = 0.0, time.time()
        check, lost = last + 5, False
        try:
            while not self.stop_flag.is_set():
                now = time.time()
                if now - last > SUSPENDED:
                    self.log("a-Shell was suspended for %.0f s: nothing was announced meanwhile" % (now - last))
                    lost, check = True, now
                    self.on_state("suspended", "")
                if now >= check and self.state in ("announcing", "wrong"):
                    check = now + 5
                    try:
                        if self._rebind(lost) and lost:
                            lost, due, self.fast_since = False, 0.0, now
                    except OSError as e:
                        self.log("sockets not opened again: %s" % e)
                last = time.time()
                if now >= due:
                    self._send(TTL)
                    due = now + (1.0 if now - self.fast_since < FAST_FOR else INTERVAL)
                try:
                    if not select.select([self.listener], [], [], 0.2)[0]:
                        continue
                    conn, addr = self.listener.accept()
                except BlockingIOError:
                    continue            # it hung up before it was taken
                except (OSError, ValueError):
                    # The listener itself is gone: opened again at the next check.
                    lost = True
                    self.stop_flag.wait(0.2)
                    continue
                self.log("the device connected from %s" % netinfo.shown(addr[0]))
                self._set("connected")
                threading.Thread(target=self._session, args=(conn,), daemon=True).start()
        finally:
            self._close()

    def _issue(self):
        self.code = new_code()
        self.tries += 1
        self.log("pairing code made (try %d)" % self.tries)
        self._set("code", self.code)
        return self.code

    def _session(self, conn):
        conn.setblocking(True)
        conn.settimeout(300)
        h = host.PairableHost(conn, self.identity, self.name, self.log)
        try:
            peer = h.accept(self._issue)
        except host.WrongCode:
            self.log("wrong code typed on the device; the next try gets a new one")
            self._set("wrong")
        except (host.PairError, OSError, ValueError) as e:
            self.log("connection ended: %s" % e)
            if self.state in ("connected", "code"):
                self._set("announcing")
        else:
            self._paired(peer)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _paired(self, peer):
        self.peer = peer
        self.record = identity.PairingRecord(self.identity, peer)
        self.log("paired with %s in %.1f s" % (peer.model, time.time() - self.started))
        self._set("paired", peer.name)
        self.stop_flag.set()

    # -- the end -----------------------------------------------------------------------

    def _close(self):
        for _ in range(2):
            self._send(0)
        for w in self.ways:
            w.close()
        try:
            self.listener.close()
        except OSError:
            pass
        self._forget()
        self.log("announcement withdrawn")
        if self.state not in ("paired", "failed"):
            self._set("stopped")

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(5)

    def wait(self, timeout=None):
        if self.thread:
            self.thread.join(timeout)
        return self.state

    # -- what an earlier start left announced --------------------------------------------

    def _live(self):
        return os.path.join(self.dir, "live.json")

    def _remember(self):
        a = self.ann
        try:
            with open(self._live(), "w") as f:
                json.dump({"service": a.service, "instance": a.instance, "host": a.host, "addresses": a.addresses,
                           "port": a.port, "txt": a.txt}, f)
        except OSError:
            pass

    def _forget(self):
        try:
            os.remove(self._live())
        except OSError:
            pass

    def sweep(self):
        """Goodbyes for a name the last run left announced (a-Shell closed
        or suspended before its own goodbye)."""
        try:
            with open(self._live()) as f:
                r = json.load(f)
            a = mdns.Announcement(r["service"], r["instance"], r["host"], r["addresses"], r["port"],
                                  [tuple(kv) for kv in r["txt"]])
            goodbye = a.packet(0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error):
            self._forget()      # one that cannot be read cannot be withdrawn: not read again
            return
        net = ways.Net(self.info or netinfo.discover())
        for wid in ways.WAYS:
            w = ways.Way(net, wid)
            try:
                w.open()
            except (OSError, ValueError):
                continue
            for _ in range(2):
                w.send(goodbye)
            w.close()
        self._forget()
        self.log("withdrew “%s”, left announced by an earlier run" % dict(a.txt).get("name", a.instance))
