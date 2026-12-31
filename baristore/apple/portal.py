"""Developer services (developerservices2.apple.com, protocol QH65B2): teams,
devices, development certificates, App IDs, app groups, profiles, and the
v1 bundleIds PATCH that adds Increased Memory Limit and Extended Virtual
Addressing."""

import base64
import json
import plistlib
import time
import uuid

from .. import crypto, der, http, state
from ..log import line as log
from . import anisette, gsa

MACHINE_NAME = "BariStore"
CERTS_FULL = 7460           # submitDevelopmentCSR's code when the team has no room for a certificate
MEMORY = ("INCREASED_MEMORY_LIMIT", "EXTENDED_VIRTUAL_ADDRESSING")      # the capabilities of Increased Memory Limit
FREE_APP_IDS = 10           # App IDs a free team may hold at once (they expire 7 days after creation)
# What only reads is asked again when the network or Apple's server fails
# (issue 29: a refresh from a Shortcut failed where the App IDs came slowly).
READS = {"listTeams", "listDevices", "listAllDevelopmentCerts", "listAppIds", "listApplicationGroups",
         "downloadTeamProvisioningProfile"}
RETRY_WAITS = (2, 5)


class PortalError(Exception):
    def __init__(self, message, code=0):
        super().__init__(message)
        self.message, self.code = message, code

    def __str__(self):
        return self.message if self.code == 0 else "%s (Apple code %d)" % (self.message, self.code)


# "Your session has expired. Please log in." (Xcode's DVTPortalServiceErrorDomain 1100).
SESSION_EXPIRED = 1100


class HeadersUnavailable(PortalError):
    """No request reached Apple. Other team queries need the same headers."""


class SessionEnded(PortalError):
    """The developer services refused the session's token (1100, or HTTP
    401), or no anisette server takes its identity: its account is marked
    `ended`, and a new token, else a new sign-in, is what helps."""


class DevCert:
    """A development certificate: DER, its key, the serial AltStore-family
    apps match ALTCertificateID against, and the machineId sent with the CSR
    (the password of ALTCertificate.p12)."""

    def __init__(self, der_bytes, key, serial, machine_id):
        self.der, self.key, self.serial, self.machine_id = der_bytes, key, serial, machine_id

    @classmethod
    def listed(cls, c, content, key):
        return cls(content, key, _serial(c), _s(c, "machineId"))


class Team:
    """`free`: a free Apple ID's team (the Xcode free provisioning
    membership): 10 App IDs a week, 7-day profiles, 3 apps on a device. Paid
    teams (the Apple Developer Program) have none of these limits."""

    def __init__(self, id, name, kind, free):
        self.id, self.name, self.kind, self.free = id, name, kind, free


def is_free(t):
    """Whether listTeams describes a free team, as AltSign reads it: a company
    is paid; an individual is free when its only membership is the free one
    (no memberships at all: treated as free, the stricter case)."""
    if _s(t, "type") in ("Company/Organization", "In-House"):
        return False
    names = [_s(m, "name").lower() for m in _list(t, "memberships")]
    return not names or (len(names) == 1 and "free" in names[0])


class AppId:
    """`expires`: unix seconds; 0 when Apple gives none (paid teams)."""

    def __init__(self, id, identifier, name, features, expires):
        self.id, self.identifier, self.name, self.features, self.expires = id, identifier, name, features, expires


def _s(d, k):
    v = d.get(k) if isinstance(d, dict) else None
    return v if isinstance(v, str) else ""


def _serial(c):
    return _s(c, "serialNumber") or _s(c, "serialNum")


def _content(c):
    """A listed certificate's DER, b"" when Apple sent none."""
    v = c.get("certContent")
    return v if isinstance(v, bytes) else b""


