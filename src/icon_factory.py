"""
Ginger Tracker — 4x Supersampled Anti-Aliased Icon Factory (PIL + LANCZOS).

Renders crisp, Lucide-style geometric vector icons in memory at 4x resolution
and downsamples with Image.Resampling.LANCZOS for razor-sharp HiDPI display.
Also generates the multi-size Windows app_icon.ico (16, 24, 32, 48, 64, 256).
"""

import math
import struct
import io
import tkinter as tk
from PIL import Image, ImageDraw, ImageTk

_PHOTO_CACHE = {}


def _parse_hex(color_str, alpha=255):
    c = color_str.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)


def _draw_rounded_line(draw, x0, y0, x1, y1, color, width):
    """Draws an anti-aliased line segment with crisp rounded endcaps."""
    draw.line([(x0, y0), (x1, y1)], fill=color, width=width)
    r = width / 2.0
    draw.ellipse((x0 - r, y0 - r, x0 + r, y0 + r), fill=color)
    draw.ellipse((x1 - r, y1 - r, x1 + r, y1 + r), fill=color)


def _draw_polyline(draw, pts, color, width):
    """Draws a connected polyline with rounded joints and caps."""
    for i in range(len(pts) - 1):
        _draw_rounded_line(draw, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color, width)


def render_app_logo_image(size, scale=4):
    """Renders the Ginger Tracker app icon: ultra-minimal geometric pulse mark on pure dark squircle."""
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    margin = max(2, int(S * 0.04))
    radius = int(S * 0.24)
    rim_w = max(scale, int(S * 0.032))

    # Pure dark squircle (#09090B) with crisp hairline rim (#27272A)
    draw.rounded_rectangle(
        (margin, margin, S - margin - 1, S - margin - 1),
        radius=radius,
        fill=_parse_hex("#09090B"),
        outline=_parse_hex("#27272A"),
        width=rim_w,
    )

    # Ultra-minimal geometric pulse mark: clean horizontal baseline -> crisp peak -> dip -> baseline
    sw = max(scale * 2, int(S * 0.085))
    cy = S * 0.52
    pts = [
        (S * 0.19, cy),
        (S * 0.34, cy),
        (S * 0.44, S * 0.27),
        (S * 0.56, S * 0.72),
        (S * 0.66, cy),
        (S * 0.81, cy),
    ]
    # Primary pulse in crisp pure white (#FAFAFA)
    _draw_polyline(draw, pts[:4], _parse_hex("#FAFAFA"), sw)
    # Accent tail in electric blue (#3B82F6)
    _draw_polyline(draw, pts[3:], _parse_hex("#3B82F6"), sw)

    # Subtle status dot at the trailing end
    dot_r = sw * 0.62
    dx, dy = S * 0.81, cy
    draw.ellipse((dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r), fill=_parse_hex("#3B82F6"))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_app_ico(output_path, sizes=(16, 24, 32, 48, 64, 256)):
    """Generates multi-size RGBA PNG-packed Windows .ico using 4x LANCZOS supersampling."""
    png_blobs = []
    for sz in sizes:
        scale = 4 if sz <= 64 else 2
        im = render_app_logo_image(sz, scale=scale)
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        png_blobs.append((sz, buf.getvalue()))

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    dir_entries = bytearray()
    offset = 6 + 16 * len(png_blobs)

    for sz, blob in png_blobs:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        dir_entries.extend(
            struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset)
        )
        offset += len(blob)

    with open(output_path, "wb") as f:
        f.write(header)
        f.write(dir_entries)
        for _, blob in png_blobs:
            f.write(blob)

    return output_path


