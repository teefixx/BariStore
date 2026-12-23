"""AppNest diagnostics against a simulated CoreDevice, with no launch or writes."""
import os
import plistlib
import struct
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from baristore import app, install, lcstatus as lc, main, store  # noqa: E402

APP = {"CFBundleIdentifier": "com.kdt.LiveContainer2.TEAM", "Path": "/var/apps/2/App.app"}
TOKEN = (123 << 32) | 17
LOCK = {"uuid": {"runningLC": "livecontainer2", "auditToken57": TOKEN}, "livecontainer2": TOKEN}
RUNNING = {123: {"executableURL": {"relative": "file:///private/var/apps/2/App.app/App"}}}


class Diagnostic(unittest.TestCase):
    def test_guest_and_stale_records(self):
        def status(running, locks):
            return lc.occupancy(2, APP, running, locks, {"uuid": {"Reader"}})
        self.assertIn("Reader", status(RUNNING, LOCK))
        for procs, locks in [({}, LOCK), (RUNNING, {}), (RUNNING, dict(LOCK, livecontainer2=TOKEN+1)),
                             ({123: {"bundleIdentifier": "other"}}, LOCK), ({123: {}}, LOCK)]:
            result = status(procs, locks)
            self.assertNotIn("Reader", result)
            self.assertNotIn("frei", result)

    def test_restricted_apps(self):
        g = Mock()
        g.plist.side_effect = [{"isLocked": True}, {"isHidden": True},
                               {"LCContainers": [{"folderName": "uuid"}]}, {"CFBundleName": "Reader"}]
        self.assertEqual(lc.guests(g, ["A.app", "B.app", "C.app"]), ({"uuid": {"Reader"}}, 0))
        self.assertEqual(g.plist.call_count, 4)

    def test_missing_group(self):
        s = Mock()
        s.connect.side_effect = PermissionError("private details")
        result = " ".join(lc.inspect_group(s, "group", [(2, APP)]))
        self.assertIn("AppNest 2: installiert, Belegung unbekannt", result)
        self.assertNotIn("private details", result)

    def test_protocol(self):
        s, channel, procs = Mock(), Mock(), Mock()
        channel.recv.side_effect = [{"NewSessionID": "session"}, {"Response": 1, "NewFileID": 5},
                                    {"FileList": ["../bad.app", "Guest.app", ".app", "other"]},
                                    {"Response": 2, "NewFileID": 6}, {"Response": 3, "NewFileID": 7}]
        blobs = [plistlib.dumps(x) for x in (LOCK, {"LCDataUUID": "uuid"}, {"CFBundleName": "Reader"})]
        s.connect.return_value.read_exact.side_effect = [
            x for b in blobs for x in (bytes(36) + struct.pack(">I", len(b)), b)]
        procs.recv.return_value = {"CoreDevice.output": {"processTokens": [dict(RUNNING[123], processIdentifier=123)]}}
        entry = install.Installed(bundle_id=APP["CFBundleIdentifier"], original_id="com.kdt.LiveContainer2",
                                  team="TEAM", origin=store.APPNEST_SOURCE)
        with patch.object(lc.RemoteXpc, "connect", side_effect=[channel, procs]), \
                patch.object(lc.services, "installed_apps", return_value=[APP]), \
                patch.object(install, "installed", return_value=[entry]):
            result = lc.report(s)
        self.assertIn("AppNest 2: Hinweis: Reader", result)
        self.assertIn("1 Ordner", result)
        calls = [c.args[0] for c in channel.send.call_args_list]
        self.assertEqual(calls[0]["Identifier"], "group.com.kdt.livecontainer.TEAM")
        self.assertEqual([c["Cmd"] for c in calls], ["CreateSession", "RetrieveFile", "RetrieveDirectoryList",
                                                     "RetrieveFile", "RetrieveFile"])
        self.assertEqual(procs.send.call_args.args[0]["CoreDevice.featureIdentifier"],
                         "com.apple.coredevice.feature.listprocesses")

    def test_limit(self):
        s = Mock()
        s.connect.return_value.read_exact.return_value = bytes(36) + struct.pack(">I", lc.MAX_FILE + 1)
        with patch.object(lc.RemoteXpc, "connect") as x:
            x.return_value.recv.side_effect = [{"NewSessionID": "a"}, {"Response": 1, "NewFileID": 4}]
            with self.assertRaises(ValueError):
                lc.Group(s, Mock(), "group").plist("containerLock.plist")
        s.connect.return_value.close.assert_called_once()

    def test_no_private_data_in_device_errors(self):
        reply = {"EncodedError": {"NSDomain": "NSPOSIXErrorDomain", "NSCode": 13},
                 "LocalizedDescription": "Denied /private/secret"}
        with self.assertRaises(lc.ReplyError) as e:
            lc.check_reply(reply, "FileList")
        self.assertIn("Zugriff verweigert", str(e.exception))
        self.assertIn("13", str(e.exception))
        self.assertNotIn("secret", str(e.exception))
        with self.assertRaisesRegex(lc.ReplyError, "fehlt: FileList"):
            lc.check_reply({"Other": "private"}, "FileList")

    def test_read_only_fallback(self):
        with patch.object(lc.RemoteXpc, "connect") as x:
            c = x.return_value
            raw = plistlib.dumps(LOCK)
            c.recv.side_effect = [{"NewSessionID": "test"}, {"Response": 0}, {"FileDescriptor": 3},
                                  {"FileData": raw[:50]}, {"FileData": raw[50:]}, {"FileData": b""}, {}]
            self.assertEqual(lc.Group(Mock(), Mock(), "test").plist("containerLock.plist"), LOCK)
            calls = c.send.call_args_list
            self.assertEqual([r.kwargs["message_id"] for r in calls], [1, 3, 5, 7, 9, 11, 13])
            self.assertEqual(calls[2].args[0]["Flags"], 0)
            self.assertEqual(calls[4].args[0]["Offset"], 50)
            self.assertEqual(calls[-1].args[0]["OperationType"], "CloseFile")

    def test_session_is_not_proof_of_access(self):
        c = Mock()
        missing = {"EncodedError": {"NSDomain": "NSPOSIXErrorDomain", "NSCode": 2}}
        c.recv.side_effect = [{"NewSessionID": "test"}, missing, missing, {"FileList": ["abc"]}]
        with patch.object(lc.RemoteXpc, "connect", return_value=c), patch.object(lc, "processes", return_value=RUNNING):
            out = " ".join(lc.inspect_group(Mock(), "group", [(2, APP)]))
        self.assertNotIn("KeyError", out)
        self.assertNotIn("abc", out)
        self.assertIn("nicht gefunden", out)
        self.assertIn("LiveContainer nicht gelistet", out)
        self.assertIn("Prozess aktiv", out)

    def test_denied_is_not_retried_as_file_operation(self):
        with patch.object(lc.RemoteXpc, "connect") as x:
            c = x.return_value
            c.recv.side_effect = [{"NewSessionID": "test"}, {"EncodedError": {"NSCode": 13},
                                                             "LocalizedDescription": "Permission denied"}]
            with self.assertRaisesRegex(lc.ReplyError, "verweigert"):
                lc.Group(Mock(), Mock(), "test").plist("containerLock.plist")
            self.assertEqual(c.send.call_count, 2)

    def test_command(self):
        with patch.object(app, "App") as reader, patch.object(main, "say") as say, \
                patch.object(lc, "report", return_value="OK"), patch.object(lc.jit, "launch") as launch:
            self.assertEqual(main.main(["lcstatus"]), 0)
            reader.assert_called_once_with(reading=True)
            reader.return_value._drop_session.assert_called_once()
            say.assert_called_with("OK")
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
