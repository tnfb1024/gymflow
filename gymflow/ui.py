"""界面零件：苹果风格的圆角卡片、胶囊按钮。

Tk 本身没有圆角，这里用 Canvas + 平滑多边形画出来，
再把真正的控件塞进卡片里，视觉上就是一张圆角白卡。
"""

from __future__ import annotations

import tkinter as tk

BG = "#f5f5f7"
CARD = "#ffffff"
INK = "#1d1d1f"
MUTED = "#86868b"
LINE = "#e8e8ed"
BLUE = "#0071e3"
BLUE_DARK = "#0077ed"
GREEN = "#34c759"
RED = "#ff3b30"
ORANGE = "#ff9500"

FONT = "Microsoft YaHei UI"
try:  # 中文优先用雅黑，字形更接近苹果的中文
    import tkinter.font as tkfont

    _probe = tkfont.families()
except Exception:  # noqa: BLE001
    _probe = []


def _rr(canvas, x1, y1, x2, y2, r, **kw):
    """圆角矩形（用平滑多边形近似）。"""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1,
        x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r,
        x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2,
        x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
        x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kw)


class Card(tk.Canvas):
    """圆角白卡片。往 self.body 里放内容即可。"""

    def __init__(self, master, height=100, radius=18, pad=18, fill=CARD, bg=None, **kw):
        bg = bg or master.cget("bg")
        tk.Canvas.__init__(self, master, height=height, bg=bg, highlightthickness=0, bd=0, **kw)
        self.body = tk.Frame(self, bg=fill)
        self._win = self.create_window(pad, pad, anchor="nw", window=self.body)
        self._r, self._pad, self._fill = radius, pad, fill
        self.bind("<Configure>", self._redraw)

    def _redraw(self, event):
        self.delete("card")
        _rr(
            self, 1, 1, event.width - 1, event.height - 1, self._r,
            fill=self._fill, outline=LINE, width=1, tags="card",
        )
        self.tag_lower("card")
        self.itemconfigure(self._win, width=max(10, event.width - 2 * self._pad))


class Pill(tk.Canvas):
    """胶囊按钮。kind: primary / secondary / ghost / danger。"""

    PALETTE = {
        "primary": (BLUE, BLUE_DARK, "#ffffff", ""),
        "secondary": (CARD, "#f2f2f5", INK, LINE),
        "ghost": (BG, "#e9e9ee", INK, ""),
        "danger": (CARD, "#fff1f0", RED, LINE),
    }

    def __init__(self, master, text, command, kind="secondary", width=150, height=40, size=11, bg=None):
        bg = bg or master.cget("bg")
        tk.Canvas.__init__(self, master, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._text = text
        self._cmd = command
        self._kind = kind
        self._bw, self._bh = width, height
        self._size = size
        self._enabled = True
        self._hover = False
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", lambda e: self._paint(True))
        self.bind("<Leave>", lambda e: self._paint(False))
        self._paint(False)

    def _paint(self, hover):
        self._hover = hover
        self.delete("all")
        fill, hover_fill, fg, outline = self.PALETTE[self._kind]
        color = hover_fill if hover else fill
        if not self._enabled:
            color, fg = "#f2f2f5", "#c7c7cc"
        _rr(self, 1, 1, self._bw - 1, self._bh - 1, self._bh / 2, fill=color, outline=outline, width=1)
        self.create_text(
            self._bw / 2, self._bh / 2, text=self._text, fill=fg,
            font=(FONT, self._size, "bold" if self._kind == "primary" else "normal"),
        )

    def _click(self, _e):
        if self._enabled and self._cmd:
            self._cmd()

    def set_text(self, text):
        self._text = text
        self._paint(self._hover)

    def set_enabled(self, flag):
        self._enabled = bool(flag)
        self._paint(self._hover)

    def set_kind(self, kind):
        self._kind = kind
        self._paint(self._hover)


def label(master, text="", size=11, color=INK, bold=False, bg=None):
    return tk.Label(
        master, text=text, fg=color, bg=bg or master.cget("bg"),
        font=(FONT, size, "bold" if bold else "normal"), anchor="w", justify="left",
    )


def flat_entry(master, width=30, size=12):
    return tk.Entry(
        master, width=width, font=(FONT, size), relief="flat", bg="#ffffff", fg=INK,
        highlightthickness=1, highlightbackground=LINE, highlightcolor=BLUE,
        insertbackground=INK,
    )


def divider(master, pady=8):
    holder = tk.Frame(master, bg=master.cget("bg"))
    line = tk.Frame(holder, bg=LINE, height=1)
    line.pack(fill="x", pady=pady)
    return holder
