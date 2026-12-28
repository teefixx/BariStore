"""What the tests share: a scratch home, a thin arm64 Mach-O, a self-signed
identity from OpenSSL, a fat binary, and an IPA built from files."""

import atexit
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

# Every test writes under its own home, never ~/.baristore.
os.environ["BARISTORE_HOME"] = tempfile.mkdtemp(prefix="baristore-test-home-")

from baristore import crypto, log  # noqa: E402
from baristore.sign import codesign  # noqa: E402

# The store keeps its log open while it runs; a test run closes it as it ends.
atexit.register(lambda: log._file and log._file.close())

def scratch(name="t"):
    return tempfile.mkdtemp(prefix="baristore-%s-" % name)


def macho(text):
    """A thin arm64 executable: __TEXT (one section at 0x1000, a pattern)
    and an empty __LINKEDIT at the end, unsigned."""
    d = bytearray(text + 0x4000)
    for i, v in enumerate([0xFEEDFACF, 0x0100000C, 0, codesign.MH_EXECUTE, 2, 152 + 72, 0, 0]):
        struct.pack_into("<I", d, i * 4, v)

    def segment(at, size, name, fileoff, filesize, nsects):
        struct.pack_into("<II", d, at, codesign.LC_SEGMENT_64, size)
        d[at + 8:at + 8 + len(name)] = name
        struct.pack_into("<QQQQ", d, at + 24, 0x100000000 + fileoff, filesize, fileoff, filesize)
        struct.pack_into("<I", d, at + 64, nsects)

    segment(32, 152, b"__TEXT", 0, text, 1)
    d[104:110] = b"__text"
    d[120:126] = b"__TEXT"
    struct.pack_into("<I", d, 104 + 48, 0x1000)
    segment(184, 72, b"__LINKEDIT", text, 0x4000, 0)
    for i in range(0x1000, text):
        d[i] = ((i - 0x1000) * 13 // 7) & 0xFF
    return bytes(d)


def library(needs=(), name="", platform=2, weak=(), arm64e=False, kind=codesign.MH_DYLIB, encrypted=False):
    """A library (or a program) made for `platform`, called `name`, that loads `needs` and does without `weak`."""
    d = bytearray(macho(0x8000))
    struct.pack_into("<I", d, 12, kind)
    if arm64e:
        struct.pack_into("<I", d, 8, 0x80000002)
    commands = [struct.pack("<6I", 0x32, 24, platform, 0, 0, 0)] if platform else []
    for cmd, names in ((0xD, [name] if name else []), (0xC, needs), (0x80000018, weak)):
        for n in names:
            raw = n.encode() + b"\0"
            raw += bytes(-len(raw) % 8)
            commands.append(struct.pack("<6I", cmd, 24 + len(raw), 24, 2, 0x10000, 0x10000) + raw)
    if encrypted:
        commands.append(struct.pack("<6I", 0x2C, 24, 0x4000, 0x4000, 1, 0))
    count, size = struct.unpack_from("<2I", d, 16)
    body = b"".join(commands)
    d[32 + size:32 + size + len(body)] = body
    struct.pack_into("<2I", d, 16, count + len(commands), size + len(body))
    return bytes(d)


def armv7():
    """A thin 32-bit (armv7) Mach-O's header, as old tweak libraries carry
    beside their arm64 slice."""
    return struct.pack("<7I", 0xFEEDFACE, 12, 9, 6, 0, 0, 0) + b"\0" * (0x4000 - 28)


def watch_macho(text):
    """A thin arm64_32 executable, an Apple Watch's: `macho` with the 32-bit header, segments (__PAGEZERO too) and
    sections, a UUID and a library it loads."""
    name = lambda n: n.ljust(16, b"\0")
    segment = lambda n, at, size, off, length, sections: struct.pack(
        "<II16s8I", 1, 56 + 68 * sections, name(n), at, size, off, length, 5, 5, sections, 0)
    library = b"/usr/lib/libSystem.B.dylib\0\0"
    commands = [segment(b"__PAGEZERO", 0, 0x1000, 0, 0, 0),
                segment(b"__TEXT", 0x4000, text, 0, text, 1) + struct.pack(
                    "<16s16s9I", name(b"__text"), name(b"__TEXT"), 0x5000, text - 0x1000, 0x1000, 2, 0, 0, 0, 0, 0),
                segment(b"__LINKEDIT", 0x4000 + text, 0x4000, text, 0x4000, 0),
                struct.pack("<II16s", codesign.LC_UUID, 24, b"\xab" * 16),
                struct.pack("<6I", codesign.LC_LOAD_DYLIB, 24 + len(library), 24, 2, 0, 0) + library]
    head = struct.pack("<7I", 0xFEEDFACE, codesign.CPU_ARM64_32, 1, codesign.MH_EXECUTE, len(commands),
                       sum(map(len, commands)), 0) + b"".join(commands)
    code = bytes(((i - 0x1000) * 13 // 7) & 0xFF for i in range(0x1000, text))
    return head.ljust(0x1000, b"\0") + code + bytes(0x4000)


def fat(*slices):
    """A fat binary of these slices (arm64, an Apple Watch's arm64_32, or armv7 for another 32-bit one), each
    at a 16 KiB boundary."""
    d = bytearray(struct.pack(">II", 0xCAFEBABE, len(slices)))
    at, body = 0x4000, b""
    for s in slices:
        cpu = struct.unpack_from("<2I", s, 4) if s[:4] == b"\xce\xfa\xed\xfe" else (0x0100000C, 0)
        d += struct.pack(">5I", cpu[0], cpu[1], at, len(s), 14)
        padded = s + b"\0" * (-len(s) % 0x4000)
        body += padded
        at += len(padded)
    d += b"\0" * (0x4000 - len(d))
    return bytes(d) + body


def identity():
    """A self-signed identity from openssl: (Identity, key PEM path, cert DER path)."""
    d = scratch("id")
    key, cert = os.path.join(d, "k.pem"), os.path.join(d, "c.der")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj",
                    "/CN=Apple Development: Test/OU=TEAMID1234", "-days", "1", "-outform", "DER", "-keyout", key,
                    "-out", cert], check=True, capture_output=True)
    from cryptography.hazmat.primitives import serialization
    with open(key, "rb") as f:
        k = serialization.load_pem_private_key(f.read(), None, crypto.BACKEND)
    with open(cert, "rb") as f:
        leaf = f.read()
    return codesign.Identity(leaf, [], k, "TEAMID1234", "Apple Development: Test"), key, cert


def stop(listener):
    """A test's listener closed for good: its accept() wakes (shutdown)
    first. Closed alone, a thread blocked in accept() keeps it listening,
    and a later test's connection to that port reaches it."""
    try:
        listener.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    listener.close()


def done(client):
    """A test's http.Client let go: the connections it keeps closed."""
    with client._lock:
        for pool in client._idle.values():
            for conn, _ in pool:
                conn.close()
        client._idle.clear()


def make_ipa(path, files):
    """files: [(name, bytes, mode)]."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data, mode in files:
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)


def blob_at(signed, slot):
    """The blob at `slot` of a signed thin binary's superblob."""
    t = codesign.Thin(signed, len(signed))
    _, dataoff, _ = t.signature
    sb = signed[dataoff:]
    be = lambda o: struct.unpack_from(">I", sb, o)[0]
    for i in range(be(8)):
        if be(12 + i * 8) == slot:
            at = be(16 + i * 8)
            return sb[at:at + be(at + 4)]
    return None


def rmtree(path):
    shutil.rmtree(path, ignore_errors=True)
