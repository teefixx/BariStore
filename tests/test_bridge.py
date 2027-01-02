"""The a-Shell bridge (bridge.py) over a fake Objective-C runtime: a-Shell's
windows, web views, their histories and navigator bar as plain objects, each
message a method. What it changes, it puts back; a step that fails leaves
nothing changed; off a device it does nothing."""

import contextlib
import ctypes
import itertools
import os
import queue
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401
from baristore import bridge, links, log as log_mod  # noqa: E402
from baristore.bridge import Bridge, Missing  # noqa: E402


class Obj:
    kinds = ()

    def __init__(self, **kw):
        self.retained = 0
        self.__dict__.update(kw)

    def retain(self):
        self.retained += 1
        return self

    def release(self):
        self.retained -= 1


class Text(Obj):
    def __init__(self, text):
        super().__init__(value=text)


class Predicate(Obj):
    def __init__(self, fmt):
        super().__init__(fmt=fmt)

    def evaluateWithObject_(self, wv):
        if self.fmt == "window != nil":
            return wv.window
        prefix = self.fmt.split("BEGINSWITH '")[1][:-1]
        return wv.url.startswith(prefix)


class History(Obj):
    """A web view's back-forward list: a-Shell's entries, then the page's."""

    def __init__(self, entries):
        super().__init__(entries=list(entries))

    def _clear(self):
        self.entries = self.entries[-1:]


class Nav(Obj):
    kinds = ("UIViewController", "UINavigationController")

    def __init__(self):
        super().__init__(hidden=False, shows_again=False)

    def isNavigationBarHidden(self):
        return self.hidden

    def setNavigationBarHidden_animated_(self, hidden, animated):
        self.hidden = hidden


class Hosting(Obj):
    kinds = ("UIViewController",)

    def __init__(self, nav):
        super().__init__(nav=nav)

    def navigationController(self):
        return self.nav

    def nextResponder(self):
        return None


class WebView(Obj):
    kinds = ("WKWebView",)

    def __init__(self, url, nav=None):
        super().__init__(url=url, swipes=True, window=True, reloads=0, blanked=0, up=Hosting(nav) if nav else None,
                         history=History(["http://localhost/wasm.html", url]))

    def loadHTMLString_baseURL_(self, text, base):
        self.blanked += 1
        self.url = "about:blank"

    def setAllowsBackForwardNavigationGestures_(self, on):
        self.swipes = on

    def backForwardList(self):
        return self.history

    def nextResponder(self):
        return self.up

    def reload(self):
        self.reloads += 1


class Scene(Obj):
    def __init__(self, ident, web_view, window=None, active=0):
        super().__init__(ident=ident, active=active,
                         the_delegate=Obj(webView=web_view, **({"window": lambda: window} if window else {})))

    def activationState(self):
        return self.active

    def delegate(self):
        return self.the_delegate

    def session(self):
        return Obj(persistentIdentifier=lambda: Text(self.ident))


class App(Obj):
    def __init__(self):
        super().__init__(scenes=[], activated=[], destroyed=[], state=0)

    def applicationState(self):
        return self.state

    def connectedScenes(self):
        return list(self.scenes)

    def requestSceneSessionActivation_userActivity_options_errorHandler_(self, session, *rest):
        self.activated.append(session.persistentIdentifier().value)

    def requestSceneSessionDestruction_options_errorHandler_(self, session, *rest):
        self.destroyed.append(session.persistentIdentifier().value)


class Center(Obj):
    def __init__(self):
        super().__init__(posted=[], events=None)

    def postNotificationName_object_(self, name, obj):
        self.posted.append(name.value)
        if self.events is not None:
            self.events.append("post " + name.value)


class Made(Obj):
    """An object BariStore's own view makes (alloc, init: retained once), with the setters it is sent."""

    def __init__(self, runtime, **kw):
        super().__init__(runtime=runtime, sent={}, **kw)
        self.retained = 1
        runtime.made.append(self)

    def init(self):
        return self

    def __getattr__(self, name):
        if name.startswith("set") and name.endswith("_"):
            return lambda *args: self.sent.__setitem__(name, args[0] if len(args) == 1 else args)
        raise AttributeError(name)


class Constraint(Obj):
    def __init__(self, a, b):
        super().__init__(a=a, b=b, active=False)

    def setActive_(self, on):
        self.active = on

    def firstItem(self):
        return self.a.owner

    def firstAttribute(self):
        return {"topAnchor": 3, "bottomAnchor": 4, "leadingAnchor": 5, "trailingAnchor": 6}[self.a.name]


class Anchor(Obj):
    def __init__(self, owner, name):
        super().__init__(owner=owner, name=name)

    def constraintEqualToAnchor_(self, other):
        fix = Constraint(self, other)
        self.owner.fixes.append(fix)
        return fix


def anchored(obj):
    obj.fixes = []
    for name in ("topAnchor", "leadingAnchor", "trailingAnchor", "bottomAnchor"):
        setattr(obj, name, (lambda a: lambda: a)(Anchor(obj, name)))


class Anchored(Obj):
    def __init__(self):
        super().__init__()
        anchored(self)


class Guide(Anchored):
    def __init__(self):
        super().__init__()
        self.sent = {}

    def setUsesBottomSafeArea_(self, on):
        self.sent["bottom"] = on


class Contents(Anchored):
    """A view controller's view."""

    def __init__(self):
        super().__init__()
        self.guide, self.subviews, self.sent = Guide(), [], {}

    def keyboardLayoutGuide(self):
        return self.guide

    def window(self):
        return self.in_window

    def constraints(self):
        return [c for v in self.subviews for c in v.fixes if c.active]

    def addSubview_(self, view):
        self.subviews.append(view)

    def setBackgroundColor_(self, colour):
        self.sent["background"] = colour.value


