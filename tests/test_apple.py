"""Apple sign-in on Linux, against a scripted GrandSlam: the SRP exchange
(s2k and s2k_fo, session data keyed on S or H(S)), what Apple's Status asks
for next (a code from the devices or by phone, hsc 409, `au=repair` for an
Apple ID without a second factor), the second factor's ways (texts and calls
per trusted number, the devices, again; nowhere to send one), the same
through BariStore's own HTTP client and GrandSlam's headers against a local
server playing Apple's endpoints (1.3.0's text-message codes failed there:
"'Headers' object is not iterable"). Anisette servers on
local ports: another server answering for an identity whose own server is
down (issue 53), one that cannot use it passed over without losing it, a
saved session's client info from another server, Manual asking only its
server, and a sign-in whose URL bag fails saying so. A saved session that
Apple refuses (its token, or the developer services' 1100) and one it could
not be asked about; the store then asks for a new token, else the password,
and does the task again.

    python3 -I tests/test_apple.py"""

import base64
import hashlib
import hmac
import http.server
import json
import os
import plistlib
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch BARISTORE_HOME)
from baristore import app as app_mod, crypto, http as bhttp, srp, state  # noqa: E402
from baristore.apple import anisette, gsa, portal  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402


class Headers:
    routing_info = "17106176"

    def cpd(self):
        return {"bootstrap": True}

    def pairs(self):
        return [("X-Apple-I-MD", "x")]


class Response:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body
        self.ok = 200 <= status < 300

    def read(self):
        return self.body


class Apple:
    """GrandSlam's two SRP requests, and the second factor's endpoints."""

    SESSION_KEY = b"k" * 32

    def __init__(self, password, status=None, protocol="s2k", key_on_hash=False, numbers=(), no_devices=False):
        self.password, self.status, self.protocol, self.key_on_hash = password, status or {}, protocol, key_on_hash
        self.numbers, self.no_devices = list(numbers), no_devices
        self.calls, self.code, self.refuse_send, self.refuses = [], "123456", None, False
        self.http = self

    # GrandSlam (gsa.GrandSlam's interface)
    def url(self, key):
        return "https://gsa.example/" + key

    def headers(self):
        return Headers()

    def base_headers(self, as_json):
        return {}

    def plist_post(self, url, body, extra=None):
        r = body["Request"]
        if r["o"] == "apptokens":       # the Xcode token, sealed with the session's key
            whole = b"000123com.apple.gs.xcode.auth"
            assert r["checksum"] == hmac.new(self.SESSION_KEY, b"apptokens" + whole, hashlib.sha256).digest()
            token = plistlib.dumps({"status-code": 200, "t": {"com.apple.gs.xcode.auth": {
                "token": "xcode-token", "expiry": 4102444800000}}})
            sealed = AESGCM(self.SESSION_KEY).encrypt(b"n" * 16, token, b"XYZ")
            return {"Status": {"ec": 0}, "et": b"XYZ" + b"n" * 16 + sealed}
        # As Apple since 2026-12-25: an exchange that does not name its app is turned away, whatever the account.
        if not (extra or {}).get("X-Apple-Client-App-Name") or r["u"] == "nobody@icloud.com" or self.refuses:
            return {"Status": {"ec": -20970, "em": "Your account information was entered incorrectly."}}
        if r["u"] == gsa.NOBODY:
            return {"Status": {"ec": -1, "em": "An unknown error occurred."}}
        if r["o"] == "init":
            self.email = r["u"]
            self.salt, iterations = os.urandom(16), 1000
            digest = hashlib.sha256(self.password.encode()).digest()
            pin = digest.hex().encode() if self.protocol == "s2k_fo" else digest
            x = srp.x_without_user(srp.GRANDSLAM, self.salt, hashlib.pbkdf2_hmac("sha256", pin, self.salt,
                                                                                  iterations, 32))
            self.server = srp.Server(srp.GRANDSLAM, self.email.encode(), self.salt, x)
            self.a = r["A2k"]
            return {"s": self.salt, "B": self.server.public(), "i": iterations, "c": "c-value", "sp": self.protocol,
                    "Status": {"ec": 0}}
        session = self.server.process(self.a)
        if r["M1"] != session.client_proof:
            return {"Status": {"ec": -20101, "em": "Your Apple ID or password was entered incorrectly."}}
        base = hashlib.sha256(session.premaster).digest() if self.key_on_hash else session.premaster
        key = hmac.new(base, b"extra data key:", hashlib.sha256).digest()
        iv = hmac.new(base, b"extra data iv:", hashlib.sha256).digest()[:16]
        spd = plistlib.dumps({"adsid": "000123", "GsIdmsToken": "token", "fn": "Test", "sk": self.SESSION_KEY, "c": b"c"})
        return {"M2": session.server_proof, "spd": crypto.aes_cbc(key, iv, crypto.pkcs7_pad(spd), True),
                "Status": dict({"ec": 0}, **self.status)}

    # The second factor's endpoints (gs.http)
    def get(self, url, headers=None):
        self.calls.append(("GET", url, None))
        if url == "https://gsa.apple.com/auth":
            return Response(200, json.dumps({"trustedPhoneNumbers": [
                {"id": i, "numberWithDialCode": shown, "pushMode": "voice" if calls else "sms"}
                for i, shown, calls in self.numbers], "noTrustedDevices": self.no_devices}).encode())
        if url.endswith("trustedDeviceSecondaryAuth"):
            return Response(200)
        if url.endswith("validateCode"):
            ok = headers["security-code"] == self.code
            return Response(200, plistlib.dumps({"Status": {"ec": 0 if ok else -21669}}))
        raise AssertionError(url)

    def put(self, url, headers=None, json=None):
        self.calls.append(("PUT", url, json))
        number = json["phoneNumber"]["id"]
        if self.refuse_send:
            return Response(self.refuse_send, b"")
        if number not in [n[0] for n in self.numbers]:
            return Response(412, _json({"trustedPhoneNumbers": [{"id": self.numbers[0][0]}]}))
        return Response(200, b"{}")

    def post(self, url, headers=None, json=None):
        self.calls.append(("POST", url, json))
        if json["securityCode"]["code"] == self.code:
            return Response(200, b"{}")
        return Response(400, _json({"serviceErrors": [{"code": "-21669", "message": "Incorrect code"}]}))


