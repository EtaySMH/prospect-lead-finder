"""Tkinter desktop UI (ships with Python on Windows; no extra GUI install)."""
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME, __version__, backup, config, exporter, lookup, sources, states, updater
from .db import Database
from .engine import run_sources
from .fetcher import Control

log = logging.getLogger(__name__)

GREEN, BLUE, AMBER, RED, GREY = "#1f8a4c", "#1d5fbf", "#b7791f", "#b42318", "#5b6472"
CATEGORIES = ["", "Realtor / Real Estate Agent", "Real Estate Broker", "Self-Employed / Sole Proprietor",
              "1099 Contractor", "Small Business Owner", "Independent Professional", "Consultant / Freelancer"]
PAGE = 1000


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        config.setup_logging()
        self.settings = config.load_settings()
        sources.load_plugins(config.APP_DIR / "plugins")
        if config.INSTALL_DIR != config.APP_DIR:
            sources.load_plugins(config.INSTALL_DIR / "plugins")
        self.src_cfg = config.load_sources_config()
        self.db = Database(config.DB_PATH)
        self.db.dnc_required_days = int(self.settings.get("require_dnc_scrub_days") or 0)
        self.db.require_carrier_mobile = bool(self.settings.get("require_carrier_mobile"))
        self.db.require_mobile = bool(self.settings.get("require_mobile"))
        self.q = queue.Queue()
        self.control = None
        self.worker = None
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("1280x820")
        self.minsize(1050, 680)
        self._style()
        self._build()
        self.after(300, self._poll)
        self.after(500, self._startup_backup)
        self.after(2500, lambda: self.check_updates(silent=True))
        self.after(60_000, self._auto_search_tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh_all()

    # ------------------------------------------------------------ layout
    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            st.theme_use("clam")
        base = ("Segoe UI", 10)
        self.option_add("*Font", base)
        st.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=(14, 9))
        st.configure("Stat.TLabel", font=("Segoe UI", 20, "bold"))
        st.configure("StatCap.TLabel", font=("Segoe UI", 9), foreground=GREY)
        st.configure("H.TLabel", font=("Segoe UI", 12, "bold"))
        st.configure("Treeview", rowheight=24)

    def _bigbtn(self, parent, text, color, cmd):
        b = tk.Button(parent, text=text, command=cmd, bg=color, fg="white", activebackground=color,
                      activeforeground="white", font=("Segoe UI", 9, "bold"), relief="flat", padx=8, pady=8,
                      cursor="hand2", disabledforeground="#dddddd")
        return b

    def _build(self):
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        self.btn_search = self._bigbtn(top, "▶  SEARCH / SCRAPE PROSPECTS", GREEN, self.start_search)
        self.btn_search.pack(side="left", padx=(0, 6))
        self.btn_pause = self._bigbtn(top, "❚❚  PAUSE", AMBER, self.toggle_pause)
        self.btn_pause.pack(side="left", padx=3)
        self.btn_stop = self._bigbtn(top, "■  STOP", RED, self.stop_search)
        self.btn_stop.pack(side="left", padx=3)
        ttk.Separator(top, orient="vertical").pack(side="left", fill="y", padx=10)
        self._bigbtn(top, "⬇  DOWNLOAD QUALIFIED CSV", BLUE, lambda: self.export("qualified")).pack(side="left", padx=3)
        self._bigbtn(top, "⬇  DOWNLOAD TEXT-READY CSV", BLUE, lambda: self.export("text_ready")).pack(side="left", padx=3)
        self._bigbtn(top, "⬇  EXPORT DISCOVERY LIST", GREY, lambda: self.export("discovery")).pack(side="left", padx=3)
        self._bigbtn(top, "⬇  REJECTED CSV", GREY, lambda: self.export("rejected")).pack(side="left", padx=3)
        self._set_running(False)

        self.status = tk.StringVar(value="Ready.")
        bar = ttk.Frame(self, padding=(10, 2))
        bar.pack(fill="x", side="bottom")
        ttk.Label(bar, textvariable=self.status, foreground=GREY).pack(side="left")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self._tab_dashboard()
        self._tab_prospects()
        self._tab_rejected()
        self._tab_sources()
        self._tab_compliance()
        self._tab_history()
        self._tab_settings()

    # ---------------------------------------------------------- dashboard
    def _tab_dashboard(self):
        f = ttk.Frame(self.nb, padding=10)
        self.nb.add(f, text="Dashboard")
        cards = ttk.Frame(f)
        cards.pack(fill="x")
        self.stat_vars = {}
        for i, (k, cap) in enumerate([("total", "Total records discovered"), ("qualified", "Qualified (name + phone)"),
                                       ("text_ready", "Text-ready contacts"), ("missing_phone", "Missing phone numbers"),
                                       ("invalid_phones", "Invalid phone numbers"), ("duplicates", "Duplicates removed/merged")]):
            box = ttk.Frame(cards, padding=10, relief="groove", borderwidth=1)
            box.grid(row=0, column=i, sticky="nsew", padx=4)
            cards.columnconfigure(i, weight=1)
            v = tk.StringVar(value="0")
            self.stat_vars[k] = v
            ttk.Label(box, textvariable=v, style="Stat.TLabel").pack(anchor="w")
            ttk.Label(box, text=cap, style="StatCap.TLabel").pack(anchor="w")

        mid = ttk.Frame(f)
        mid.pack(fill="both", expand=True, pady=(10, 0))
        self.tbl_state = self._mini_table(mid, "Records by state", 0)
        self.tbl_occ = self._mini_table(mid, "Records by category / occupation", 1)
        self.tbl_src = self._mini_table(mid, "Records collected per source", 2)

        stf = ttk.LabelFrame(f, text="States to search — tick the states, then press SEARCH   (● = has sources ready)", padding=6)
        stf.pack(fill="x", pady=(10, 0))
        grid = ttk.Frame(stf); grid.pack(side="top", anchor="w")
        self.state_vars = {}
        sel = set(self.settings.get("selected_states") or ["FL"])
        for i, code in enumerate(states.STATES):
            v = tk.BooleanVar(value=code in sel)
            self.state_vars[code] = v
            cb = ttk.Checkbutton(grid, text=code, variable=v, command=self._states_changed, width=5)
            cb.grid(row=i // 17, column=i % 17, sticky="w")
            self.state_vars[code + "_cb"] = cb
        sb = ttk.Frame(stf); sb.pack(side="top", fill="x", pady=(4, 0))
        ttk.Button(sb, text="All states", command=lambda: self._set_states(True)).pack(side="left")
        ttk.Button(sb, text="None", command=lambda: self._set_states(False)).pack(side="left", padx=4)
        ttk.Button(sb, text="🔍 Find sources for ticked states…", command=self.discover_dialog).pack(side="left")
        self.lbl_states = ttk.Label(sb, text="", foreground=GREY)
        self.lbl_states.pack(side="left", padx=10)

        sf = ttk.LabelFrame(f, text="Narrow the area (optional, for license files)", padding=6)
        sf.pack(fill="x", pady=(6, 0))
        self.f_counties, self.f_cities, self.f_zips = tk.StringVar(), tk.StringVar(), tk.StringVar()
        for i, (lbl, var) in enumerate([("Counties (e.g. DADE, BROWARD)", self.f_counties),
                                        ("Cities", self.f_cities), ("ZIP prefixes (e.g. 331, 33301)", self.f_zips)]):
            ttk.Label(sf, text=lbl).grid(row=0, column=i * 2, sticky="w", padx=(0, 4))
            ttk.Entry(sf, textvariable=var, width=26).grid(row=0, column=i * 2 + 1, sticky="w", padx=(0, 12))

        lf = ttk.LabelFrame(f, text="Activity log", padding=4)
        lf.pack(fill="both", expand=True, pady=(10, 0))
        self.logbox = tk.Text(lf, height=9, wrap="word", state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(lf, command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=sb.set)
        self.logbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # -------------------------------------------------------------- states
    def selected_states(self):
        return [c for c in states.STATES if self.state_vars[c].get()]

    def _set_states(self, on):
        for c in states.STATES:
            self.state_vars[c].set(on)
        self._states_changed()

    def _states_changed(self):
        self.settings["selected_states"] = self.selected_states()
        config.save_settings(self.settings)
        self._refresh_state_labels()

    def _sources_for_states(self, codes):
        codes = set(codes)
        return [s for s in self.src_cfg if s.get("enabled", True) and (s.get("state", "*") in codes or s.get("state", "*") == "*")]

    def _refresh_state_labels(self):
        ready = {s.get("state") for s in self.src_cfg if s.get("enabled", True)}
        for c in states.STATES:
            self.state_vars[c + "_cb"].config(text=c + (" ●" if c in ready else ""))
        sel = self.selected_states()
        n = len([s for s in self._sources_for_states(sel) if s.get("state") != "*"])
        missing = [c for c in sel if c not in ready]
        txt = f"{len(sel)} state(s) ticked, {n} state source(s) will run."
        if missing:
            txt += f" No sources yet for: {', '.join(missing[:12])}{'…' if len(missing) > 12 else ''} — use 'Find sources'."
        self.lbl_states.config(text=txt)

    def discover_dialog(self):
        sel = self.selected_states()
        if not sel:
            messagebox.showinfo(APP_NAME, "Tick at least one state first."); return
        win = tk.Toplevel(self); win.title("Find license data sources"); win.geometry("1000x560"); win.transient(self)
        top = ttk.Frame(win, padding=8); top.pack(fill="x")
        v_q = tk.StringVar(value="real estate license")
        v_cat = tk.StringVar(value="Realtor / Real Estate Agent")
        ttk.Label(top, text="Look for:").pack(side="left")
        ttk.Combobox(top, textvariable=v_q, width=28, values=["real estate license", "professional license", "contractor license",
                     "insurance license", "cosmetology license", "business license"]).pack(side="left", padx=4)
        ttk.Label(top, text="Category for these leads:").pack(side="left", padx=(12, 0))
        ttk.Combobox(top, textvariable=v_cat, values=CATEGORIES[1:], width=28).pack(side="left", padx=4)
        btn = ttk.Button(top, text="Search portals", command=lambda: go()); btn.pack(side="left", padx=8)
        info = ttk.Label(win, text=f"Searching the official open-data portals of: {', '.join(sel)}. States without a public "
                         "portal or bulk file won't return results — use brokerage websites or a provider CSV there.",
                         foreground=GREY, wraplength=960, padding=(8, 0)); info.pack(anchor="w")
        cols = ("state", "title", "kind", "where")
        tv = ttk.Treeview(win, columns=cols, show="headings", selectmode="extended")
        for c, h, w in zip(cols, ("State", "Dataset", "Type", "Portal"), (50, 560, 70, 280)):
            tv.heading(c, text=h); tv.column(c, width=w)
        tv.pack(fill="both", expand=True, padx=8, pady=6)
        status = ttk.Label(win, text="", foreground=GREY); status.pack(anchor="w", padx=8)
        found = {}

        def go():
            tv.delete(*tv.get_children()); found.clear(); btn.config(state="disabled")
            status.config(text="Searching…")
            q = v_q.get().strip() or "license"

            def work():
                res, errs = [], []
                for code in sel:
                    try:
                        res += states.discover(code, q)
                    except Exception as e:
                        errs.append(f"{code}: {e}")
                self.after(0, lambda: show(res, errs))
            threading.Thread(target=work, daemon=True).start()

        def show(res, errs):
            btn.config(state="normal")
            have = {(s.get("params", {}).get("dataset") or s.get("params", {}).get("url")) for s in self.src_cfg}
            for i, it in enumerate(res):
                key = it.get("dataset") or it.get("url")
                found[str(i)] = it
                tv.insert("", "end", iid=str(i), values=(it["state"], it["title"] + ("   (already added)" if key in have else ""),
                                                          it["kind"], it["domain"]))
            nores = [c for c in sel if c not in {r["state"] for r in res}]
            msg = f"{len(res)} dataset(s) found. Select the ones that list individual license holders, then Add."
            if nores:
                msg += f"  Nothing found for: {', '.join(nores)}."
            if errs:
                msg += "  Errors: " + "; ".join(errs[:3])
            status.config(text=msg)

        def add():
            picked = [found[i] for i in tv.selection()]
            if not picked:
                return
            q = v_q.get().replace("license", "").strip()
            for it in picked:
                cfg = states.source_from_discovery(it, v_cat.get(), q)
                if cfg["id"] not in {s.get("id") for s in self.src_cfg}:
                    self.src_cfg.append(cfg)
            self._save_sources(); self._refresh_state_labels()
            messagebox.showinfo(APP_NAME, f"Added {len(picked)} source(s). They'll run when their state is ticked.", parent=win)
            win.destroy()
        ttk.Button(win, text="Add selected as sources", command=add).pack(anchor="e", padx=8, pady=6)
        go()

    def _mini_table(self, parent, title, col):
        lf = ttk.LabelFrame(parent, text=title, padding=4)
        lf.grid(row=0, column=col, sticky="nsew", padx=4)
        parent.columnconfigure(col, weight=1)
        parent.rowconfigure(0, weight=1)
        t = ttk.Treeview(lf, columns=("k", "n"), show="headings", height=7)
        t.heading("k", text="Value"); t.heading("n", text="Count")
        t.column("k", width=220); t.column("n", width=70, anchor="e")
        t.pack(fill="both", expand=True)
        return t

    # ---------------------------------------------------------- prospects
    def _tab_prospects(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="View All Prospects")
        fb = ttk.Frame(f)
        fb.pack(fill="x")
        self.flt = {k: tk.StringVar() for k in ("text", "status", "state", "city", "zip", "occupation", "category",
                                                 "phone_type", "verification", "consent", "min_score", "source")}
        specs = [("Search", "text", None, 18), ("Status", "status", ["", "qualified", "text-ready", "discovery"], 11),
                 ("State", "state", None, 5), ("City", "city", None, 12), ("ZIP", "zip", None, 7),
                 ("Occupation", "occupation", None, 12), ("Category", "category", CATEGORIES, 22),
                 ("Phone type", "phone_type", ["", "mobile", "landline", "business", "unknown"], 9),
                 ("Verification", "verification", ["", "verified", "provider-supplied", "publicly-listed", "unverified"], 14),
                 ("Consent", "consent", ["", "documented consent", "none on file"], 15),
                 ("Min score", "min_score", None, 5), ("Source", "source", None, 14)]
        for i, (lbl, key, vals, w) in enumerate(specs):
            r, c = divmod(i, 6)
            ttk.Label(fb, text=lbl).grid(row=r, column=c * 2, sticky="e", padx=(6, 2), pady=2)
            if vals:
                cb = ttk.Combobox(fb, textvariable=self.flt[key], values=vals, width=w, state="readonly")
                cb.bind("<<ComboboxSelected>>", lambda e: self.load_prospects())
                cb.grid(row=r, column=c * 2 + 1, sticky="w", pady=2)
            elif key == "source":
                self.cb_source = ttk.Combobox(fb, textvariable=self.flt[key], width=w)
                self.cb_source.grid(row=r, column=c * 2 + 1, sticky="w", pady=2)
            else:
                e = ttk.Entry(fb, textvariable=self.flt[key], width=w)
                e.bind("<Return>", lambda e: self.load_prospects())
                e.grid(row=r, column=c * 2 + 1, sticky="w", pady=2)
        bb = ttk.Frame(fb)
        bb.grid(row=0, column=12, rowspan=2, padx=10)
        ttk.Button(bb, text="Apply filters", command=self.load_prospects).pack(fill="x")
        ttk.Button(bb, text="Clear", command=self._clear_filters).pack(fill="x", pady=2)
        self.lbl_count = ttk.Label(f, text="", foreground=GREY)
        self.lbl_count.pack(anchor="w", pady=(4, 2))

        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True)
        tf = ttk.Frame(pw)
        cols = ("id", "first", "last", "phone", "ptype", "pstatus", "city", "state", "zip", "category", "business",
                "status", "consent", "score")
        heads = ("ID", "First", "Last", "Best phone", "Type", "Phone status", "City", "St", "ZIP", "Category",
                 "Business / Brokerage", "Status", "Text-ready", "Score")
        widths = (50, 90, 100, 128, 70, 110, 110, 35, 60, 170, 190, 80, 70, 50)
        self.tv = ttk.Treeview(tf, columns=cols, show="headings", selectmode="extended")
        for c, h, w in zip(cols, heads, widths):
            self.tv.heading(c, text=h, command=lambda c=c: self._sort(c))
            self.tv.column(c, width=w, anchor="w", stretch=c in ("business", "category"))
        vs = ttk.Scrollbar(tf, command=self.tv.yview)
        self.tv.configure(yscrollcommand=vs.set)
        self.tv.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tv.tag_configure("q", foreground=GREEN)
        self.tv.tag_configure("t", foreground=BLUE)
        self.tv.bind("<<TreeviewSelect>>", self._show_detail)
        pw.add(tf, weight=3)

        df = ttk.Frame(pw)
        pw.add(df, weight=2)
        act = ttk.Frame(df)
        act.pack(fill="x", pady=(4, 2))
        ttk.Button(act, text="Record texting consent…", command=self.consent_dialog).pack(side="left")
        ttk.Button(act, text="Mark opted out (STOP)", command=self.mark_optout).pack(side="left", padx=4)
        ttk.Button(act, text="Set phone type…", command=self.set_phone_type).pack(side="left")
        ttk.Button(act, text="Delete selected", command=self.delete_selected).pack(side="right")
        self.detail = tk.Text(df, height=10, wrap="word", state="disabled", font=("Consolas", 9))
        self.detail.pack(fill="both", expand=True)
        self._sort_col, self._sort_rev = "score", True

    def _clear_filters(self):
        for v in self.flt.values():
            v.set("")
        self.load_prospects()

    def _filters(self):
        return {k: v.get().strip() for k, v in self.flt.items() if v.get().strip()}

    def _sort(self, col):
        self._sort_rev = not self._sort_rev if self._sort_col == col else False
        self._sort_col = col
        self.load_prospects()

    def load_prospects(self):
        where, args = exporter._where(self._filters())
        order = {"id": "p.id", "first": "p.first_name", "last": "p.last_name", "city": "p.city", "state": "p.state",
                 "zip": "p.zip", "category": "p.category", "business": "p.business_name", "status": "p.status",
                 "consent": "p.text_ready", "score": "p.score"}.get(self._sort_col, "p.score")
        total = self.db.q(f"SELECT COUNT(*) c FROM prospects p WHERE 1=1{where}", args)[0]["c"]
        rows = self.db.q(f"SELECT p.* FROM prospects p WHERE 1=1{where} ORDER BY {order} {'DESC' if self._sort_rev else 'ASC'} LIMIT {PAGE}", args)
        self.tv.delete(*self.tv.get_children())
        for p in rows:
            best, allp = self.db.best_phone(p["id"])
            ph = best or (allp[0] if allp else None)
            disp = ph["e164"][2:5] + "-" + ph["e164"][5:8] + "-" + ph["e164"][8:] if ph else ""
            tag = "t" if p["text_ready"] else ("q" if p["status"] == "qualified" else "")
            self.tv.insert("", "end", iid=str(p["id"]), tags=(tag,), values=(
                p["id"], p["first_name"], p["last_name"], disp + ("" if best or not ph else " ⚠"),
                ph["phone_type"] if ph else "", ph["verification_status"] if ph else "", p["city"] or "",
                p["state"] or "", p["zip"] or "", p["category"] or "", p["business_name"] or p["brokerage"] or "",
                p["status"], "yes" if p["text_ready"] else "", p["score"]))
        self.lbl_count.config(text=f"{total:,} matching record(s)" + (f" — showing first {PAGE:,}; narrow with filters" if total > PAGE else "")
                              + "   (green = qualified, blue = text-ready, ⚠ = phone not usable)")

    def _sel_ids(self):
        return [int(i) for i in self.tv.selection()]

    def _show_detail(self, _=None):
        ids = self._sel_ids()
        if not ids:
            return
        pid = ids[0]
        p = self.db.q("SELECT * FROM prospects WHERE id=?", (pid,))[0]
        out = [f"{p['first_name']} {p['middle_name'] or ''} {p['last_name']}".replace("  ", " "),
               f"Status: {p['status'].upper()}{'  |  TEXT-READY' if p['text_ready'] else ''}   {p['status_note'] or ''}",
               f"Score {p['score']}:", *("   " + r for r in (p["score_reasons"] or "").splitlines()),
               f"Occupation: {p['occupation'] or ''}   Category: {p['category'] or ''}   License: {p['license_number'] or ''} {p['license_status'] or ''}",
               f"Business: {p['business_name'] or ''}   Brokerage/employer: {p['brokerage'] or ''}   Website: {p['website'] or ''}",
               f"Location: {p['city'] or ''}, {p['state'] or ''} {p['zip'] or ''}  County: {p['county'] or ''}",
               f"Collected: {p['created_at']}   Updated: {p['updated_at']}", "", "Phones:"]
        for f in self.db.q("SELECT * FROM phones WHERE prospect_id=?", (pid,)):
            flags = [x for x, on in (("SHARED/switchboard", f["shared"]), ("toll-free", f["toll_free"])) if on]
            sup = self.db.is_suppressed(f["e164"])
            out.append(f"   {f['e164']}  type={f['phone_type']} ({f['type_basis'] or 'no evidence'})  "
                       f"status={f['verification_status']}  match={f['match_confidence']}  consent={self.db.consent_status(f['e164'])}"
                       f"{'  ' + ','.join(flags) if flags else ''}{'  SUPPRESSED:' + ','.join(sup) if sup else ''}")
            out.append(f"      source: {f['source_url']}")
        out.append("")
        out.append("Sources (provenance):")
        for v in self.db.q("SELECT * FROM provenance WHERE prospect_id=?", (pid,)):
            out.append(f"   {v['source_id']} [{v['source_quality']}] {v['source_url']}  first seen {v['first_seen'][:10]}, last {v['last_seen'][:10]}")
        if p["dob"] or p["income"]:
            out.append(f"DOB: {p['dob'] or ''} ({p['dob_source'] or ''})  Income: {p['income'] or ''} ({p['income_source'] or ''})")
        self._set_text(self.detail, "\n".join(out))

    def _set_text(self, w, s):
        w.configure(state="normal"); w.delete("1.0", "end"); w.insert("1.0", s); w.configure(state="disabled")

    def _pick_phone(self, pid):
        nums = [r["e164"] for r in self.db.q("SELECT e164 FROM phones WHERE prospect_id=?", (pid,))]
        if not nums:
            messagebox.showinfo(APP_NAME, "This prospect has no phone number.")
            return None
        if len(nums) == 1:
            return nums[0]
        return self._choose("Choose phone", "Which number?", nums)

    def _choose(self, title, prompt, options):
        win = tk.Toplevel(self); win.title(title); win.transient(self); win.grab_set()
        ttk.Label(win, text=prompt, padding=8).pack()
        var = tk.StringVar(value=options[0])
        ttk.Combobox(win, textvariable=var, values=options, state="readonly", width=30).pack(padx=10)
        res = {}
        ttk.Button(win, text="OK", command=lambda: (res.setdefault("v", var.get()), win.destroy())).pack(pady=8)
        self.wait_window(win)
        return res.get("v")

    def consent_dialog(self):
        ids = self._sel_ids()
        if len(ids) != 1:
            messagebox.showinfo(APP_NAME, "Select one prospect first."); return
        e164 = self._pick_phone(ids[0])
        if not e164:
            return
        win = tk.Toplevel(self); win.title("Record texting consent"); win.transient(self); win.grab_set()
        frm = ttk.Frame(win, padding=12); frm.pack(fill="both")
        ttk.Label(frm, text=f"Number: {e164}\nOnly record consent you actually obtained and can prove "
                            "(e.g. signed opt-in form, web form record, keyword opt-in log).", wraplength=420).grid(row=0, column=0, columnspan=2, sticky="w")
        v_date = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        v_method = tk.StringVar(value="Web form opt-in")
        v_ev = tk.StringVar()
        for i, (lbl, var, vals) in enumerate([("Date obtained", v_date, None),
                                              ("Method", v_method, ["Web form opt-in", "Signed paper form", "Text keyword opt-in", "Recorded verbal (where permitted)", "Other"]),
                                              ("Evidence (URL, file path, record ID)", v_ev, None)], start=1):
            ttk.Label(frm, text=lbl).grid(row=i, column=0, sticky="e", pady=3, padx=4)
            (ttk.Combobox(frm, textvariable=var, values=vals, width=40) if vals else ttk.Entry(frm, textvariable=var, width=43)).grid(row=i, column=1, sticky="w")

        def save():
            try:
                self.db.add_consent(e164, v_date.get().strip(), v_method.get().strip(), v_ev.get().strip(),
                                    os.environ.get("USERNAME", "user"), ids[0])
                self.db.commit()
            except ValueError as e:
                messagebox.showerror(APP_NAME, str(e), parent=win); return
            win.destroy(); self.refresh_all(); self._show_detail()
        ttk.Button(frm, text="Save consent record", command=save).grid(row=5, column=1, sticky="e", pady=8)

    def mark_optout(self):
        for pid in self._sel_ids():
            for r in self.db.q("SELECT e164 FROM phones WHERE prospect_id=?", (pid,)):
                self.db.revoke_consent(r["e164"], "marked opted out in app")
        self.db.commit(); self.refresh_all()

    def set_phone_type(self):
        ids = self._sel_ids()
        if len(ids) != 1:
            messagebox.showinfo(APP_NAME, "Select one prospect first."); return
        e164 = self._pick_phone(ids[0])
        if not e164:
            return
        t = self._choose("Phone type", f"Line type for {e164} (only set this from real evidence):",
                         ["mobile", "landline", "business", "unknown"])
        if t:
            self.db.x("UPDATE phones SET phone_type=?, type_basis='set manually by user' WHERE prospect_id=? AND e164=?", (t, ids[0], e164))
            self.db.reclassify(ids[0]); self.db.commit(); self.refresh_all(); self._show_detail()

    def delete_selected(self):
        ids = self._sel_ids()
        if ids and messagebox.askyesno(APP_NAME, f"Delete {len(ids)} prospect(s)? This cannot be undone (backups are kept)."):
            for pid in ids:
                self.db.x("DELETE FROM prospects WHERE id=?", (pid,))
            self.db.commit(); self.refresh_all()

    # ----------------------------------------------------------- rejected
    def _tab_rejected(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="View Rejected Records")
        ttk.Label(f, text="Records kept out of the qualified list: incomplete names, malformed phones, duplicates, "
                          "and numbers that couldn't be tied to one person.", foreground=GREY).pack(anchor="w")
        cols = ("reason", "name", "phone", "city", "state", "business", "source", "url", "date")
        self.tv_rej = ttk.Treeview(f, columns=cols, show="headings")
        for c, w in zip(cols, (300, 170, 120, 100, 40, 160, 90, 260, 80)):
            self.tv_rej.heading(c, text=c.title()); self.tv_rej.column(c, width=w)
        self.tv_rej.pack(fill="both", expand=True, pady=6)
        ttk.Button(f, text="Clear rejected list", command=self._clear_rejected).pack(anchor="e")

    def _clear_rejected(self):
        if messagebox.askyesno(APP_NAME, "Empty the rejected-records list?"):
            self.db.x("DELETE FROM rejected"); self.db.commit(); self.refresh_all()

    def load_rejected(self):
        self.tv_rej.delete(*self.tv_rej.get_children())
        for r in self.db.q("SELECT * FROM rejected ORDER BY id DESC LIMIT 2000"):
            nm = " ".join(x for x in (r["first_name"], r["last_name"]) if x) or (r["raw_name"] or "")
            self.tv_rej.insert("", "end", values=(r["reason"], nm, r["phone_raw"] or "", r["city"] or "", r["state"] or "",
                                                  r["business_name"] or "", r["source_id"] or "", r["source_url"] or "", r["created_at"][:10]))

    # ------------------------------------------------------------ sources
    def _tab_sources(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Source Management")
        ttk.Label(f, text="Double-click a source to turn it on/off. Sources run top to bottom. "
                          "Edit settings with 'Edit…'. New source types can be dropped into the plugins folder.",
                  foreground=GREY).pack(anchor="w")
        cols = ("on", "state", "name", "type", "group", "detail")
        self.tv_src = ttk.Treeview(f, columns=cols, show="headings", height=16)
        for c, h, w in zip(cols, ("On", "State", "Name", "Type", "Group", "Settings"), (40, 50, 420, 100, 120, 400)):
            self.tv_src.heading(c, text=h); self.tv_src.column(c, width=w)
        self.tv_src.pack(fill="both", expand=True, pady=6)
        self.tv_src.bind("<Double-1>", lambda e: self._toggle_source())
        bb = ttk.Frame(f); bb.pack(fill="x")
        for txt, cmd in [("Turn on/off", self._toggle_source), ("Edit…", self._edit_source), ("Add source…", self._add_source),
                         ("Duplicate", self._dup_source), ("Remove", self._remove_source), ("Move up", lambda: self._move_source(-1)),
                         ("Move down", lambda: self._move_source(1)), ("Run only this source", self._run_selected_source),
                         ("Import a CSV file now…", self._quick_import)]:
            ttk.Button(bb, text=txt, command=cmd).pack(side="left", padx=2)
        self.lbl_types = ttk.Label(f, text="", foreground=GREY, wraplength=1100, justify="left")
        self.lbl_types.pack(anchor="w", pady=6)

    def load_sources(self):
        self.tv_src.delete(*self.tv_src.get_children())
        for i, s in enumerate(self.src_cfg):
            p = s.get("params", {})
            detail = ", ".join(f"{k}={v if not isinstance(v, list) else str(len(v)) + ' item(s)'}" for k, v in p.items() if v not in ("", None, [], False))
            self.tv_src.insert("", "end", iid=str(i), values=("✔" if s.get("enabled", True) else "—", s.get("state", "*"), s.get("name"), s.get("type"), s.get("group", ""), detail))
        self.lbl_types.config(text="Available source types: " + "; ".join(f"{t} — {c.description}" for t, c in sources.REGISTRY.items()))
        self.cb_source["values"] = [""] + [s.get("id") for s in self.src_cfg]
        if hasattr(self, "state_vars"):
            self._refresh_state_labels()

    def _sel_src(self):
        sel = self.tv_src.selection()
        return int(sel[0]) if sel else None

    def _save_sources(self):
        config.save_sources_config(self.src_cfg); self.load_sources()

    def _toggle_source(self):
        i = self._sel_src()
        if i is not None:
            self.src_cfg[i]["enabled"] = not self.src_cfg[i].get("enabled", True); self._save_sources()
            self.tv_src.selection_set(str(i))

    def _move_source(self, d):
        i = self._sel_src()
        if i is None or not (0 <= i + d < len(self.src_cfg)):
            return
        self.src_cfg[i], self.src_cfg[i + d] = self.src_cfg[i + d], self.src_cfg[i]
        self._save_sources(); self.tv_src.selection_set(str(i + d))

    def _remove_source(self):
        i = self._sel_src()
        if i is not None and messagebox.askyesno(APP_NAME, f"Remove source '{self.src_cfg[i]['name']}'? (Records already collected stay.)"):
            self.src_cfg.pop(i); self._save_sources()

    def _dup_source(self):
        i = self._sel_src()
        if i is not None:
            c = json.loads(json.dumps(self.src_cfg[i]))
            c["id"] += "_copy"; c["name"] += " (copy)"
            self.src_cfg.insert(i + 1, c); self._save_sources()

    def _add_source(self):
        t = self._choose("Add source", "Source type:", list(sources.REGISTRY))
        if not t:
            return
        cls = sources.REGISTRY[t]
        st = self._choose("State", "Which state does this source cover? (* = any / several)", ["*"] + list(states.STATES))
        if not st:
            return
        cfg = {"id": f"{t}_{datetime.now():%Y%m%d%H%M%S}", "name": cls.label, "type": t, "group": "Custom", "state": st,
               "enabled": True, "params": {k: ([] if "list" in v.lower() else "") for k, v in cls.param_help.items()}}
        if self._source_editor(cfg):
            self.src_cfg.append(cfg); self._save_sources()

    def _edit_source(self):
        i = self._sel_src()
        if i is not None and self._source_editor(self.src_cfg[i]):
            self._save_sources()

    def _source_editor(self, cfg) -> bool:
        win = tk.Toplevel(self); win.title(f"Source: {cfg.get('name')}"); win.transient(self); win.grab_set(); win.geometry("760x560")
        frm = ttk.Frame(win, padding=10); frm.pack(fill="both", expand=True)
        v_name = tk.StringVar(value=cfg.get("name", ""))
        ttk.Label(frm, text="Name").pack(anchor="w"); ttk.Entry(frm, textvariable=v_name, width=80).pack(anchor="w")
        cls = sources.REGISTRY.get(cfg.get("type"))
        help_txt = "\n".join(f"  {k}: {v}" for k, v in (cls.param_help if cls else {}).items())
        ttk.Label(frm, text=f"Settings (JSON). Lists use [\"a\", \"b\"]. Fields:\n{help_txt}", foreground=GREY, justify="left").pack(anchor="w", pady=6)
        txt = tk.Text(frm, height=16, font=("Consolas", 10)); txt.pack(fill="both", expand=True)
        txt.insert("1.0", json.dumps(cfg.get("params", {}), indent=2))
        res = {"ok": False}

        def save():
            try:
                params = json.loads(txt.get("1.0", "end"))
            except json.JSONDecodeError as e:
                messagebox.showerror(APP_NAME, f"Settings aren't valid JSON: {e}", parent=win); return
            cfg["name"], cfg["params"] = v_name.get().strip() or cfg["name"], params
            res["ok"] = True; win.destroy()
        ttk.Button(frm, text="Save", command=save).pack(anchor="e", pady=6)
        self.wait_window(win)
        return res["ok"]

    def _quick_import(self):
        path = filedialog.askopenfilename(title="Choose a CSV you're authorized to use", filetypes=[("CSV", "*.csv"), ("All", "*.*")])
        if not path:
            return
        is_prov = messagebox.askyesno(APP_NAME, "Is this file from a licensed data provider?\n\nYes = phones marked 'provider-supplied'.\nNo = your own list; phones marked 'unverified'.")
        cfg = {"id": "import_" + Path(path).stem[:30], "name": f"Import: {Path(path).name}", "type": "csv_import",
               "params": {"path": path, "provider_name": Path(path).name, "is_provider": is_prov, "default_state": "FL"}}
        self._launch([cfg])

    def _run_selected_source(self):
        i = self._sel_src()
        if i is not None:
            self._launch([dict(self.src_cfg[i], enabled=True)])

    # --------------------------------------------------------- compliance
    def _tab_compliance(self):
        f = ttk.Frame(self.nb, padding=10)
        self.nb.add(f, text="Consent & Do-Not-Call")
        msg = ("Text-Ready requires: (1) a valid number tied to this person, (2) a documented consent record "
               "(date, method, evidence), (3) not on any suppression list, (4) not a known landline/business line, "
               "and (5) a Do-Not-Call list imported within the last N days (Settings). Publicly listed numbers are "
               "never treated as permission to text. This app is a record-keeping tool, not legal advice — confirm "
               "your process with a TCPA / Florida Telephone Solicitation Act attorney.")
        ttk.Label(f, text=msg, wraplength=1150, justify="left").pack(anchor="w")
        bb = ttk.Frame(f); bb.pack(fill="x", pady=8)
        ttk.Button(bb, text="Import National DNC list (.txt/.csv)…", command=lambda: self._import_supp("federal_dnc")).pack(side="left", padx=2)
        ttk.Button(bb, text="Import Florida/state DNC list…", command=lambda: self._import_supp("state_dnc")).pack(side="left", padx=2)
        ttk.Button(bb, text="Import internal opt-out list…", command=lambda: self._import_supp("internal_optout")).pack(side="left", padx=2)
        ttk.Button(bb, text="Import other suppression list…", command=lambda: self._import_supp("other")).pack(side="left", padx=2)
        self.lbl_dnc = ttk.Label(f, text="", style="H.TLabel"); self.lbl_dnc.pack(anchor="w", pady=4)
        ttk.Label(f, text="Consent records", style="H.TLabel").pack(anchor="w", pady=(8, 2))
        cols = ("phone", "who", "obtained", "method", "evidence", "by", "revoked")
        self.tv_con = ttk.Treeview(f, columns=cols, show="headings", height=12)
        for c, w in zip(cols, (120, 170, 150, 170, 330, 110, 150)):
            self.tv_con.heading(c, text=c.title()); self.tv_con.column(c, width=w)
        self.tv_con.pack(fill="both", expand=True)

    def _import_supp(self, name):
        path = filedialog.askopenfilename(title=f"Choose {name} file", filetypes=[("Text/CSV", "*.txt *.csv"), ("All", "*.*")])
        if not path:
            return
        import re
        nums = []
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            for line in fh:
                nums += re.findall(r"\+?1?[\s\-.(]*\d{3}[\s\-.)]*\d{3}[\s\-.]*\d{4}", line) or ([line.strip()] if line.strip() else [])
        self.status.set("Importing suppression list…"); self.update_idletasks()
        ok, bad = self.db.import_suppression(name, nums, Path(path).name)
        messagebox.showinfo(APP_NAME, f"Imported {ok:,} number(s) into '{name}'. {bad:,} line(s) skipped as not phone numbers.")
        self.refresh_all()

    def load_compliance(self):
        last = self.db.last_dnc_import()
        days = self.db.dnc_required_days
        if last:
            age = (datetime.now().astimezone() - datetime.fromisoformat(last)).days
            self.lbl_dnc.config(text=f"Last DNC list import: {last[:10]} ({age} day(s) ago){'  — OUT OF DATE' if days and age > days else ''}",
                                foreground=RED if days and age > days else GREEN)
        else:
            self.lbl_dnc.config(text="No Do-Not-Call list imported yet — nothing can be Text-Ready until you import one"
                                if days else "DNC freshness check is turned off in Settings", foreground=RED if days else AMBER)
        self.tv_con.delete(*self.tv_con.get_children())
        for c in self.db.q("""SELECT c.*, (SELECT p.first_name||' '||p.last_name FROM phones f JOIN prospects p ON p.id=f.prospect_id
                              WHERE f.e164=c.e164 LIMIT 1) who FROM consent c ORDER BY c.id DESC LIMIT 2000"""):
            self.tv_con.insert("", "end", values=(c["e164"], c["who"] or "", c["obtained_at"], c["method"], c["evidence"],
                                                  c["recorded_by"] or "", (c["revoked_at"] or "")[:16]))

    # ------------------------------------------------------------ history
    def _tab_history(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Scrape History")
        cols = ("id", "source", "started", "finished", "status", "fetched", "new", "updated", "phones", "dupes", "rejected", "badph", "error")
        self.tv_runs = ttk.Treeview(f, columns=cols, show="headings")
        for c, h, w in zip(cols, ("#", "Source", "Started (UTC)", "Finished", "Status", "Found", "New", "Updated", "Phones",
                                  "Dupes", "Rejected", "Bad phones", "Error"), (40, 330, 150, 150, 80, 60, 60, 60, 60, 60, 60, 70, 300)):
            self.tv_runs.heading(c, text=h); self.tv_runs.column(c, width=w)
        self.tv_runs.pack(fill="both", expand=True)

    def load_history(self):
        self.tv_runs.delete(*self.tv_runs.get_children())
        for r in self.db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 500"):
            self.tv_runs.insert("", "end", values=(r["id"], r["source_name"], (r["started_at"] or "")[:19], (r["finished_at"] or "")[:19],
                                                   r["status"], r["fetched"], r["new_records"], r["updated_records"], r["phones_added"],
                                                   r["duplicates"], r["rejected"], r["invalid_phones"], r["error"] or ""))

    # ----------------------------------------------------------- settings
    def _tab_settings(self):
        f = ttk.Frame(self.nb, padding=12)
        self.nb.add(f, text="Settings")
        self.set_vars = {}
        rows = [("user_agent", "Crawler identity (include your email so site owners can reach you)"),
                ("min_delay_seconds", "Minimum seconds between requests to the same website"),
                ("max_pages_per_site", "Max pages per website per run"),
                ("export_phone_format", "Phone format in exports: 10digit | e164 | pretty"),
                ("require_dnc_scrub_days", "Text-Ready needs a DNC list imported within this many days (0 = off)"),
                ("auto_backup_keep", "Number of automatic daily backups to keep"),
                ("twilio_account_sid", "Optional (paid): Twilio Account SID for line-type lookup"),
                ("twilio_auth_token", "Optional (paid): Twilio Auth Token"),
                ("auto_mobile_check", "After each search, check which new numbers are mobile (True/False, needs Twilio)"),
                ("mobile_check_limit", "Max mobile checks per search (cost control)"),
                ("require_mobile", "Only confirmed mobiles qualify (True/False). Off = let OnlySales check textability"),
                ("require_carrier_mobile", "Only carrier-checked mobiles qualify, ignore 'Cell:' labels (True/False)"),
                ("auto_search_hours", "Run SEARCH automatically every N hours while the app is open (0 = off)"),
                ("update_repo", "Update channel (GitHub owner/repo) — leave as set up"),
                ("auto_update_check", "Check for app updates at startup (True/False)")]
        for i, (k, lbl) in enumerate(rows):
            ttk.Label(f, text=lbl).grid(row=i, column=0, sticky="w", pady=4)
            v = tk.StringVar(value=str(self.settings.get(k, "")))
            self.set_vars[k] = v
            ttk.Entry(f, textvariable=v, width=60, show="•" if "token" in k else "").grid(row=i, column=1, sticky="w", padx=8)
        bb = ttk.Frame(f); bb.grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=14)
        ttk.Button(bb, text="Save settings", command=self._save_settings).pack(side="left")
        ttk.Button(bb, text="Back up database now", command=self._backup_now).pack(side="left", padx=6)
        ttk.Button(bb, text="Open data folder", command=lambda: _open(config.HOME)).pack(side="left")
        ttk.Button(bb, text="Open plugins folder", command=lambda: _open(config.INSTALL_DIR / "plugins")).pack(side="left", padx=6)
        ttk.Button(bb, text="Verify line types with Twilio (paid)…", command=self._twilio).pack(side="left")
        ttk.Button(bb, text="Recalculate all scores/statuses", command=self._reclass).pack(side="left", padx=6)
        ttk.Button(bb, text="Check for updates", command=lambda: self.check_updates(silent=False)).pack(side="left")
        ttk.Label(f, text=f"Version {__version__}   ·   Data folder: {config.HOME}", foreground=GREY).grid(row=len(rows) + 1, column=0, columnspan=2, sticky="w")

    def _save_settings(self):
        for k, v in self.set_vars.items():
            val = v.get().strip()
            if isinstance(config.DEFAULT_SETTINGS.get(k), bool):
                val = val.lower() in ("true", "yes", "1", "on")
            elif isinstance(config.DEFAULT_SETTINGS.get(k), (int, float)):
                try:
                    val = type(config.DEFAULT_SETTINGS[k])(float(val))
                except ValueError:
                    messagebox.showerror(APP_NAME, f"'{k}' must be a number"); return
            self.settings[k] = val
        config.save_settings(self.settings)
        self.db.dnc_required_days = int(self.settings.get("require_dnc_scrub_days") or 0)
        self.db.require_carrier_mobile = bool(self.settings.get("require_carrier_mobile"))
        self.db.require_mobile = bool(self.settings.get("require_mobile"))
        self._reclass()
        messagebox.showinfo(APP_NAME, "Settings saved.")

    def _reclass(self):
        self.status.set("Recalculating…"); self.update_idletasks()
        self.db.reclassify_all(); self.refresh_all(); self.status.set("Recalculated.")

    def _backup_now(self):
        p = backup.backup(config.DB_PATH, config.BACKUP_DIR, int(self.settings.get("auto_backup_keep", 14)))
        messagebox.showinfo(APP_NAME, f"Backup saved:\n{p}")

    def _startup_backup(self):
        try:
            if not backup.backed_up_today(config.BACKUP_DIR):
                backup.backup(config.DB_PATH, config.BACKUP_DIR, int(self.settings.get("auto_backup_keep", 14)))
                self._log("Automatic daily backup saved.")
        except Exception as e:
            log.exception("backup failed"); self._log(f"Backup failed: {e}")

    def _twilio(self):
        if not (self.settings.get("twilio_account_sid") and self.settings.get("twilio_auth_token")):
            messagebox.showinfo(APP_NAME, "Add Twilio credentials above first. This is an optional paid service billed per lookup."); return
        if not messagebox.askyesno(APP_NAME, "Look up line type for up to 200 qualified numbers? Twilio charges per lookup."):
            return
        self._launch(None, job=lambda db, ctl, emit: lookup.lookup_line_types(db, self.settings, ctl, emit))

    # ------------------------------------------------------------- worker
    # ------------------------------------------------------------ updates
    def check_updates(self, silent=True):
        repo = self.settings.get("update_repo", "")
        if silent and not self.settings.get("auto_update_check", True):
            return
        if not repo:
            if not silent:
                messagebox.showinfo(APP_NAME, "Automatic updates aren't connected yet (no update channel set).")
            return

        def work():
            try:
                info = updater.check(repo)
                self.q.put(("update_found", info, silent))
            except Exception as e:
                log.warning("update check failed: %s", e)
                if not silent:
                    self.q.put(("update_error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _offer_update(self, info, silent):
        if not info:
            if not silent:
                messagebox.showinfo(APP_NAME, f"You're on the latest version ({__version__}).")
            return
        if self.worker and self.worker.is_alive():
            self._log(f"Update {info['version']} is available — it will be offered when the search finishes.")
            self._pending_update = info
            return
        notes = (info["notes"] or "").strip()[:600]
        if not messagebox.askyesno(APP_NAME, f"A new version ({info['version']}) is available. You have {__version__}.\n\n"
                                   f"{notes}\n\nInstall it now? The app will restart; your leads and settings are kept."):
            return
        self.status.set("Downloading update…"); self.update_idletasks()

        def work():
            try:
                root = updater.download_and_stage(info, lambda g, t: self.q.put(("upd_progress", g, t)))
                self.q.put(("update_ready", root))
            except Exception as e:
                log.exception("update download failed"); self.q.put(("update_error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _install_update(self, root):
        try:
            backup.backup(config.DB_PATH, config.BACKUP_DIR, int(self.settings.get("auto_backup_keep", 14)))
            updater.apply_and_restart(root)
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't start the update: {e}"); return
        self.db.close(); self.destroy()

    def _auto_search_tick(self):
        try:
            hrs = float(self.settings.get("auto_search_hours") or 0)
            if hrs > 0 and not (self.worker and self.worker.is_alive()):
                last = self.db.q("SELECT MAX(started_at) m FROM runs")[0]["m"]
                due = not last or (datetime.now().astimezone() - datetime.fromisoformat(last)).total_seconds() >= hrs * 3600
                if due and any(s.get("enabled", True) for s in self.src_cfg):
                    self._log(f"Automatic search (every {hrs:g} h) starting.")
                    self._launch([s for s in self.src_cfg if s.get("enabled", True)])
        finally:
            self.after(60_000, self._auto_search_tick)

    def start_search(self):
        sel = self.selected_states()
        if not sel:
            messagebox.showinfo(APP_NAME, "Tick at least one state on the Dashboard."); return
        run = self._sources_for_states(sel)
        if not run:
            messagebox.showinfo(APP_NAME, "No sources are turned on for the ticked states. Click 'Find sources for ticked "
                                          "states…' on the Dashboard, or add one under Source Management."); return
        self._log(f"Searching {', '.join(sel)} with {len(run)} source(s).")
        self._launch(run)

    def _launch(self, cfgs, job=None):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(APP_NAME, "A search is already running."); return
        filters = {"counties": _split(self.f_counties.get()), "cities": _split(self.f_cities.get()), "zips": _split(self.f_zips.get())}
        self.control = Control()
        emit = self.q.put

        def work():
            db = Database(config.DB_PATH)
            try:
                if job:
                    job(db, self.control, emit)
                else:
                    run_sources(db, cfgs, self.settings, self.control, emit=emit, filters=filters)
                    if (self.settings.get("auto_mobile_check") and self.settings.get("twilio_account_sid")
                            and not self.control.stop_event.is_set()):
                        emit("Checking which numbers are mobile (textable)…")
                        lookup.lookup_line_types(db, self.settings, self.control, emit,
                                                 limit=int(self.settings.get("mobile_check_limit") or 500))
                    backup.backup(config.DB_PATH, config.BACKUP_DIR, int(self.settings.get("auto_backup_keep", 14)))
                    emit("Backup saved after search.")
            except Exception as e:
                log.exception("worker failed"); emit(f"ERROR: {e}")
            finally:
                db.close(); emit(("done",))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self._set_running(True)
        self.status.set("Searching… you can keep using the app; numbers update live.")
        self.nb.select(0)

    def toggle_pause(self):
        if not self.control:
            return
        if self.control.paused:
            self.control.resume(); self.btn_pause.config(text="❚❚  PAUSE"); self.status.set("Resumed.")
        else:
            self.control.pause(); self.btn_pause.config(text="▶  RESUME"); self.status.set("Paused.")

    def stop_search(self):
        if self.control:
            self.control.stop(); self.status.set("Stopping after the current record…")

    def _set_running(self, running):
        self.btn_search.config(state="disabled" if running else "normal")
        self.btn_pause.config(state="normal" if running else "disabled", text="❚❚  PAUSE")
        self.btn_stop.config(state="normal" if running else "disabled")

    def _poll(self):
        changed = False
        try:
            while True:
                m = self.q.get_nowait()
                if isinstance(m, tuple):
                    if m[0] == "done":
                        self._set_running(False); self.status.set("Search finished."); changed = True
                        if getattr(self, "_pending_update", None):
                            info, self._pending_update = self._pending_update, None
                            self.after(500, lambda: self._offer_update(info, False))
                    elif m[0] == "update_found":
                        self._offer_update(m[1], m[2])
                    elif m[0] == "upd_progress":
                        self.status.set(f"Downloading update… {m[1]/1e6:.1f} MB" + (f" of {m[2]/1e6:.1f} MB" if m[2] else ""))
                    elif m[0] == "update_ready":
                        self._install_update(m[1])
                    elif m[0] == "update_error":
                        messagebox.showerror(APP_NAME, f"Update failed: {m[1]}\nYour current version keeps working.")
                    elif m[0] == "progress":
                        c = m[2]
                        self.status.set(f"{m[1]}: found {c['fetched']:,}, new {c['new_records']:,}, phones {c['phones_added']:,}")
                        changed = True
                else:
                    self._log(str(m))
        except queue.Empty:
            pass
        if changed:
            self.refresh_all()
        self.after(400, self._poll)

    def _log(self, s):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", f"{datetime.now():%H:%M:%S}  {s}\n")
        if int(self.logbox.index("end-1c").split(".")[0]) > 3000:
            self.logbox.delete("1.0", "500.0")
        self.logbox.see("end"); self.logbox.configure(state="disabled")
        logging.getLogger("activity").info(s)

    # ------------------------------------------------------------- export
    def export(self, kind):
        names = {"qualified": "Qualified_Prospects", "text_ready": "Text_Ready", "discovery": "Discovery_List", "rejected": "Rejected_Leads"}
        path = filedialog.asksaveasfilename(title="Save CSV", initialdir=str(config.EXPORT_DIR), defaultextension=".csv",
                                            initialfile=exporter.default_name(names[kind]), filetypes=[("CSV", "*.csv")])
        if not path:
            return
        flt = self._filters()
        flt.pop("status", None)
        fmt = self.settings.get("export_phone_format", "10digit")
        try:
            if kind == "qualified":
                n = exporter.export_qualified(self.db, Path(path), fmt, flt)
            elif kind == "text_ready":
                n = exporter.export_qualified(self.db, Path(path), fmt, flt, text_ready_only=True)
            elif kind == "discovery":
                n = exporter.export_discovery(self.db, Path(path), flt)
            else:
                n = exporter.export_rejected(self.db, Path(path))
        except PermissionError:
            messagebox.showerror(APP_NAME, "Couldn't write the file. Is it open in Excel? Close it and try again."); return
        note = " (filters from the Prospects tab were applied)" if flt and kind != "rejected" else ""
        self._log(f"Exported {n:,} row(s) to {path}{note}")
        if messagebox.askyesno(APP_NAME, f"Saved {n:,} row(s){note}.\n\n{path}\n\nOpen the folder?"):
            _open(Path(path).parent)

    # ------------------------------------------------------------ refresh
    def refresh_all(self):
        s = self.db.stats()
        for k, v in self.stat_vars.items():
            v.set(f"{s.get(k, 0):,}")
        for tv, key in ((self.tbl_state, "by_state"), (self.tbl_occ, "by_occupation"), (self.tbl_src, "by_source")):
            tv.delete(*tv.get_children())
            for k, n in s[key]:
                tv.insert("", "end", values=(k, f"{n:,}"))
        self.load_prospects(); self.load_rejected(); self.load_sources(); self.load_compliance(); self.load_history()

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_NAME, "A search is running. Stop it and exit?"):
                return
            self.control.stop(); self.worker.join(timeout=10)
        self.db.close(); self.destroy()


def _split(s):
    return [x.strip() for x in s.split(",") if x.strip()]


def _open(path):
    path = Path(path); path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def main():
    try:
        App().mainloop()
    except Exception as e:
        logging.getLogger(__name__).exception("fatal")
        try:
            messagebox.showerror(APP_NAME, f"Unexpected error: {e}\n\nDetails are in the logs folder.")
        except Exception:
            pass
        raise