class OwnWebView(Made):
    kinds = ("WKWebView",)

    def __init__(self, runtime):
        super().__init__(runtime, loaded=None, reloads=0, blanked=0)
        anchored(self)

    def loadRequest_(self, request):
        self.loaded = request.url.text

    def _killWebContentProcessAndResetState(self):
        self.killed = self.reloads      # before the page is loaded again

    def reload(self):
        self.reloads += 1

    def loadHTMLString_baseURL_(self, text, base):
        self.blanked += 1


class Controller(Made):
    kinds = ("UIViewController",)

    def __init__(self, runtime):
        super().__init__(runtime, contents=Contents(), presenter=None, dismissed=False)

    def view(self):
        return self.contents

    def dismissViewControllerAnimated_completion_(self, animated, completion):
        self.runtime.events.append("dismiss")
        self.dismissed = True
        self.presenter.presented = None


class Root(Obj):
    def __init__(self, runtime):
        super().__init__(runtime=runtime, presented=None)

    def presentedViewController(self):
        return self.presented

    def presentViewController_animated_completion_(self, vc, animated, completion):
        self.runtime.events.append("present")
        vc.contents.in_window = self.runtime.window
        vc.presenter, self.presented = self, vc


class Window(Obj):
    def __init__(self, root):
        super().__init__(root=root, ended=0)

    def rootViewController(self):
        return self.root

    def endEditing_(self, force):
        self.ended += 1
        return True


class FakeRuntime:
    """bridge.Runtime's calls, on the objects above; `stuck`: the main thread
    does not answer."""

    def __init__(self):
        self.app, self.center = App(), Center()
        self.center.events = self.events = []
        self.stuck = False
        self.has_method = True
        self.method_ = Obj(imp=ORIGINAL)    # a-Shell's scene:openURLContexts:, its implementation's address
        self.imps = {ORIGINAL: lambda *args: self.original_calls.append(args)}
        self.original_calls = []
        self.made = []
        self.root = Root(self)
        self.window = Window(self.root)
        self.classes = {
            "WKWebView": Obj(alloc=lambda: OwnWebView(self)),
            "UIViewController": Obj(alloc=lambda: Controller(self)),
            "UIColor": Obj(clearColor=lambda: Text("clear"), systemGroupedBackgroundColor=lambda: Text("grouped")),
            "NSURL": Obj(URLWithString_=lambda text: Obj(text=text.value)),
            "NSURLRequest": Obj(requestWithURL_=lambda url: Obj(url=url)),

            "NSDictionary": Obj(dictionaryWithObject_forKey_=lambda value, key: {key.value: value}),
            "NSUserActivity": Obj(alloc=lambda: Obj(initWithActivityType_=lambda kind: Made(self, kind=kind.value))),
            "UIApplication": Obj(sharedApplication=lambda: self.app),
            "NSPredicate": Obj(predicateWithFormat_=lambda f: Predicate(f.value)),
            "NSNotificationCenter": Obj(defaultCenter=lambda: self.center),
            "UIDevice": Obj(currentDevice=lambda: Obj(model=lambda: Text(self.model))),
        }
        self.model = "iPhone"

    def cls(self, name):
        if name not in self.classes:
            raise Missing("no class %s" % name)
        return self.classes[name]

    def send(self, obj, name, *args, restype=None, argtypes=()):
        return getattr(obj, name.replace(":", "_"))(*args)

    def responds(self, obj, name):
        return bool(obj) and callable(getattr(obj, name.replace(":", "_"), None))

    def kind_of(self, obj, class_name):
        return bool(obj) and class_name in type(obj).kinds

    def string(self, text):
        return Text(text)

    def text(self, obj):
        return obj.value if obj else ""

    def ivar(self, obj, name):
        return getattr(obj, name, None)

    def items(self, collection):
        return list(collection or [])

    @contextlib.contextmanager
    def pool(self):
        yield

    def main(self, fn, late=None, always=False):
        if self.stuck and not always:
            raise Missing("the main thread did not answer")
        return fn()

    def on_main(self, obj, name, args=(), ret=None):
        if self.stuck:
            raise Missing("the main thread did not answer %s" % name)
        answer = self.send(obj, name, *[v for _, v in args])
        return answer if ret is not None else None

    def class_of(self, obj):
        return "SceneDelegate"

    def method(self, cls, name):
        return self.method_ if self.has_method and name == "scene:openURLContexts:" else None

    def imp(self, method):
        return method.imp

    def set_imp(self, method, address):
        method.imp = address

    def make_imp(self, function):
        address = max(self.imps) + 1
        self.imps[address] = function
        return function, address

    def imp_caller(self, address):
        return self.imps[address]

    def native(self, *contexts):
        """a-Shell's main thread calling the scene delegate's current implementation."""
        self.imps[self.method_.imp]("this", "cmd", "scene", list(contexts))


ORIGINAL = 1


def context(url):
    def absolute_string():
        if isinstance(url, Exception):
            raise url
        return Text(url)
    return Obj(URL=lambda: Obj(absoluteString=absolute_string))


URL = "http://127.0.0.1:50000/" + "a" * 32 + "/"


