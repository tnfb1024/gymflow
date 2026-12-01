"""GymFlow 控制台：一个窗口、两个按钮，点开就能记录。

界面走苹果路数：浅灰底、白圆角卡、蓝色胶囊按钮、大字号数字。
真正干活的还是 gymflow 包里的采集器和看板服务，这里只负责调度和展示。
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
import webbrowser
from tkinter import messagebox

from gymflow import db
from gymflow.config import EXAMPLE_CONFIG_NAME
from gymflow.ui import (
    BG, BLUE, CARD, FONT, GREEN, INK, LINE, MUTED, ORANGE, RED,
    Card, Pill, flat_entry, label,
)
from gymflow.util import fmt_ts

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.toml"
PORT = 8787
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def dashboard_up(port: int = PORT) -> bool:
    from gymflow.net import local_status

    return local_status("http://127.0.0.1:%d/api/meta" % port) == 200


class App:
    def __init__(self, root: tk.Tk, autostart: bool = True) -> None:
        self.root = root
        self.collector: subprocess.Popen | None = None
        self.server: subprocess.Popen | None = None
        self.cfg = None
        self.capture_win = None
        self.settings_win = None
        self.last_line = ""
        self.q: queue.Queue = queue.Queue()

        root.title("GymFlow")
        root.geometry("520x742")
        root.resizable(False, False)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._ensure_config()
        self._reload_config()
        self._build()

        root.after(300, self._drain)
        root.after(600, self._tick)
        if autostart:
            root.after(400, self._autostart)

    # ------------------------------------------------------------ 配置

    def _ensure_config(self) -> None:
        if not CONFIG_PATH.exists():
            (ROOT / EXAMPLE_CONFIG_NAME).is_file() and CONFIG_PATH.write_text(
                (ROOT / EXAMPLE_CONFIG_NAME).read_text(encoding="utf-8"), encoding="utf-8"
            )

    def _reload_config(self) -> None:
        from gymflow.config import load_config

        try:
            self.cfg = load_config(CONFIG_PATH)
        except Exception:  # noqa: BLE001
            self.cfg = None

    def _configured(self) -> bool:
        return bool(self.cfg and self.cfg.provider.kind == "http_api" and self.cfg.provider.url)

    # ------------------------------------------------------------ 界面

    def _build(self) -> None:
        wrap = tk.Frame(self.root, bg=BG, padx=26, pady=22)
        wrap.pack(fill="both", expand=True)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        left = tk.Frame(head, bg=BG)
        left.pack(side="left", anchor="n")
        tk.Label(left, text="GymFlow", font=(FONT, 22, "bold"), bg=BG, fg=INK).pack(anchor="w")
        self.lbl_store = tk.Label(left, text="", font=(FONT, 10), bg=BG, fg=MUTED)
        self.lbl_store.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(head, bg=BG)
        right.pack(side="right", anchor="n")
        Pill(right, "抓包", self.open_capture, kind="ghost", width=62, height=30, size=10).pack(
            side="left", padx=(0, 8)
        )
        Pill(right, "设置", self.open_settings, kind="ghost", width=62, height=30, size=10).pack(side="left")

        # 当前人数
        hero = Card(wrap, height=196, radius=22, pad=22)
        hero.pack(fill="x", pady=(20, 12))
        body = hero.body
        self.lbl_people = tk.Label(body, text="—", font=(FONT, 62, "bold"), bg=CARD, fg=INK)
        self.lbl_people.pack(anchor="w")
        self.lbl_unit = label(body, "人正在健身", 12, MUTED, bg=CARD)
        self.lbl_unit.pack(anchor="w")
        tk.Frame(body, bg=LINE, height=1).pack(fill="x", pady=(14, 10))
        self.lbl_meta = label(body, "还没有数据", 10, MUTED, bg=CARD)
        self.lbl_meta.pack(anchor="w")

        # 两个小卡
        row = tk.Frame(wrap, bg=BG)
        row.pack(fill="x")
        row.grid_columnconfigure(0, weight=1)
        row.grid_columnconfigure(1, weight=1)

        peak = Card(row, height=92, radius=18, pad=16)
        peak.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        label(peak.body, "今日峰值", 10, MUTED, bg=CARD).pack(anchor="w")
        self.lbl_peak = tk.Label(peak.body, text="—", font=(FONT, 20, "bold"), bg=CARD, fg=INK)
        self.lbl_peak.pack(anchor="w", pady=(4, 0))

        avg = Card(row, height=92, radius=18, pad=16)
        avg.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        label(avg.body, "今日平均", 10, MUTED, bg=CARD).pack(anchor="w")
        self.lbl_avg = tk.Label(avg.body, text="—", font=(FONT, 20, "bold"), bg=CARD, fg=INK)
        self.lbl_avg.pack(anchor="w", pady=(4, 0))

        # 按钮
        self.btn_record = Pill(wrap, "开始记录", self.toggle_record, kind="primary",
                               width=468, height=48, size=13)
        self.btn_record.pack(pady=(20, 10))
        Pill(wrap, "打开看板", self.open_dashboard, kind="secondary",
             width=468, height=44, size=12).pack()

        # 状态行
        self.lbl_status = label(wrap, "", 9, MUTED)
        self.lbl_status.pack(fill="x", pady=(18, 0))

    # ------------------------------------------------------------ 状态

    def _tick(self) -> None:
        try:
            self._refresh()
        except Exception:  # noqa: BLE001
            pass
        self.root.after(2000, self._tick)

    def _refresh(self) -> None:
        running = self.collector is not None and self.collector.poll() is None
        self.btn_record.set_text("停止记录" if running else "开始记录")
        self.btn_record.set_kind("danger" if running else "primary")

        if not self.cfg:
            self.lbl_store.configure(text="配置读不出来", fg=RED)
            return

        cfg = self.cfg
        self.lbl_store.configure(
            text=cfg.store.name if self._configured() else "尚未配置接口 · 现在是模拟数据",
            fg=MUTED if self._configured() else ORANGE,
        )

        conn = db.connect(cfg.resolve_db())
        try:
            db.init_db(conn)
            row = db.latest(conn, cfg.store.id)
            from gymflow.stats import summarize
            from gymflow.util import today_str

            summary = summarize(conn, cfg, today_str(cfg.timezone))
        finally:
            conn.close()

        if row:
            self.lbl_people.configure(text="%d" % int(row["people"]))
            self.lbl_unit.configure(text="人正在健身 · %s 采集" % fmt_ts(
                int(row["bucket_ts"]), cfg.timezone, "%H:%M"))
        else:
            self.lbl_people.configure(text="—")
            self.lbl_unit.configure(text="还没有数据")

        if cfg.night_interval_minutes > 0:
            self.lbl_meta.configure(
                text="白天每 %d 分钟 · %02d:00-%02d:00 每 %d 分钟 · 共 %d 条记录"
                % (cfg.interval_minutes, cfg.night_start_hour, cfg.night_end_hour,
                   cfg.night_interval_minutes, summary["samples"])
            )
        else:
            self.lbl_meta.configure(text="每 %d 分钟一次 · 共 %d 条记录" % (cfg.interval_minutes, summary["samples"]))

        self.lbl_peak.configure(text="%d 人" % summary["peak"] if summary["peak"] is not None else "—")
        self.lbl_avg.configure(text="%.1f 人" % summary["avg"] if summary["avg"] is not None else "—")

        if running:
            self.lbl_status.configure(text="● 正在记录" + ("　" + self.last_line if self.last_line else ""), fg=GREEN)
        else:
            self.lbl_status.configure(text="○ 已停止" + ("　" + self.last_line if self.last_line else ""), fg=MUTED)

    # ------------------------------------------------------------ 进程

    def _spawn(self, args):
        return subprocess.Popen(
            [sys.executable] + args, cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )

    def _pump(self, proc) -> None:
        def reader():
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if line:
                        self.q.put(line)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=reader, daemon=True).start()

    def _drain(self) -> None:
        try:
            while True:
                self.last_line = self.q.get_nowait()[-70:]
        except queue.Empty:
            pass
        self.root.after(300, self._drain)

    # ------------------------------------------------------------ 动作

    def _autostart(self) -> None:
        if self._configured():
            self.start_record(silent=True)

    def toggle_record(self) -> None:
        if self.collector is not None and self.collector.poll() is None:
            self.stop_record()
        else:
            if not self._configured():
                self.open_capture()
                return
            self.start_record()

    def start_record(self, silent: bool = False) -> None:
        if self.collector is not None and self.collector.poll() is None:
            return
        self.collector = self._spawn(["-m", "gymflow", "run"])
        self._pump(self.collector)
        if not silent:
            self.last_line = "已开始记录"

    def stop_record(self) -> None:
        proc = self.collector
        self.collector = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=6)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        self.last_line = "已停止"

    def _meta_matches(self, port: int) -> bool:
        """这个端口上跑的看板，配置是不是和我这边一致。"""
        from gymflow.net import local_json

        cfg = self.cfg
        if not cfg:
            return False
        try:
            meta = local_json("http://127.0.0.1:%d/api/meta" % port)
        except Exception:  # noqa: BLE001
            return False
        return (
            meta.get("store", {}).get("id") == cfg.store.id
            and meta.get("interval_minutes") == cfg.interval_minutes
            and meta.get("night_interval_minutes") == cfg.night_interval_minutes
            and meta.get("night_start_hour") == cfg.night_start_hour
            and meta.get("night_end_hour") == cfg.night_end_hour
        )

    def _choose_port(self) -> int:
        """找一个能用、且配置不过期的端口（旧进程占着就顺延）。"""
        for p in (PORT, PORT + 1, PORT + 2):
            if not dashboard_up(p):
                return p
            if self._meta_matches(p):
                return p
        return PORT

    def open_dashboard(self) -> None:
        port = self._choose_port()
        if not dashboard_up(port):
            if self.server is None or self.server.poll() is not None:
                self.server = self._spawn(["-m", "gymflow", "serve", "--port", str(port), "--no-browser"])

        def wait():
            for _ in range(30):
                if dashboard_up(port):
                    webbrowser.open("http://127.0.0.1:%d/" % port)
                    return
                threading.Event().wait(0.3)

        threading.Thread(target=wait, daemon=True).start()

    def open_capture(self) -> None:
        if self.capture_win is not None and self.capture_win.alive():
            self.capture_win.lift()
            return
        self.capture_win = CaptureWindow(self)

    def open_settings(self) -> None:
        if self.settings_win is not None and self.settings_win.alive():
            self.settings_win.lift()
            return
        self.settings_win = SettingsWindow(self)

    def after_capture(self) -> None:
        self._reload_config()
        self.last_line = "配置已更新"
        self._refresh()

    def on_close(self) -> None:
        running = self.collector is not None and self.collector.poll() is None
        if running and not messagebox.askyesno(
            "确认退出", "关闭窗口会停止记录，这段空档的数据之后补不回来。\n\n确定退出吗？", parent=self.root
        ):
            return
        self.stop_record()
        if self.capture_win is not None and self.capture_win.alive():
            self.capture_win.do_close()
        if self.server is not None and self.server.poll() is None:
            try:
                self.server.terminate()
            except Exception:  # noqa: BLE001
                pass
        self.root.destroy()


class BaseWindow(tk.Toplevel):
    def __init__(self, app: App, title: str, size: str):
        tk.Toplevel.__init__(self, app.root)
        self.app = app
        self.title(title)
        self.configure(bg=BG)
        self.geometry(size)
        self.resizable(False, False)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.do_close)

    def alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except Exception:  # noqa: BLE001
            return False

    def do_close(self) -> None:
        self.destroy()


class CaptureWindow(BaseWindow):
    def __init__(self, app: App):
        BaseWindow.__init__(self, app, "抓包", "780x640")
        self.session = None
        self.selected = None
        self.flows_snapshot = []
        self._build()
        self.after(200, self._start)
        self.after(800, self._poll)

    def _build(self) -> None:
        wrap = tk.Frame(self, bg=BG, padx=22, pady=18)
        wrap.pack(fill="both", expand=True)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        Pill(head, "‹ 返回", self.do_close, kind="ghost", width=74, height=30, size=10).pack(side="left")
        self.lbl_state = label(head, "正在准备…", 10, MUTED)
        self.lbl_state.pack(side="left", padx=(12, 0))

        label(wrap, "1. 在微信里打开小程序，进到有数据的那一页", 11, INK).pack(anchor="w", pady=(14, 2))
        label(wrap, "2. 下面的列表里，挑那条「返回内容里带着你要的数字」", 11, INK).pack(anchor="w")
        label(wrap, "3. 点绿色按钮，配置就写好了", 11, INK).pack(anchor="w", pady=(0, 10))

        search_row = tk.Frame(wrap, bg=BG)
        search_row.pack(fill="x", pady=(4, 8))
        self.var_q = tk.StringVar()
        entry = flat_entry(search_row, width=40, size=11)
        entry.configure(textvariable=self.var_q)
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.var_q.trace_add("write", lambda *a: self._render_list())

        self.listbox = tk.Listbox(
            wrap, height=9, font=(FONT, 10), relief="flat", bg=CARD, fg=INK,
            selectbackground=BLUE, selectforeground="#ffffff", highlightthickness=1,
            highlightbackground=LINE, activestyle="none",
        )
        self.listbox.pack(fill="x")
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        self.detail = tk.Text(
            wrap, height=9, font=("Consolas", 9), relief="flat", bg="#1d1d1f", fg="#e8e8ed",
            padx=12, pady=10, wrap="word", state="disabled", highlightthickness=0,
        )
        self.detail.pack(fill="both", expand=True, pady=(12, 10))

        self.chips = tk.Frame(wrap, bg=BG)
        self.chips.pack(fill="x")

        self.chips2 = tk.Frame(wrap, bg=BG)
        self.chips2.pack(fill="x", pady=(10, 0))

    # ---------------------------------------------------------- 抓包

    def _start(self) -> None:
        from gymflow.capture import CaptureSession

        self.session = CaptureSession(ROOT / "data" / "capture")
        ok, msg = self.session.start()
        if not ok:
            self.lbl_state.configure(text="启动失败", fg=RED)
            messagebox.showerror("抓包没能启动", msg, parent=self)
            return
        self.lbl_state.configure(text="● 正在抓包，去微信里点几下", fg=GREEN)

    def _poll(self) -> None:
        if not self.alive():
            return
        if self.session:
            self._render_list()
        self.after(900, self._poll)

    def _filtered(self):
        q = self.var_q.get().strip().lower()
        flows = self.session.flows if self.session else []
        if not q:
            return flows
        return [
            f for f in flows
            if q in (f["path"] + f["host"] + f["resp_text"] + f["req_body"]).lower()
        ]

    def _render_list(self) -> None:
        flows = self._filtered()
        if len(flows) == len(self.flows_snapshot) and all(
            a["id"] == b["id"] for a, b in zip(flows, self.flows_snapshot)
        ):
            return
        self.flows_snapshot = flows
        self.listbox.delete(0, "end")
        for f in flows:
            self.listbox.insert("end", "%s  %s %s" % (f["at"], f["method"], (f["host"] + f["path"])[:70]))

    def _on_select(self, _event) -> None:
        idx = self.listbox.curselection()
        if not idx:
            return
        flows = self._filtered()
        if idx[0] >= len(flows):
            return
        self.selected = flows[idx[0]]
        self._render_detail()

    def _render_detail(self) -> None:
        f = self.selected
        if not f:
            return
        for child in self.chips.winfo_children():
            child.destroy()
        for child in self.chips2.winfo_children():
            child.destroy()

        try:
            import json as _json

            pretty = _json.dumps(_json.loads(f["resp_text"]), ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            pretty = f["resp_text"][:1500]

        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", pretty[:4000])
        self.detail.configure(state="disabled")

        if not f["candidates"]:
            label(self.chips, "这条响应里没找到像数字的字段", 10, MUTED).pack(side="left")
            return

        label(self.chips, "用哪个字段：", 10, MUTED).pack(side="left", padx=(0, 8))
        for c in f["candidates"][:3]:
            txt = "%s = %s" % (c["path"], c["value"])
            Pill(self.chips, txt, lambda c=c: self._apply(c["path"]), kind="primary",
                 width=max(150, 8 * len(txt)), height=34, size=9).pack(side="left", padx=(0, 8))

    def _apply(self, path: str) -> None:
        from gymflow.capture import build_config_from_flow

        try:
            build_config_from_flow(self.selected, path, ROOT)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("写入失败", str(exc), parent=self)
            return
        self.app.after_capture()
        messagebox.showinfo(
            "配置已写好",
            "字段：%s\n\n回到主界面点「开始记录」即可。" % path,
            parent=self,
        )
        self.do_close()

    def do_close(self) -> None:
        try:
            if self.session:
                self.session.stop()
                self.session = None
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


class SettingsWindow(BaseWindow):
    def __init__(self, app: App):
        BaseWindow.__init__(self, app, "设置", "520x600")
        self._build()
        self._fill()

    def _build(self) -> None:
        wrap = tk.Frame(self, bg=BG, padx=26, pady=20)
        wrap.pack(fill="both", expand=True)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        Pill(head, "‹ 返回", self.do_close, kind="ghost", width=74, height=30, size=10).pack(side="left")
        label(head, "设置", 14, INK, bold=True).pack(side="left", padx=(12, 0))

        card = Card(wrap, height=300, radius=20, pad=20)
        card.pack(fill="x", pady=(16, 0))
        body = card.body

        self.var_name = tk.StringVar()
        self.var_day = tk.StringVar()
        self.var_night = tk.StringVar()
        self.var_ns = tk.StringVar()
        self.var_ne = tk.StringVar()

        rows = [
            ("门店名称", self.var_name),
            ("白天间隔（分钟）", self.var_day),
            ("夜间间隔（分钟）", self.var_night),
            ("夜间从几点开始", self.var_ns),
            ("夜间到几点结束", self.var_ne),
        ]
        for idx, (title, var) in enumerate(rows):
            label(body, title, 10, MUTED, bg=CARD).grid(row=idx, column=0, sticky="w", pady=(0, 8), padx=(0, 16))
            e = flat_entry(body, width=16, size=11)
            e.configure(textvariable=var)
            e.grid(row=idx, column=1, sticky="w", pady=(0, 8), ipady=4)

        label(wrap, "夜间填 0 表示不降频；健身房凌晨基本没人，60 分钟足够。", 9, MUTED).pack(
            fill="x", pady=(12, 0)
        )

        self.lbl_hint = label(wrap, "", 9, MUTED)
        self.lbl_hint.pack(fill="x", pady=(6, 0))

        btns = tk.Frame(wrap, bg=BG)
        btns.pack(fill="x", pady=(18, 0))
        Pill(btns, "测试连接", self._test, kind="secondary", width=190, height=42).pack(side="left")
        Pill(btns, "保存", self._save, kind="primary", width=190, height=42).pack(side="right")

    def _fill(self) -> None:
        cfg = self.app.cfg
        if not cfg:
            return
        self.var_name.set(cfg.store.name)
        self.var_day.set(str(cfg.interval_minutes))
        self.var_night.set(str(cfg.night_interval_minutes))
        self.var_ns.set(str(cfg.night_start_hour))
        self.var_ne.set(str(cfg.night_end_hour))

    def _save(self) -> None:
        from gymflow.writer import build_config_toml, save_config

        cfg = self.app.cfg
        if not cfg:
            return
        try:
            day = int(self.var_day.get() or 10)
            night = int(self.var_night.get() or 0)
            ns = int(self.var_ns.get() or 0)
            ne = int(self.var_ne.get() or 0)
        except ValueError:
            messagebox.showerror("填得不对", "间隔和时间都要填数字。", parent=self)
            return

        text = build_config_toml(
            store_name=self.var_name.get().strip() or cfg.store.name,
            store_id=cfg.store.id,
            interval_minutes=day,
            night_interval_minutes=night,
            night_start_hour=ns,
            night_end_hour=ne,
            url=cfg.provider.url,
            method=cfg.provider.method,
            headers=cfg.provider.headers,
            params=cfg.provider.params,
            body=cfg.provider.body,
            parse_mode=cfg.provider.parse.mode,
            parse_path=cfg.provider.parse.path,
            parse_regex=cfg.provider.parse.regex,
        )
        save_config(CONFIG_PATH, text)
        self.app._reload_config()
        self.app.last_line = "设置已保存"
        self.app._refresh()
        self.destroy()

    def _test(self) -> None:
        self.lbl_hint.configure(text="正在测试…", fg=MUTED)

        def work():
            proc = subprocess.run(
                [sys.executable, "-m", "gymflow", "check"], cwd=str(ROOT),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            text = (proc.stdout or "") + (proc.stderr or "")
            last = [ln for ln in text.splitlines() if ln.strip()][-1:] or ["无输出"]
            ok = proc.returncode == 0
            self.after(0, lambda: self.lbl_hint.configure(
                text=("✓ " if ok else "✗ ") + last[0][:80], fg=GREEN if ok else RED))

        threading.Thread(target=work, daemon=True).start()


def main() -> int:
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        print("无法创建窗口：%s" % exc, file=sys.stderr)
        return 1
    try:
        App(root)
        root.mainloop()
        return 0
    except Exception:  # noqa: BLE001
        import traceback

        tb = traceback.format_exc()
        try:
            (ROOT / "data").mkdir(parents=True, exist_ok=True)
            (ROOT / "data" / "gui-error.log").write_text(tb, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        try:
            messagebox.showerror("GymFlow 启动失败", tb[-1200:])
        except Exception:  # noqa: BLE001
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
