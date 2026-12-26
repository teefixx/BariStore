"""The Developer Disk Image before iOS 26.4: a personalised image the device's
image mounter takes (`com.apple.mobile.mobile_image_mounter`), signed by
Apple's TSS for this device; from 26.4 on it is a cryptex (jit.py). The device
keeps Apple's ticket itself and gives it back after a restart.

Protocol read from jkcoxson/idevice (MIT) and pymobiledevice3's behaviour."""

import hashlib
import plistlib

from ..log import line as log
from . import jit, services

SERVICE = ("com.apple.mobile.mobile_image_mounter.shim.remote",)
KIND = "Personalized"
FIRST_CRYPTEX = (26, 4)
IMAGE_KEY, TRUST_KEY = "PersonalizedDMG", "LoadableTrustCache"


def _chip(identity):
    return int(identity["ApChipID"], 0), int(identity["ApBoardID"], 0)


def _identities(manifest):
    return [i for i in manifest.get("BuildIdentities") or [] if "ApChipID" in i and "ApBoardID" in i]


def _newest(manifest):
    """The identity of the newest chip: every device from iOS 17 on (A10 and later) has the same files; older chips,
    which stay on iOS 16, have others."""
    found = _identities(manifest)
    if not found:
        raise jit.JitError("the disk image's BuildManifest has no device identity")
    return max(found, key=_chip)


IMAGE = jit.Image("Xcode_iOS_DDI_Personalized", "ddi-personalized", _newest, (IMAGE_KEY, TRUST_KEY))


def needed(version):
    """Whether iOS `version` takes this image; one that cannot be read is taken as the newest."""
    try:
        parts = [int(x) for x in str(version or "").split(".")[:2]]
    except ValueError:
        return False
    return tuple(parts + [0])[:2] < FIRST_CRYPTEX


def _ask(session, command, **more):
    """One command on its own connection: the device closes it after one it refuses."""
    s = services.ServiceConn.open(session, SERVICE)
    try:
        return s.request({"Command": command, **more})
    finally:
        s.close()


def _need(reply, key, kind):
    v = reply.get(key)
    if not isinstance(v, kind) or isinstance(v, bool):
        raise jit.JitError("the image mounter sent no %s (%s)" % (key, reply.get("Error") or "no error"))
    return v


def mounted(session):
    """Whether the image is there: by its signature, else among what is mounted (a mounted one may be listed without
    a signature)."""
    reply = _ask(session, "LookupImage", ImageType=KIND)
    if reply.get("ImagePresent", True) and reply.get("ImageSignature"):
        return True
    listed = _ask(session, "CopyDevices").get("EntryList")
    return any(isinstance(d, dict) and d.get("DiskImageType") == KIND for d in listed or [])


def kept_ticket(session, image):
    """Apple's ticket for `image` the device kept, else None."""
    reply = _ask(session, "QueryPersonalizationManifest", PersonalizedImageType="DeveloperDiskImage",
                 ImageType="DeveloperDiskImage", ImageSignature=hashlib.sha384(image).digest())
    v = reply.get("ImageSignature")
    return v if isinstance(v, bytes) and v else None


def signing(session):
    """What Apple signs the image for: (the device's identifiers, its ECID, its nonce)."""
    about = _need(_ask(session, "QueryPersonalizationIdentifiers"), "PersonalizationIdentifiers", dict)
    nonce = _need(_ask(session, "QueryNonce", PersonalizedImageType="DeveloperDiskImage"), "PersonalizationNonce",
                  bytes)
    ecid = services.lockdown_value(session, "UniqueChipID")
    if not isinstance(ecid, int):
        raise jit.JitError("the device sent no UniqueChipID")
    return about, ecid, nonce


# What a restore rule's condition asks of the device: a production device in secure mode. What is not here is not so.
FACTS = {"ApRawProductionMode": True, "ApCurrentProductionMode": True, "ApRawSecurityMode": True,
         "ApRequiresImage4": True}


def _entry(entry, rules):
    """A file of the manifest as TSS is asked for it: without its Info, with what the rules that apply add."""
    out = {k: v for k, v in entry.items() if k != "Info"}
    out.setdefault("Digest", b"")
    for rule in rules:
        if all(FACTS.get(k) == v for k, v in rule.get("Conditions", {}).items()):
            out.update({k: v for k, v in rule.get("Actions", {}).items() if v != 255})
    return out


def ticket(client, about, ecid, nonce):
    """Apple's ticket for this device and nonce (TSS), from the manifest kept."""
    try:
        chip, board = int(about["ChipID"]), int(about["BoardId"])
    except (KeyError, TypeError, ValueError):
        raise jit.JitError("the device sent no chip and board")
    manifest = plistlib.loads(jit.kept_file(IMAGE, jit.MANIFEST))
    identity = next((i for i in _identities(manifest) if _chip(i) == (chip, board)), None)
    files, newest = (identity or {}).get("Manifest") or {}, _newest(manifest)["Manifest"]
    if any((files.get(k) or {}).get("Digest") != newest[k]["Digest"] for k in IMAGE.keys):
        raise jit.JitError("The developer disk image does not support this device.")
    rules = (files[TRUST_KEY].get("Info") or {}).get("RestoreRequestRules") or []
    req = jit.tss_request(**{
        "@ApImg4Ticket": True, "@BBTicket": True, "ApBoardID": board, "ApChipID": chip, "ApECID": ecid,
        "ApNonce": nonce, "ApProductionMode": True, "ApSecurityDomain": 1, "ApSecurityMode": True,
        "SepNonce": bytes(20), "UID_MODE": False})
    req.update({k: v for k, v in about.items() if k.startswith("Ap,")})
    req.update({k: _entry(v, rules) for k, v in files.items() if v.get("Trusted") is True and "Info" in v})
    return jit.tss_ticket(client, req, "ApImg4Ticket")


def mount(session, image, trust_cache, signed):
    """The image sent and mounted with Apple's ticket."""
    s = services.ServiceConn.open(session, SERVICE)

    def expect(reply, status):
        if reply.get("Status") != status:
            raise jit.JitError("the device did not take the disk image: %s" % (
                reply.get("DetailedError") or reply.get("Error") or reply.get("Status") or "no reason given"))
    try:
        expect(s.request({"Command": "ReceiveBytes", "ImageType": KIND, "ImageSize": len(image),
                          "ImageSignature": signed}), "ReceiveBytesAck")
        for at in range(0, len(image), 1 << 20):
            s.conn.write_all(image[at:at + (1 << 20)])
        expect(s.recv(), "Complete")
        expect(s.request({"Command": "MountImage", "ImageType": KIND, "ImageSignature": signed,
                          "ImageTrustCache": trust_cache}), "Complete")
    finally:
        s.close()
    log("jit: developer disk image mounted")