def _json(v):
    return json.dumps(v).encode()


class SignIn(unittest.TestCase):
    def login(self, apple, password="right"):
        return gsa.srp_login(apple, "a@example.com", password)

    def test_a_whole_sign_in_ends_with_the_xcode_token(self):
        """The password, a code from the devices, the password again and the token the developer services take, which a
        refresh renews with no password (issue 124: 1.7.0 could not open it)."""
        apple = Apple("right", status={"au": "trustedDeviceSecondaryAuth"})
        asked = []

        def ask(prompt):
            asked.append(prompt)
            apple.status = {}       # Apple wants no code once it took one
            return "123456"
        account = gsa.login_on(apple, "a@example.com", "right", ask)
        self.assertEqual((len(asked), account.adsid, account.xcode_token), (1, "000123", "xcode-token"))
        self.assertTrue(account.token_fresh())
        account.xcode_token = ""
        gsa.app_token(apple, account)
        self.assertEqual(account.xcode_token, "xcode-token")

    def test_logged_in_and_the_session_data(self):
        for protocol in ("s2k", "s2k_fo"):
            for key_on_hash in (False, True):
                stage = self.login(Apple("right", protocol=protocol, key_on_hash=key_on_hash))
                self.assertEqual(stage[0], "logged_in")
                self.assertEqual(stage[1]["adsid"], "000123")

    def test_wrong_password(self):
        with self.assertRaises(gsa.WrongPassword):
            self.login(Apple("right"), "wrong")

    def test_an_unknown_address_is_not_called_a_wrong_password(self):
        with self.assertRaises(gsa.UnknownAccount) as e:
            gsa.srp_login(Apple("right"), "nobody@icloud.com", "right")
        self.assertIn("Check the email address", str(e.exception))

    def test_a_refusal_every_address_gets(self):
        apple = Apple("right")
        self.assertFalse(gsa.refuses_all(apple))
        apple.refuses = True
        self.assertTrue(gsa.refuses_all(apple))
        apple.plist_post = lambda *a: (_ for _ in ()).throw(RuntimeError("closed"))
        self.assertFalse(gsa.refuses_all(apple))        # not asked: the account's own answer stands

    def test_what_comes_next(self):
        self.assertEqual(self.login(Apple("right", {"au": "trustedDeviceSecondaryAuth"}))[::2],
                         ("devices", False))
        self.assertEqual(self.login(Apple("right", {"au": "secondaryAuth"}))[0], "phone")
        self.assertEqual(self.login(Apple("right", {"hsc": 409}))[::2], ("devices", True))
        # An Apple ID with no second factor: au=repair is signed in, even with hsc 409 (main 1.2.x's fix).
        self.assertEqual(self.login(Apple("right", {"au": "repair", "hsc": 409}))[0], "logged_in")


class SecondFactor(unittest.TestCase):
    NUMBERS = [(1, "+90 ••• •• 12", False), (3, "+1 ••• 77", True)]

    def run_with(self, apple, answers, by_phone=False, sent=False):
        asked = []

        def ask(prompt):
            asked.append(prompt)
            return answers.pop(0) if answers else None

        gsa.second_factor(apple, {"adsid": "1", "GsIdmsToken": "t"}, by_phone, sent, ask)
        return asked

    def test_ways_offered(self):
        apple = Apple("x", numbers=self.NUMBERS)
        asked = self.run_with(apple, ["123456"])
        labels = [label for _, label in asked[0].options]
        self.assertEqual(labels, ["Text +90 ••• •• 12", "Call +90 ••• •• 12", "Call +1 ••• 77",
                                  "Send it to my Apple devices", "Send the code again"])
        self.assertIn("Apple devices", asked[0].message)
        self.assertEqual(apple.calls[-1][0], "GET")       # validated with the devices

    def test_another_way_then_the_code(self):
        apple = Apple("x", numbers=self.NUMBERS)
        asked = self.run_with(apple, ["call:3", "123456"])
        self.assertIn("Apple is calling +1 ••• 77", asked[1].message)
        self.assertEqual(apple.calls[-2][2], {"phoneNumber": {"id": 3}, "mode": "voice"})
        self.assertEqual(apple.calls[-1][2]["mode"], "voice")

    def test_wrong_code_then_right(self):
        apple = Apple("x", numbers=self.NUMBERS)
        asked = self.run_with(apple, ["text:1", "654321", "123456"], by_phone=False)
        self.assertTrue(asked[2].message.startswith("That code was wrong."))

    def test_by_phone_texts_the_first_number_that_takes_texts(self):
        apple = Apple("x", numbers=[(3, "+1 ••• 77", True), (5, "+44 ••• 01", False)])
        asked = self.run_with(apple, ["123456"], by_phone=True)
        self.assertEqual(apple.calls[1][2], {"phoneNumber": {"id": 5}, "mode": "sms"})
        self.assertIn("texted to +44 ••• 01", asked[0].message)

    def test_412_names_the_number_apple_has(self):
        apple = Apple("x", numbers=[(4, "+90 ••• 44", False)])
        self.run_with(apple, ["text:9", "123456"])
        puts = [c[2]["phoneNumber"]["id"] for c in apple.calls if c[0] == "PUT"]
        self.assertEqual(puts, [9, 4])

    def test_nowhere_to_send_a_code(self):
        with self.assertRaises(gsa.NoCode):
            self.run_with(Apple("x", no_devices=True), [])

    def test_refused_before_a_choice_is_nocode_after_one_a_hint(self):
        apple = Apple("x", numbers=self.NUMBERS)
        apple.refuse_send = 403
        with self.assertRaises(gsa.NoCode):
            self.run_with(apple, [], by_phone=True)
        apple = Apple("x", numbers=self.NUMBERS)
        apple.refuse_send = 403
        asked = self.run_with(apple, ["text:1", "123456"])
        self.assertTrue(asked[1].message.startswith("Apple did not send it that way (HTTP 403)"))

    def test_cancel(self):
        with self.assertRaises(gsa.Cancelled):
            self.run_with(Apple("x", numbers=self.NUMBERS), [])


