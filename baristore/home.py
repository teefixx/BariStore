"""BariStore, or an app to open with JIT, on the Home Screen without a
Shortcut (1.5.1; untested on device): a configuration profile with a Web Clip
(`com.apple.webClip.managed`, Apple's DeviceManagement "WebClip") whose address
is the URL scheme of the app BariStore runs in, which opens it and runs BariStore's command:
`ashellplus://baristore` or a link (links.py), `ashellplus://baristore%20open%20jit%20<id>`
(`lcjit` for an app in LiveContainer), which the page answers by starting JIT,
waiting for the loopback VPN if it is not connected. Safari installs a profile it is given
as `application/x-apple-aspen-config` (Settings › Profile Downloaded). The
same identifier replaces a profile added before; the user removes it with its
icon or in Settings › General › VPN & Device Management."""

import io
import pkgutil
import plistlib
import re
import urllib.parse
import uuid

from . import ashell, icons, png, texts

KIND = "application/x-apple-aspen-config"
PREFIX = "io.github.barismd.baristore.home"
SIZE = 180      # a Web Clip's icon, px
NAVY = (0x15, 0x33, 0x7F)
BOLT = ((13, 2), (3, 14), (11, 14), (10, 22), (20, 10), (12, 10))       # a lightning bolt in a 24-unit box


class Target:
    """What a Home Screen icon opens: its label, the command's words, the profile's identifier (stable for it, so
    adding it again replaces it), and where its icon is (`icons.get`'s address; "" BariStore's own)."""

    def __init__(self, label, words, key, icon):
        self.label, self.words, self.key, self.icon = label, words, key, icon


def address(words):
    """The command as the app's own URL scheme runs it: the words percent-encoded, joined by %20. Both apps take
    `ashell` and iOS picks either when both are installed (owner, alpha.4): `ashellplus` is a-Shell's alone,
    `ashellmini` a-Shell mini's."""
    scheme = "ashellmini" if ashell.app_name() == "a-Shell mini" else "ashellplus"
    return "%s://%s" % (scheme, "%20".join(urllib.parse.quote(w, safe="") for w in words))


def is_jit(target):
    return target.words[2:3] in (["jit"], ["lcjit"])


def badge():
    """The JIT badge of a 180 px icon (a white circle 66 px across, its centre 40 px from the top and right, inside
    iOS's rounded corner, with a navy bolt in it), as coverage 0-255 of each pixel (supersampled 4x) of the square
    that holds it: (left, top, width, white, navy)."""
    cx, cy, r = SIZE - 40, 40, 33
    unit = r * 2 * 0.6 / 24
    bolt = [(cx + (x - 11.5) * unit, cy + (y - 12) * unit) for x, y in BOLT]
    edges = list(zip(bolt, bolt[1:] + bolt[:1]))
    left, top, n = int(cx - r) - 1, int(cy - r) - 1, int(2 * r) + 3
    white, navy = bytearray(n * n), bytearray(n * n)
    for j in range(n):
        for i in range(n):
            inside = lit = 0
            for sy in range(4):
                y = top + j + (sy + .5) / 4
                for sx in range(4):
                    x = left + i + (sx + .5) / 4
                    inside += (x - cx) ** 2 + (y - cy) ** 2 <= r * r
                    lit += sum((y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                               for (x1, y1), (x2, y2) in edges) % 2
            white[j * n + i], navy[j * n + i] = inside * 255 // 16, lit * 255 // 16
    return left, top, n, white, navy


def badged(img):
    """A Pillow picture made 180 px square, with the JIT badge on it."""
    left, top, n, white, navy = badge()
    img = img.convert("RGBA").resize((SIZE, SIZE), icons.LANCZOS)
    region = img.crop((left, top, left + n, top + n))
    for colour, cover in (((255, 255, 255, 255), white), (NAVY + (255,), navy)):
        region = icons.Image.composite(icons.Image.new("RGBA", (n, n), colour), region,
                                       icons.Image.frombytes("L", (n, n), bytes(cover)))
    img.paste(region, (left, top))
    return img


def badged_png(data):
    """A PNG with the JIT badge, without Pillow (png.py: RGB, a 180 px square); as it is when it cannot be read."""
    try:
        width, height, rgb = png.decode(data)
    except ValueError:
        return data
    side, rgb = png.square(width, height, rgb)
    side, rgb = SIZE, bytearray(png.resized(side, rgb, SIZE) if side != SIZE else rgb)
    left, top, n, white, navy = badge()
    for j in range(n):
        for i in range(n):
            at = ((top + j) * side + left + i) * 3
            for colour, cover in (((255, 255, 255), white), (NAVY, navy)):
                a = cover[j * n + i]
                for c in range(3):
                    rgb[at + c] = (colour[c] * a + rgb[at + c] * (255 - a) + 127) // 255
    return png.encode(side, side, bytes(rgb))


def picture(data, jit=False):
    """A PNG of at most 180 px of a picture (any Pillow reads), or None; `jit`: with the JIT badge (a-Shell's
    mini, without Pillow: a PNG only, as it is when it cannot be badged)."""
    if icons.Image is None:
        if icons.kind(data) != "image/png":
            return None
        return badged_png(data) if jit else data
    try:
        img = icons.Image.open(io.BytesIO(data))
        img.load()
        if max(img.size) > SIZE:
            img.thumbnail((SIZE, SIZE), icons.LANCZOS)
        elif not jit and icons.kind(data) == "image/png":
            return data
        if jit:
            img = badged(img)
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()
    except Exception:
        return None


def icon(client, target):
    """The target's icon as a PNG for the profile (BariStore's own when it has no address; a JIT one with its
    badge), or None. Raises ValueError."""
    data = icons.get(client, target.icon, icons.BIG) if target.icon else pkgutil.get_data(__package__, "icon.png")
    return picture(data, is_jit(target))


def file_name(label):
    return re.sub(r'[\x00-\x1f\\/:*?"<>|]', "_", label).strip(". ")[:60] + ".mobileconfig"


def profile(target, picture):
    """The profile's bytes (a property list); `picture`: the icon's PNG or None."""
    ident = "%s.%s" % (PREFIX, target.key)
    name = texts.say("BariStore on the Home Screen") if target.words == ["baristore"] else texts.say("{0} with JIT", target.label)
    clip = {"PayloadType": "com.apple.webClip.managed", "PayloadVersion": 1, "PayloadIdentifier": ident + ".clip",
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, ident + ".clip")), "PayloadDisplayName": target.label,
            "Label": target.label, "URL": address(target.words), "IsRemovable": True, "Precomposed": True,
            # Full screen, as LiveContainer's own: a web app, not Safari, opens the scheme, with no question (a
            # Web Clip in Safari asked "Open in a-Shell?" at every tap, alpha.4).
            "FullScreen": True, "IgnoreManifestScope": True}
    if picture:
        clip["Icon"] = picture
    return plistlib.dumps({"PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": ident,
                           "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, ident)), "PayloadDisplayName": name,
                           "PayloadOrganization": "BariStore", "PayloadContent": [clip]})