def render_icon_image(name, size=16, fg="#FAFAFA", bg=None):
    """Renders a 4x supersampled anti-aliased RGBA PIL Image and downsamples via LANCZOS."""
    if name == "logo":
        return render_app_logo_image(size, scale=4)

    scale = 4
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    col = _parse_hex(fg)
    sw = max(4, int(round(S * 0.088)))
    cx = S / 2.0
    cy = S / 2.0

    if name in ("overview", "pulse"):
        pts = [
            (S * 0.12, cy),
            (S * 0.28, cy),
            (S * 0.40, S * 0.20),
            (S * 0.58, S * 0.80),
            (S * 0.70, cy),
            (S * 0.88, cy),
        ]
        _draw_polyline(draw, pts, col, sw)

    elif name in ("projects", "layers"):
        # Clean stacked isometric diamond layers
        top = [(cx, S * 0.16), (S * 0.84, S * 0.36), (cx, S * 0.56), (S * 0.16, S * 0.36), (cx, S * 0.16)]
        _draw_polyline(draw, top, col, sw)
        mid = [(S * 0.16, S * 0.54), (cx, S * 0.74), (S * 0.84, S * 0.54)]
        _draw_polyline(draw, mid, col, sw)
        bot = [(S * 0.16, S * 0.70), (cx, S * 0.90), (S * 0.84, S * 0.70)]
        _draw_polyline(draw, bot, col, sw)

    elif name in ("cutoff", "clock"):
        p = S * 0.14
        draw.ellipse((p, p, S - p, S - p), outline=col, width=sw)
        _draw_polyline(draw, [(cx, S * 0.29), (cx, cy), (S * 0.67, cy + S * 0.10)], col, sw)

    elif name in ("history", "list"):
        for y_frac in (0.26, 0.50, 0.74):
            y = S * y_frac
            r = sw * 0.62
            draw.ellipse((S * 0.18 - r, y - r, S * 0.18 + r, y + r), fill=col)
            _draw_rounded_line(draw, S * 0.35, y, S * 0.84, y, col, sw)

    elif name == "dashboard":
        p = S * 0.15
        g = S * 0.08
        r = max(4, int(S * 0.08))
        draw.rounded_rectangle((p, p, cx - g, cy - g), radius=r, outline=col, width=sw)
        draw.rounded_rectangle((cx + g, p, S - p, cy - g), radius=r, outline=col, width=sw)
        draw.rounded_rectangle((p, cy + g, cx - g, S - p), radius=r, outline=col, width=sw)
        draw.rounded_rectangle((cx + g, cy + g, S - p, S - p), radius=r, fill=col)

    elif name in ("refresh", "sync"):
        p = S * 0.17
        draw.arc((p, p, S - p, S - p), start=-55, end=250, fill=col, width=sw)
        # Arrow head at top-right (-55 deg)
        rad = math.radians(-55)
        r_arc = (S - 2 * p) / 2.0
        ax = cx + r_arc * math.cos(rad)
        ay = cy + r_arc * math.sin(rad)
        _draw_polyline(
            draw,
            [(ax - S * 0.14, ay - S * 0.02), (ax + S * 0.02, ay + S * 0.02), (ax + S * 0.04, ay - S * 0.15)],
            col,
            sw,
        )

    elif name == "clean":
        _draw_rounded_line(draw, S * 0.18, S * 0.27, S * 0.82, S * 0.27, col, sw)
        _draw_rounded_line(draw, S * 0.38, S * 0.16, S * 0.62, S * 0.16, col, sw)
        pts = [(S * 0.26, S * 0.28), (S * 0.31, S * 0.84), (S * 0.69, S * 0.84), (S * 0.74, S * 0.28)]
        _draw_polyline(draw, pts, col, sw)
        _draw_rounded_line(draw, S * 0.43, S * 0.42, S * 0.43, S * 0.70, col, max(3, sw - 1))
        _draw_rounded_line(draw, S * 0.57, S * 0.42, S * 0.57, S * 0.70, col, max(3, sw - 1))

    elif name == "reset":
        p = S * 0.18
        draw.arc((p, p, S - p, S - p), start=-125, end=155, fill=col, width=sw)
        rad = math.radians(-125)
        r_arc = (S - 2 * p) / 2.0
        ax = cx + r_arc * math.cos(rad)
        ay = cy + r_arc * math.sin(rad)
        _draw_polyline(
            draw,
            [(ax - S * 0.04, ay - S * 0.15), (ax - S * 0.02, ay + S * 0.02), (ax + S * 0.15, ay + S * 0.02)],
            col,
            sw,
        )

    elif name == "sun":
        r = S * 0.19
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=sw)
        r1 = S * 0.31
        r2 = S * 0.42
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            _draw_rounded_line(
                draw,
                cx + r1 * math.cos(rad),
                cy + r1 * math.sin(rad),
                cx + r2 * math.cos(rad),
                cy + r2 * math.sin(rad),
                col,
                max(3, sw - 1),
            )

    elif name == "moon":
        # Crisp anti-aliased crescent via alpha mask
        mask = Image.new("L", (S, S), 0)
        md = ImageDraw.Draw(mask)
        r = S * 0.34
        md.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
        md.ellipse((cx - r * 0.18, cy - r * 1.15, cx + r * 1.42, cy + r * 0.45), fill=0)
        solid = Image.new("RGBA", (S, S), col)
        img = Image.composite(solid, img, mask)

    elif name == "pin":
        r = S * 0.18
        draw.ellipse((cx - r, S * 0.18, cx + r, S * 0.18 + 2 * r), outline=col, width=sw)
        _draw_rounded_line(draw, cx, S * 0.18 + 2 * r, cx, S * 0.84, col, sw)

    elif name == "minimize":
        _draw_rounded_line(draw, S * 0.22, cy, S * 0.78, cy, col, sw)

    elif name == "close":
        p = S * 0.24
        _draw_rounded_line(draw, p, p, S - p, S - p, col, sw)
        _draw_rounded_line(draw, S - p, p, p, S - p, col, sw)

    elif name == "pause":
        w = max(5, int(S * 0.14))
        _draw_rounded_line(draw, S * 0.35, S * 0.24, S * 0.35, S * 0.76, col, w)
        _draw_rounded_line(draw, S * 0.65, S * 0.24, S * 0.65, S * 0.76, col, w)

    elif name == "play":
        draw.polygon(
            [(S * 0.30, S * 0.20), (S * 0.78, cy), (S * 0.30, S * 0.80)],
            fill=col,
        )

    elif name == "expand":
        p = S * 0.18
        ln = S * 0.22
        _draw_polyline(draw, [(p, p + ln), (p, p), (p + ln, p)], col, sw)
        _draw_polyline(draw, [(S - p - ln, p), (S - p, p), (S - p, p + ln)], col, sw)
        _draw_polyline(draw, [(p, S - p - ln), (p, S - p), (p + ln, S - p)], col, sw)
        _draw_polyline(draw, [(S - p - ln, S - p), (S - p, S - p), (S - p, S - p - ln)], col, sw)

    elif name == "chevron_left":
        _draw_polyline(draw, [(S * 0.62, S * 0.22), (S * 0.34, cy), (S * 0.62, S * 0.78)], col, sw)

    elif name == "chevron_right":
        _draw_polyline(draw, [(S * 0.38, S * 0.22), (S * 0.66, cy), (S * 0.38, S * 0.78)], col, sw)

    elif name == "export":
        _draw_rounded_line(draw, cx, S * 0.16, cx, S * 0.64, col, sw)
        _draw_polyline(draw, [(S * 0.32, S * 0.46), (cx, S * 0.66), (S * 0.68, S * 0.46)], col, sw)
        _draw_polyline(draw, [(S * 0.18, S * 0.68), (S * 0.18, S * 0.84), (S * 0.82, S * 0.84), (S * 0.82, S * 0.68)], col, sw)

    elif name == "search":
        r = S * 0.26
        c_x, c_y = S * 0.44, S * 0.44
        draw.ellipse((c_x - r, c_y - r, c_x + r, c_y + r), outline=col, width=sw)
        _draw_rounded_line(draw, S * 0.63, S * 0.63, S * 0.84, S * 0.84, col, sw)

    elif name == "dot":
        r = S * 0.34
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def get_photo_icon(name, size=16, fg="#FAFAFA", master=None):
    """Returns a cached ImageTk.PhotoImage for the given icon name, pixel size, and hex color."""
    key = (name, size, fg.upper(), id(master) if master is not None else 0)
    cached = _PHOTO_CACHE.get(key)
    if cached is not None:
        return cached
    im = render_icon_image(name, size=size, fg=fg)
    photo = ImageTk.PhotoImage(im, master=master)
    _PHOTO_CACHE[key] = photo
    return photo