class AppleOverHttp(http.server.BaseHTTPRequestHandler):
    """Apple's second-factor endpoints on a local port, as they answer
    (xtool #424, iloader #814): what each request carried is recorded."""
    seen = []
    numbers = [{"id": 2, "numberWithDialCode": "+90 ••• •• 12", "pushMode": "sms"},
               {"id": 3, "numberWithDialCode": "+1 ••• 77", "pushMode": "voice"}]

    def log_message(self, *a):
        pass

    def answer(self, status, body=b"", kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def record(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        self.seen.append((self.command, self.path, dict(self.headers), body))
        return body

    def do_GET(self):
        self.record()
        if self.path == "/auth":
            return self.answer(200, _json({"trustedPhoneNumbers": self.numbers, "noTrustedDevices": False}))
        if self.path == "/trustedDeviceSecondaryAuth":
            return self.answer(200, b"", "text/plain")
        if self.path == "/validateCode":
            ok = self.headers.get("security-code") == "123456"
            return self.answer(200, plistlib.dumps({"Status": {"ec": 0 if ok else -21669}}), "text/x-xml-plist")
        self.answer(404)

    def do_PUT(self):
        body = self.record()
        if self.path == "/auth/verify/phone":
            if body["phoneNumber"]["id"] not in [n["id"] for n in self.numbers]:
                return self.answer(412, _json({"trustedPhoneNumbers": [self.numbers[0]]}))
            return self.answer(200, _json({"trustedPhoneNumber": self.numbers[0]}))
        self.answer(404)

    def do_POST(self):
        body = self.record()
        if self.path == "/auth/verify/phone/securitycode":
            if body["securityCode"]["code"] == "123456":
                return self.answer(200, b"{}")
            return self.answer(400, _json({"serviceErrors": [{"code": "-21669", "message": "Incorrect code"}]}))
        self.answer(404)


class LocalApple(bhttp.Client):
    """BariStore's HTTP client, its requests for gsa.apple.com sent to the local server."""

    def __init__(self, base):
        super().__init__(timeout=10, fresh=True)
        self.base = base

    def request(self, method, url, **kw):
        return super().request(method, url.replace("https://gsa.apple.com", self.base), **kw)


class GrandSlamOverHttp:
    """gsa.GrandSlam as sign-in uses it, without the URL bag and the anisette
    server: its own headers and HTTP client."""
    base_headers = gsa.GrandSlam.base_headers

    def __init__(self, base):
        self.http = LocalApple(base)
        self.info = {"client_info": "<MacBookPro18,3> <Mac OS X;26.6;25F84>", "user_agent": "akd/1.0"}

    def headers(self):
        from baristore.apple import anisette
        return anisette.Headers("machine", "otp", "17106176", "device-id")

    def url(self, key):
        return "https://gsa.apple.com/" + key


class SecondFactorOverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AppleOverHttp)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.gs = GrandSlamOverHttp("http://127.0.0.1:%d" % cls.server.server_address[1])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        AppleOverHttp.seen = []

    def run_with(self, answers, by_phone):
        asked = []

        def ask(prompt):
            asked.append(prompt)
            return answers.pop(0) if answers else None

        gsa.second_factor(self.gs, {"adsid": "000123", "GsIdmsToken": "token"}, by_phone, False, ask)
        return asked

    def test_a_text_message_code(self):
        # Apple asks for a text (secondaryAuth): a wrong code, then the right one.
        asked = self.run_with(["654321", "123456"], by_phone=True)
        self.assertIn("texted to +90 ••• •• 12", asked[0].message)
        self.assertTrue(asked[1].message.startswith("That code was wrong."))
        calls = [(m, p, b) for m, p, _, b in AppleOverHttp.seen]
        self.assertEqual(calls, [
            ("GET", "/auth", None),
            ("PUT", "/auth/verify/phone", {"phoneNumber": {"id": 2}, "mode": "sms"}),
            ("POST", "/auth/verify/phone/securitycode",
             {"securityCode": {"code": "654321"}, "phoneNumber": {"id": 2}, "mode": "sms"}),
            ("POST", "/auth/verify/phone/securitycode",
             {"securityCode": {"code": "123456"}, "phoneNumber": {"id": 2}, "mode": "sms"})])
        for method, _, headers, _ in AppleOverHttp.seen:
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(headers["Accept"], "application/json")
            self.assertEqual(headers["X-Apple-Identity-Token"], base64.b64encode(b"000123:token").decode())
            self.assertEqual((headers["X-Apple-I-MD"], headers["X-Apple-I-MD-M"]), ("otp", "machine"))
            self.assertEqual(headers["X-Apple-I-MD-RINFO"], "17106176")
            self.assertEqual(headers["X-Mme-Client-Info"], self.gs.info["client_info"])

    def test_a_call_another_number_and_the_devices(self):
        # The devices first; then a call to the second number; a number Apple
        # does not have (412) becomes the one it names; then the devices again.
        asked = self.run_with(["call:3", "text:9", "devices", "123456"], by_phone=False)
        self.assertIn("Apple is calling +1 ••• 77", asked[1].message)
        sent = [(p, b) for m, p, _, b in AppleOverHttp.seen if m in ("PUT", "GET") and p != "/auth"]
        self.assertEqual(sent, [
            ("/trustedDeviceSecondaryAuth", None),
            ("/auth/verify/phone", {"phoneNumber": {"id": 3}, "mode": "voice"}),
            ("/auth/verify/phone", {"phoneNumber": {"id": 9}, "mode": "sms"}),
            ("/auth/verify/phone", {"phoneNumber": {"id": 2}, "mode": "sms"}),
            ("/trustedDeviceSecondaryAuth", None),
            ("/validateCode", None)])
        self.assertEqual(AppleOverHttp.seen[-1][2]["security-code"], "123456")
        self.assertEqual(AppleOverHttp.seen[-1][2]["Content-Type"], "text/x-xml-plist")

    def test_json_requests_take_any_headers(self):
        # Headers, a dict, pairs or none, never changed by the request.
        h = bhttp.Headers([("X-One", "1")])
        for headers in (h, {"X-One": "1"}, [("X-One", "1")], None):
            r = self.gs.http.put("https://gsa.apple.com/auth/verify/phone", headers=headers,
                                 json={"phoneNumber": {"id": 2}, "mode": "sms"})
            r.read()
            self.assertEqual(r.status, 200)
            self.assertEqual(AppleOverHttp.seen[-1][2]["Content-Type"], "application/json")
        self.assertEqual(h.pairs, [("X-One", "1")])
        self.assertEqual(bhttp.Headers(h).pairs, h.pairs)


MAC = "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"


class AnisetteServer(http.server.BaseHTTPRequestHandler):
    """An anisette v3 server on a local port: it computes headers from any
    identity (`ok`), or refuses one its ADI did not make (`refuse`)."""

    def log_message(self, *a):
        pass

    def answer(self, d):
        body = _json(d)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.asked.append(self.path)
        self.answer({"client_info": self.server.client_info, "user_agent": "akd/1.0"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        self.server.asked.append(self.path)
        if self.server.mode == "refuse":
            return self.answer({"result": "GetHeadersError",
                                "message": "provision.adi.ADIException: not provisioned (-45061)"})
        self.answer({"result": "Headers", "X-Apple-I-MD-M": "machine-" + body["identifier"],
                     "X-Apple-I-MD": "otp", "X-Apple-I-MD-RINFO": "17106176"})


def anisette_server(mode="ok", client_info=MAC):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AnisetteServer)
    s.mode, s.client_info, s.asked = mode, client_info, []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, "http://127.0.0.1:%d" % s.server_address[1]


def closed_port(test):
    """An address nothing listens at: a server that does not answer. Its port
    stays bound, not listening, until `test` ends: closed, it was handed to a
    server started after it (GitHub's runner, 1.5.0's release)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    test.addCleanup(s.close)
    return "http://127.0.0.1:%d" % s.getsockname()[1]


class AnisetteFallback(unittest.TestCase):
    def setUp(self):
        self.servers = []
        self.saved = (anisette.SERVERS, gsa.URL_BAG, anisette.SERVER_LIST)
        anisette.SERVER_LIST = closed_port(self) + "/servers.json"
        self.down = closed_port(self)
        self.refusing, self.refusing_url = self.start("refuse")
        self.ok, self.ok_url = self.start()
        self.other, self.other_url = self.start(client_info="<iMac20,1> <Mac OS X;13.5;22G74>")
        anisette.SERVERS = [self.down, self.refusing_url, self.ok_url, self.other_url]
        state.save_settings({"anisette": ""})

    def tearDown(self):
        anisette.SERVERS, gsa.URL_BAG, anisette.SERVER_LIST = self.saved
        state.save_settings({"anisette": ""})
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def start(self, mode="ok", client_info=MAC):
        s, url = anisette_server(mode, client_info)
        self.servers.append(s)
        return s, url

    def identity(self, server, claim=anisette.CURRENT_MAC, info=MAC):
        """An identity `server` made, as sign-in leaves it."""
        a = anisette.Anisette.for_claim(server, {"client_info": info, "user_agent": "akd/1.0"}, claim)
        a.adi_pb = b"provisioned"
        a._save()
        return a

    def test_another_server_answers_while_the_identity_s_own_is_down(self):
        a = self.identity(self.down)
        h = a.headers(gsa.http_client(), None)
        # The same identity, from the first server that can use it; the one
        # that cannot (another ADI) was passed over, and nothing was forgotten.
        self.assertEqual(h.machine_id, "machine-" + base64.b64encode(a.keychain_id).decode())
        self.assertEqual(a.via, self.ok_url)
        self.assertEqual(self.refusing.asked, ["/v3/get_headers"])
        self.assertEqual(anisette.Anisette(self.down, a.info).adi_pb, b"provisioned")
        # It stays the one asked, in a later run too.
        a.headers(gsa.http_client(), None)
        anisette.Anisette(self.down, a.info).headers(gsa.http_client(), None)
        self.assertEqual(self.refusing.asked, ["/v3/get_headers"])
        self.assertEqual(self.ok.asked, ["/v3/get_headers"] * 3)

    def test_only_the_identity_s_own_server_can_say_it_is_lost(self):
        a = self.identity(self.refusing_url)
        gs = GrandSlamOverHttp(self.down)
        with self.assertRaises(anisette.IdentityLost):     # forgotten, then provisioning (no socket here) fails
            a.headers(gsa.http_client(), gs)
        # A new identity that cannot be made is no lost one: a server or a network did not answer.
        with self.assertRaises(RuntimeError) as e:
            anisette.Anisette(self.refusing_url, a.info).headers(gsa.http_client(), gs)
        self.assertNotIsInstance(e.exception, anisette.IdentityLost)
        self.assertIsNone(anisette.Anisette(self.refusing_url, a.info).adi_pb)
        self.assertEqual(self.ok.asked, [])

    def test_nothing_answers(self):
        anisette.SERVERS = [self.down, self.refusing_url]
        a = self.identity(self.down)
        with self.assertRaises(RuntimeError) as e:
            a.headers(gsa.http_client(), None)
        self.assertEqual(str(e.exception), anisette.NO_USE)
        self.assertEqual(anisette.Anisette(self.down, a.info).adi_pb, b"provisioned")
        anisette.SERVERS = [self.down]
        with self.assertRaises(anisette.Unusable) as e:
            a.headers(gsa.http_client(), None)
        self.assertEqual(str(e.exception), anisette.NO_ANSWER)
        # A chosen server is named, in setup too.
        state.save_settings({"anisette": self.down})
        for ask in (lambda: a.headers(gsa.http_client(), None), lambda: gsa.login("a@example.com", "p", None, lambda s: None)):
            with self.assertRaises((RuntimeError, gsa.Other)) as e:
                ask()
            self.assertEqual(str(e.exception), anisette.ALONE_NO_ANSWER % self.down)

    def test_manual_asks_only_its_server(self):
        self.assertEqual(anisette.fallbacks(self.down), [self.refusing_url, self.ok_url, self.other_url])
        state.save_settings({"anisette": self.other_url})
        self.assertEqual(anisette.fallbacks(self.down), [self.other_url])
        self.assertEqual(anisette.fallbacks(self.other_url), [])

    def test_a_saved_session_s_client_info_from_another_server(self):
        client = gsa.http_client()
        # The current-Mac claim: any server naming a Mac gives the same identity.
        self.identity(self.down)
        adv = anisette.advertised_for(client, self.down, anisette.CURRENT_MAC)
        self.assertEqual(adv["client_info"], MAC)
        # The advertised claim: only a server advertising the info the
        # identity was made under.
        self.identity(self.down, anisette.ADVERTISED, "<iMac20,1> <Mac OS X;13.5;22G74>")
        adv = anisette.advertised_for(client, self.down, anisette.ADVERTISED)
        self.assertEqual(adv["client_info"], "<iMac20,1> <Mac OS X;13.5;22G74>")
        anisette.SERVERS = [self.down, self.ok_url]
        with self.assertRaises(RuntimeError) as e:
            anisette.advertised_for(client, self.down, anisette.ADVERTISED)
        self.assertIn(self.down, str(e.exception))
        self.assertIsInstance(e.exception, anisette.IdentityLost)       # ok_url answered, for another Mac
        anisette.SERVERS = [self.down]
        with self.assertRaises(RuntimeError) as e:
            anisette.advertised_for(client, self.down, anisette.ADVERTISED)
        self.assertNotIsInstance(e.exception, anisette.IdentityLost)

    def test_an_identity_apple_calls_a_mismatch_is_made_anew(self):
        """-29004 stays with an identity: each is forgotten and another made, 5 on each of two servers, all on a
        chosen one, each with a serial number of its own; the one Apple takes is kept."""
        from unittest.mock import patch
        used, bags, serials = [], [], []

        class Gs:
            def __init__(self, server, adv, claim):
                bags.append((server, claim))
                self.anisette_lock, self.info = threading.Lock(), anisette.claim_info(claim, adv)
                self.anisette = anisette.Anisette.for_claim(server, adv, claim)

        def login_on(gs, email, password, ask):
            if gs.anisette.adi_pb is None:
                gs.anisette.adi_pb = b"provisioned"
                gs.anisette._save()
            used.append(gs.anisette.keychain_id)
            serials.append(gs.anisette.serial)
            if len(used) <= refusals:
                gsa.check({"Status": {"ec": -29004, "em": "possible environment mismatch"}})
            if fails:
                raise gsa.Other("anisette provisioning socket: closed")
            return "account"
        anisette.SERVERS = [self.ok_url, self.other_url, self.down]
        first, second = (self.ok_url, anisette.CURRENT_MAC), (self.other_url, anisette.CURRENT_MAC)
        for chosen, refusals, fails, tries, where in (
                ("", 3, False, 4, [first]), ("", 7, False, 8, [first, second]), ("", 99, False, 10, [first, second]),
                (self.ok_url, 99, False, 10, [first]), (self.ok_url, 5, True, 6, [first])):
            with self.subTest(chosen=chosen, refusals=refusals, fails=fails):
                state.save_settings({"anisette": chosen})
                used.clear()
                bags.clear()
                serials.clear()
                said = []
                with patch.object(gsa, "GrandSlam", Gs), patch.object(gsa, "login_on", login_on):
                    if tries > refusals and not fails:
                        gs, account = gsa.login("someone@example.com", "password", None, said.append)
                        self.assertEqual(account, "account")
                        self.assertEqual(anisette.Anisette(gs.route[0], gs.info).keychain_id, used[-1])
                        gs.anisette.forget()
                    else:
                        with self.assertRaises(gsa.Other if fails else gsa.IdentityRefused) as e:
                            gsa.login("someone@example.com", "password", None, said.append)
                        if not fails:
                            self.assertIn("Your Apple ID is fine", str(e.exception))
                self.assertEqual((len(used), len(set(used)), bags), (tries, tries, where))
                self.assertEqual(said[1], "Signing in to Apple (attempt 2)")
                self.assertEqual(len(set(serials)), tries)

    def test_a_sign_in_apple_refuses_whoever_asks(self):
        """Issues 188, 190: -20970 for every address is not the address. Each client is tried with an identity of its
        own, and the page says so; an address Apple does not know ends at once."""
        from unittest.mock import patch
        used = []

        def login_on(gs, email, password, ask):
            used.append(gs.anisette.keychain_id)
            gsa.check({"Status": {"ec": -20970, "em": "Your account information was entered incorrectly."}})

        class Gs:
            def __init__(self, server, adv, claim):
                self.anisette_lock, self.info = threading.Lock(), anisette.claim_info(claim, adv)
                self.anisette = anisette.Anisette.for_claim(server, adv, claim)
        anisette.SERVERS = [self.ok_url, self.other_url, self.down]
        for all_of_them, tries, error in ((True, 4, gsa.RequestRefused), (False, 1, gsa.UnknownAccount)):
            used.clear()
            with patch.object(gsa, "GrandSlam", Gs), patch.object(gsa, "login_on", login_on), \
                    patch.object(gsa, "refuses_all", lambda gs: all_of_them), self.assertRaises(error):
                gsa.login("someone@example.com", "password", None, lambda s: None)
            self.assertEqual((len(used), len(set(used))), (tries, tries))

    def test_the_serial_number_every_sideloader_sent_is_changed(self):
        """An identity made with it goes on with another number: at a sign-in, and in a saved session once Apple refuses
        its token for it."""
        from unittest.mock import patch
        adv = {"client_info": MAC, "user_agent": ""}
        a = anisette.Anisette.for_claim(self.ok_url, adv, anisette.CURRENT_MAC)
        a.adi_pb, a.serial = b"made", anisette.SHARED
        a._save()
        state.write_private(state.mine("anisette-server"), "%s\n%s\n%s\n" % (self.ok_url, anisette.CURRENT_MAC, MAC))
        gsa.Account("a@b.c", "1", "t", b"k" * 32, b"c").save()
        sent = []

        def app_token(gs, account):
            sent.append(gs.anisette.serial)
            if gs.anisette.serial == anisette.SHARED or ended:
                gsa.check({"Status": {"ec": -20970, "em": "no"}})
        ended = False
        bag = patch.object(gsa.GrandSlam, "__init__", lambda gs, server, adv, claim: gs.__dict__.update(
            anisette=anisette.Anisette.for_claim(server, adv, claim)))
        with bag, patch.object(gsa, "app_token", app_token):
            gs, _ = gsa.resume()
            self.assertEqual((sent[0], len(sent), sent[1]), (anisette.SHARED, 2, gs.anisette.serial))
            kept = anisette.Anisette(self.ok_url, a.info)
            self.assertEqual((kept.keychain_id, kept.adi_pb, kept.serial), (a.keychain_id, b"made", sent[1]))
            ended = True
            with self.assertRaises(gsa.SessionEnded):
                gsa.resume()
        self.assertEqual(len(sent), 3)      # its own number: no second try
        a.forget()

    def test_an_identity_keeps_the_serial_number_it_was_made_with(self):
        """Apple takes a new one only when both provisioning requests have it; one from before 1.7.5 goes on without."""
        from unittest.mock import patch
        sent = []

        class Socket:
            def __init__(self, *a, **k):
                self.told = [{"result": "GiveIdentifier"}, {"result": "GiveStartProvisioningData"},
                             {"result": "GiveEndProvisioningData", "cpim": "x"},
                             {"result": "ProvisioningSuccess", "adi_pb": base64.b64encode(b"made").decode()}]

            def next_text(self, timeout):
                return json.dumps(self.told.pop(0))

            def send_text(self, text):
                pass

            def close(self):
                pass

        class Gs:
            def url(self, key):
                return key

            def plist_post(self, url, body, extra=None):
                sent.append((url, extra.get("X-Apple-I-SRL-NO")))
                return {}
        a = anisette.Anisette.for_claim(self.ok_url, {"client_info": MAC, "user_agent": ""}, anisette.CURRENT_MAC)
        a.forget()
        with patch.object(bhttp, "websocket", Socket):
            h = a.headers(gsa.http_client(), Gs())
        self.assertRegex(a.serial, "^[0-9C-Z]{10}$")
        self.assertEqual(sent, [("midStartProvisioning", a.serial), ("midFinishProvisioning", a.serial)])
        self.assertEqual(dict(h.pairs())["X-Apple-I-SRL-NO"], a.serial)
        self.assertEqual(h.cpd()["X-Apple-I-SRL-NO"], a.serial)
        self.assertEqual(h.cpd()["X-Apple-I-MD-LU"], a.local_user())
        self.assertEqual(anisette.Anisette(self.ok_url, a.info).serial, a.serial)
        with open(a.state_path(), "rb") as f:
            old = plistlib.load(f)
        del old["serial"]
        state.write_private(a.state_path(), plistlib.dumps(old))
        before = anisette.Anisette(self.ok_url, a.info)
        self.assertEqual((before.adi_pb, before.serial), (b"made", ""))
        self.assertNotIn("X-Apple-I-SRL-NO", before.headers(gsa.http_client(), None).cpd())
        before.forget()

    def test_a_sign_in_without_apple_s_url_bag_says_so(self):
        gsa.URL_BAG, anisette.SERVER_LIST = closed_port(self) + "/lookup", closed_port(self) + "/servers.json"
        anisette.SERVERS = [self.ok_url, self.other_url]
        with self.assertRaises(gsa.Other) as e:
            gsa.login("someone@example.com", "password", lambda p: None, lambda s: None)
        self.assertIn("connection refused", str(e.exception))
        self.assertNotIn("anisette", str(e.exception))
        # Both claims on the first server; no other server is asked.
        self.assertEqual(self.ok.asked, ["/v3/client_info"])
        self.assertEqual(self.other.asked, [])
        # One failure is enough to say it: a chosen server that is no Mac
        # has one claim.
        _, pc = self.start(client_info="<PC> <Windows;6.2(0,0);9200>")
        state.save_settings({"anisette": pc})
        with self.assertRaises(gsa.Other) as e:
            gsa.login("someone@example.com", "password", lambda p: None, lambda s: None)
        self.assertIn("connection refused", str(e.exception))


class SavedSession(unittest.TestCase):
    def setUp(self):
        self.real = (gsa.GrandSlam, gsa.app_token, anisette.advertised, gsa.resume)
        gsa.Account("someone@example.com", "000123", "token", b"k" * 32, b"c").save()

    def tearDown(self):
        gsa.GrandSlam, gsa.app_token, anisette.advertised, gsa.resume = self.real
        for name in ("account.plist", "anisette-server"):
            try:
                os.remove(state.path(name))
            except OSError:
                pass

    def test_apple_refusing_it_and_apple_not_asked(self):
        gsa._save_route("https://down.example", anisette.CURRENT_MAC, {"client_info": MAC, "user_agent": "akd/1.0"})
        self.assertEqual(gsa.saved_route()[2], {"client_info": MAC, "user_agent": "akd/1.0"})
        made = []
        identity = type("A", (), {"adi_pb": b"kept"})()
        gsa.GrandSlam = lambda server, adv, claim: (made.append((server, adv["client_info"], claim)),
                                                    type("Gs", (), {"anisette": identity})())[1]

        def asked(client, server):
            raise AssertionError("the route keeps what the server advertised")
        anisette.advertised = asked
        for error, ended in ((gsa.Refused("Apple error -22406 invalid"), True),
                             (gsa.WrongPassword("-22406 Your Apple ID or password was entered incorrectly."), True),
                             (gsa.IdentityRefused("-80045"), True),
                             (gsa.Refused("app token refused: {}"), True),
                             (gsa.IdentityLost("No compatible anisette server answered", False), True),
                             (gsa.Other("https://ani3.stikstore.app: it did not answer in time"), False),
                             (gsa.Stop("Apple locked this Apple Account"), False),
                             (gsa.ServiceRefused("HTTP 503"), False)):
            def refuse(gs, account, error=error):
                raise error
            gsa.app_token = refuse
            with self.assertRaises(gsa.SessionEnded if ended else RuntimeError) as e:
                gsa.resume()
            self.assertEqual(isinstance(e.exception, gsa.SessionEnded), ended, error)
            self.assertEqual(isinstance(e.exception, gsa.SignInLost), isinstance(error, gsa.IdentityLost), error)
        self.assertEqual(made[0], ("https://down.example", MAC, anisette.CURRENT_MAC))
        # Its identity gone (the server that made it said so): a new token cannot come, nobody is asked.
        identity.adi_pb = None
        gsa.app_token = lambda gs, account: self.fail("nothing to ask with")
        with self.assertRaises(gsa.SignInLost):
            gsa.resume()

    def test_saved_token_transient_and_persistent_503(self):
        from unittest.mock import patch
        gsa._save_route("https://down.example", anisette.CURRENT_MAC, {"client_info": MAC, "user_agent": "akd/1.0"})
        with patch.object(gsa, "GrandSlam"), patch.object(gsa.time, "sleep"), \
                patch.object(gsa, "app_token") as token, patch.object(gsa.Account, "save") as save:
            token.side_effect = [gsa.ServiceRefused("HTTP 503"), None]
            gsa.resume()
            self.assertEqual(token.call_count, 2)
            save.assert_called_once()
            token.reset_mock()
            token.side_effect = gsa.ServiceRefused("HTTP 503")
            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                gsa.resume()
            self.assertEqual(token.call_count, 2)
            save.assert_called_once()

    def test_a_route_from_before_1_4_4(self):
        state.write_private(state.path("anisette-server"), "https://ani3.stikstore.app\ncurrent-mac")
        self.assertEqual(gsa.saved_route(), ("https://ani3.stikstore.app", anisette.CURRENT_MAC, None))

    def test_the_developer_services_ending_it(self):
        class Reply:
            def __init__(self, status, body):
                self.status, self.body = status, body

            def read(self):
                return self.body

        class Gs:
            base_headers = gsa.GrandSlam.base_headers
            info = {"client_info": MAC, "user_agent": "akd/1.0"}

            def __init__(self, reply):
                self.http = type("Http", (), {"post": lambda _, url, **kw: reply})()

            def portal_headers(self):
                return anisette.Headers("machine", "otp", "17106176", "device-id")

        expired = plistlib.dumps({"resultCode": 1100, "resultString": "Your session has expired. Please log in."})
        for reply in (Reply(200, expired), Reply(401, b"Unauthorized")):
            account = gsa.Account.load()
            with self.assertRaises(portal.SessionEnded):
                portal.Portal(Gs(reply), account).call("listTeams")
            self.assertTrue(account.ended)
        account = gsa.Account.load()
        with self.assertRaises(portal.PortalError) as e:
            portal.Portal(Gs(Reply(200, plistlib.dumps({"resultCode": 35, "userString": "Invalid name"}))),
                          account).call("listTeams")
        self.assertNotIsInstance(e.exception, portal.SessionEnded)
        self.assertFalse(account.ended)

    def test_app_groups(self):
        """Every group an app came signed with (issue 156): the ones there are taken, others made, one Apple refuses
        left out; the App ID gets them in one request, as each replaces what it had."""
        asked = []

        def call(endpoint, team=None, body=None, watch=False):
            asked.append((endpoint, body))
            if endpoint == "listApplicationGroups":
                return {"applicationGroupList": [{"identifier": "group.a.T", "applicationGroup": "A1"}]}
            if endpoint == "addApplicationGroup":
                if "no" in body["identifier"]:
                    raise portal.PortalError("Refused.")
                return {"applicationGroup": {"applicationGroup": "NEW", "identifier": body["identifier"]}}
            return {}
        p = portal.Portal(None, None)
        p.call = call
        ids = p.group_ids("T", ["group.b.T", "group.no.T", "group.a.T"])
        self.assertEqual(ids, {"group.b.T": "NEW", "group.a.T": "A1"})
        self.assertEqual([e for e, _ in asked], ["listApplicationGroups"] + ["addApplicationGroup"] * 2)
        app = portal.AppId("id", "com.a.T", "A", {"APG3427HIY": True}, 0)
        self.assertTrue(p.assign_groups("T", app, ids.values()))
        self.assertEqual(asked[-1], ("assignApplicationGroupToAppId", {"appIdId": "id", "applicationGroups": ["NEW", "A1"]}))

    def test_no_anisette_server_taking_its_identity(self):
        def refused():
            raise anisette.IdentityLost("No compatible anisette server answered")
        account = gsa.Account.load()
        gs = type("Gs", (), {"portal_headers": staticmethod(refused), "http": gsa.http_client()})()
        with self.assertRaises(portal.SessionEnded) as e:
            portal.Portal(gs, account).call("listTeams")
        self.assertEqual(str(e.exception), gsa.SIGN_IN_LOST)
        self.assertTrue(account.ended)

    def test_a_lost_identity_asks_the_servers_again_then_for_the_password(self):
        def job(a):
            self.runs.append(1)
            if len(self.runs) == 1:
                raise gsa.SignInLost("refused")
            return "Done."
        store = self.store(None, renews=True)       # a server takes it this time
        self.assertEqual((store.run_job(job), self.asked), ("Done.", []))
        for answer in ("password", None):
            store = self.store(answer, renews=False, error=gsa.SignInLost("refused"))
            store.apple_pair = None                 # as App.apple leaves it
            if answer:
                self.assertEqual(store.run_job(job), "Done.")
                self.assertEqual(self.signed, [("someone@example.com", "password", True)])
            else:
                with self.assertRaises(app_mod.TaskError) as e:
                    store.run_job(job)
                self.assertEqual(str(e.exception), gsa.SIGN_IN_LOST)
            self.assertEqual(self.asked, [("password", "The saved sign-in of someone@example.com no longer works. "
                                                       "Enter its password to sign in again.")])

    def test_sign_in_again_is_offered_for_an_ended_sign_in_alone(self):
        offered = {"label": "Sign in again", "action": "reauthenticate"}
        cases = (
            (gsa.SignInLost("refused"), True), (gsa.SessionEnded("-22406"), True), (portal.SessionEnded("ended", 1100), True),
            (gsa.Other("https://ani.example: it did not answer in time"), False), (gsa.ServiceRefused("HTTP 503"), False),
            (gsa.Stop("Apple locked this Apple Account"), False), (portal.HeadersUnavailable("HTTP 502 × 4"), False),
            (portal.PortalError("Invalid name", 35), False), (gsa.WrongPassword("-20101"), False),
            (gsa.IdentityLost("No compatible anisette server answered (no headers × 4)", False), False),
            (app_mod.TaskError("Couldn't check the saved sign-in (HTTP 503). Try again."), False), (OSError("no route"), False))
        for renew in (True, False):
            for error, offer in cases:
                with self.subTest(error=error, renew=renew):
                    store = self.store(None, renews=False)      # no password is given
                    store.apple_pair = None

                    def fails(a):
                        raise error
                    self.assertTrue(store.spawn("Refreshing", {"action": "refresh_all"}, fails, renew))
                    with store.busy_lock:       # the task's end
                        task = store.i["task"]
                    self.assertTrue(task["done"] and task["error"])
                    self.assertEqual((task["next"], task["retry"]),
                                     (offered, None) if offer else (None, {"action": "refresh_all"}))
                    self.assertEqual(len(self.asked), 1 if offer and renew else 0)

    def store(self, answer, renews, error=None):
        """A store whose session the developer services refuse at a task's
        first run; `renews`: whether Apple gives the saved session a new
        token (else `error`). What it asked and whom it signed in are recorded."""
        store, self.asked, self.signed, self.runs = app_mod.App(), [], [], []
        store.i["setup"]["email"] = "someone@example.com"
        store.apple_pair = (None, fresh_account())

        def ask(kind, title, message, options=()):
            self.asked.append((kind, message))
            return answer
        store.ask = ask

        def resume():
            if not renews:
                raise error or gsa.SessionEnded("-22406")
            return None, fresh_account()
        gsa.resume = resume
        store.login = lambda email, password, again=False: (
            self.signed.append((email, password, again)), setattr(store, "apple_pair", (None, fresh_account())))
        return store

    def job(self, store):
        self.runs.append(1)
        account = store.apple()[1]
        if len(self.runs) == 1:
            account.ended = True                 # as Portal.call marks it
            raise app_mod.TaskError("Not refreshed: A: Your session has expired. Please log in. (Apple code 1100)")
        return "All apps are refreshed."

    def test_a_new_token_first(self):
        store = self.store(None, renews=True)
        self.assertEqual(store.run_job(self.job), "All apps are refreshed.")
        self.assertEqual((len(self.runs), self.asked, self.signed), (2, [], []))
        # The refused token was marked stale before Apple was asked for another.
        self.assertEqual(gsa.Account.load().xcode_expiry_ms, 0)

    def test_else_the_password(self):
        store = self.store("password", renews=False)
        self.assertEqual(store.run_job(self.job), "All apps are refreshed.")
        self.assertEqual([k for k, _ in self.asked], ["password"])
        self.assertIn("someone@example.com", self.asked[0][1])
        self.assertEqual(self.signed, [("someone@example.com", "password", True)])

    def test_cancelled_or_from_a_shortcut(self):
        store = self.store(None, renews=False)
        with self.assertRaises(app_mod.TaskError) as e:
            store.run_job(self.job)
        self.assertEqual(str(e.exception), "Apple ended the saved sign-in. Sign in again in Options.")
        self.assertEqual((len(self.runs), self.signed), (1, []))

    def test_refused_at_the_start_asks_at_once(self):
        store = self.store(None, renews=False)
        store.apple_pair = None
        resumed = []
        real = gsa.resume
        gsa.resume = lambda: (resumed.append(1), real())[1]
        with self.assertRaises(app_mod.TaskError):
            store.run_job(lambda a: a.apple())
        self.assertEqual((len(resumed), [k for k, _ in self.asked]), (1, ["password"]))

    def test_other_failures_are_not_a_sign_in(self):
        store = self.store("password", renews=True)
        store.apple_pair[1].ended = True         # refused before this task, which needs no Apple ID

        def fails(a):
            self.runs.append(1)
            raise app_mod.TaskError("This device is not paired yet.")
        with self.assertRaises(app_mod.TaskError):
            store.run_job(fails)
        self.assertEqual((len(self.runs), self.asked), (1, []))
        # And a network failure is said as one: nothing is asked.
        store.apple_pair = None
        gsa.resume = lambda: (_ for _ in ()).throw(RuntimeError("gsa.apple.com: it did not answer in time"))
        with self.assertRaises(app_mod.TaskError) as e:
            store.run_job(lambda a: a.apple())
        self.assertEqual(str(e.exception), "Couldn't check the saved sign-in (gsa.apple.com: it did not answer in "
                                           "time). Try again.")
        self.assertEqual(self.asked, [])


def fresh_account():
    a = gsa.Account.load()
    a.xcode_expiry_ms = int(time.time() * 1000) + 3600 * 1000
    return a


if __name__ == "__main__":
    unittest.main()
