"""Tk workbench for reviewing, signing and releasing imposed signatures."""

import argparse
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .imposition import Stock, trim_fits
from .job import Job
from .manuscript import Page, reorder_range
from .output import export_job, preflight

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
INK = "#23352d"
PAPER = "#fffdf7"
WASH = "#e6eee7"
BAND = "#355c4d"


class Workbench:
    def __init__(self, root, path, job):
        self.root, self.path, self.job = root, path, job
        self.archived = None
        self.dirty = False
        self.signature = tk.IntVar(value=1)
        self.sheet = tk.IntVar(value=1)
        self.mode = tk.StringVar(value="Front")
        self.status = tk.StringVar()
        self.caption = tk.StringVar()

        root.geometry("1110x720")
        root.minsize(870, 500)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 17, "bold"))

        commands = ttk.Frame(root, padding=(12, 10))
        commands.pack(fill="x")
        for title, command in (
            ("Open project", self.open_project), ("Save as", self.save),
            ("Paper & fold", self.configure), ("Sign signature", self.sign),
            ("Proof history", self.show_history), ("Preflight", self.inspect),
            ("Export press package", self.export),
        ):
            ttk.Button(commands, text=title, command=lambda action=command: self.run(action)).pack(side="left", padx=(0, 4))

        body = ttk.Panedwindow(root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12)
        rail, workspace = ttk.Frame(body, padding=(0, 8, 8, 8)), ttk.Frame(body, padding=(8, 8, 0, 8))
        body.add(rail, weight=0)
        body.add(workspace, weight=1)

        ttk.Label(rail, text="Approved manuscript", style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        listing = ttk.Frame(rail)
        listing.pack(fill="both", expand=True)
        self.pages = ttk.Treeview(listing, columns=("position", "folio", "title", "revision", "page_id"),
                                  show="headings", selectmode="browse")
        for column, label, width in (
            ("position", "Read", 46), ("folio", "Print", 46), ("title", "Artwork", 172),
            ("revision", "Rev", 46), ("page_id", "ID", 62),
        ):
            self.pages.heading(column, text=label)
            self.pages.column(column, width=width, minwidth=38, stretch=column == "title")
        page_scroll = ttk.Scrollbar(listing, orient="vertical", command=self.pages.yview)
        self.pages.configure(yscrollcommand=page_scroll.set)
        self.pages.pack(side="left", fill="both", expand=True)
        page_scroll.pack(side="right", fill="y")
        self.pages.bind("<<TreeviewSelect>>", self.page_selected)
        ttk.Button(rail, text="Replace selected page", command=lambda: self.run(self.replace)).pack(fill="x", pady=(8, 0))
        ttk.Button(rail, text="Reorder consecutive block…",
                   command=lambda: self.run(self.reorder)).pack(fill="x", pady=(4, 0))

        ttk.Label(workspace, textvariable=self.caption, style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        selectors = ttk.Frame(workspace)
        selectors.pack(fill="x")
        ttk.Label(selectors, text="Signature").pack(side="left")
        self.signature_box = ttk.Combobox(selectors, textvariable=self.signature, width=4, state="readonly")
        self.signature_box.pack(side="left", padx=(4, 12))
        self.signature_box.bind("<<ComboboxSelected>>", self.select_signature)
        ttk.Label(selectors, text="Sheet").pack(side="left")
        self.sheet_box = ttk.Combobox(selectors, textvariable=self.sheet, width=4, state="readonly")
        self.sheet_box.pack(side="left", padx=(4, 12))
        self.sheet_box.bind("<<ComboboxSelected>>", self.draw)
        for mode in ("Front", "Back", "Folded"):
            ttk.Radiobutton(selectors, text=mode, variable=self.mode, value=mode, command=self.draw).pack(side="left")
        ttk.Button(selectors, text="Current layout", command=self.show_current).pack(side="right")

        self.canvas = tk.Canvas(workspace, background=WASH, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=(10, 0))
        self.canvas.bind("<Configure>", self.draw)
        ttk.Label(root, textvariable=self.status, padding=(12, 8)).pack(fill="x")
        self.refresh()

    def run(self, action):
        try:
            action()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror("FolioImpose", str(exc), parent=self.root)

    def confirm_discard(self):
        return not self.dirty or messagebox.askyesno(
            "Unsaved project", "Discard unsaved project changes?", parent=self.root
        )

    def close(self):
        if self.confirm_discard():
            self.root.destroy()

    def open_project(self):
        if not self.confirm_discard():
            return
        selected = filedialog.askopenfilename(parent=self.root, filetypes=[("FolioImpose project", "*.json")])
        if selected:
            job = Job.read(selected)
            self.job, self.path = job, Path(selected)
            self.archived, self.dirty = None, False
            self.pages.selection_remove(*self.pages.selection())
            self.signature.set(1)
            self.sheet.set(1)
            self.refresh()

    def save(self):
        selected = filedialog.asksaveasfilename(
            parent=self.root, defaultextension=".json", initialfile=self.path.name,
            filetypes=[("FolioImpose project", "*.json")],
        )
        if selected:
            self.job.save(selected)
            self.path, self.dirty = Path(selected), False
            self.refresh()

    def require_current(self):
        if self.archived is not None:
            raise ValueError("Switch to Current layout to change or export the project")

    def replace(self):
        self.require_current()
        selected = self.pages.selection()
        if not selected:
            raise ValueError("Select a logical page first")
        path = filedialog.askopenfilename(
            parent=self.root, initialdir=SAMPLES, filetypes=[("Approved page", "*.json")]
        )
        if path:
            page = Page.read(json.loads(Path(path).read_text(encoding="utf-8-sig")))
            self.job.replace_page(selected[0], page)
            self.dirty = True
            self.refresh()
            self.pages.selection_set(page.id)

    def reorder(self):
        self.require_current()
        pages = self.job.pages
        labels = [
            f"{page.id}   {page.title}   (read {index + 1}, printed {self.job.printed_number(page.id)})"
            for index, page in enumerate(pages)
        ]
        label_to_id = dict(zip(labels, (page.id for page in pages)))
        id_to_label = dict(zip((page.id for page in pages), labels))
        selected = self.pages.selection()
        current_id = selected[0] if selected and selected[0] in id_to_label else pages[0].id
        current_pos = next(i for i, page in enumerate(pages) if page.id == current_id)

        dialog = tk.Toplevel(self.root)
        dialog.title("Reorder consecutive pages")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(True, True)
        dialog.geometry("720x620")

        form = ttk.Frame(dialog, padding=(14, 12))
        form.pack(fill="x")
        ttk.Label(form, text="Move the consecutive range named by logical page IDs. "
                              "Group order and outside order are preserved.",
                   wraplength=680, justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        start_var = tk.StringVar(value=id_to_label[current_id])
        end_var = tk.StringVar(value=id_to_label[current_id])
        default_target_pos = current_pos + 1 if current_pos + 1 < len(pages) else max(0, current_pos - 1)
        target_var = tk.StringVar(value=id_to_label[pages[default_target_pos].id])
        anchor_var = tk.StringVar(value="after")
        rows = (
            ("Range starts at", start_var),
            ("Range ends at", end_var),
            ("Target page", target_var),
        )
        for row, (label, variable) in enumerate(rows, start=1):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=3)
            box = ttk.Combobox(form, textvariable=variable, values=labels, state="readonly", width=64)
            box.grid(row=row, column=1, sticky="ew", pady=3)
        form.columnconfigure(1, weight=1)
        anchor_frame = ttk.Frame(form)
        anchor_frame.grid(row=4, column=1, sticky="w", pady=(6, 0))
        ttk.Label(form, text="Insert block").grid(row=4, column=0, sticky="w", padx=(0, 10), pady=3)
        for value, text in (("before", "Before target"), ("after", "After target")):
            ttk.Radiobutton(anchor_frame, text=text, variable=anchor_var, value=value).pack(side="left", padx=(0, 14))

        ttk.Label(dialog, text="New reading order (preview)", padding=(14, 0)).pack(anchor="w")
        preview = tk.Listbox(dialog, height=12, exportselection=False, font=("TkFixedFont", 9))
        preview.pack(fill="both", expand=True, padx=14, pady=(4, 6))
        preview_status = tk.StringVar()
        ttk.Label(dialog, textvariable=preview_status, padding=(14, 0), wraplength=690,
                  justify="left", foreground=BAND).pack(anchor="w")

        def evaluate():
            start_id = label_to_id.get(start_var.get())
            end_id = label_to_id.get(end_var.get())
            target_id = label_to_id.get(target_var.get())
            try:
                new_pages = reorder_range(
                    self.job.pages, start_id, end_id, target_id, where=anchor_var.get()
                )
            except ValueError as exc:
                preview.delete(0, "end")
                preview.insert("end", f"Cannot apply this move: {exc}")
                preview_status.set("The page order and all signed proofs stay unchanged.")
                return None
            lo = min(self.job.reading_position(start_id), self.job.reading_position(end_id)) - 1
            hi = max(self.job.reading_position(start_id), self.job.reading_position(end_id)) - 1
            block_ids = {page.id for page in self.job.pages[lo:hi + 1]}
            preview.delete(0, "end")
            for position, page in enumerate(new_pages, 1):
                marker = ">>" if page.id in block_ids else "  "
                preview.insert(
                    "end",
                    f"{marker} {position:2d}  {page.id:<4}  printed {self.job.printed_number(page.id):>2}   {page.title}",
                )
            preview_status.set(
                f"Block of {hi - lo + 1} page(s) moves in one operation; "
                "signatures whose plate positions change will require a new proof."
            )
            return new_pages

        def refresh_preview(_=None):
            evaluate()

        for variable in (start_var, end_var, target_var, anchor_var):
            variable.trace_add("write", lambda *_: refresh_preview())
        evaluate()

        buttons = ttk.Frame(dialog, padding=(14, 10))
        buttons.pack(fill="x")

        def apply_move():
            start_id = label_to_id.get(start_var.get())
            end_id = label_to_id.get(end_var.get())
            target_id = label_to_id.get(target_var.get())
            first_pos = min(self.job.reading_position(start_id),
                            self.job.reading_position(end_id))
            block_first = self.job.pages[first_pos - 1].id
            try:
                self.job.reorder_range(start_id, end_id, target_id, where=anchor_var.get())
            except ValueError as exc:
                messagebox.showerror("Reorder pages", str(exc), parent=dialog)
                evaluate()
                return
            self.dirty = True
            dialog.destroy()
            self.refresh()
            self.pages.selection_set(block_first)
            self.pages.see(block_first)
            self.page_selected(None)

        ttk.Button(buttons, text="Apply reorder", command=apply_move).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _: dialog.destroy())

    def configure(self):
        self.require_current()
        dialog = tk.Toplevel(self.root)
        dialog.title("Paper and fold")
        dialog.transient(self.root)
        dialog.grab_set()
        values = {}
        for i, (field, label, value) in enumerate((
            ("name", "Stock name", self.job.stock.name),
            ("width", "Width (mm)", self.job.stock.width),
            ("height", "Height (mm)", self.job.stock.height),
            ("margin", "Edge allowance (mm)", self.job.stock.margin),
            ("turn", "Turnover", self.job.stock.turn),
            ("capacity", "Pages per signature", self.job.capacity),
        )):
            ttk.Label(dialog, text=label, padding=(12, 6)).grid(row=i, column=0, sticky="w")
            values[field] = tk.StringVar(value=value)
            if field in ("turn", "capacity"):
                options = ("long", "short") if field == "turn" else (4, 8, 12, 16)
                widget = ttk.Combobox(dialog, textvariable=values[field], values=options, state="readonly")
            else:
                widget = ttk.Entry(dialog, textvariable=values[field])
            widget.grid(row=i, column=1, padx=(0, 12), sticky="ew")

        def apply():
            try:
                stock = Stock.read({
                    key: int(values[key].get()) if key in ("width", "height", "margin") else values[key].get()
                    for key in ("name", "width", "height", "margin", "turn")
                })
                self.job.configure(stock, int(values["capacity"].get()))
            except ValueError as exc:
                messagebox.showerror("Paper and fold", str(exc), parent=dialog)
                return
            self.dirty = True
            dialog.destroy()
            self.refresh()

        ttk.Button(dialog, text="Reimpose", command=apply).grid(row=len(values), column=1, padx=12, pady=12, sticky="e")
        dialog.bind("<Escape>", lambda _: dialog.destroy())

    def sign(self):
        self.require_current()
        signer = simpledialog.askstring("Sign proof", "Proofreader name", parent=self.root)
        if signer is not None:
            self.job.sign(self.signature.get(), signer.strip())
            self.dirty = True
            self.refresh()

    def show_history(self):
        if not self.job.history:
            messagebox.showinfo("Proof history", "This project has no signed proofs.", parent=self.root)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Proof history")
        dialog.transient(self.root)
        rows = tk.Listbox(dialog, width=72, height=min(len(self.job.history), 12), exportselection=False)
        rows.pack(fill="both", expand=True, padx=12, pady=12)
        history = tuple(reversed(self.job.history))
        for approval in history:
            layout = approval.signature
            rows.insert("end", f"Signature {layout.number}  |  {approval.signer}  |  {layout.stock.name}  |  {approval.digest[:12]}")
        rows.selection_set(0)

        def choose(_=None):
            selected = rows.curselection()
            if selected:
                self.archived = history[selected[0]]
                self.signature.set(self.archived.signature.number)
                self.sheet.set(1)
                dialog.destroy()
                self.refresh()

        rows.bind("<Double-Button-1>", choose)
        rows.bind("<Return>", choose)
        ttk.Button(dialog, text="Review selected proof", command=choose).pack(anchor="e", padx=12, pady=(0, 12))

    def show_current(self):
        self.archived = None
        self.refresh()

    def inspect(self):
        self.require_current()
        issues = preflight(self.job)
        if not issues:
            messagebox.showinfo("Preflight", "All signatures are signed and fit the stock.", parent=self.root)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Preflight findings")
        rows = tk.Listbox(dialog, width=86, height=min(14, len(issues)), exportselection=False)
        rows.pack(fill="both", expand=True, padx=12, pady=12)
        for issue in issues:
            rows.insert("end", f"Signature {issue.signature}  |  {issue.message}")

        def focus(_):
            selection = rows.curselection()
            if selection:
                self.signature.set(issues[selection[0]].signature)
                self.select_signature()
                dialog.destroy()

        rows.bind("<Double-Button-1>", focus)
        rows.bind("<Return>", focus)

    def export(self):
        self.require_current()
        if preflight(self.job):
            self.inspect()
            return
        selected = filedialog.asksaveasfilename(
            parent=self.root, defaultextension=".zip", filetypes=[("Press package", "*.zip")]
        )
        if selected:
            path = export_job(self.job, selected)
            self.status.set(f"Exported {path.name}")

    def current_signature(self):
        if self.archived is not None:
            return self.archived.signature
        return self.job.layout[self.signature.get() - 1]

    def refresh(self):
        self.root.title(f"FolioImpose   |   {self.job.name}{' *' if self.dirty else ''}")
        if self.archived:
            archived_pages = [
                (slot.number, slot.folio, slot.page)
                for slot in self.archived.signature.slots if slot.page is not None
            ]
            display_pages = archived_pages
            allowed = (self.archived.signature.number,)
        else:
            display_pages = [
                (position, self.job.printed_number(page.id), page)
                for position, page in enumerate(self.job.pages, 1)
            ]
            allowed = tuple(item.number for item in self.job.layout)
        self.signature_box.configure(values=allowed)
        if self.signature.get() not in allowed:
            self.signature.set(allowed[0])
        children = self.pages.get_children()
        desired = tuple(page.id for _, _, page in display_pages)
        if children != desired:
            if children:
                self.pages.delete(*children)
            for page_id in desired:
                self.pages.insert("", "end", iid=page_id)
        for position, folio, page in display_pages:
            self.pages.item(page.id, values=(position, folio, page.title, page.revision, page.id))
        self.update_sheet_options()
        self.draw()

    def update_sheet_options(self):
        sheets = tuple(sheet.number for sheet in self.current_signature().sheets)
        self.sheet_box.configure(values=sheets)
        if self.sheet.get() not in sheets:
            self.sheet.set(1)

    def select_signature(self, _=None):
        self.sheet.set(1)
        self.update_sheet_options()
        self.draw()

    def page_selected(self, _):
        selected = self.pages.selection()
        if selected and self.archived is None:
            page_number = int(self.pages.item(selected[0], "values")[0])
            self.signature.set((page_number - 1) // self.job.capacity + 1)
            signature = self.current_signature()
            for sheet in signature.sheets:
                for mode, placements in (("Front", sheet.front), ("Back", sheet.back)):
                    if any(p.slot.page is not None and p.slot.page.id == selected[0] for p in placements):
                        self.sheet.set(sheet.number)
                        if self.mode.get() != "Folded":
                            self.mode.set(mode)
        self.update_sheet_options()
        self.draw()

    def draw(self, _=None):
        self.canvas.delete("all")
        signature = self.current_signature()
        approval = self.archived or self.job.approval_for(signature)
        view = "Archived proof" if self.archived else "Signature"
        self.caption.set(f"{view} {signature.number}   ·   {signature.stock.name}")
        state = f"Signed by {approval.signer}   ·   {approval.digest[:12]}" if approval else "Proof required"
        self.status.set(f"{state}   ·   {signature.capacity} binding slots")
        if self.mode.get() == "Folded":
            self.draw_folded(signature)
        else:
            self.draw_sheet(signature)

    def draw_sheet(self, signature):
        canvas, stock = self.canvas, signature.stock
        width, height = canvas.winfo_width(), canvas.winfo_height()
        scale = max(0.05, min((width - 44) / stock.width, (height - 62) / stock.height))
        x, y = (width - stock.width * scale) / 2, (height - stock.height * scale) / 2
        right, bottom = x + stock.width * scale, y + stock.height * scale
        canvas.create_rectangle(x, y, right, bottom, fill=PAPER, outline=INK)
        allowance = stock.margin * scale
        canvas.create_rectangle(x + allowance, y + allowance, right - allowance, bottom - allowance,
                                outline="#89998e", dash=(4, 3))
        fold = (x + right) / 2
        canvas.create_line(fold, y, fold, bottom, fill=INK, dash=(3, 3))
        sheet = signature.sheets[self.sheet.get() - 1]
        side = self.mode.get().lower()
        canvas.create_text(x, y - 12, anchor="w", fill=INK,
                           text=f"Sheet {sheet.number}  ·  {side}  ·  {stock.width} × {stock.height} mm")
        selected = self.pages.selection()
        for placement in getattr(sheet, side):
            slot, rect = placement.slot, placement.trim
            center = (x + fold) / 2 if placement.panel == "left" else (fold + right) / 2
            if rect is None:
                canvas.create_text(center, (y + bottom) / 2, text=f"Padding · slot {slot.binding}", fill=INK)
                continue
            x0, y0 = x + rect.x * scale, y + rect.y * scale
            x1, y1 = x0 + rect.width * scale, y0 + rect.height * scale
            active = bool(selected and slot.page.id == selected[0])
            outline = "#9e3f22" if not trim_fits(placement, stock) else BAND
            canvas.create_rectangle(x0, y0, x1, y1, fill="#f0f3eb", outline=outline, width=3 if active else 1)
            mirrored = placement.rotation == 180
            band_height = (y1 - y0) * 0.18
            band_top, band_bottom = (y1 - band_height, y1) if mirrored else (y0, y0 + band_height)
            canvas.create_rectangle(x0, band_top, x1, band_bottom, fill=BAND, width=0)
            canvas.create_text((x0 + x1) / 2, (band_top + band_bottom) / 2,
                               text=f"{slot.folio} · {slot.page.title}", width=max(1, x1 - x0 - 8),
                               angle=placement.rotation, justify="center", fill="white")
            if y1 - y0 > 80:
                canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2,
                                   text="\n".join(slot.page.lines), width=max(1, x1 - x0 - 14),
                                   angle=placement.rotation, justify="center", fill=INK)

    def draw_folded(self, signature):
        canvas = self.canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        columns = 4
        rows = (signature.capacity + columns - 1) // columns
        cell_width, cell_height = max(1, (width - 32) / columns), max(1, (height - 52) / rows)
        canvas.create_text(16, 18, anchor="w", fill=INK, text="Folded reading order")
        sources = {
            placement.slot.binding: (sheet.number, side, placement.panel)
            for sheet in signature.sheets
            for side in ("front", "back")
            for placement in getattr(sheet, side)
        }
        selected = self.pages.selection()
        for i, slot in enumerate(signature.slots):
            x = 16 + i % columns * cell_width
            y = 34 + i // columns * cell_height
            right, bottom = x + cell_width - 5, y + cell_height - 5
            tag = f"binding-{slot.binding}"
            active = bool(slot.page and selected and slot.page.id == selected[0])
            canvas.create_rectangle(x, y, right, bottom, fill=PAPER if slot.page else WASH,
                                    outline=BAND, width=3 if active else 1, tags=(tag,))
            if slot.page is None:
                label = "Padding"
            elif slot.folio != slot.number:
                # New reading ordinal vs. the approved folio that stays on the page.
                label = f"read {slot.number} · print {slot.folio}\n{slot.page.title}"
            else:
                label = f"{slot.number}\n{slot.page.title}"
            sheet, side, panel = sources[slot.binding]
            canvas.create_text((x + right) / 2, (y + bottom) / 2, justify="center", fill=INK,
                               width=max(1, cell_width - 12),
                               text=f"{label}\nSheet {sheet} · {side} {panel}", tags=(tag,))
            if slot.page is not None:
                canvas.tag_bind(tag, "<Button-1>", lambda _, page_id=slot.page.id: self.focus_page(page_id))

    def focus_page(self, page_id):
        self.pages.selection_set(page_id)
        self.pages.see(page_id)


def main():
    parser = argparse.ArgumentParser(description="Open the FolioImpose desktop workbench")
    parser.add_argument("project", type=Path, nargs="?", default=SAMPLES / "field-notes.json")
    args = parser.parse_args()
    job = Job.read(args.project)
    root = tk.Tk()
    Workbench(root, args.project, job)
    root.mainloop()
