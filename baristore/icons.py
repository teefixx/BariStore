"""App icons and screenshots, served from BariStore's own cache: each one is
fetched once, shrunk (PNG/JPEG; other formats are kept as they are) and
kept in ~/.baristore/icons. Sources link images of up to several megabytes
on slow hosts; the page then loads small copies from the device itself.
Screenshots must be shrunk: a 1290×2796 one takes 14 MB once decoded, and a
page of them would take the web view's memory. The icon of an app added as
an IPA comes from inside the IPA ("ipa:<file>"); a picture the user chose as
an app's icon from app-icons/ ("custom:<file>"). Pictures are decoded with
Pillow, which a-Shell's Python ships. a-Shell mini's has no Pillow: there
pictures are kept as they are, Apple's CgBI icons are made plain, and the
user's icons are read and sized by png.py; a picture bigger than its size
is shrunk by the page the first time it shows it, which gives the small
copy back to keep in its place (`keep_small`): a source's 1024 px icons and
1290×2796 screenshots, each 4 to 14 MB once decoded, filled the web view's
memory as a big source was looked through (1.3.5-alpha.1, a user: "very
laggy and sometimes crashes the store").

A picture shown is looked at again at its address once a day, behind the one
kept: sources change an icon and keep its address (issue 159: a new icon
never came, as BariStore and the web view each kept the old one). What the
page needs to ask for the new one is in `changes`."""

import collections
import hashlib
import io
import json
import os
import struct
import threading
import time
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor

from . import png, state
from .log import line as log

try:
    from PIL import Image
    LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
except ImportError:     # a-Shell mini: png.py instead
    Image = LANCZOS = None

# Icons fit 120 px in lists and 360 px where they are drawn big (an app's
# page, the task's square: 120 px enlarged was blurry there), screenshots
# 1100 px (an app's page; Featured's tiles show none since 1.1.0). The page
# asks only for these.
ICON = 120
BIG = 360
ICONS = (ICON, BIG)
SIZES = (ICON, BIG, 1100)
MAX_BYTES = 8 << 20
CAP = 80 << 20          # the cache's size at most: the oldest pictures go first

# Bounded decoding: one icon and two screenshots at a time (iOS gives an app
# only so much memory, and takes some back in the background); icons never
# wait behind a screenshot.
_ICON_TURN = threading.Semaphore(1)
_SHOT_TURN = threading.Semaphore(2)

# A picture being made: who asks for it meanwhile waits for it instead of
# making it again (the page and the prefetch ask for the same icons).
_making = {}
_making_lock = threading.Lock()

# Pictures that could not be had are not asked for again until a while
# later, and a host that answered 429 (too many requests) is left alone
# until it said, as long as nothing else is asked of it meanwhile: 1.3.2
# asked again each time the page drew an icon or the prefetch came to it
# (a user's log: one icon twenty times in a second, a source's CDN then
# answering 429 to every icon of the source).
AGAIN_MISSING = 3600        # not there, or not a picture
AGAIN_LOST = 120            # no answer, or a server error
AGAIN_BUSY = 600            # 429 without a Retry-After
BUSY = "is busy (HTTP 429)"
_failed = {}                # path -> (monotonic time to try again, why)
_busy_hosts = {}            # host -> monotonic time to ask it again

# A picture kept is looked at again (`_look_again`) a day after its address
# last answered; one that does not answer, not twice in an hour.
AGAIN_KEPT = 86400
AGAIN_LOOKED = 3600
_look = collections.deque()  # (client, url, size) to look at, one at a time
_looked = {}                # path -> monotonic time it may be looked at again
_looking = threading.Lock()  # held by the thread that empties _look
# The web view keeps pictures by their address, longer than BariStore runs: the
# page's addresses have this run's stamp, and how often the picture changed in it.
_stamp = [os.urandom(4).hex()]
_changed = {}               # url -> how often


def _path(url, size):
    key = url if size == ICON else "%s@%d" % (url, size)
    return os.path.join(state.path("icons"), hashlib.sha256(key.encode()).hexdigest()[:24])


def kind(data):
    """The MIME type of image bytes, from their magic number."""
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:3] == b"GIF":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if b"<svg" in data[:259]:
        return "image/svg+xml"
    return "application/octet-stream"