def _list(d, k):
    v = d.get(k) if isinstance(d, dict) else None
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def to_app_id(d):
    features = d.get("features") if isinstance(d.get("features"), dict) else {}
    return AppId(_s(d, "appIdId"), _s(d, "identifier"), _s(d, "name"), dict(features),
                 der.unix(d.get("expirationDate")))


def clean_name(name):
    """Apple accepts letters, digits and spaces in App ID names."""
    cleaned = "".join(c if (c.isascii() and c.isalnum()) or c == " " else " " for c in name)
    trimmed = " ".join(cleaned.split())
    return trimmed[:60] if trimmed else "BariStore App"


def spki_matches(spki, pkcs1_public):
    return pkcs1_public in spki


def load_key():
    try:
        with open(state.mine("signing-key.der"), "rb") as f:
            return crypto.rsa_from_der(f.read())
    except (OSError, ValueError, TypeError):
        return None


def load_or_create_key():
    key = load_key()
    if key is not None:
        return key
    log("portal: generating a 2048-bit signing key")
    key = crypto.rsa_generate(2048)
    state.write_private(state.mine("signing-key.der"), crypto.rsa_to_der(key))
    return key


def build_csr(key):
    """PKCS#10 request, PEM, subject CN/O/C as Xcode's."""
    rdn = lambda o, v: der.set_of(der.seq(der.oid(o), v))
    subject = der.seq(rdn("2.5.4.6", der.printable("US")), rdn("2.5.4.10", der.utf8("BariStore")),
                      rdn("2.5.4.3", der.utf8("BariStore")))
    spki = der.seq(der.seq(der.oid("1.2.840.113549.1.1.1"), der.null()), der.bits(crypto.rsa_public_pkcs1(key)))
    info = der.seq(der.integer(0), subject, spki, der.ctx(0, b""))
    signature = crypto.rsa_sign_sha256(key, info)
    csr = der.seq(info, der.seq(der.oid("1.2.840.113549.1.1.11"), der.null()), der.bits(signature))
    b64 = base64.b64encode(csr).decode()
    lines = "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64))
    return "-----BEGIN CERTIFICATE REQUEST-----\n%s\n-----END CERTIFICATE REQUEST-----\n" % lines


class CertSummary:
    """A development certificate as Options › Apple ID › Certificates lists
    it: serial, the machine name the tool that made it gave, expiry (unix
    seconds), whether BariStore signs with it."""

    def __init__(self, serial, name, expires, current):
        self.serial, self.name, self.expires, self.current = serial, name, expires, current

    def json(self):
        return {"serial": self.serial, "name": self.name, "expires": self.expires, "current": self.current}