def changed(wv):
    return not wv.swipes or (wv.up and wv.up.nav.hidden)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.rt = FakeRuntime()
        self.nav = Nav()
        self.wv = WebView(URL, self.nav)
        self.terminal = WebView("http://localhost/wasm.html")
        self.rt.app.scenes = [Scene("w1", self.wv), Scene("w2", self.terminal)]
        self.b = Bridge(self.rt)

    def test_on_then_all_put_back(self):
        self.assertTrue(self.b.start(URL))
        self.assertFalse(self.wv.swipes)                # the edges are the page's own swipe, everywhere
        self.assertTrue(self.nav.hidden)
        self.assertEqual(self.b.state(), {"on": True, "own": False, "pinned": False, "edges": True})
        self.assertFalse(changed(self.terminal))        # a window that shows another page is left as it is
        self.assertTrue(self.b.start(URL))              # asked again: nothing more
        self.assertFalse(self.wv.swipes)
        self.b.stop(to_terminal=True)
        self.assertTrue(self.wv.swipes)                 # put back
        self.assertFalse(changed(self.wv))
        self.assertEqual(self.rt.center.posted, ["hideWebView"])
        self.assertEqual([self.wv.retained, self.nav.retained], [0, 0])
        self.assertEqual(self.b.state()["on"], False)
        self.b.stop()                                   # twice: nothing more
        self.assertEqual(self.rt.center.posted, ["hideWebView"])

    def test_not_shown_yet_asked_again(self):
        self.wv.url = ""
        self.assertFalse(self.b.start(URL))
        self.assertFalse(changed(self.wv))
        self.wv.url = URL
        self.assertTrue(self.b.start(URL))

    def test_a_step_that_fails_changes_nothing_for_good(self):
        class Odd(WebView):
            reload = None                               # not a web view as read
        self.rt.app.scenes = [Scene("w1", Odd(URL, self.nav))]
        self.assertFalse(self.b.start(URL))
        self.assertFalse(self.nav.hidden)
        self.rt.app.scenes = [Scene("w1", self.wv)]
        self.assertFalse(self.b.start(URL))             # given up: the page goes on with the web alone
        self.assertFalse(self.b.state()["on"])
        self.assertFalse(changed(self.wv))

    def test_swipes_that_cannot_be_turned_off_give_up(self):
        class Stubborn(WebView):
            def setAllowsBackForwardNavigationGestures_(self, on):
                raise Missing("no such setter")
        stubborn = Stubborn(URL, self.nav)
        self.rt.app.scenes = [Scene("w1", stubborn)]
        self.assertFalse(self.b.start(URL))
        self.assertFalse(self.b.state()["on"])
        self.assertFalse(self.nav.hidden)
        self.assertEqual(stubborn.retained, 0)
        self.assertTrue(self.b.given_up)
        self.assertFalse(self.b.start(URL))

    def test_history_before_the_page_cleared(self):
        self.assertFalse(self.b.clear_history())        # not on yet
        self.assertTrue(self.b.start(URL))
        self.assertTrue(self.b.clear_history())
        self.assertEqual(self.wv.history.entries, [URL])
        other = WebView(URL, Nav())
        self.rt.app.scenes.append(Scene("w3", other))
        self.assertTrue(self.b.start(URL))
        self.assertFalse(self.b.clear_history())        # two windows show the page: each history is its own
        self.assertEqual(len(other.history.entries), 2)
        self.rt.app.scenes.pop()
        self.wv.history = Obj(entries=["http://localhost/wasm.html", URL])
        b = Bridge(self.rt)
        self.assertTrue(b.start(URL))
        self.assertFalse(b.clear_history())             # a WebKit without it: the history stays
        self.assertEqual(len(self.wv.history.entries), 2)

    def test_main_thread_that_does_not_answer(self):
        self.rt.stuck = True
        self.assertFalse(self.b.start(URL))
        self.assertFalse(self.b.state()["on"])

    def test_another_window(self):
        self.assertTrue(self.b.start(URL))
        other = WebView(URL, Nav())
        self.rt.app.scenes.append(Scene("w3", other))
        self.assertTrue(self.b.start(URL))
        self.assertFalse(self.wv.swipes or other.swipes)
        self.b.stop()
        self.assertTrue(self.wv.swipes and other.swipes)
        self.assertFalse(changed(self.wv) or changed(other))

    def test_bar_hidden_again_a_few_times_at_most(self):
        self.assertTrue(self.b.start(URL))
        for _ in range(bridge.NAV_AGAIN):
            self.nav.hidden = False
            self.assertTrue(self.b.hide_nav())
            self.assertTrue(self.nav.hidden)
        self.nav.hidden = False
        self.assertFalse(self.b.hide_nav())
        self.assertFalse(self.nav.hidden)               # left shown
        self.assertEqual(self.nav.retained, 0)
        self.assertTrue(self.b.state()["on"])

    def test_no_bar_found(self):
        self.wv.up = None
        self.assertTrue(self.b.start(URL))
        self.assertEqual(self.b.state(), {"on": True, "own": False, "pinned": False, "edges": True})

    def test_shown_reload_and_windows(self):
        self.assertFalse(self.b.shown())
        self.assertTrue(self.b.start(URL))
        self.assertTrue(self.b.shown())
        self.wv.window = False                          # a-Shell's terminal in front
        self.assertFalse(self.b.shown())
        self.assertTrue(self.b.reload())
        self.assertEqual(self.wv.reloads, 1)
        self.assertFalse(self.b.end_page(), "a WebKit without the method: the page is left as it is")
        self.assertEqual(self.wv.reloads, 1)
        self.assertTrue(self.b.window_shows("w1"))
        self.assertFalse(self.b.window_shows("w2"))
        self.assertFalse(self.b.window_shows(""))
        self.assertTrue(Bridge(self.rt).window_shows("w1", URL))

    def test_to_window(self):
        self.assertTrue(self.b.to_window("w1", "w2"))
        self.assertEqual((self.rt.app.activated, self.rt.app.destroyed), (["w1"], ["w2"]))
        self.assertFalse(self.b.to_window("w1", "w9"))
        self.assertFalse(self.b.to_window("w1", "w1"))

    def test_an_ipads_windows(self):
        self.assertFalse(self.b.ipad())
        self.rt.model = "iPad"
        self.assertTrue(self.b.ipad())
        self.assertEqual(self.b.windows(), [])          # no page yet
        self.assertTrue(self.b.start(URL))
        self.rt.app.scenes.append(Scene("w3", WebView(URL + "?w=w3")))
        self.assertEqual(self.b.windows(), ["w1", "w3"])
        self.b.own = bridge.Own(None, None, "w3")       # BariStore's own view's window first, once
        self.assertEqual(self.b.windows(), ["w3", "w1"])
        self.b.page_url = ""
        self.assertEqual(self.b.windows(), ["w3"])
        self.b.own = None
        del self.rt.classes["UIDevice"]
        self.assertFalse(self.b.ipad())
        self.assertFalse(Bridge(None).ipad())
        self.assertEqual(Bridge(None).windows(), [])

    def catch(self, wants=lambda: True):
        got = self.ran = queue.Queue()
        self.assertTrue(self.b.catch_links(got.put, wants))
        return got

    def test_links_taken_from_a_shells_handler(self):
        got = self.catch()
        self.assertTrue(self.b.catch is not None)
        self.assertNotEqual(self.rt.method_.imp, ORIGINAL)
        one, two = "ashell://baristore%20open%20app%20a.b", "ashellmini://baristore%20open%20source.aHR0cHM6Ly9hLmIv"
        self.rt.native(context(one), context(two))
        self.assertEqual([got.get(timeout=5), got.get(timeout=5)],
                         [links.read(["app", "a.b"]), links.read(["source.aHR0cHM6Ly9hLmIv"])])
        self.assertEqual(self.rt.original_calls, [])    # no command is queued
        self.b.stop()

    def test_what_is_not_baristores_goes_to_a_shell(self):
        got = self.catch()
        other, mine = context("ashell://ls%20-l"), context("ashell://baristore%20open%20app%20a.b")
        sets = [[other], [mine, other], [], [context("ashell://baristore%20open%20app%20%27x")],
                [context(ValueError("no URL"))], [context("")], [context("ashell://baristore%20openjit")],
                [context("ashell://baristore%20openjit%20a%20b%20c")], [context("ashell://baristore%20openjit%20lc%20a")],
                [context("ashell://baristore%20refresh")], [context("ashell://baristore%20log")],
                [context("ashell://baristore"), other]]
        for contexts in sets:
            self.rt.original_calls.clear()
            self.rt.native(*contexts)
            self.assertEqual(self.rt.original_calls, [("this", "cmd", "scene", contexts)], contexts)
        self.assertTrue(got.empty())
        self.b.stop()

    def test_the_icon_of_the_store_is_answered_at_once(self):
        got = self.catch()
        self.rt.native(context("ashell://baristore"))
        self.rt.native(context("ashellmini://baristore"))
        self.assertEqual((self.rt.original_calls, got.empty()), ([], True))     # no command is queued
        until = time.monotonic() + 5
        while "\n".join(log_mod.recent()).count("BariStore's icon was tapped while it runs") < 2 and time.monotonic() < until:
            time.sleep(0.01)
        self.b.stop()
        self.assertEqual("\n".join(log_mod.recent()).count("BariStore's icon was tapped while it runs"), 2)

    def test_running_store_execute_command(self):
        method = Obj(imp=ORIGINAL)
        lookup = self.rt.method
        self.rt.method = lambda cls, n: method if n == "scene:continueUserActivity:" else lookup(cls, n)
        got = self.catch()

        def send(body, kind="AsheKube.app.a-Shell.ExecuteCommand"):
            url = Obj(absoluteString=lambda: Text("ashell:" + body))
            info = Obj(objectForKey_=lambda key: url if key.value == "url" else None)
            self.rt.imps[method.imp]("self", "cmd", "scene", Obj(activityType=lambda: Text(kind), userInfo=lambda: info))

        send("baristore%20openlc%20com.atebits.Tweetie2%0A")
        send("baristore%20openjit%20lc%20org.demo.Guest%0A")
        self.assertEqual(got.get(timeout=5), links.read(["lcstart", "com.atebits.Tweetie2"]))
        self.assertEqual(got.get(timeout=5), links.read(["lcjit", "org.demo.Guest"]))
        self.assertFalse(self.rt.original_calls)
        send("baristore%20openlc%20org.demo.App%0Aecho%20test%0A")
        send("baristore%20openlc%20org.demo.App", "other")
        send("baristore%20refresh%0A")
        self.assertEqual(len(self.rt.original_calls), 3)
        self.b.stop()
        self.assertEqual(method.imp, ORIGINAL)

    def test_a_jit_icon_is_a_link(self):
        got = self.catch()
        self.rt.native(context("ashell://baristore%20open%20jit%20com.a.b"),
                       context("ashellmini://baristore%20open%20lcjit%20com.c.d"))
        self.assertEqual([got.get(timeout=5), got.get(timeout=5)],
                         [links.read(["jit", "com.a.b"]), links.read(["lcjit", "com.c.d"])])
        self.assertEqual(self.rt.original_calls, [])
        self.b.stop()

    def test_a_store_that_quits_leaves_links_to_a_shell(self):
        quitting = []
        got = self.catch(lambda: not quitting)
        quitting.append(1)
        mine = context("ashell://baristore%20open%20app%20a.b")
        self.rt.native(mine)
        self.assertEqual(self.rt.original_calls, [("this", "cmd", "scene", [mine])])
        self.assertTrue(got.empty())
        self.b.stop()

    def test_a_handler_that_raises_calls_a_shells_once(self):
        def wants():
            raise RuntimeError("odd")
        self.catch(wants)
        self.rt.native(context("ashell://baristore%20open%20app%20a.b"))
        self.assertEqual(len(self.rt.original_calls), 1)
        self.b.stop()

    def test_the_link_logged_by_kind_only(self):
        got = self.catch()
        self.rt.native(context("ashell://baristore%20open%20source%20https://secret.example/x?token=1"))
        got.get(timeout=5)
        text = "\n".join(log_mod.recent())
        self.assertIn("a link came while BariStore runs (source)", text)
        self.assertNotIn("secret.example", text)
        self.b.stop()

    def test_a_link_the_store_fails_on_is_logged(self):
        def take(link):
            raise ValueError("secret")
        done = threading.Event()
        self.assertTrue(self.b.catch_links(lambda link: (done.set(), take(link)), lambda: True))
        self.rt.native(context("ashell://baristore%20open%20app%20a.b"))
        self.assertTrue(done.wait(5))
        self.b.stop()
        self.assertIn("a link could not be opened (ValueError)", "\n".join(log_mod.recent()))

    def test_stop_puts_a_shells_handler_back_once_whatever_is_there(self):
        self.catch()
        self.b.stop()
        self.assertEqual(self.rt.method_.imp, ORIGINAL)
        self.assertFalse(self.b.catch is not None)
        self.rt.method_.imp = 99
        self.b.stop()                                   # twice: nothing more
        self.assertEqual(self.rt.method_.imp, 99)
        self.rt.method_.imp = ORIGINAL
        self.catch()
        self.rt.method_.imp = 98                        # ours as the runtime gives it, told apart or not
        self.b.stop()
        self.assertEqual(self.rt.method_.imp, ORIGINAL)

    def test_stop_puts_it_back_whatever_else_fails(self):
        self.assertTrue(self.b.start(URL))
        self.catch()
        self.rt.stuck = True
        self.rt.pool = None                             # the rest of stop fails
        self.b.stop(to_terminal=True)
        self.assertEqual(self.rt.method_.imp, ORIGINAL)

    def test_no_links_on_an_ipad_or_where_it_cannot_be(self):
        self.rt.model = "iPad"
        self.assertFalse(self.b.catch_links(lambda link: None, lambda: True))
        self.assertEqual(self.rt.method_.imp, ORIGINAL)
        self.rt.model = "iPhone"
        for fail in ("method", "delegate", "make"):
            self.rt = self.b.rt = FakeRuntime()
            self.rt.app.scenes = [Scene("w1", self.wv)]
            if fail == "method":
                self.rt.has_method = False
            elif fail == "delegate":
                self.rt.app.scenes = []
            else:
                self.rt.make_imp = lambda function: 1 / 0
            before = len("\n".join(log_mod.recent()).split("links are not taken from a-Shell's handler")) - 1
            self.assertFalse(self.b.catch_links(lambda link: None, lambda: True), fail)
            after = len("\n".join(log_mod.recent()).split("links are not taken from a-Shell's handler")) - 1
            self.assertEqual((after - before, self.rt.method_.imp, self.b.catch is not None), (1, ORIGINAL, False), fail)

    def test_a_real_callback_runs_from_another_thread(self):
        # What a-Shell's main thread does: call the address as native code, through the prototype.
        ran, args = threading.Event(), []

        def function(this, cmd, scene, contexts):
            args.append((this, cmd, scene, contexts))
            ran.set()
        callback = bridge._imp(function)
        address = ctypes.cast(callback, ctypes.c_void_p).value
        result = []
        native = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(address)
        t = threading.Thread(target=lambda: result.append(native(1, 2, 3, 4)))
        t.start()
        t.join(5)
        self.assertTrue(ran.is_set() and not t.is_alive())
        self.assertEqual((args, result), ([(1, 2, 3, 4)], [None]))

    def test_shown_is_none_when_it_cannot_tell(self):
        self.assertTrue(self.b.start(URL))
        self.rt.stuck = True
        self.assertIsNone(self.b.shown())

    def test_off_a_device(self):
        b = Bridge.make()
        self.assertIsNone(b.rt)
        self.assertFalse(b.start(URL))
        self.assertFalse(b.hide_nav() or b.reload() or b.shown() or b.window_shows("w1", URL) or b.catch_links(None, None)
                         or b.clear_history())
        self.assertFalse(b.to_window("w1", "w2"))
        b.stop(to_terminal=True)
        self.assertEqual(b.state(), {"on": False, "own": False, "pinned": False, "edges": False})
        self.assertEqual(bridge.context(), "")