def dimensions(data):
    """(width, height) of PNG or JPEG bytes, from their header; None for
    another kind or one that cannot be read."""
    if data[:4] == b"\x89PNG":
        return png.size_of(data)
    if data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        marker, n = data[at + 1], struct.unpack_from(">H", data, at + 2)[0]
        # A frame's header (SOF0…SOF15 but DHT, JPG and DAC): its height, then its width.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack_from(">HH", data, at + 5)
            return w, h
        at += 2 + n
    return None


def fits(data, size):
    """Whether a picture is known to fit size×size (PNG or JPEG)."""
    d = dimensions(data)
    return d is not None and max(d) <= size


def crushed(data):
    """Whether PNG bytes are Apple's "CgBI" variant (see `uncrush`)."""
    return len(data) > 16 and data[:4] == b"\x89PNG" and data[12:16] == b"CgBI"


def plain(data):
    """Apple's "CgBI" PNG, as Xcode stores the icons in an app, as a plain
    PNG (its alpha still premultiplied), or None: a CgBI chunk first, the
    image data deflated without zlib's wrapper, pixels as BGRA. Only Apple's
    own decoder reads it as it is. 8-bit, not interlaced, RGB or RGBA (what
    Xcode writes). PNG filters work channel by channel, so red and blue are
    swapped in the filtered rows as they are."""
    at, width, height, channels, ihdr = 8, 0, 0, 0, None
    deflated = bytearray()
    while at + 8 <= len(data):
        n = struct.unpack_from(">I", data, at)[0]
        kind_, body = data[at + 4:at + 8], data[at + 8:at + 8 + n]
        if len(body) != n:
            return None
        if kind_ == b"IHDR" and n == 13:
            width, height = struct.unpack_from(">II", body)
            if body[8] != 8 or body[12] != 0 or body[9] not in (2, 6):
                return None
            channels, ihdr = (4 if body[9] == 6 else 3), body
        elif kind_ == b"IDAT":
            deflated += body
        elif kind_ == b"IEND":
            break
        at += 12 + n
    if not ihdr or not (0 < width <= 2048 and 0 < height <= 2048):
        return None
    stride = width * channels
    try:
        rows = bytearray(zlib.decompressobj(-15).decompress(bytes(deflated), (stride + 1) * height))
    except zlib.error:
        return None
    if len(rows) != (stride + 1) * height:
        return None
    for y in range(height):
        start = y * (stride + 1) + 1
        row = rows[start:start + stride]
        row[0::channels], row[2::channels] = row[2::channels], row[0::channels]
        rows[start:start + stride] = row
    return png.SIGNATURE + png.chunk(b"IHDR", ihdr) + png.chunk(b"IDAT", zlib.compress(bytes(rows))) + \
        png.chunk(b"IEND", b"")


