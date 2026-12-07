"""Changing a picture's size in pixels (smaller, or plainly bigger).

Pictures always keep their proportions: a size is a width, a height, a screen size (a
box the picture fits in, turned for portrait pictures), the longest side, or a
percentage. Pictures get the chosen size, smaller ones too, unless ``enlarge`` is off
("Don't enlarge smaller pictures"). Enlarging is smooth and adds no detail, unless
``ai`` is on: then the AI model in :mod:`upscale` invents plausible detail, and a picture
that keeps its size comes out sharper, with less noise. Nothing changes unless the user
chooses a size (or AI).

Option ``resize`` (a :class:`Resize`) is read by the image converter; the command line
writes it as ``50%``, ``2000`` (longest side), ``1920x1080`` (screen size), ``1920x``
(width) or ``x1080`` (height).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from PIL import Image

PERCENT = "percent"
LONGEST = "longest"
WIDTH = "width"
HEIGHT = "height"
FIT = "fit"
MODES = (PERCENT, LONGEST, WIDTH, HEIGHT, FIT)
DENOISE_LEVELS = ("low", "medium", "high")  # the same as upscale.DENOISE

MIN_PERCENT = 1
MAX_PERCENT = 800
MAX_SIDE = 60_000
MAX_PIXELS = 250_000_000
"""Larger results would need many GB of memory (and most programs can't open them)."""


class ResizeError(ValueError):
    """A size the user entered can't be used. The message is shown to the user."""


@dataclass(frozen=True)
class Resize:
    mode: str
    width: int = 0
    """Pixels for WIDTH, LONGEST and FIT."""
    height: int = 0
    """Pixels for HEIGHT and FIT."""
    percent: float = 100
    enlarge: bool = True
    """Make pictures bigger that are smaller than the chosen size. Off: they stay as they
    are. (Not for PERCENT, where the number says whether the picture gets bigger.)"""
    ai: bool = False
    """Enlarge with AI (invented detail), and improve pictures that keep their size.
    Not used for pictures that get smaller."""
    denoise: str = "medium"
    """With ``ai``: how strongly noise and JPEG blocks are removed (low, medium, high)."""
    best: bool = False
    """With ``ai``: use the big, slow model ("Best quality"); ``denoise`` doesn't apply."""
    drawing: bool = False
    """With ``ai``: use the model for drawings and icons (used for each icon); ``best`` and
    ``denoise`` don't apply."""

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ResizeError(f"“{self.mode}” is not a known size selection.")
        if self.denoise not in DENOISE_LEVELS:
            raise ResizeError(f"“{self.denoise}” is not a known noise removal level.")
        if self.mode == PERCENT:
            if not MIN_PERCENT <= self.percent <= MAX_PERCENT:
                raise ResizeError(f"Select a percentage from {MIN_PERCENT} to {MAX_PERCENT}.")
            return
        needed = {LONGEST: ("width",), WIDTH: ("width",), HEIGHT: ("height",)}
        for name in needed.get(self.mode, ("width", "height")):
            if not 1 <= getattr(self, name) <= MAX_SIDE:
                raise ResizeError(f"Select a size from 1 to {MAX_SIDE:,} pixels.")

    def describe(self) -> str:
        """Short text for messages, e.g. "longest side 2000 px"."""
        kind = " (drawings)" if self.drawing else " (best quality)" if self.best else ""
        ai = f" with AI{kind}" if self.ai else ""
        if self.mode == PERCENT:
            if self.percent == 100 and self.ai:
                return "improved with AI" + kind
            return f"{self.percent:g} %{ai}"
        text = {
            LONGEST: f"longest side {self.width} px",
            WIDTH: f"{self.width} px wide",
            HEIGHT: f"{self.height} px high",
            FIT: f"screen size {self.width} × {self.height} px",
        }[self.mode]
        return text + ai

    def would_enlarge(self, width: int, height: int) -> bool:
        """True if the picture stays as it is only because ``enlarge`` is off."""
        if self.mode == PERCENT or self.enlarge:
            return False
        return replace(self, enlarge=True).new_size(width, height) != (width, height)

    def new_size(self, width: int, height: int) -> tuple[int, int]:
        """The size a ``width`` × ``height`` picture gets (the same size if it stays)."""
        box_w, box_h = self.width, self.height
        if self.mode == FIT and (height > width) != (box_h > box_w) and width != height:
            box_w, box_h = box_h, box_w  # a screen size turned for portrait pictures
        if self.mode == PERCENT:
            scale = self.percent / 100
        else:
            scale = {
                LONGEST: lambda: self.width / max(width, height),
                WIDTH: lambda: self.width / width,
                HEIGHT: lambda: self.height / height,
                FIT: lambda: min(box_w / width, box_h / height),
            }[self.mode]()
            if scale > 1 and not self.enlarge:
                return width, height
        if self.mode == WIDTH:
            size = (self.width, round(height * scale))
        elif self.mode == HEIGHT:
            size = (round(width * scale), self.height)
        elif self.mode == LONGEST and width >= height:
            size = (self.width, round(height * scale))
        elif self.mode == LONGEST:
            size = (round(width * scale), self.width)
        else:
            size = (round(width * scale), round(height * scale))
        return max(1, size[0]), max(1, size[1])


_SPEC = re.compile(r"^\s*(?:(\d+(?:\.\d+)?)\s*%|(\d+)|(\d*)\s*[x×]\s*(\d*))\s*$", re.IGNORECASE)


def parse(text: str, enlarge: bool = True) -> Resize:
    """Read a size typed on the command line (see the module help for the forms)."""
    match = _SPEC.match(text or "")
    if not match or (match.group(3) == "" and match.group(4) == ""):
        raise ResizeError(
            f'"{text}" is not a size. Use one of these formats: 50%, 2000 (longest side), '
            "1920x1080 (the picture goes in this area), 1920x (width), x1080 (height)."
        )
    percent, longest, width, height = match.groups()
    if percent is not None:
        return Resize(PERCENT, percent=float(percent))
    if longest is not None:
        return Resize(LONGEST, width=int(longest), enlarge=enlarge)
    if width and height:
        return Resize(FIT, width=int(width), height=int(height), enlarge=enlarge)
    if width:
        return Resize(WIDTH, width=int(width), enlarge=enlarge)
    return Resize(HEIGHT, height=int(height), enlarge=enlarge)


def picture_size(path) -> tuple[int, int] | None:
    """Width × height of a picture as it is shown (turned per its EXIF orientation), or
    None if it can't be read. Only the file's header is read, so this is fast."""
    from .converters import images  # noqa: F401 - registers HEIC/AVIF reading

    try:
        with Image.open(path) as im:
            width, height = im.size
            if im.format == "PNG":  # Pillow would decode the whole picture to find EXIF
                exif = Image.Exif()
                exif.load(_png_exif(path))
            else:
                exif = im.getexif()
            orientation = exif.get(0x0112, 1)
    except Exception:  # noqa: BLE001 - damaged or unknown files simply show no size
        return None
    return (height, width) if orientation in (5, 6, 7, 8) else (width, height)


def _png_exif(path) -> bytes:
    """The EXIF block of a PNG (its "eXIf" chunk), found by skipping from chunk to chunk
    without reading the picture data. Empty if there is none."""
    import struct

    with open(path, "rb") as fh:
        fh.seek(8)  # the PNG signature
        while header := fh.read(8):
            if len(header) < 8:
                break
            length, kind = struct.unpack(">I4s", header)
            if kind == b"eXIf":
                return fh.read(length)
            if kind == b"IEND":
                break
            fh.seek(length + 4, 1)  # the data and its checksum
    return b""


# Pillow modes that resize directly; others are converted first. Transparent pictures
# are resized "premultiplied" (RGBa, La), so edges don't get dark fringes.
_PREMULTIPLIED = {"RGBA": "RGBa", "LA": "La"}
_DIRECT = {"RGB", "L", "I", "F", "CMYK", "I;16"}


def uses_ai(spec: Resize | None, width: int, height: int) -> bool:
    """True if a ``width`` × ``height`` picture is worked on by the AI (``ai`` is on and
    the picture doesn't get smaller or stay as it is because enlarging is off)."""
    if spec is None or not spec.ai or spec.would_enlarge(width, height):
        return False
    new_w, new_h = spec.new_size(width, height)
    return new_w * new_h >= width * height


def apply(
    img: Image.Image,
    spec: Resize | None,
    progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], None] | None = None,
) -> Image.Image:
    """``img`` in its new size (the same picture if the size doesn't change).

    With AI, ``progress`` gets the share done (0…1) and ``cancelled`` is called now and
    then and may raise to stop."""
    if spec is None:
        return img
    size = spec.new_size(*img.size)
    ai = uses_ai(spec, *img.size)
    if size == img.size and not ai:
        return img
    if size[0] * size[1] > MAX_PIXELS:
        raise ResizeError(
            f"The new size ({size[0]:,} × {size[1]:,} pixels) is too large. Select a smaller size."
        )
    # Lanczos: the sharpest clean result when making smaller. Bicubic for enlarging:
    # smooth, without the halos Lanczos can add around edges.
    smaller = size[0] * size[1] < img.size[0] * img.size[1]
    method = Image.Resampling.LANCZOS if smaller else Image.Resampling.BICUBIC
    info = dict(img.info)
    if img.mode == "P" or "transparency" in info:
        # A transparent colour (or a palette) can't be blended: use a real alpha channel.
        transparent = "transparency" in info or (img.mode == "P" and img.palette.mode == "RGBA")
        info.pop("transparency", None)
        img = img.convert("RGBA" if transparent else "RGB")
    elif img.mode == "1":
        img = img.convert("L")
    elif img.mode not in _DIRECT and img.mode not in _PREMULTIPLIED:
        img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
    if ai:
        return _apply_ai(img, size, spec, info, progress, cancelled)
    mode = img.mode
    if mode in _PREMULTIPLIED:
        resized = img.convert(_PREMULTIPLIED[mode]).resize(size, method).convert(mode)
    else:
        resized = img.resize(size, method)
    resized.info = info
    return resized