class OwnViewTest(unittest.TestCase):
    """BariStore's own view on an iPhone (1.5.1): a web view in a view controller presented over a-Shell's root
    one, pinned to the keyboard's layout guide."""

    def setUp(self):
        self.rt = FakeRuntime()
        self.wv = WebView(URL, Nav())
        self.rt.app.scenes = [Scene("w1", self.wv, self.rt.window), Scene("w2", None, Window(Root(self.rt)))]
        self.b = Bridge(self.rt)

    def own(self):
        return self.b.own.vc

    def test_the_page_in_its_own_view(self):
        self.assertTrue(self.b.present(URL, "w1", "dark"))
        vc = self.own()
        view, wv = vc.contents, vc.contents.subviews[0]
        self.assertEqual(self.b.state(), {"on": True, "own": True, "pinned": False, "edges": True})
        self.assertEqual(self.rt.window.ended, 1)               # the terminal's keyboard goes
        self.assertEqual(wv.loaded, URL)
        self.assertEqual((wv.sent["setTranslatesAutoresizingMaskIntoConstraints_"], wv.sent["setOpaque_"]), (False, False))
        self.assertEqual(wv.sent["setBackgroundColor_"].value, "clear")
        self.assertEqual(view.sent["background"], "grouped")
        self.assertEqual(vc.sent["setOverrideUserInterfaceStyle_"], 2)
        self.assertEqual((vc.sent["setModalPresentationStyle_"], vc.sent["setModalTransitionStyle_"]), (0, 2))
        self.assertEqual(view.guide.sent, {"bottom": False})
        want = [("topAnchor", view.topAnchor()), ("leadingAnchor", view.leadingAnchor()),
                ("trailingAnchor", view.trailingAnchor()), ("bottomAnchor", view.guide.topAnchor())]
        self.assertEqual([(c.a.name, c.b) for c in wv.fixes], want)
        self.assertTrue(all(c.active for c in wv.fixes))
        self.assertEqual([m.retained for m in self.rt.made], [1, 1])
        self.assertTrue(self.b.present(URL, "w1", "dark") is False)     # one at a time
        self.assertTrue(self.b.start(URL))
        self.assertTrue(self.b.state()["on"])

    def test_the_window_of_the_command_the_only_one_or_the_one_in_front(self):
        self.assertTrue(self.b.present(URL, "w2", "system"))
        self.assertIs(self.rt.app.scenes[1].delegate().window().root.presented, self.own())
        self.assertIsNone(self.rt.root.presented)
        self.assertEqual(self.b.own.window, "w2")
        self.assertEqual(self.own().sent["setOverrideUserInterfaceStyle_"], 0)
        self.b.stop()
        rt = self.rt = self.b.rt = FakeRuntime()
        rt.app.scenes = [Scene("w1", None, rt.window)]
        self.assertTrue(self.b.present(URL, "", "light"))       # the only window
        self.assertEqual((self.b.own.window, self.own().sent["setOverrideUserInterfaceStyle_"]), ("w1", 1))
        self.b.stop()
        rt = self.rt = self.b.rt = FakeRuntime()
        rt.app.scenes = [Scene("w1", None, Window(Root(rt)), active=2), Scene("w2", None, rt.window)]
        self.assertTrue(self.b.present(URL, "gone", "system"))  # the one in front
        self.assertEqual(self.b.own.window, "w2")

    def test_a_command_given_to_a_window(self):
        """`baristore` as a Shortcut's Execute Command gives it: the window's delegate gets the activity a-Shell makes."""
        got = []
        self.rt.app.scenes[1].the_delegate.scene_continueUserActivity_ = lambda scene, activity: got.append(
            (scene.ident, activity.kind, activity.sent["setUserInfo_"]["url"].text))
        self.assertTrue(self.b.run_command("baristore", "w2"))
        self.assertEqual(got, [("w2", "AsheKube.app.a-Shell.ExecuteCommand", "ashell://baristore")])
        self.assertEqual([m.retained for m in self.rt.made], [0])
        self.assertFalse(self.b.run_command("baristore", "w1"))       # an a-Shell without it
        self.assertFalse(Bridge(None).run_command("baristore", "w1"))

    def test_where_it_cannot_be_nothing_is_left(self):
        self.rt.root.presented = Obj()                          # a-Shell shows something over its window
        self.assertFalse(self.b.present(URL, "w1", "system"))
        self.assertEqual((self.rt.made, self.rt.events), ([], []))
        self.rt.root.presented = None
        del self.rt.classes["UIColor"]                          # a step after both were made
        self.assertFalse(self.b.present(URL, "w1", "system"))
        self.assertEqual([m.retained for m in self.rt.made], [0, 0])
        self.assertEqual((self.rt.events, self.rt.root.presented, self.b.own), ([], None, None))
        self.assertFalse(self.b.state()["on"])
        del self.rt.classes["WKWebView"]
        self.assertFalse(self.b.present(URL, "w1", "system"))
        self.rt.classes["WKWebView"] = Obj(alloc=lambda: OwnWebView(self.rt))
        self.rt.classes["UIColor"] = Obj(clearColor=lambda: Text("clear"), systemGroupedBackgroundColor=lambda: Text("g"))
        self.rt.app.scenes = []
        self.assertFalse(self.b.present(URL, "w1", "system"))   # no window
        self.rt.stuck = True
        self.assertFalse(self.b.present(URL, "w1", "system"))
        self.assertFalse(Bridge(None).present(URL, "w1", "system"))

    def test_no_keyboard_guide_is_no_own_view(self):
        class Plain(Controller):
            def view(self):
                return Obj(setBackgroundColor_=lambda c: None, addSubview_=lambda v: None)
        self.rt.classes["UIViewController"] = Obj(alloc=lambda: Plain(self.rt))
        self.assertFalse(self.b.present(URL, "w1", "system"))
        self.assertEqual(([m.retained for m in self.rt.made], self.rt.root.presented), ([0, 0], None))

    def test_stop_closes_it_with_the_terminal(self):
        self.assertTrue(self.b.present(URL, "w1", "system"))
        vc = self.own()
        self.b.stop()                                           # whatever the reason
        self.assertEqual(self.rt.events, ["present", "post hideWebView", "dismiss"])
        self.assertEqual(([m.retained for m in self.rt.made], self.rt.root.presented, self.b.own), ([0, 0], None, None))
        self.assertFalse(self.b.state()["on"])
        self.assertTrue(vc.dismissed)
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.b.stop(to_terminal=True)                           # the terminal is asked once
        self.assertEqual(self.rt.center.posted, ["hideWebView"] * 2)

    def test_room_left_under_the_page(self):
        """Issue 185: down to the screen's bottom, to the keyboard's top while a field is typed in, one constraint at a
        time; the next build knows."""
        self.assertFalse(self.b.fit(False))                     # no own view
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.assertFalse(self.b.state()["pinned"])
        view, wv = self.own().contents, self.own().contents.subviews[0]
        bottom = lambda: [c.b for c in view.constraints() if c.a.name == "bottomAnchor"]
        self.assertEqual(bottom(), [view.guide.topAnchor()])
        for typing, to in ((False, view.bottomAnchor()), (True, view.guide.topAnchor()), (False, view.bottomAnchor())):
            self.assertTrue(self.b.fit(typing))
            self.assertEqual((bottom(), len(view.constraints())), ([to], 4))
        self.assertEqual(self.rt.window.ended, 2)               # a-Shell's keyboard asked to go once more
        self.assertTrue(self.b.state()["pinned"])
        self.assertTrue(self.b.hand_over()["pinned"])

    def test_whether_a_shell_is_in_front(self):
        self.assertFalse(self.b.active())                       # a-Shell's browser: not asked
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.assertTrue(self.b.active())
        self.rt.app.state = 2
        self.assertFalse(self.b.active())
        self.rt.main = lambda fn, **kw: setattr(self.rt, "stuck", True) or fn(1)     # stopped by iOS as it was asked
        self.assertFalse(self.b.active())
        self.assertFalse(self.rt.stuck)

    def test_an_update_hands_it_over(self):
        self.assertTrue(self.b.present(URL, "w1", "system"))
        vc = self.own()
        self.b.stop(keep=True)
        self.assertEqual((self.rt.events, vc.dismissed), (["present"], False))
        given = self.b.hand_over()
        self.assertEqual(set(given), {"vc", "wv", "window", "pinned", "close"})
        self.assertIsNone(self.b.own)
        self.assertIsNone(self.b.hand_over())
        saved = bridge.ashell.is_ashell, bridge.Runtime
        bridge.ashell.is_ashell, bridge.Runtime = lambda: True, lambda: self.rt
        self.addCleanup(lambda: (setattr(bridge.ashell, "is_ashell", saved[0]), setattr(bridge, "Runtime", saved[1])))
        again = Bridge.make(own=given)
        self.assertEqual((again.own.vc, again.own.window, again.state()["on"]), (vc, "w1", True))
        self.assertEqual(self.rt.events, ["present"])           # nothing closed or retained again
        self.assertEqual([m.retained for m in self.rt.made], [1, 1])
        again.stop()
        self.assertEqual(self.rt.events, ["present", "post hideWebView", "dismiss"])
        self.assertEqual([m.retained for m in self.rt.made], [0, 0])
        # A build that does not start closes what it was handed with its own `close`.
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.b.stop(keep=True)
        self.b.hand_over()["close"]()
        self.assertEqual(self.rt.root.presented, None)
        # No runtime this time: the view is closed, not left over a-Shell.
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.b.stop(keep=True)
        given = self.b.hand_over()
        bridge.Runtime = lambda: 1 / 0 if False else (_ for _ in ()).throw(OSError("no objc"))
        self.assertIsNone(Bridge.make(own=given).rt)
        self.assertEqual(self.rt.root.presented, None)

    def test_the_window_the_page_and_its_history(self):
        self.assertTrue(self.b.present(URL, "w1", "system"))
        wv = self.own().contents.subviews[0]
        self.assertTrue(self.b.own_shows("w1") and not self.b.own_shows("w2") and not self.b.own_shows(""))
        self.assertTrue(self.b.window_shows("w1", URL))
        self.assertFalse(self.b.window_shows("w2", URL))
        self.assertTrue(self.b.shown())
        self.assertTrue(self.b.clear_history())                 # nothing of a-Shell's before the page
        self.assertTrue(self.b.reload())
        self.assertEqual(wv.reloads, 1)
        self.assertTrue(self.b.end_page())
        self.assertEqual((wv.killed, wv.reloads), (1, 2))
        self.assertTrue(self.b.start(URL))                      # nothing of a-Shell's to take: still held
        self.assertTrue(self.b.state()["edges"])
        self.b.load(URL + "x")
        self.assertEqual(wv.loaded, URL + "x")
        self.b.look("light")
        self.assertEqual(self.own().sent["setOverrideUserInterfaceStyle_"], 1)
        self.rt.stuck = True
        self.b.load(URL)                                        # a main thread that does not answer: logged
        self.b.look("dark")
        self.assertEqual(self.own().sent["setOverrideUserInterfaceStyle_"], 1)

    def test_a_shells_browser_that_shows_the_page_is_blanked_as_the_own_view_comes(self):
        other = WebView(URL, Nav())
        self.rt.app.scenes.append(Scene("w3", other))
        elsewhere = WebView("http://localhost/wasm.html")
        self.rt.app.scenes.append(Scene("w4", elsewhere))
        self.assertTrue(self.b.start(URL))                      # a-Shell's browser has it: taken, bar hidden
        self.assertTrue(self.wv.up.nav.hidden)
        self.assertTrue(self.b.present(URL, "w1", "dark"))
        self.assertEqual((self.wv.blanked, other.blanked, elsewhere.blanked), (1, 1, 0))    # taken or not
        self.assertEqual((self.b.views, self.wv.retained, other.retained), ([], 0, 0))      # all put back
        self.assertTrue(self.wv.swipes and not self.wv.up.nav.hidden)
        self.assertEqual(self.b.state(), {"on": True, "own": True, "pinned": False, "edges": True})
        self.assertEqual(self.b.windows(), ["w1"])              # its own view's window only: the browsers show nothing
        self.assertEqual(len(self.rt.made), 2)

    def test_a_browser_that_cannot_be_blanked_is_logged_and_put_back(self):
        self.assertTrue(self.b.start(URL))
        self.wv.loadHTMLString_baseURL_ = None                  # not callable: the step fails
        self.assertTrue(self.b.present(URL, "w1", "dark"))
        self.assertEqual((self.b.views, self.wv.retained, self.wv.swipes), ([], 0, True))
        self.assertIn("a-Shell's browser keeps the page", "\n".join(log_mod.recent()))

    def test_it_is_the_view_on_an_ipad_too(self):
        self.rt.model = "iPad"
        self.assertTrue(self.b.present(URL, "w1", "system"))
        self.assertEqual((self.b.own.window, self.b.windows()), ("w1", ["w1"]))
        self.assertFalse(self.b.catch_links(lambda link: None, lambda: True))     # links stay the iPhone's

    def test_a_background_task_while_the_browser_asks(self):
        app = self.rt.app
        tasks = []
        app.beginBackgroundTaskWithName_expirationHandler_ = lambda name, handler: tasks.append((name.value, handler, "begin")) or 7
        app.endBackgroundTask_ = lambda task: tasks.append(task)
        end = self.b.keep_running(30)
        self.assertEqual(tasks, [("BariStore", None, "begin")])
        end()
        end()                                                   # once
        self.assertEqual(tasks[1:], [7])
        # Ended at its time at the latest.
        end = self.b.keep_running(0.05)
        deadline = time.monotonic() + 5
        while len(tasks) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(tasks[2:], [("BariStore", None, "begin"), 7])
        end()
        self.assertEqual(len(tasks), 4)
        # Nothing to end where there is none: no runtime, a refusal, a main thread that does not answer.
        Bridge(None).keep_running(1)()
        app.beginBackgroundTaskWithName_expirationHandler_ = lambda name, handler: 0
        self.b.keep_running(1)()
        self.rt.stuck = True
        self.b.keep_running(1)()
        self.assertEqual(len(tasks), 4)

    def test_off_a_device_nothing_of_it(self):
        b = Bridge(None)
        self.assertFalse(b.present(URL, "w1", "system"))
        self.assertIsNone(b.hand_over())
        self.assertFalse(b.own_shows("w1"))
        b.look("dark")
        b.load(URL)