def uncrush(data):
    """A CgBI PNG decoded (Pillow), its alpha made straight; None when it
    cannot be read."""
    made = plain(data)
    if made is None:
        return None
    try:
        img = Image.open(io.BytesIO(made))
        img.load()
    except Exception:
        return None
    if img.mode == "RGBA":
        alpha = img.getchannel("A").tobytes()
        if alpha.count(255) != len(alpha):
            px = bytearray(img.tobytes())
            for i, a in enumerate(alpha):
                if a != 255:
                    p = i * 4
                    for c in range(3):
                        px[p + c] = 0 if a == 0 else min(255, (px[p + c] * 255 + a // 2) // a)
            img = Image.frombytes("RGBA", img.size, bytes(px))
    return img


def open_picture(data):
    """A PNG or JPEG of at most png.MOST (2048) px a side, decoded (Pillow). Raises
    ValueError."""
    try:
        img = Image.open(io.BytesIO(data))
        if img.width > png.MOST or img.height > png.MOST or img.format not in ("PNG", "JPEG"):
            raise ValueError("too big or not a PNG or JPEG")
        img.load()
        return img
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(str(e)) from e


def shrink(data, size):
    """("smaller", bytes), ("fits", None) or ("unreadable", None): fits the
    image into size×size, PNG for icons (transparency), JPEG for screenshots
    (a tenth of the bytes). A CgBI PNG always becomes a plain one. Without
    Pillow (a-Shell mini) pictures stay as they are, a CgBI PNG made plain."""
    apple = crushed(data)
    if Image is None:
        made = plain(data) if apple else None
        return ("smaller", made) if made else ("unreadable", None) if apple else ("fits", None)
    try:
        if apple:
            img = uncrush(data)
        else:
            img = Image.open(io.BytesIO(data))
            if img.width > 3000 or img.height > 3000:
                return "unreadable", None
            img.load()
    except Exception:
        img = None
    if img is None:
        return "unreadable", None
    fits = img.width <= size and img.height <= size
    if fits and not apple:
        return "fits", None
    try:
        if not fits:
            img.thumbnail((size, size), LANCZOS)
        out = io.BytesIO()
        if size in ICONS:
            img.save(out, "PNG")
        else:
            img.convert("RGB").save(out, "JPEG", quality=75)
        return "smaller", out.getvalue()
    except Exception:
        return "unreadable", None


def cached(url, size):
    try:
        with open(_path(url, size), "rb") as f:
            data = f.read()
        return data or None
    except OSError:
        return None


def ipa_icon_url(path):
    """The icon address of an app added as the IPA at `path` (in ipas/)."""
    return "ipa:" + os.path.basename(path)


def custom_dir():
    """Where the pictures the user chose as app icons are kept (the page sends
    them square, 512 px): an app signed again later (an update) keeps its
    icon."""
    return state.path("app-icons")


def custom_icon(name):
    """The picture called `name` in app-icons/ (names BariStore made only)."""
    ours = len(name) == 28 and name.endswith(".png") and all(c in "0123456789abcdef" for c in name[:24])
    if not ours:
        return None
    try:
        with open(os.path.join(custom_dir(), name), "rb") as f:
            return f.read()
    except OSError:
        return None


def custom_icon_url(name):
    return "custom:" + name


def icon_files(picture, sizes):
    """The user's picture as square RGB PNGs of each of `sizes` px: its
    middle square, made smaller (Pillow, else png.py). Raises ValueError."""
    if Image is None:
        side, rgb = png.square(*png.decode(picture))
        return [png.encode(px, px, png.resized(side, rgb, px)) for px in sizes]
    img = open_picture(picture)
    side = min(img.width, img.height)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side)).convert("RGB")
    out = []
    for px in sizes:
        b = io.BytesIO()
        img.resize((px, px), LANCZOS).save(b, "PNG")
        out.append(b.getvalue())
    return out


def save_custom_icon(data):
    """Keeps a picture the page sent as an app's icon, once it is known to be
    a PNG or JPEG of at most 2048 px (a PNG without Pillow: the page sends
    one); its name in app-icons/."""
    try:
        open_picture(data) if Image is not None else png.decode(data)
    except ValueError:
        raise ValueError("That picture cannot be read: choose a PNG or JPEG.")
    name = os.urandom(12).hex() + ".png"
    os.makedirs(custom_dir(), exist_ok=True)
    with open(os.path.join(custom_dir(), name), "wb") as f:
        f.write(data)
    return name


def _on_the_web(url):
    return url.startswith(("https://", "http://"))


def _here(url):
    """The bytes of a picture that is on the device: the app icon inside an
    IPA BariStore keeps ("ipa:<file name in ipas/>"), one of LiveContainer's
    apps' ("lc:…", lcapps.py), or one the user chose ("custom:…")."""
    from . import lcapps
    from .sign import bundle
    if url.startswith("ipa:"):
        name = url[4:]
        if "/" in name or not name.endswith(".ipa"):
            raise ValueError("not an IPA BariStore keeps")
        try:
            return bundle.icon(os.path.join(state.path("ipas"), name))
        except bundle.BundleError as e:
            raise ValueError(str(e)) from e
    if url.startswith("lc:"):
        data = lcapps.icon(url)
        if data is None:
            raise ValueError("no such icon")
        return data
    if url.startswith("custom:"):
        data = custom_icon(url[7:])
        if data is None:
            raise ValueError("no such icon")
        return data
    raise ValueError("not a web address")


