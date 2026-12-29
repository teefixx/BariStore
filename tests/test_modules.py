"""Offline BSM lifecycle, consent, IPC, locale, archive and signing regressions."""
import os
import sys
import base64
import tempfile
import threading
import time
import tracemalloc
import zipfile
import io
import json
import plistlib
import struct
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
from baristore import install, modules as b, state, links, store
from baristore.sign import bundle, zipwriter
from baristore.device import services
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

MID = "org.example.notes"
OTHER = "org.example.second"
URL = "https://example.org/a.bsm"
PROXY = ("http", "10.0.0.2", 80, None, None)


def package(key=None, **args):
    m = dict(id=MID, name="Notes", version="1.0.0", author="Demo", apiVersion=1, processor=dict(rename="First"),
             settings=dict(processor=True), updateURL=URL)
    m.update(args)
    out = io.BytesIO()
    data = json.dumps(m).encode()
    with zipfile.ZipFile(out,"w") as z:
        z.writestr("module.json",data)
        if key:
            enc = lambda x: base64.b64encode(x).decode()
            sig = dict(key=enc(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)),signature=enc(key.sign(data)))
            z.writestr("signature.json", json.dumps(sig))
    return out.getvalue()


class Modules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, BARISTORE_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.m = b.Manager()
        self.a = Mock(modules=self.m)
        self.a.cancelled.is_set.return_value = False
        self.req = lambda op, **kw: self.m.request(self.a,dict(op=op,**kw))

    def add(self, **args):
        r = self.m.preview(package(**args))
        self.m.commit(r["token"])
        return r

    def options(self, req, original, origin="", **given):
        """How an app is signed once what the user approved is applied."""
        return b.process(self.a, b.approved(self.m, req, original, origin), "", install.Options(**given))[1]

    def test_reserved_and_damaged_records(self):
        with self.assertRaises(ValueError):
            self.add(id="manager.json")
        self.add()
        b.write(b.path(OTHER, "module.json"), {"manifest": "damaged"})
        self.assertEqual([r["manifest"]["id"] for r in b.listed()], [MID])
        # One it cannot read is listed as such, and can be removed.
        self.assertEqual([x["id"] for x in b.model()["broken"]], [OTHER])
        self.req("remove", id=OTHER)
        self.assertEqual(b.model()["broken"], [])
        b.safe_mode()
        self.assertFalse(b.config()["enabled"])
        self.assertTrue(b.record(MID)["enabled"])

    def test_bad_manifests(self):
        for changes in [dict(id="../account"),dict(id="A"),dict(apiVersion=True),dict(apiVersion=2),dict(code="hello"),
                        dict(version="1.0"),dict(destination=dict(mode="to",scheme="ashell")),
                        dict(sources=["file:///private"]),dict(language=dict(name="A",strings={"Allow":"Go"})),
                        dict(language=dict(name="A",strings={"Search":'" onpointerdown="x'})),
                        dict(processor={"password":"a"}),dict(icon="not base64"),dict(requests=["apple"]),
                        dict(wasm=base64.b64encode(b"\0asm\1\0\0\0\2\1\0").decode())]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.add(**changes)
        self.assertFalse(b.listed())

    def test_unknown_member(self):
        data = io.BytesIO(package())
        with zipfile.ZipFile(data,"a") as z:
            z.writestr("../apple.py","deny")
        with self.assertRaises(ValueError):
            self.m.preview(data.getvalue())

    def test_stale_review_and_rollback(self):
        a = self.add()
        with self.assertRaises(ValueError):
            self.m.commit(a["token"])
        pending = self.m.preview(package(version="1.0.1"))
        self.req("setting",id=MID,key="processor",value=False)
        with self.assertRaises(ValueError):
            self.m.commit(pending["token"])
        self.assertFalse(b.record(MID)["settings"]["processor"])

    def test_safe_mode(self):
        self.add()
        self.add(id=OTHER)
        self.req("toggle",id=OTHER,value=False)
        b.safe_mode()
        self.assertTrue(b.config()["safe"])
        with self.assertRaises(ValueError):
            self.m.plan([dict(id=MID, values=dict(rename=1))], MID)
        self.req("master",value=True)
        self.assertTrue(b.active(MID))
        with self.assertRaises(ValueError):
            b.active(OTHER)

    def test_module_settings_are_local(self):
        self.add(renameChoices=["First","Book"])
        picked = [dict(id=MID, values=dict(rename=2))]
        self.assertEqual(self.m.plan(picked, MID)["changes"], dict(rename="Book"))
        self.assertNotIn("choice", b.record(MID))
        self.assertFalse(os.path.exists(state.path("settings.json")))
        with self.assertRaises(ValueError):
            self.req("setting",id=MID,key="theme",value=False)
        self.req("remove",id=MID)
        self.assertFalse(os.path.exists(b.path(MID)))

    def test_conflicts_and_approval(self):
        self.add()
        self.add(id=OTHER, processor=dict(rename="Second"))
        selected = [dict(id=MID, values=dict(rename=1)), dict(id=OTHER, values=dict(rename=1))]
        with self.assertRaises(ValueError):
            self.m.plan(selected, MID)
        selected.pop()
        plan = self.m.plan(selected, MID)
        request = dict(processors=selected, approval=plan)
        self.assertEqual(self.options(request, MID, rename="User").rename, "First")
        # An approval holds while the module is the same and in use, whatever else changed meanwhile (issue 102).
        self.req("toggle", id=OTHER, value=False)
        self.m.check()
        self.assertEqual(self.options(request, MID.upper()).rename, "First")
        self.req("master", value=False)
        with self.assertRaises(ValueError):
            self.options(request, MID)
        self.req("master", value=True)
        self.assertEqual(self.options(request, MID).rename, "First")
        self.m.commit(self.m.preview(package(version="1.0.1"))["token"])
        with self.assertRaises(ValueError):
            self.options(request, MID)

    def test_review_http_round_trip(self):
        from baristore import web
        self.add(targets=[MID])
        self.a.busy.return_value = False
        selected = [dict(id=MID, values=dict(rename=1))]
        response = web.action(self.a, dict(action="modules", op="plan", id=MID, selected=selected, original=MID), None)
        self.assertTrue(response["ok"])
        req = json.loads(json.dumps(dict(processors=selected, approval=response["plan"])))
        opts = self.options(req, MID)
        self.assertEqual(opts.rename, "First")
        req["approval"]["changes"]["rename"] = "Tampered"
        with self.assertRaises(ValueError):
            self.options(req, MID)

    def test_explicit_conflict(self):
        self.add(conflicts=[OTHER])
        self.add(id=OTHER, processor={"increased_memory":True}, settings={})
        with self.assertRaises(ValueError):
            self.m.plan([dict(id=OTHER, values=dict(increased_memory=1)),dict(id=MID, values=dict(rename=1))], MID)

    def test_scoped_options_and_changed_identifier(self):
        feature = dict(id="edition", title="Edition", default=2, targets=[MID],
                       choices=[dict(label=v, changes=dict(rename=v)) for v in ["Personal", "Work"]])
        memory = dict(id="heavy", title="Large files", default=False, changes={"entitlements":{b.MEMORY:True}})
        self.add(processor={}, settings={}, targets=[MID,OTHER], installOptions=[feature,memory])
        self.assertEqual([c["default"] for c in b.model()["items"][0]["controls"]], [2,0])
        choice = [dict(id=MID, values=dict(edition=1,heavy=1))]
        plan = self.m.plan(choice, MID)
        self.assertEqual(plan["changes"], {"rename":"Personal","increased_memory":True})
        request = dict(processors=choice, approval=plan, custom_id="org.custom.copy")
        self.assertTrue(self.options(request, MID).increased_memory)
        for bad in [OTHER, "org.custom.copy", MID+".TEAM"]:
            with self.assertRaises(ValueError):
                self.options(request, bad)
        for index in [0,3,-1,True]:
            with self.assertRaises(ValueError):
                self.m.plan([dict(id=MID,values=dict(edition=index))],MID)
        copy = install.Installed(original_id=MID,bundle_id="org.custom.copy.TEAM",ipa_id=MID)
        self.assertTrue(b.in_folder(copy, dict(id=MID, folder=[MID.upper()])))
        self.assertFalse(b.in_folder(copy, dict(id=MID, folder=[copy.bundle_id])))

    def test_unknown_entitlement_and_duplicate_controls(self):
        opt = dict(id="special",title="Read",changes=dict(entitlements={"unknown":True}))
        with self.assertRaises(ValueError):
            self.add(installOptions=[opt])
        opt["changes"] = dict(rename="Special")
        with self.assertRaises(ValueError):
            self.add(installOptions=[opt,opt])
        with self.assertRaises(ValueError):
            self.add(installOptions=[dict(opt, targets=[])])

    def test_module_without_apps_or_processor(self):
        minimal = dict(id=MID, apiVersion=1, name="News", author="Editor", version="1.0.0",
                       news=[dict(title="Release",body="Now available")])
        self.assertEqual(b.controls(b.validate(minimal)),[])
        self.assertEqual(b.offers(minimal),[])

    def test_runtime_package_and_scoped_preferences(self):
        with open(os.path.join(os.path.dirname(__file__), "../docs/modules/examples/edition.json")) as f:
            manifest = json.load(f)
        mid = manifest["id"]
        manifest["preferences"] = {"work": {"title": "Work", "default": True}}
        self.add(processor={}, settings={}, **manifest)
        self.req("preference", id=mid, key="work", value=False)
        self.assertFalse(b.active(mid)["preferences"]["work"])
        self.assertEqual(self.req("program", id=mid)["program"], manifest["wasm"])
        raw = base64.b64decode(manifest["wasm"])
        with self.assertRaises(ValueError):
            b.validate(dict(manifest, wasm=base64.b64encode(raw.replace(bytes([5,4,1,1,1,1]),
                                                                        bytes([5,6,1,1,0x81,8,0x81,8]))).decode()))
        row = dict(id=mid, values=dict(edition=1), output=dict(resources={"edition.txt":"Notes Edition"}))
        original = manifest["targets"][0]
        for output in [{"rename":"Undeclared"}, {"resources":{"../evil.txt":"unsafe"}}, {"resources":{"/evil.txt":"unsafe"}},
                       {"resources":{"Info.plist":"hidden"}}, {"resources":{"a.txt":{"asset":"missing"}}}]:
            with self.assertRaises(ValueError):
                self.m.plan([dict(row, output=output)], original)
        plan = self.m.plan([row], original)
        req = dict(approval=plan, processors=[row])
        path, root = state.path("src.ipa"), "Payload/A.app/"
        info = dict(CFBundleExecutable="A", CFBundleIdentifier=original)
        helpers.make_ipa(path, [(root+"Info.plist", plistlib.dumps(info), 0o644),
                                (root+"A", helpers.macho(0x5000), 0o755)])
        changed, opts = b.process(self.a, b.approved(self.m, req, original), path, install.Options())
        self.assertNotEqual(changed, path)
        ipa, main = install.read_ipa(changed, opts, "T", lambda *a:None, lambda *a:None)
        target = state.path("output.ipa")
        signing = bundle.Plan(helpers.identity()[0], {main.dir:bundle.Signing("org.custom.id",b"profile",{})})
        ipa.write(bundle.sign(ipa, signing, target))
        with zipfile.ZipFile(target) as z:
            self.assertEqual(z.read(root+"edition.txt"), b"Notes Edition")
        self.assertEqual(bundle.peek(target).id, "org.custom.id")
        with zipfile.ZipFile(path) as z:
            self.assertNotIn(root+"edition.txt", z.namelist())
        self.req("remove", id=mid)
        self.assertFalse(os.path.exists(b.path(mid)))

    def test_signing_contract(self):
        flag = "com.apple.developer.game-center"
        self.add(installOptions=[dict(id="game", title="Game", changes=dict(
            info={"UIUserInterfaceStyle":"Dark"}, entitlements={flag:True}))])
        rows = [dict(id=MID, values=dict(game=1))]
        req = dict(approval=self.m.plan(rows, OTHER), processors=rows)
        plan = b.approved(self.m, req, OTHER)
        self.assertEqual(plan["changes"]["info"], {"UIUserInterfaceStyle":"Dark"})
        opts = install.Options(entitlements=plan["changes"]["entitlements"])
        # Asked for: the profile has it, or the app is not signed; not asked for, it is as the profile says.
        with self.assertRaises(install.InstallError):
            install.wanted_entitlements(opts, {})
        install.wanted_entitlements(opts, {flag:True})
        granted = {flag:True}
        install.wanted_entitlements(install.Options(entitlements={flag:False}), granted)
        self.assertEqual(granted, {})
        for changes in [dict(info={"CFBundleIdentifier":"org.changed"}),dict(entitlements={"get-task-allow":True})]:
            with self.assertRaises(ValueError):
                b.patch_options({}, changes)

    def test_a_vpns_own_addresses(self):
        h = sys.modules["baristore.http"]
        asked = []

        class Answer:
            ok, status = True, 200

            def __init__(self, data):
                self.data = data

            def json(self):
                if isinstance(self.data, Exception):
                    raise self.data
                return self.data

        def look(local, *answers):
            asked.clear()
            h._asked.clear()
            answers = iter(answers)

            def get(client, url, **kw):
                asked.append(url)
                return Answer(next(answers))
            with patch.object(h.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, (local, 443))]), \
                 patch.object(h.Client, "get", get):
                found = b.on_the_internet("example.org")
                self.assertEqual(b.on_the_internet("example.org"), found)       # not asked for again
                return found

        def dns(kind, *found):
            return {"Answer": [{"type": 5, "data": "cdn.example.org."}] + [{"type": kind, "data": a} for a in found]}
        self.assertEqual(look("8.8.8.8"), "8.8.8.8")
        self.assertEqual(asked, [])                     # an honest DNS is enough
        self.assertEqual(look("172.19.0.7", dns(1, "185.199.108.133")), "185.199.108.133")
        self.assertEqual(asked, ["https://1.1.1.1/dns-query?name=example.org&type=A"])
        self.assertEqual(look("198.18.0.7", {}, dns(28, "2606:50c0:8000::154")), "2606:50c0:8000::154")
        self.assertEqual(look("172.19.0.7", h.HttpError("no"), dns(1, "185.199.108.133")), "185.199.108.133")
        self.assertTrue(asked[1].startswith("https://8.8.8.8/"))
        for answers in ([dns(1, "192.168.1.1")], [dns(1, "185.199.108.133", "10.0.0.1")], [dns(1, "nonsense")],
                        [{}, {}], [[], []], [h.HttpError("no")] * 2):
            with self.assertRaises(ValueError):         # one of the Wi-Fi stays refused
                look("172.19.0.7", *answers)

    def test_a_repository_names_the_file_it_lists(self):
        data = package()
        for sha, right in ((b.digest(data), True), ("0" * 64, False)):
            listing = {"schema": 1, "modules": [{"id": MID, "name": "Notes", "url": "https://example.org/a.bsm", "sha256": sha}]}
            with patch.object(b, "download", lambda url, *a: data if url.endswith(".bsm") else json.dumps(listing).encode()):
                row = self.m.request(None, {"op": "catalog"})["items"][0]
                if right:
                    self.assertEqual(self.m.request(None, {"op": "preview", **row})["preview"]["hash"], sha)
                else:
                    with self.assertRaisesRegex(ValueError, "The file changed."):
                        self.m.request(None, {"op": "preview", **row})

    def test_provider_session_and_alternate_build(self):
        data = package()
        item = dict(name="Puzzle", ipa="https://example.org/demo", account=True, sha256="0"*64, bundleID=OTHER,
                    builds=[dict(label="Custom", ipa="https://example.org/alt", sha256=b.digest(data))])
        self.add(key=Ed25519PrivateKey.generate(), featured=[item])
        row = b.offers(b.active(MID)["manifest"])[0]
        first, v = row["versions"]
        self.assertNotEqual(first["offer"], v["offer"])
        self.assertEqual(v["channel"], "Custom")
        token = os.urandom(24).hex()
        with patch.object(b.http.client.socket,"getaddrinfo",return_value=[(0,0,0,0,("8.8.8.8",443))]), \
             patch.object(b.http.client,"HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = data
            response.getheader.side_effect = {"Content-Length":str(len(data)), "BariStore-Session":token}.get
            self.a.ask.side_effect = ["Sign in and remember", "Download", "Download"]
            rev = self.m.rev
            b.private_download(self.a, row["key"], v)
            self.assertEqual(rev, self.m.rev)
            self.assertNotIn(token, json.dumps(b.model()))
            b.private_download(self.a, row["key"], v)
            self.assertEqual(self.a.open_app.call_count, 1)
            state.save_settings({"proxy": "http://10.0.0.2:80", "proxy_on": True})
            with patch.object(b, "dial") as dial:
                conn.return_value._create_connection()
                dial.assert_called_once_with("example.org", 443, 60, PROXY, "8.8.8.8")
            self.assertEqual(conn.return_value.request.call_args.args[-1]["Authorization"], "Bearer "+token)
            self.req("disconnect", id=MID)
            self.assertFalse(os.path.exists(b.path(MID, "provider.json")))

    def test_module_selects_approved_build(self):
        item = dict(name="Puzzle", ipa="https://example.org/base", bundleID=OTHER,
                    builds=[dict(label="Edition", ipa="https://example.org/edition", sha256="a"*64)])
        opt = dict(id="edition", title="Choose edition", changes={"build":"Edition"})
        self.add(key=Ed25519PrivateKey.generate(), featured=[item], ownAppsOnly=True, installOptions=[opt])
        entry = b.offers(b.active(MID)["manifest"])[0]
        rows = [dict(id=MID, values={"edition":1})]
        plan = self.m.plan(rows, OTHER, entry["key"])
        req = dict(approval=plan, processors=rows)
        first, second = entry["versions"]
        self.assertEqual(plan["changes"]["build"]["sha256"], "a"*64)
        self.assertEqual(b.approved(self.m, req, OTHER, entry["key"]), plan)
        self.assertEqual(b.build_offer(entry["key"], MID, "Edition"), second)
        for bad, origin in [(req, ""), (dict(req, approval={}), entry["key"])]:
            with self.assertRaises(ValueError):
                b.approved(self.m, bad, OTHER, origin)
        self.req("master", value=False)
        with self.assertRaises(ValueError):
            b.approved(self.m, req, OTHER, entry["key"])

    def test_a_part_of_its_own_app_is_not_left_out(self):
        item = dict(name="Puzzle", ipa="https://example.org/base", bundleID=OTHER)
        opt = dict(id="asis", title="As signed", changes={"rename": "Mine"}, default=True, required=True)
        ok = dict(featured=[item], ownAppsOnly=True, installOptions=[opt], processor={}, settings={})
        for bad in (dict(ownAppsOnly=False), dict(settings=dict(processor=True)), dict(installOptions=[dict(opt, default=False)]),
                    dict(installOptions=[dict(opt, required=1)])):
            with self.assertRaises(ValueError):
                self.add(**{**ok, **bad})
        self.add(**ok)
        key = b.offers(b.active(MID)["manifest"])[0]["key"]
        rows = [dict(id=MID, values={"asis": 1})]
        plan = self.m.plan(rows, OTHER, key)
        self.assertEqual(b.approved(self.m, dict(approval=plan, processors=rows), OTHER, key), plan)
        for request in (None, {}, {"processors": []}):
            with self.assertRaisesRegex(ValueError, b.AGAIN):
                b.approved(self.m, request, OTHER, key)
            self.assertIsNone(b.approved(self.m, request, OTHER, ""))     # the same app of a source
        entry = dict(bundle_id=OTHER, original_id=OTHER, name="Puzzle", version="1", ipa_path="")
        with self.assertRaisesRegex(ValueError, "Its modules changed"):
            b.again(self.m, install.Installed(**entry, store_key=key))
        self.assertIsNone(b.again(self.m, install.Installed(**entry, store_key=OTHER)))

    def test_private_provider(self):
        data = package()
        item = dict(name="Puzzle", ipa="https://example.org/releases/demo", bundleID=OTHER,
                    account=True, sha256=b.digest(data))
        with self.assertRaises(ValueError):
            self.add(featured=[item])
        for bad in [dict(sha256="x"), dict(ipa=URL+"?token=bad"), dict(account=False)]:
            with self.assertRaises(ValueError):
                self.add(key=Ed25519PrivateKey.generate(), featured=[dict(item, **bad)])
        self.add(key=Ed25519PrivateKey.generate(), featured=[item])
        row = b.model()["items"][0]["offers"][0]
        key, v = row["key"], row["versions"][0]
        self.a.ask.return_value = "Cancel"
        with self.assertRaises(ValueError):
            b.private_download(self.a, key, v)
        self.a.open_app.assert_not_called()
        with patch.object(b.http.client.socket, "getaddrinfo", return_value=[(0,0,0,0,("127.0.0.1",443))]):
            self.a.ask.return_value = "Open website"
            with self.assertRaises(ValueError):
                b.private_download(self.a, key, v)
            self.a.open_app.assert_not_called()
        with patch.object(b.http.client.socket, "getaddrinfo", return_value=[(0,0,0,0,("8.8.8.8",443))]), \
             patch.object(b.http.client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value.__enter__.return_value
            response.getheader.side_effect = lambda k: str(len(data)) if k == "Content-Length" else None
            for status, body in [(302,data), (403,data), (200,b"x"*len(data)), (200,data)]:
                response.status = status
                response.read.return_value = body
                self.a.ask.side_effect = ["Open website", "Download"]
                if status != 200 or body != data:
                    with self.assertRaises(ValueError):
                        b.private_download(self.a, key, v)
                    self.assertEqual(os.listdir(state.path("ipas")), [])
                    continue
                path = b.private_download(self.a, key, v)
                self.assertEqual(store.file_sha256(path), item["sha256"])
                method, endpoint, raw, _ = conn.return_value.request.call_args.args
                verifier = json.loads(raw)["verifier"]
                self.assertEqual((method,endpoint), ("POST","/releases/demo"))
                self.assertEqual(self.a.open_app.call_args.args[0], item["ipa"]+"?challenge="+b.digest(verifier.encode()))
                self.assertNotIn(verifier, json.dumps(b.model()))

    def test_own_apps_only(self):
        item = dict(name="Puzzle", ipa=URL, bundleID=OTHER, category="games", version="1.2")
        self.add(featured=[item], ownAppsOnly=True, settings=dict(featured=True))
        origin = b.model()["items"][0]["offers"][0]["key"]
        selected = [dict(id=MID, values=dict(rename=1))]
        plan = self.m.plan(selected, OTHER, origin)
        review = dict(processors=selected, approval=plan, origin=origin)
        self.assertEqual(self.options(review, OTHER, origin).rename, "First")
        for key, bid in [("", OTHER), ("module:"+OTHER+":"+OTHER, OTHER), (origin, MID)]:
            with self.assertRaises(ValueError):
                self.options(review, bid, key)
        self.req("setting", id=MID, key="featured", value=False)
        with self.assertRaises(ValueError):
            self.m.plan(selected, OTHER, origin)

    def test_module_catalog_rechecks_origin(self):
        from baristore.app import App
        item = dict(name="Puzzle", ipa=URL, bundleID=OTHER, category="games", version="1.2")
        self.add(featured=[item])
        row = b.model()["items"][0]["offers"][0]
        self.assertEqual(row["category"], "games")
        self.assertEqual(row["versions"][0]["source"], "Notes")
        app = App(reading=True)
        self.assertEqual(app.selected(row["key"],0,row["versions"][0]["offer"])[0],row)
        self.req("toggle", id=MID, value=False)
        with self.assertRaises(ValueError):
            app.selected(row["key"],0,row["versions"][0]["offer"])

    def test_a_module_may_be_a_whole_store(self):
        """No count of apps, news or options is refused; the page gets each app once."""
        apps = [dict(name="App %d" % i, ipa="https://example.org/%d.ipa" % i, bundleID="org.demo.app%d" % i,
                     description="Words " * 60, screenshots=["https://example.org/%d-%d.png" % (i, n) for n in range(8)])
                for i in range(2000)]
        self.add(featured=apps, folder=[a["bundleID"] for a in apps],
                 news=[dict(title="News %d" % i, body="x") for i in range(300)],
                 installOptions=[dict(id="o%d" % i, title="O%d" % i, changes=dict(info={"Key%d" % i: True}))
                                 for i in range(60)])
        row = b.model()["items"][0]
        self.assertEqual([a["bundle_id"] for a in row["offers"]], [a["bundleID"] for a in apps])
        self.assertEqual(len(row["offers"][0]["screenshots"]), 8)
        self.assertEqual(row["manifest"]["featured"][5], dict(bundleID=apps[5]["bundleID"], ipa=apps[5]["ipa"]))
        self.assertEqual((len(row["manifest"]["news"]), len(row["controls"])), (300, 61))
        with self.assertRaisesRegex(ValueError, "too big"):
            self.m.preview(package(description="x", news=[dict(title="x", body=os.urandom(9000).hex())] * 300))

    def test_big_plans_are_made_at_once(self):
        """Thousands of files or keys take a moment, not minutes: the store waits for the plan."""
        files = {"Files/%d.txt" % i: "" for i in range(20000)}
        self.add(targets=[OTHER], installOptions=[dict(id="all", title="All", changes=dict(resources=files))])
        self.add(id=OTHER, targets=[OTHER], installOptions=[
            dict(id="key", title="Key", changes=dict(info={"K%d~ipad" % i: True for i in range(5000)})),
            dict(id="one", title="One", changes=dict(resources={"files/7.TXT": "x"}))])
        rows = [dict(id=MID, values=dict(all=1)), dict(id=OTHER, values=dict(key=1))]
        began = time.monotonic()
        self.assertEqual(len(self.m.plan(rows, OTHER)["changes"]["resources"]), 20000)
        self.assertLess(time.monotonic() - began, 5)
        rows[1]["values"] = dict(one=1)
        with self.assertRaisesRegex(ValueError, "same option"):
            self.m.plan(rows, OTHER)
        for mid, key in ((MID, "A%d"), (OTHER, "B%d")):
            self.add(id=mid, version="2.0.0", targets=[OTHER], installOptions=[
                dict(id="o%d" % i, title="O", changes=dict(info={key % i: True})) for i in range(3000)])
        began = time.monotonic()
        plan = self.m.plan([dict(id=mid, values={"o%d" % i: 1 for i in range(3000)}) for mid in (MID, OTHER)], OTHER)
        self.assertEqual(len(plan["changes"]["info"]), 6000)
        self.assertLess(time.monotonic() - began, 2)

    def test_an_archive_that_is_only_a_list(self):
        """Refused by its end alone, before its list is read into memory."""
        end = lambda size: b"PK\5\6" + bytes(8) + size.to_bytes(4, "little") + bytes(4) + b"\0\0"
        with patch.object(b.zipfile, "ZipFile", side_effect=AssertionError("read")):
            for data in (bytes(100) + end(b.LIMIT + 1), b"PK\6\7" + bytes(16) + end(10), end(b.LIMIT + 1) + b"comment",
                         b""):
                with self.assertRaises(ValueError):
                    b.inspect(data)

    def test_an_archive_with_a_comment(self):
        """As `git archive` writes one."""
        data = io.BytesIO(package())
        with zipfile.ZipFile(data, "a") as z:
            z.comment = b"0123456789abcdef"
        self.assertEqual(b.inspect(data.getvalue())[0]["manifest"]["id"], MID)

    def test_a_manifest_bigger_than_its_archive_says(self):
        """No more of it is unpacked than was allowed for it."""
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("module.json", b" " * (200 << 20))
        data = bytearray(data.getvalue())
        at = data.rindex(b"PK\1\2") + 24
        data[at:at + 4] = (100).to_bytes(4, "little")
        tracemalloc.start()
        try:
            with self.assertRaises(ValueError):
                b.inspect(bytes(data))
            self.assertLess(tracemalloc.get_traced_memory()[1], 4 * b.LIMIT)
        finally:
            tracemalloc.stop()

    def test_names_in_every_script(self):
        for name in ("\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "\U0001F469\u200d\U0001F4BB Tools", "\u30ce\u30fc\u30c8\u3000A", "Prix\u00a0fixe"):
            self.assertEqual(self.m.preview(package(name=name))["preview"]["manifest"]["name"], name)
        for name in ("a\u202eb", "a\nb", "a\0b", "\u2066x"):
            with self.assertRaises(ValueError):
                self.m.preview(package(name=name))

    def test_one_review_is_kept(self):
        first, last = self.m.preview(package()), self.m.preview(package(id=OTHER))
        self.assertEqual(list(self.m.pending), [last["token"]])
        with self.assertRaises(ValueError):
            self.m.commit(first["token"])
        self.req("drop")
        self.assertEqual(self.m.pending, {})

    def test_a_program_of_the_page_that_does_not_stop(self):
        ended = threading.Event()
        self.a.page_stuck = ended.set
        with patch.object(b, "STUCK", 0):
            self.req("stuck", id=MID)
            self.assertTrue(ended.wait(5))

    def test_an_update_check_asks_only_for_what_changed(self):
        class Answer:
            def __init__(self, status, data=b""):
                self.status, self.data = status, io.BytesIO(data)

            def getheader(self, name, default=None):
                return {"etag": '"one"'}.get(name.lower(), default)

            def read(self, n=-1):
                return self.data.read(n)

            read1 = read

        class Conn:
            sent, answers = [], []

            def __init__(self, *a, **k):
                self.sock = None

            def request(self, method, path, headers={}, **k):
                Conn.sent.append(headers)

            def getresponse(self):
                return Conn.answers.pop(0)

            def close(self):
                pass
        with patch.object(b, "dial"), \
                patch.object(b.http.client, "HTTPSConnection", Conn), patch.object(b.ssl, "create_default_context"), \
                patch.object(b.http.client.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]):
            Conn.answers[:] = [Answer(200, b"data"), Answer(304)]
            etag = []
            self.assertEqual((b.download(URL, etag=etag), etag), (b"data", ['"one"']))
            self.assertIsNone(b.download(URL, etag=etag))
        self.assertNotIn("If-None-Match", Conn.sent[0])
        self.assertEqual(Conn.sent[1]["If-None-Match"], '"one"')

    def test_one_module_does_not_stop_the_others_updates(self):
        for mid in (MID, OTHER):
            self.add(id=mid)
        self.m.updates = {mid: dict(auto=True, old="", hash="") for mid in (MID, OTHER)}
        with patch.object(self.m, "update_one", side_effect=[ValueError("one failed"), None]) as one:
            with self.assertRaisesRegex(ValueError, "one failed"):
                self.m.update_all()
            self.assertEqual([c.args[0] for c in one.call_args_list], [MID, OTHER])
        self.req("toggle", id=MID, value=False)
        with patch.object(self.m, "update_one") as one:
            self.m.update_all()
            self.assertEqual([c.args[0] for c in one.call_args_list], [OTHER])

    def test_downloads_use_the_proxy_at_the_checked_address(self):
        with patch.object(b.http.client.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]), \
                patch.object(b, "dial", side_effect=OSError("stop")) as dial:
            for on, proxy in ((True, PROXY), (False, None)):
                state.save_settings({"proxy": "http://10.0.0.2:80", "proxy_on": on})
                with self.assertRaisesRegex(OSError, "stop"):
                    b.download(URL)
                dial.assert_called_with("example.org", 443, 30, proxy, "8.8.8.8")

    def test_unsigned_never_automatic(self):
        self.add()
        with patch.object(b,"download",return_value=package(version="1.0.1")):
            self.m.check()
            self.assertFalse(self.m.updates[MID]["auto"])
            self.m.update_all()
            self.assertEqual(b.record(MID)["manifest"]["version"],"1.0.0")
        self.add(version="1.0.1")
        self.assertEqual(b.record(MID)["manifest"]["version"],"1.0.1")

    def test_key_continuity(self):
        k = Ed25519PrivateKey.generate()
        self.add(key=k)
        for wrong in [None,Ed25519PrivateKey.generate()]:
            with self.assertRaises(ValueError):
                self.add(key=wrong,version="1.0.1")
        with patch.object(b,"download",return_value=package(k,version="1.0.1")):
            self.m.check()
            self.assertTrue(self.m.updates[MID]["auto"])
            self.m.update_all()
            self.assertEqual(b.record(MID)["manifest"]["version"],"1.0.1")
        with patch.object(b,"download",return_value=package(k,version="1.0.2",requests=["certificate"])):
            self.m.check()
            self.assertFalse(self.m.updates[MID]["auto"])

    def test_decline_does_not_send(self):
        self.add(requests=["pairing","apps","certificate"],folder=[OTHER])
        target=install.Installed(name="Second",bundle_id=OTHER,cert_serial="X",installed_at=23)
        self.a.ask.return_value="Cancel"
        with patch.object(install,"installed",return_value=[target]),patch.object(services,"app_container") as afc, \
             patch.object(services,"installed_apps",return_value=[dict(CFBundleIdentifier=OTHER,Path="/A",SignerIdentity="X")]):
            for kind in ("certificate","pairing","apps"):
                with self.assertRaises(ValueError):
                    b.transfer(self.a,dict(id=MID,recipient=OTHER,kind=kind,hash=b.record(MID)["hash"],scope=[OTHER]))
            afc.assert_not_called()
            self.a.signing_cert.assert_not_called()

    def test_share_every_time_and_revoke(self):
        self.add(requests=["apps"],folder=[OTHER])
        target=install.Installed(name="Second",bundle_id=OTHER,cert_serial="X",installed_at=23)
        self.a.ask.return_value="Share"
        request=dict(id=MID,recipient=OTHER,kind="apps",hash=b.record(MID)["hash"],scope=[OTHER])
        installed=dict(CFBundleIdentifier=OTHER,Path="/A",SignerIdentity="X")
        with patch.object(install,"installed",return_value=[target]),patch.object(services,"app_container") as afc, \
             patch.object(services,"installed_apps",return_value=[installed]):
            b.transfer(self.a,request)
            b.transfer(self.a,request)
            self.assertEqual(self.a.ask.call_count,2)
            self.assertEqual(self.a.ask.call_args.args[-1],["Share","Cancel"])
            self.assertEqual(json.loads(afc.return_value.write_file.call_args.args[1].getvalue()),[dict(id=OTHER,name="Second")])
            self.req("revoke", id=MID, value=True)
            request["hash"] = b.record(MID)["hash"]
            with self.assertRaises(ValueError):
                b.transfer(self.a,request)
            self.assertEqual(afc.return_value.write_file.call_count,2)

    def test_transfer_without_processor_or_install_selection(self):
        from baristore.pairing import flow
        from baristore.sign import p12
        self.add(processor={}, settings={}, requests=["pairing","certificate"], folder=[OTHER],
                 destination={"scheme":"example","mode":"with","all":[OTHER]})
        self.assertFalse(b.controls(b.active(MID)["manifest"]))
        bid = OTHER + ".renamed"
        target = install.Installed(name="Second", bundle_id=bid, original_id=OTHER, cert_serial="X")
        self.a.ask.return_value = "Share"
        self.a.signing_cert.return_value.serial = "X"
        with patch.object(install,"installed",return_value=[target]), patch.object(services,"app_container") as afc, \
             patch.object(services,"installed_apps",return_value=[dict(CFBundleIdentifier=bid,Path="/A",SignerIdentity="X")]), \
             patch.object(flow,"load_record") as record, patch.object(p12,"pkcs12",return_value=b"test"), \
             patch.object(install,"p12_password",return_value="test"):
            record.return_value.remote_only_xml.return_value = b"pair"
            for kind in ("pairing", "certificate"):
                b.transfer(self.a, dict(id=MID,recipient=bid,kind=kind,hash=b.record(MID)["hash"]))
            self.assertEqual([c.args[0] for c in afc.return_value.write_file.call_args_list],
                             ["/Documents/BariStore-Pairing.plist", "/Documents/BariStore-Certificate.p12"])
            self.assertEqual([c.args[1] for c in afc.call_args_list], [bid, bid])
            self.a.signing_cert.assert_called_once_with("X")
            self.assertEqual(sum(c.args[-1] == ["Share","Cancel"] for c in self.a.ask.call_args_list), 2)

    def test_wrong_certificate(self):
        self.add(requests=["certificate"])
        target=install.Installed(name="Second",bundle_id=OTHER,cert_serial="X",installed_at=23)
        self.a.ask.return_value="Share"
        self.a.signing_cert.return_value.serial="Y"
        with patch.object(install,"installed",return_value=[target]),patch.object(services,"app_container") as afc, \
             patch.object(services,"installed_apps",return_value=[dict(CFBundleIdentifier=OTHER,Path="/A",SignerIdentity="X")]):
            with self.assertRaises(ValueError):
                b.transfer(self.a,dict(id=MID,recipient=OTHER,kind="certificate",hash=b.record(MID)["hash"]))
            afc.assert_not_called()

    def test_target_conditions(self):
        self.add(destination={"scheme":"example","mode":"with","all":[OTHER]})
        self.a.i={"device_apps":[]}
        req=dict(id=MID,key="app",version=0,offer="offer",hash=b.record(MID)["hash"])
        with self.assertRaises(ValueError):
            b.destination(self.a,req)
        self.a.i["device_apps"]=[dict(bundle_id=OTHER)]
        self.a.selected.return_value=(dict(bundle_id=MID,key="app"),dict(url="https://example.org/demo.ipa"))
        b.destination(self.a,req)
        self.a.open_app.assert_called_once_with("example://install?url=https%3A%2F%2Fexample.org%2Fdemo.ipa")

    def test_links(self):
        self.assertEqual(links.from_url("ashell://baristore%20module%20add%20"+URL),["module","add",URL])
        steps=[dict(module=URL),dict(source=URL),dict(app=MID)]
        payload=base64.urlsafe_b64encode(json.dumps(steps).encode()).decode().rstrip("=")
        link=links.parse(["action."+payload])
        self.assertEqual(links.steps("action",link["parts"]),steps)
        self.assertEqual(links.again(link),link)
        for bad in [steps[::-1],[dict(shell="ls")],[dict(module="file://example")],[],[dict(source=URL)]*13]:
            self.assertIn("error",links.read(["action",json.dumps(bad)]))

    def test_built_in_share_each_time(self):
        from baristore.app import App, Cancelled
        approve = App._authorize_handoff(self.a, install.Installed(name="Atlas"))
        self.a.ask.side_effect = ["Share", "Share", "Cancel"]
        approve("certificate", MID, "X")
        approve("certificate", MID, "X")
        with self.assertRaises(Cancelled):
            approve("pairing", MID, "X")
        self.assertEqual(self.a.ask.call_count, 3)
        for call in self.a.ask.call_args_list:
            self.assertEqual(call.args[-1], ["Share","Cancel"])

    def test_cache_fallback(self):
        with patch.object(b,"download",return_value=b'{"schema":1,"period":"2000-01","all":["A"],"month":["B"]}'):
            self.assertEqual(b.supporters()["month"],[])
        names=[str(i) for i in range(25)]
        with patch.object(b,"download",return_value=json.dumps(dict(schema=1,period="2000-01",all=names,month=[])).encode()):
            self.assertEqual(b.supporters()["all"],names[:20])
        with patch.object(b,"download",return_value=b'{"schema":1,"period":"2000-01","all":["A"],"month":["B"]}'):
            b.supporters()
        with patch.object(b,"download",side_effect=OSError):
            self.assertEqual(b.supporters()["all"],["A"])

    def test_name_roundtrip(self):
        path=state.path("src.ipa")
        root="Payload/A.app/"
        info=dict(CFBundleExecutable="A",CFBundleIdentifier=MID)
        helpers.make_ipa(path,[(root+"Info.plist",plistlib.dumps(info),0o644),(root+"A",helpers.macho(0x5000),0o755),
                               (root+"en.lproj/InfoPlist.strings",b'"CFBundleDisplayName" = "Original";',0o644),
                               (root+"tr.lproj/InfoPlist.strings",plistlib.dumps(dict(other="x")),0o644)])
        opts=install.Options(rename="Yeni ✨")
        ipa,main=install.read_ipa(path,opts,"T",lambda *a:None,lambda *a:None)
        self.assertEqual(main.name,opts.rename)
        self.assertEqual(install.Options.of(opts.json()).rename,main.name)
        out=state.path("out.ipa")
        plan=bundle.Plan(helpers.identity()[0],{main.dir:bundle.Signing(MID,b"profile",{})})
        ipa.write(bundle.sign(ipa,plan,out))
        self.assertEqual(bundle.peek(out).name,opts.rename)
        with zipfile.ZipFile(out) as z:
            self.assertIn(opts.rename,z.read(root+"en.lproj/InfoPlist.strings").decode())
            self.assertEqual(plistlib.loads(z.read(root+"tr.lproj/InfoPlist.strings"))["CFBundleDisplayName"],opts.rename)
        self.assertEqual(bundle.peek(path).name,"A")

    def test_zip64_lengths(self):
        path=state.path("test.zip")
        w=zipwriter.ZipWriter(path)
        e=w.start("x",0o644)
        e.write(b"abc")
        e.usize=2**32+1
        e.close()
        w.finish()
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.getinfo("x").file_size,2**32+1)
        with open(path,"rb") as f:
            data=f.read(51)
        self.assertEqual(struct.unpack_from("<II",data,18),(0xffffffff,0xffffffff))
        self.assertEqual(struct.unpack_from("<HHQ",data,31),(1,16,2**32+1))

if __name__ == "__main__":
    unittest.main()