class MainThreadTest(unittest.TestCase):
    """Runtime.main: a turn on the main thread, here another thread that calls `_run` as dispatch_sync_f would."""

    class Loop(bridge.Runtime):
        def __init__(self, answers=True):
            self.stuck, self.jobs, self.keys, self.answers = False, {}, itertools.count(1), answers
            self.ran, self.finished = [], threading.Event()

        def _prepare(self):
            pass

        def pool(self):
            return contextlib.nullcontext()

        def _sync(self, key):
            if self.answers:
                self.ran.append(threading.current_thread().name)
                self._run(key)
            else:
                self.gate.wait(5)
                self._run(key)
                self.finished.set()

    def test_its_answer_or_what_it_raised(self):
        rt = self.Loop()
        self.assertEqual(rt.main(lambda: 42), 42)
        with self.assertRaises(ZeroDivisionError):
            rt.main(lambda: 1 / 0)
        self.assertNotEqual(rt.ran[0], threading.current_thread().name)
        self.assertEqual((rt.jobs, rt.stuck), ({}, False))

    def test_a_main_thread_that_does_not_answer_leaves_the_bridge_stuck_and_the_turn_unrun(self):
        rt, ran = self.Loop(False), []
        rt.gate = threading.Event()
        saved, bridge.MAIN_WAIT = bridge.MAIN_WAIT, 0.05
        self.addCleanup(lambda: setattr(bridge, "MAIN_WAIT", saved))
        with self.assertRaises(Missing):
            rt.main(lambda: ran.append(1))
        self.assertTrue(rt.stuck)
        rt.gate.set()                                           # the main thread gets to it later
        self.assertTrue(rt.finished.wait(5))
        self.assertEqual((ran, rt.jobs), ([], {}))
        with self.assertRaises(Missing):
            rt.main(lambda: ran.append(2))

    def test_a_turn_still_running_as_its_caller_gives_up_undoes_what_it_made(self):
        rt, undone = self.Loop(False), []
        rt.gate = threading.Event()
        saved, bridge.MAIN_WAIT = bridge.MAIN_WAIT, 0.05
        self.addCleanup(lambda: setattr(bridge, "MAIN_WAIT", saved))

        def slow():
            rt.gate.wait(5)         # the caller gives up while this runs
            return "made"
        rt._sync = lambda key: (rt._run(key), rt.finished.set())
        threading.Timer(0.2, rt.gate.set).start()
        with self.assertRaises(Missing):
            rt.main(slow, late=undone.append)
        self.assertTrue(rt.finished.wait(5))
        self.assertEqual(undone, ["made"])

    def test_a_stuck_bridge_still_asks_to_close_its_own_view(self):
        rt, ran = self.Loop(), []
        rt.stuck = True
        with self.assertRaises(Missing):
            rt.main(lambda: ran.append("other"))
        rt.main(lambda: ran.append("close"), always=True)
        self.assertEqual(ran, ["close"])

    def test_no_dispatch_is_missing(self):
        rt = self.Loop()
        rt._prepare = lambda: bridge.Runtime._prepare(rt)
        rt.dispatch = None
        with self.assertRaises(Missing):
            rt.main(lambda: 1)