def _fetch(client, url, seen=None):
    """(bytes, what tells them from later ones: `seen` the next time); no
    bytes when the address still has the picture `seen` is of."""
    from . import http, store
    seen = seen or {}
    asked = {name: seen[k] for k, name in (("etag", "If-None-Match"), ("modified", "If-Modified-Since")) if seen.get(k)}
    host = urllib.parse.urlsplit(url).hostname or ""
    if _busy_hosts.get(host, 0) > time.monotonic():
        raise _unavailable("%s %s" % (host, BUSY), _busy_hosts[host] - time.monotonic())
    try:
        r = store.get(client, url, "image/*", asked)
        if r.status == 304:
            r.read()
            return None, seen
        if not r.ok:
            r.read()
            if r.status == 429:
                again = _seconds(r.headers.get("Retry-After"))
                _busy_hosts[host] = time.monotonic() + again
                raise _unavailable("HTTP 429", again)
            raise _unavailable("HTTP %d" % r.status, AGAIN_LOST if r.status >= 500 else AGAIN_MISSING)
        data = r.read(MAX_BYTES + 1)        # one too big is refused by its size (`_made`)
        new = {"etag": r.headers.get("ETag") or "", "modified": r.headers.get("Last-Modified") or "",
               "sha256": hashlib.sha256(data).hexdigest()}
        return (None if new["sha256"] == seen.get("sha256") else data), new
    except (http.HttpError, RuntimeError) as e:
        raise _unavailable(str(e), AGAIN_LOST) from e


def _unavailable(why, again):
    """A ValueError saying `why`, the picture asked for again in `again` s."""
    e = ValueError(why)
    e.again = again
    return e


def _seconds(retry_after):
    """Retry-After in seconds (only its number of seconds is read), between
    a minute and an hour."""
    try:
        return min(max(int(retry_after), 60), 3600)
    except (TypeError, ValueError):
        return AGAIN_BUSY


def get(client, url, size):
    """The image at `url` fitted into `size` (one of SIZES), from the cache
    or made (and cached) now. An icon that cannot be decoded is kept as it is
    (SVG, WebP); a screenshot is not, it would be too big. Raises ValueError,
    the same one again while the picture is not to be asked for again."""
    if size not in SIZES:
        raise ValueError("no such size")
    data = cached(url, size)
    if data:
        _look_again(client, url, size)
        return data
    path = _path(url, size)
    with _making_lock:
        lock = _making.setdefault(path, threading.Lock())
    try:
        with lock:
            data = cached(url, size)
            if data:
                return data
            failed = _failed.get(path)
            if failed and failed[0] > time.monotonic():
                raise ValueError(failed[1])
            try:
                return _make(client, url, size, path)
            except ValueError as e:
                if _on_the_web(url):
                    _failed[path] = (time.monotonic() + getattr(e, "again", AGAIN_MISSING), str(e))
                raise
    finally:
        with _making_lock:
            _making.pop(path, None)


def _make(client, url, size, path):
    data, seen = _fetch(client, url) if _on_the_web(url) else (_here(url), None)
    data = _made(data, size)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write(path, data)
    if seen:
        _write(path + SEEN, json.dumps(seen).encode())
    return data


def _made(data, size):
    """The picture as it is kept for `size`, or ValueError."""
    if len(data) > MAX_BYTES or kind(data) == "application/octet-stream":
        raise ValueError("not an image")
    with _ICON_TURN if size in ICONS else _SHOT_TURN:
        result, small = shrink(data, size)
    if result == "smaller":
        data = small
    elif result == "unreadable" and size not in ICONS:
        raise ValueError("the screenshot is too big or not readable")
    return data


SEEN = ".seen"      # beside a picture from the web: _fetch's `seen`, written when its address last answered


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _look_again(client, url, size):
    """Asks for the picture at `url` once more, on a thread of its own, when
    its address has not answered for a day."""
    path = _path(url, size)
    if not _on_the_web(url) or _looked.get(path, 0) > time.monotonic():
        return
    try:
        # One kept before 1.7.4 has no SEEN: how old it is itself.
        at = os.path.getmtime(path + SEEN if os.path.exists(path + SEEN) else path)
    except OSError:
        return
    if 0 <= time.time() - at < AGAIN_KEPT:
        return
    _looked[path] = time.monotonic() + AGAIN_LOOKED
    _look.append((client, url, size))
    if not _looking.locked():
        threading.Thread(target=_look_at_all, daemon=True, name="icons-again").start()