class IconButton(tk.Frame):
    """Flat, ultra-crisp PIL-backed icon button (icon-only or icon + text) with smooth hover state."""

    def __init__(
        self,
        parent,
        icon_name,
        command=None,
        text=None,
        icon_size=16,
        pad_x=6,
        pad_y=5,
        bg="#18181B",
        fg="#FAFAFA",
        hover_bg="#27272A",
        hover_fg=None,
        font=("Segoe UI", 8),
        tooltip=None,
        on_tooltip_show=None,
        on_tooltip_hide=None,
    ):
        super().__init__(parent, bg=bg, padx=pad_x, pady=pad_y, cursor="hand2")
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._text = text
        self._bg = bg
        self._fg = fg
        self._hover_bg = hover_bg
        self._hover_fg = hover_fg or fg
        self._command = command
        self._disabled = False
        self._hovered = False
        self._tooltip = tooltip
        self._on_tooltip_show = on_tooltip_show
        self._on_tooltip_hide = on_tooltip_hide

        self._photo = get_photo_icon(icon_name, size=icon_size, fg=fg, master=self)
        self._lbl_icon = tk.Label(self, image=self._photo, bg=bg, bd=0, cursor="hand2")
        self._lbl_icon.pack(side="left")

        self._lbl_text = None
        if text:
            self._lbl_text = tk.Label(
                self, text=text, font=font, fg=fg, bg=bg, bd=0, cursor="hand2"
            )
            self._lbl_text.pack(side="left", padx=(6, 0))

        self._last_visual_bg = bg
        self._last_visual_fg = fg

        for w in self._all_widgets():
            w.bind("<Enter>", self._on_enter)
            w.bind("<Leave>", self._on_leave)
            w.bind("<Button-1>", self._on_click)

    def _all_widgets(self):
        return (self, self._lbl_icon, self._lbl_text) if self._lbl_text else (self, self._lbl_icon)

    def _apply_visuals(self):
        bg = self._hover_bg if (self._hovered and not self._disabled) else self._bg
        fg = self._hover_fg if (self._hovered and not self._disabled) else self._fg
        fg_changed = fg != self._last_visual_fg
        bg_changed = bg != self._last_visual_bg
        if not fg_changed and not bg_changed:
            return
        self._last_visual_bg = bg
        self._last_visual_fg = fg
        if bg_changed:
            self.configure(bg=bg)
        if fg_changed:
            self._photo = get_photo_icon(self._icon_name, size=self._icon_size, fg=fg, master=self)
            self._lbl_icon.configure(image=self._photo, bg=bg)
        elif bg_changed:
            self._lbl_icon.configure(bg=bg)
        if self._lbl_text:
            self._lbl_text.configure(fg=fg, bg=bg)

    def _on_enter(self, _e=None):
        if self._disabled:
            return
        self._hovered = True
        self._apply_visuals()
        if self._tooltip and self._on_tooltip_show:
            self._on_tooltip_show(self._tooltip, self)

    def _on_leave(self, _e=None):
        self._hovered = False
        self._apply_visuals()
        if self._on_tooltip_hide:
            self._on_tooltip_hide()

    def _on_click(self, _e=None):
        if not self._disabled and self._command:
            self._command()

    def set_icon(self, icon_name, tooltip=None):
        if tooltip is not None:
            self._tooltip = tooltip
        if self._icon_name != icon_name:
            self._icon_name = icon_name
            self._last_visual_fg = None
            self._apply_visuals()

    def set_text(self, text):
        if self._lbl_text and self._text != text:
            self._text = text
            self._lbl_text.configure(text=text)

    def set_colors(self, bg=None, fg=None, hover_bg=None, hover_fg=None):
        if bg is not None:
            self._bg = bg
        if fg is not None:
            self._fg = fg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if hover_fg is not None:
            self._hover_fg = hover_fg
        elif fg is not None:
            self._hover_fg = fg
        self._apply_visuals()

    def set_disabled(self, disabled):
        self._disabled = bool(disabled)
        cur = "" if self._disabled else "hand2"
        for w in self._all_widgets():
            w.configure(cursor=cur)
        self._apply_visuals()


if __name__ == "__main__":
    import os
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_icon.ico")
    generate_app_ico(out)
    print(f"Generated 4x LANCZOS icon: {out}")