class LauncherTest(unittest.TestCase):
    """launcher.run with a fake `baristore` package: an own view handed over is closed when no build takes it."""

    SCRIPT = r"""
import importlib.util, os, sys
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("launcher", sys.argv[2])
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
try:
    print("code", launcher.run([]))
except RuntimeError as e:
    print("raised", e)
"""

    def run_with(self, main_source):
        root = helpers.scratch("launcher")
        pkg = os.path.join(root, "baristore")
        os.makedirs(pkg, exist_ok=True)
        for name, text in (("__init__.py", ""), ("main.py", main_source),
                           ("log.py", "def line(text):\n    print('log', text.splitlines()[0])\n")):
            with open(os.path.join(pkg, name), "w") as f:
                f.write(text)
        launcher_py = os.path.join(os.path.dirname(os.path.abspath(bridge.__file__)), "launcher.py")
        out = subprocess.run([sys.executable, "-I", "-c", self.SCRIPT, root, launcher_py], capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.split("\n")

    def test_closed_when_the_next_build_does_not_take_it(self):
        # The first build hands its own view over and asks for an update; the next one raises, ends, or takes it.
        source = ("UPDATED = 75\n"
                  "def close():\n    print('closed')\n"
                  "def main(argv, restarted, kept):\n"
                  "    if not restarted:\n        kept['own'] = {'close': close}\n        return UPDATED\n"
                  "    %s\n")
        for second, want in (("raise RuntimeError('boom')", ["closed", "log update: the new build did not start:", "raised boom"]),
                             ("return 0", ["closed", "code 0"]),
                             ("kept.pop('own'); return 0", ["code 0"])):
            got = self.run_with(source % second)
            self.assertEqual([g[:len(w)] for g, w in zip(got, want)], want, second)


if __name__ == "__main__":
    unittest.main()