class Portal:
    def __init__(self, gs, account, tv=False):
        self.gs, self.account = gs, account
        self.tv = tv            # for an Apple TV: its devices and profiles are tvOS's

    def _headers(self):
        try:
            a = self.gs.portal_headers()
        except anisette.IdentityLost as e:
            log("portal: %s" % e)
            self.account.ended = True
            raise SessionEnded(gsa.SIGN_IN_LOST) from e
        except (RuntimeError, ValueError, KeyError, TypeError, OSError, http.HttpError) as e:
            raise HeadersUnavailable(str(e)) from e
        h = self.gs.base_headers(False)
        h.update(dict(a.pairs()))
        h["X-Apple-GS-Token"] = self.account.xcode_token
        h["X-Apple-I-Identity-Id"] = self.account.adsid
        return h

    def call(self, endpoint, team=None, body=None, watch=False):
        """`watch`: the request is about an Apple Watch or a watch app: the iOS service, told watchOS."""
        platform = "" if endpoint == "listTeams" else "ios/"
        url = "https://developerservices2.apple.com/services/QH65B2/%s%s.action?clientId=XABBG36SBA" % (
            platform, endpoint)
        body = dict(body or {})
        body.update({"clientId": "XABBG36SBA", "protocolVersion": "QH65B2",
                     "requestId": str(uuid.uuid4()).upper(), "userLocale": ["en_US"]})
        if team:
            body["teamId"] = team
        # Not listDevices: it lists every kind (as AltServer and Sidelight ask).
        if self.tv and endpoint in ("addDevice", "downloadTeamProvisioningProfile"):
            body.update({"DTDK_Platform": "tvos", "subPlatform": "tvOS"})
        elif watch:
            body["DTDK_Platform"] = "watchos"
        waits = list(RETRY_WAITS) if endpoint in READS else []
        while True:
            try:
                r = self.gs.http.post(url, headers=self._headers(),
                                      body=plistlib.dumps(body, fmt=plistlib.FMT_XML))
                text = r.read()
            except http.HttpError as e:
                if waits:
                    log("portal: %s: %s; again in %d s" % (endpoint, e, waits[0]))
                    time.sleep(waits.pop(0))
                    continue
                raise PortalError("developer services: %s" % e) from e
            try:
                reply = plistlib.loads(text)
                if not isinstance(reply, dict):
                    raise ValueError
                break
            except Exception:
                if waits and r.status >= 500:
                    log("portal: %s: HTTP %d; again in %d s" % (endpoint, r.status, waits[0]))
                    time.sleep(waits.pop(0))
                    continue
                if endpoint == "listTeams" and r.status == 403:
                    # The account's, not the request's: other tools get it for the same Apple IDs from every anisette
                    # server (iloader 713, siboot 11; issue 176).
                    log("portal: listTeams: HTTP 403: %s" % " ".join(text[:300].decode("utf-8", "replace").split()))
                    raise PortalError("Apple refuses this Apple ID its developer services (HTTP 403). Try another Apple ID.")
                message = "developer services answered HTTP %d: %s" % (r.status, text[:160].decode("utf-8", "replace"))
                if r.status == 401:
                    self.account.ended = True
                    raise SessionEnded(message)
                raise PortalError(message)
        code = reply.get("resultCode", 0)
        if isinstance(code, int) and code != 0:
            message = _s(reply, "userString") or _s(reply, "resultString") or "refused"
            log("portal: %s -> %d %s" % (endpoint, code, message))
            if code == SESSION_EXPIRED:
                self.account.ended = True
                raise SessionEnded(message, code)
            raise PortalError(message, code)
        return reply

    def teams(self):
        r = self.call("listTeams")
        return [Team(_s(t, "teamId"), _s(t, "name"), _s(t, "type"), is_free(t)) for t in _list(r, "teams")]

    def ensure_device(self, team, udid, name, watch=False):
        """Registers the device unless the team already has it; whether it did."""
        norm = lambda u: u.replace("-", "").lower()
        listed = _list(self.call("listDevices", team, watch=watch), "devices")
        if any(norm(_s(d, "deviceNumber")) == norm(udid) for d in listed):
            return False
        self.call("addDevice", team, {"deviceNumber": udid, "name": name}, watch)
        return True

    def certificates(self, team):
        return _list(self.call("listAllDevelopmentCerts", team), "certificates")

    def certificate_list(self, team):
        """The team's development certificates, newest expiry last."""
        key = load_key()
        modulus = crypto.rsa_public_pkcs1(key) if key is not None else None
        out = []
        for c in self.certificates(team):
            content = _content(c)
            try:
                info = der.cert_info(content)
            except ValueError:
                info = None
            expires = der.unix(c.get("expirationDate")) or (info.not_after if info else 0)
            current = bool(info and modulus and spki_matches(info.spki, modulus))
            name = _s(c, "machineName") or _s(c, "name") or "Unnamed"
            out.append(CertSummary(_serial(c), name, expires, current))
        out.sort(key=lambda c: c.expires)
        return out

    def revoke(self, team, serial):
        self.call("revokeDevelopmentCert", team, {"serialNumber": serial})

    def certificate(self, team):
        """Our development certificate and its key, reused while Apple still
        lists it; a new one otherwise. When the team has no room (7460),
        nothing is revoked here: a certificate BariStore cannot sign with is
        another tool's, or BariStore's on another device with this Apple ID,
        and revoking it stops that one's apps; the caller asks (CERTS_FULL)."""
        key = load_or_create_key()
        modulus = crypto.rsa_public_pkcs1(key)
        for c in self.certificates(team):
            content = _content(c)
            try:
                if spki_matches(der.cert_info(content).spki, modulus):
                    return DevCert.listed(c, content, key)
            except ValueError:
                pass
        machine_id = str(uuid.uuid4()).upper()
        submitted = self.call("submitDevelopmentCSR", team, {"csrContent": build_csr(key),
                                                             "machineName": MACHINE_NAME, "machineId": machine_id})
        request = submitted.get("certRequest") if isinstance(submitted.get("certRequest"), dict) else {}
        request_id = _s(request, "certRequestId")
        for c in self.certificates(team):
            content = _content(c)
            try:
                matches_key = spki_matches(der.cert_info(content).spki, modulus)
            except ValueError:
                matches_key = False
            if (request_id and _s(c, "certificateId") == request_id) or matches_key:
                cert = DevCert.listed(c, content, key)
                cert.machine_id = cert.machine_id or machine_id
                log("portal: new certificate")
                return cert
        raise PortalError("Apple issued a certificate but does not list it yet; try again in a minute")

    def adopt(self, team, cert_der, key):
        """Options › Apple ID › Certificates › Import: the key of a
        certificate the team still lists (BariStore's on another device,
        exported there) becomes the one BariStore signs with, so both devices
        sign with one certificate and neither has to revoke the other's."""
        try:
            info = der.cert_info(cert_der)
        except ValueError as e:
            raise PortalError(str(e)) from e
        if not spki_matches(info.spki, crypto.rsa_public_pkcs1(key)):
            raise PortalError("The key in the file does not belong to its certificate.")
        listed = next((c for c in self.certificates(team) if c.get("certContent") == cert_der), None)
        if listed is None:
            raise PortalError("This Apple ID does not list that certificate: it belongs to another Apple ID, or it "
                              "was revoked. Export it again where BariStore signs with it.")
        state.write_private(state.mine("signing-key.der"), crypto.rsa_to_der(key))
        return DevCert.listed(listed, cert_der, key).serial

    def app_ids(self, team):
        return [to_app_id(d) for d in _list(self.call("listAppIds", team), "appIds")]

    def add_app_id(self, team, identifier, name):
        r = self.call("addAppId", team, {"identifier": identifier, "name": clean_name(name)})
        if not isinstance(r.get("appId"), dict):
            raise PortalError("Apple created no App ID.")
        return to_app_id(r["appId"])

    def update_features(self, team, app, features):
        body = dict(features)
        body["appIdId"] = app.id
        r = self.call("updateAppId", team, body)
        return to_app_id(r["appId"]) if isinstance(r.get("appId"), dict) else app

    def group_ids(self, team, groups):
        """The portal's id of each app group of `groups`, created when
        missing: {group: id}, without those the team refuses."""
        have = {_s(g, "identifier"): _s(g, "applicationGroup")
                for g in _list(self.call("listApplicationGroups", team), "applicationGroupList")}
        out = {}
        for group in groups:
            if group not in have:
                try:
                    r = self.call("addApplicationGroup", team, {"identifier": group,
                                                                "name": clean_name("BariStore %s" % group)})
                except PortalError as e:
                    log("portal: cannot create group %s: %s" % (group, e))
                    continue
                made = r.get("applicationGroup")
                have[group] = _s(made, "applicationGroup") if isinstance(made, dict) else ""
            if have[group]:
                out[group] = have[group]
        return out

    def assign_groups(self, team, app, group_ids):
        """Enables App Groups on the App ID when it is off and gives it these
        groups, in place of those it has (a list, as AltSign sends it).
        False when the team refuses."""
        if app.features.get("APG3427HIY") is not True:
            try:
                self.update_features(team, app, {"APG3427HIY": True})
            except PortalError as e:
                log("portal: App Groups not enabled: %s" % e)
                return False
        try:
            self.call("assignApplicationGroupToAppId", team, {"appIdId": app.id, "applicationGroups": list(group_ids)})
            return True
        except PortalError as e:
            log("portal: the App Groups were not assigned: %s" % e)
            return False

    def profile(self, team, app, watch=False):
        r = self.call("downloadTeamProvisioningProfile", team, {"appIdId": app.id}, watch)
        p = r.get("provisioningProfile") if isinstance(r.get("provisioningProfile"), dict) else {}
        if not isinstance(p.get("encodedProfile"), bytes):
            raise PortalError("Apple sent no provisioning profile.")
        return bytes(p["encodedProfile"])

    def capabilities(self, team):
        """What an App ID of this team can be given: {an entitlement: the
        capability that puts it in the profile} (asked as Impactor asks)."""
        h = self._headers()
        h["Content-Type"] = "application/vnd.api+json"
        h["Accept"] = "application/json, text/plain, */*"
        h["X-Requested-With"] = "XMLHttpRequest"
        h["X-HTTP-Method-Override"] = "GET"
        try:
            r = self.gs.http.post("https://developerservices2.apple.com/services/v1/capabilities", headers=h, body=json.dumps(
                {"teamId": team, "urlEncodedQueryParams": "filter[platform]=IOS"}))
            text = r.read()
        except http.HttpError as e:
            raise PortalError(str(e)) from e
        try:
            listed = _list(json.loads(text), "data")
        except ValueError:
            listed = []
        out = {_s(e, "profileKey"): _s(c, "id") for c in listed for e in _list(c.get("attributes"), "entitlements")}
        if not out:
            raise PortalError("Apple listed no capabilities (HTTP %d)." % r.status)
        return out

    def add_capabilities(self, team, app, names):
        """Turns capabilities on for an App ID: those Apple took. All in one
        request, as one that names a few can take others off (issue 140:
        Increased Memory Limit alone took Extended Virtual Addressing off).
        Where Apple refuses it, they are added one by one: a free team has
        Increased Memory Limit and HealthKit, not Extended Virtual Addressing
        (HTTP 403). Needs a new profile and a reinstall to apply."""
        names = list(names)
        if self._add_capabilities(team, app, names):
            return names
        taken = []
        for name in names if len(names) > 1 else ():
            if taken + [name] != names and self._add_capabilities(team, app, taken + [name]):
                taken.append(name)
        return taken

    def _add_capabilities(self, team, app, names):
        """The PATCH that turns these on; whether Apple took it."""
        body = {"data": {
            "type": "bundleIds", "id": app.id,
            "attributes": {"hasExclusiveManagedCapabilities": False, "teamId": team, "bundleType": "bundle",
                           "identifier": app.identifier, "seedId": team, "name": app.name},
            "relationships": {"bundleIdCapabilities": {"data": [{
                "type": "bundleIdCapabilities",
                "attributes": {"settings": [], "enabled": True},
                "relationships": {"capability": {"data": {"id": name, "type": "capabilities"}}},
            } for name in names]}},
        }}
        h = self._headers()
        h["Content-Type"] = "application/vnd.api+json"
        h["Accept"] = "application/vnd.api+json"
        try:
            r = self.gs.http.patch("https://developerservices2.apple.com/services/v1/bundleIds/" + app.id, headers=h,
                                   body=json.dumps(body, separators=(",", ":")))
            text = r.read()
        except http.HttpError as e:
            raise PortalError(str(e)) from e
        if not r.ok:
            log("portal: %s refused for %s (HTTP %d): %s" % (
                ", ".join(names), app.identifier, r.status, " ".join(text[:200].decode("utf-8", "replace").split())))
        return r.ok