def _look_at_all():
    while _look and _looking.acquire(blocking=False):
        try:
            while _look:
                client, url, size = _look.popleft()
                try:
                    _renew(client, url, size)
                except (ValueError, OSError) as e:
                    log("icons: %s: not looked at again: %s" % (url, e))
        finally:
            _looking.release()


def _renew(client, url, size):
    """The picture kept of `url`, replaced when its address has another now."""
    path = _path(url, size)
    try:
        with open(path + SEEN, "rb") as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}
    data, seen = _fetch(client, url, seen)
    data = None if data is None else _made(data, size)
    old = cached(url, size)
    if old is None:
        return          # cleared meanwhile
    if data is not None and data != old:
        _write(path, data)
        for other in SIZES:
            if other != size:
                _forget(_path(url, other))
        _changed[url] = _changed.get(url, 0) + 1
        log("icons: %s has a new picture" % url)
    _write(path + SEEN, json.dumps(seen).encode())


def _forget(path):
    for p in (path, path + SEEN):
        try:
            os.remove(p)
        except OSError:
            pass


def changes():
    """What the page puts in a picture's address, so the web view asks for it
    again: {"v": for every one, "new": {url: for that one}}."""
    return {"v": _stamp[0], "new": dict(_changed)}


def clear():
    """Every picture goes, the web view's too, and each is asked for anew."""
    state.remove_tree(state.path("icons"))
    for known in (_failed, _looked, _changed):
        known.clear()
    _stamp[0] = os.urandom(4).hex()


def keep_small(url, size, data):
    """The page's smaller copy of a picture BariStore serves bigger than
    `size` (a-Shell mini has no Pillow to make it): kept in its place, once
    it is a PNG or JPEG that fits. Raises ValueError."""
    if size not in SIZES or len(data) > MAX_BYTES or not fits(data, size):
        raise ValueError("not a picture that fits")
    old = cached(url, size)
    if old is None or fits(old, size):
        raise ValueError("no bigger picture to replace")
    _write(_path(url, size), data)


def prefetch(urls, size):
    """Makes the images not cached yet at `size`, two at a time, so opening
    the store later shows them at once."""
    from . import store
    client = store.client()
    missing = [u for u in urls if u and not cached(u, size)]
    if not missing:
        return
    started = time.monotonic()

    busy = []

    def one(url):
        try:
            get(client, url, size)
        except ValueError as e:
            if str(e).endswith(BUSY):
                busy.append(url)
            else:
                log("icons: %s: %s" % (url, e))

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, missing))
    log("icons: %d at %d px made in %.1f s%s" % (len(missing), size, time.monotonic() - started,
                                               "; %d left for later: their host is busy" % len(busy) if busy else ""))


def prune(keep):
    """Keeps the pictures of `keep` (every picture the page may still show, at
    any size) and drops the rest; then the oldest while the cache is bigger
    than CAP."""
    wanted = {os.path.basename(_path(u, s)) for u in keep for s in SIZES}
    d = state.path("icons")
    try:
        names = os.listdir(d)
    except OSError:
        return
    freed, kept = 0, []
    for name in names:
        p = os.path.join(d, name)
        try:
            st = os.stat(p)
        except OSError:
            continue
        if name.endswith(SEEN) and name[:-len(SEEN)] in wanted:
            continue
        if name in wanted:
            kept.append((st.st_mtime, st.st_size, p))
        else:
            try:
                os.remove(p)
                freed += st.st_size
            except OSError:
                pass
    total = sum(k[1] for k in kept)
    for _, size, p in sorted(kept):
        if total <= CAP:
            break
        try:
            os.remove(p)
            total -= size
            freed += size
            os.remove(p + SEEN)
        except OSError:
            pass
    if freed:
        log("icons: %d KB of pictures no longer shown removed" % (freed // 1000))