def _apply_ai(img, size, spec, info, progress, cancelled) -> Image.Image:
    from . import upscale

    if img.mode in ("I", "I;16", "F"):
        raise ResizeError(
            "You can use AI enhancement only with usual pictures (8 bits for each colour). "
            "This picture has more. Select the size without AI."
        )
    try:
        result = upscale.enhance(
            img, size, spec.denoise, progress, cancelled, spec.best, spec.drawing
        )
    except upscale.UpscaleError as exc:
        raise ResizeError(str(exc)) from exc
    result.info = info
    return result


# --- ready-made sizes for the app (biggest first) ------------------------------------


@dataclass(frozen=True)
class Preset:
    label: str
    width: int = 0
    height: int = 0
    percent: float = 100


_SIDES = [
    (7680, 4320, "8K"),
    (5120, 2880, "5K"),
    (3840, 2160, "4K UHD"),
    (2560, 1440, "QHD, 1440p"),
    (1920, 1080, "Full HD, 1080p"),
    (1600, 900, "HD+"),
    (1280, 720, "HD, 720p"),
    (1024, 576, "Small"),
    (854, 480, "SD, 480p"),
    (640, 360, "Very small"),
]

PRESETS: dict[str, list[Preset]] = {
    FIT: [Preset(f"{w} × {h} ({name})", w, h) for w, h, name in _SIDES],
    LONGEST: [Preset(f"{w} px ({name})", w, h) for w, h, name in _SIDES],
    WIDTH: [Preset(f"{w} px ({name})", w, h) for w, h, name in _SIDES],
    HEIGHT: [Preset(f"{h} px ({name})", w, h) for w, h, name in _SIDES],
    PERCENT: [Preset(f"{p} %", percent=p) for p in (400, 300, 200, 150, 125, 75, 50, 33, 25, 10)],
}
DEFAULT_PRESET = {FIT: 4, LONGEST: 4, WIDTH: 4, HEIGHT: 4, PERCENT: 6}
"""Position of the preset chosen first: Full HD, or 50 %."""

ICON_PRESETS = [Preset(f"{s} × {s} px", s, s) for s in (256, 128, 64, 48, 32, 16)]
"""Icon sizes (mode LONGEST: the longest side; the icon is made square afterwards). The
icon file also holds each smaller Windows size. 256 × 256 px, the largest, comes first."""
