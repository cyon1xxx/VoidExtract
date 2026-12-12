"""VoidExtract (Windows): extracts while freeing the archive's space.
ZIP, RAR (WinRAR), TAR and .gz/.bz2/.xz/.zst on NTFS drives."""
import bz2, ctypes, gzip, io, lzma, os, queue, re, shutil, subprocess, sys, tarfile, threading, zipfile
import tkinter as tk
from stream_unzip import stream_unzip
if sys.version_info < (3, 14):          # Zstandard (method 93) support
    from backports.zstd import zipfile, tarfile
    from backports import zstd
else:
    from compression import zstd
from tkinter import ttk, filedialog, messagebox
import tkinter.font as tkfont
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    DND = True
except Exception:
    DND = False

NO_WINDOW = 0x08000000
MARGIN = 2 * 1024**3          # always keep 2 GB spare
GB = 1024**3


def find_unrar():
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        path = os.path.join(base or "", "WinRAR", "UnRAR.exe")
        if os.path.isfile(path):
            return path
    raise RuntimeError("WinRAR was not found. Please install WinRAR first.")


def rar_parts(path):
    m = re.match(r"(.*)\.part(\d+)\.rar$", path, re.I)
    if not m:
        raise RuntimeError("This is a single RAR file. Its space cannot be freed while "
                           "extracting. Only .part1.rar, .part2.rar ... sets work.")
    base, width = m.group(1), len(m.group(2))
    parts, n = [], 1
    while os.path.isfile(p := f"{base}.part{n:0{width}d}.rar"):
        parts.append(p)
        n += 1
    if not parts:
        raise RuntimeError("Part 1 is missing.")
    return parts


def run_unrar(args, on_line):
    proc = subprocess.Popen([find_unrar(), *args, "-scfr", "-idp"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    tail = []
    try:
        for line in proc.stdout:
            tail = (tail + [line.strip()])[-6:]
            on_line(line)
    except BaseException:
        proc.kill()
        raise
    if proc.wait() != 0:
        raise RuntimeError("WinRAR reported a problem:\n" + "\n".join(t for t in tail if t))


def check_space(archive, dest, unpacked):
    free = shutil.disk_usage(dest).free
    same = os.stat(archive).st_dev == os.stat(dest).st_dev
    size = sum(os.path.getsize(p) for p in
               (rar_parts(archive) if re.search(r"\.part\d+\.rar$", archive, re.I) else [archive]))
    short = unpacked + MARGIN - free - (size if same else 0)
    if short > 0:
        raise RuntimeError(f"Not enough space. Free up about {short / GB:.1f} GB more.")


def extract_single_rar(path, dest, password, status):
    pw = "-p" + password if password else "-p-"
    status("Checking the RAR for damage (nothing is deleted yet)...", 0)
    run_unrar(["t", pw, "-y", path], lambda _: None)

    files, info = {}, {}
    def read_listing(line):
        key, _, value = line.strip().partition(": ")
        if key == "Name":
            info.clear()
            info["name"] = value.replace("\\", "/")
        elif key in ("Type", "Size", "Packed size"):
            info[key] = value
        if info.get("Type") == "File" and "Packed size" in info and "Size" in info:
            files[info["name"]] = (int(info["Size"]), int(info["Packed size"]))
            info.clear()
    run_unrar(["lt", pw, path], read_listing)
    check_space(path, dest, sum(v[0] for v in files.values()))

    order, state = list(files), {"next": 0, "packed": 0, "freed": 0}
    def watch(line):
        text = line.strip()
        if not (text.startswith("Extracting") and text.endswith("OK")):
            return
        name = text[len("Extracting"):-2].strip().replace("\\", "/")
        i = state["next"]
        if i >= len(order) or order[i] != name:
            return                                   # unsure: free nothing
        state["next"] += 1
        state["packed"] += files[name][1]
        status("Extracting " + name, 100 * state["next"] / len(order))
        end = state["packed"] // 65536 * 65536
        if end > state["freed"]:
            try:
                with open(path, "r+b", buffering=0) as f:
                    ioctl(f, 0x900C4)
                    ioctl(f, 0x980C8, ctypes.string_at(
                        (ctypes.c_longlong * 2)(state["freed"], end), 16))
            except PermissionError:
                raise RuntimeError("WinRAR is holding this RAR file, so its space cannot "
                                   "be freed while extracting. The RAR is still intact.")
            state["freed"] = end
    run_unrar(["x", pw, "-y", "-o+", path, os.path.join(dest, "")], watch)
    os.remove(path)


def extract_rar(first, dest, password, status):
    if not re.search(r"\.part\d+\.rar$", first, re.I):
        return extract_single_rar(first, dest, password, status)
    parts = rar_parts(first)
    first = parts[0]
    pw = "-p" + password if password else "-p-"

    status("Checking every part for damage (nothing is deleted yet)...", 0)
    run_unrar(["t", pw, "-y", first], lambda _: None)

    sizes, name = {}, [None]
    def read_listing(line):
        key, _, value = line.strip().partition(": ")
        if key == "Name":
            name[0] = value
        elif key == "Size" and value.isdigit():
            sizes[name[0]] = int(value)
    run_unrar(["lt", "-v", pw, first], read_listing)
    check_space(first, dest, sum(sizes.values()))

    names = [os.path.basename(p).lower() for p in parts]
    done = [0]
    def watch(line):
        if "Extracting from" not in line:
            return
        current = os.path.basename(line.strip()).lower()
        for i, n in enumerate(names):
            if current.endswith(n):
                while done[0] < i:          # earlier parts are fully read
                    os.remove(parts[done[0]])
                    done[0] += 1
                status(f"Extracting part {i + 1} of {len(parts)}...", 100 * i / len(parts))
    run_unrar(["x", pw, "-y", "-o+", first, os.path.join(dest, "")], watch)
    for p in parts[done[0]:]:
        os.remove(p)


def ioctl(f, code, data=None):
    import msvcrt
    from ctypes import wintypes
    returned = wintypes.DWORD()
    ok = ctypes.WinDLL("kernel32", use_last_error=True).DeviceIoControl(
        wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno())), code,
        data, len(data) if data else 0, None, 0, ctypes.byref(returned), None)
    if not ok:
        raise RuntimeError("This drive cannot free space inside a file. The ZIP must be "
                           "on an NTFS drive.")


def zip_entries(f, password, status, label, base_pct=True):
    """Decode a ZIP front to back (Deflate, Deflate64, BZip2, ZipCrypto, AES)."""
    size = os.fstat(f.fileno()).st_size
    def feed():
        while block := f.read(1024 * 1024):
            status(label, 100 * f.tell() / size)
            yield block
    yield from stream_unzip(feed(), password=password.encode() if password else None)


def entries(f, infos, password, status, label):
    """Yield (name, data chunks), choosing the decoder that can read this ZIP."""
    if not {i.compress_type for i in infos} - {0, 8, 12, 14, 93}:
        size = os.fstat(f.fileno()).st_size
        def read(i):
            with z.open(i) as inp:
                while chunk := inp.read(1024 * 1024):
                    status(label, 100 * f.tell() / size)
                    yield chunk
        with zipfile.ZipFile(f) as z:
            if password:
                z.setpassword(password.encode())
            for i in sorted(infos, key=lambda i: i.header_offset):
                yield i.filename, read(i)
    else:                                   # Deflate64 or AES
        for raw, _, chunks in zip_entries(f, password, status, label):
            try:
                yield raw.decode("utf-8"), chunks
            except UnicodeDecodeError:
                yield raw.decode("cp437"), chunks


def extract_zip(path, dest, password, status):
    with zipfile.ZipFile(path) as z:               # reads only the file list
        infos = z.infolist()
    odd = {i.compress_type for i in infos} - {0, 8, 9, 12, 14, 93, 99}
    if odd:
        raise RuntimeError(f"This ZIP uses compression method {sorted(odd)}, which "
                           "VoidExtract cannot read yet. Nothing was deleted.")
    check_space(path, dest, sum(i.file_size for i in infos))

    with open(path, "rb", buffering=0) as src:
        for _, chunks in entries(src, infos, password, status,
                                 "Checking for damage (nothing is deleted yet)..."):
            for _ in chunks:
                pass

    root = os.path.realpath(dest)
    with open(path, "rb", buffering=0) as src, open(path, "r+b", buffering=0) as eraser:
        ioctl(eraser, 0x900C4)                     # mark as sparse
        freed = 0
        for name, chunks in entries(src, infos, password, status, "Extracting..."):
            target = os.path.realpath(os.path.join(root, name))
            if os.path.commonpath([root, target]) != root:
                raise RuntimeError("Unsafe file path inside ZIP. Stopped.")
            if name.endswith("/"):
                os.makedirs(target, exist_ok=True)
                for _ in chunks:
                    pass
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                pending = 0
                for chunk in chunks:
                    out.write(chunk)
                    pending += len(chunk)
                    if pending >= 8 * 1024 * 1024:
                        out.flush()
                        os.fsync(out.fileno())     # safely on disk before erasing
                        pending = 0
                        end = max(src.tell() - 4 * 1024 * 1024, 0) // 65536 * 65536
                        if end > freed:
                            ioctl(eraser, 0x980C8, ctypes.string_at(
                                (ctypes.c_longlong * 2)(freed, end), 16))
                            freed = end
                out.flush()
                os.fsync(out.fileno())
    os.remove(path)


SMALL = 1024 * 1024


def punch(f, start, end):
    ioctl(f, 0x980C8, ctypes.string_at((ctypes.c_longlong * 2)(start, end), 16))


def tar_entries(src, path):
    with tarfile.open(fileobj=src, mode="r|*") as t:
        for m in t:
            if m.isdir():
                yield m.name + "/", iter(())
            elif m.isreg():
                f = t.extractfile(m)
                yield m.name, iter(lambda: f.read(SMALL), b"")


def single_entries(src, path):
    low = path.lower()
    opener = ((lambda s: gzip.GzipFile(fileobj=s)) if low.endswith(".gz") else bz2.BZ2File if low.endswith(".bz2")
              else lzma.LZMAFile if low.endswith((".xz", ".lzma")) else zstd.ZstdFile)
    f = opener(src)
    yield os.path.splitext(os.path.basename(path))[0], iter(lambda: f.read(SMALL), b"")


def extract_stream(path, dest, password, status):
    """TAR (.gz .bz2 .xz .zst) and single compressed files: read front to back."""
    entries = tar_entries if re.search(r"\.(tar|tgz|tbz2?|txz|tzst)(\.\w+)?$", path, re.I) \
        else single_entries
    size = os.path.getsize(path)
    total = 0
    with open(path, "rb", buffering=0) as src:
        for _, chunks in entries(src, path):
            for c in chunks:
                total += len(c)
                status("Checking for damage (nothing is deleted yet)...", 100 * src.tell() / size)
    check_space(path, dest, total)

    root, freed = os.path.realpath(dest), 0
    with open(path, "rb", buffering=0) as src, open(path, "r+b", buffering=0) as eraser:
        ioctl(eraser, 0x900C4)
        for name, chunks in entries(src, path):
            target = os.path.realpath(os.path.join(root, name))
            if os.path.commonpath([root, target]) != root:
                raise RuntimeError("Unsafe file path inside the archive. Stopped.")
            if name.endswith("/"):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                pending = 0
                for chunk in chunks:
                    out.write(chunk)
                    pending += len(chunk)
                    if pending >= 8 * SMALL:
                        out.flush()
                        os.fsync(out.fileno())
                        pending = 0
                        end = max(src.tell() - 4 * SMALL, 0) // 65536 * 65536
                        if end > freed:
                            punch(eraser, freed, end)
                            freed = end
                        status("Extracting " + os.path.basename(name), 100 * src.tell() / size)
                out.flush()
                os.fsync(out.fileno())
    os.remove(path)


def no_7z(path, dest, password, status):
    raise RuntimeError("7z files can't be extracted while freeing space safely, because 7-Zip "
                       "reads them out of order. Extract this one to another drive. "
                       "Nothing was changed.")


def pick_engine(a):
    low = a.lower()
    if low.endswith(".zip"):
        return extract_zip
    if low.endswith(".rar"):
        return extract_rar
    if low.endswith(".7z"):
        return no_7z
    return extract_stream


BG, CARD, FIELD = "#120F24", "#1D1838", "#2A2450"
FG, MUTED, ACC, TEAL = "#EDEAFF", "#9A93C7", "#8B6CFF", "#5CF2D6"
MENU_EXTS = (".zip", ".rar", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".zst", ".lzma", ".txz", ".tbz2")
MENU_KEY = r"Software\Classes\SystemFileAssociations\%s\shell\VoidExtract"


def app_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def menu_installed():
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, MENU_KEY % ".zip"))
        return True
    except OSError:
        return False


def set_menu(on):
    import winreg
    if getattr(sys, "frozen", False):
        cmd, icon = f'"{sys.executable}" "%1"', sys.executable
    else:
        cmd = f'"{os.path.join(os.path.dirname(sys.executable), "pythonw.exe")}" ' \
              f'"{os.path.abspath(__file__)}" "%1"'
        icon = os.path.join(app_dir(), "voidextract.ico")
    for ext in MENU_EXTS:
        key = MENU_KEY % ext
        if on:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "Extract with VoidExtract")
                winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icon)
            winreg.SetValue(winreg.HKEY_CURRENT_USER, key + r"\command", winreg.REG_SZ, cmd)
        else:
            for k in (key + r"\command", key):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
                except OSError:
                    pass


def default_folder(archive):
    base = os.path.basename(archive)
    base = re.sub(r"(\.part\d+)?\.(tar\.\w+|\w+)$", "", base, flags=re.I)
    return os.path.join(os.path.dirname(archive), base)


FONT = "Segoe UI"


def f(size, bold=False):
    return (FONT, size, "bold") if bold else (FONT, size)


def load_fonts():
    for name in ("ChakraPetch-Regular.ttf", "ChakraPetch-Bold.ttf"):
        path = os.path.join(app_dir(), name)
        if os.path.isfile(path):
            ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)      # this program only


def rrect(c, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
           x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


class Card(tk.Canvas):
    def __init__(self, parent, fill=CARD, pad=18, r=20):
        super().__init__(parent, bg=BG, highlightthickness=0, height=10)
        self.fill, self.pad, self.r = fill, pad, r
        self.inner = tk.Frame(self, bg=fill)
        self.wid = self.create_window(pad, pad, window=self.inner, anchor="nw")
        self.bind("<Configure>", self.redraw)
        self.inner.bind("<Configure>", self.redraw)

    def redraw(self, _=None):
        w, h = self.winfo_width(), self.inner.winfo_reqheight() + 2 * self.pad
        if int(self["height"]) != h:
            self.config(height=h)
        self.delete("bg")
        rrect(self, 1, 1, w - 1, h - 1, self.r, fill=self.fill, outline="", tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self.wid, width=max(w - 2 * self.pad, 10))


class RoundButton(tk.Canvas):
    def __init__(self, parent, text, command, w, h, bg=ACC, fg="white", hover=TEAL,
                 outer=CARD, font=None, r=14):
        super().__init__(parent, width=w, height=h, bg=outer, highlightthickness=0, cursor="hand2")
        self.cmd, self.bg, self.hover, self.on = command, bg, hover, True
        self.shape = rrect(self, 1, 1, w - 1, h - 1, r, fill=bg, outline="")
        self.label = self.create_text(w / 2, h / 2, text=text, fill=fg, font=font or f(11, True))
        self.bind("<Enter>", lambda e: self.on and self.itemconfigure(self.shape, fill=self.hover))
        self.bind("<Leave>", lambda e: self.on and self.itemconfigure(self.shape, fill=self.bg))
        self.bind("<Button-1>", lambda e: self.on and self.cmd())

    def enable(self, on):
        self.on = on
        self.itemconfigure(self.shape, fill=self.bg if on else FIELD)
        self.config(cursor="hand2" if on else "arrow")


class RoundEntry(tk.Canvas):
    def __init__(self, parent, var, show="", outer=CARD):
        super().__init__(parent, height=40, bg=outer, highlightthickness=0)
        self.entry = tk.Entry(self, textvariable=var, bg=FIELD, fg=FG, insertbackground=FG,
                              relief="flat", font=f(11), show=show, bd=0)
        self.wid = self.create_window(14, 20, window=self.entry, anchor="w")
        self.bind("<Configure>", self.redraw)

    def redraw(self, _=None):
        w = self.winfo_width()
        self.delete("bg")
        rrect(self, 1, 1, w - 1, 39, 12, fill=FIELD, outline="", tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self.wid, width=max(w - 28, 10))


class RoundBar(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, height=14, bg=BG, highlightthickness=0)
        self.pct = 0
        self.bind("<Configure>", lambda e: self.set(self.pct))

    def set(self, pct):
        self.pct, w = pct, self.winfo_width()
        self.delete("all")
        rrect(self, 0, 0, w, 14, 7, fill=FIELD, outline="")
        if pct > 0:
            rrect(self, 0, 0, max(w * pct / 100, 14), 14, 7, fill=TEAL, outline="")


class DropZone(tk.Canvas):
    def __init__(self, parent, on_click, on_drop):
        super().__init__(parent, height=140, bg=BG, highlightthickness=0, cursor="hand2")
        self.hot = False
        self.title, self.sub = "Drop your archive here", "or click to browse"
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", lambda e: on_click())
        self.bind("<Enter>", lambda e: self.heat(True))
        self.bind("<Leave>", lambda e: self.heat(False))
        if DND:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", lambda e: on_drop(self.tk.splitlist(e.data)[0]))
            self.dnd_bind("<<DropEnter>>", lambda e: self.heat(True))
            self.dnd_bind("<<DropLeave>>", lambda e: self.heat(False))

    def heat(self, on):
        self.hot = on
        self.redraw()

    def show(self, title, sub):
        self.title, self.sub = title, sub
        self.redraw()

    def redraw(self):
        w = self.winfo_width()
        self.delete("all")
        rrect(self, 2, 2, w - 2, 138, 22, fill="#1A1535" if not self.hot else "#241E4A",
              outline=TEAL if self.hot else ACC, width=2, dash=(7, 5))
        cx = w / 2
        self.create_line(cx, 28, cx, 58, fill=TEAL, width=4, arrow="last", arrowshape=(12, 14, 6))
        self.create_text(cx, 82, text=self.title, fill=FG, font=f(14, True), width=w - 60)
        self.create_text(cx, 110, text=self.sub, fill=MUTED, font=f(10))


class App:
    def __init__(self, win, preset=""):
        self.win, self.q, self.busy = win, queue.Queue(), False
        win.title("VoidExtract")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        icon = os.path.join(app_dir(), "voidextract.ico")
        if os.path.isfile(icon):
            win.iconbitmap(icon)
        self.archive, self.dest, self.pw = tk.StringVar(), tk.StringVar(), tk.StringVar()

        head = tk.Canvas(win, width=616, height=96, bg=BG, highlightthickness=0)
        head.pack(padx=22, pady=(18, 4))
        head.create_oval(8, 12, 72, 76, outline=ACC, width=7)
        head.create_oval(26, 30, 54, 58, fill="black", outline="")
        head.create_line(40, 44, 70, 14, fill=TEAL, width=5, arrow="last")
        head.create_text(92, 36, text="VoidExtract", anchor="w", fill=FG, font=f(26, True))
        head.create_text(94, 70, anchor="w", fill=MUTED, font=f(10),
                         text="Extract huge archives without running out of space")

        self.zone = DropZone(win, self.pick_file, self.set_file)
        self.zone.pack(fill="x", padx=22, pady=(6, 10))

        card = Card(win)
        card.pack(fill="x", padx=22)
        box = card.inner
        tk.Label(box, text="Extract to", bg=CARD, fg=MUTED, font=f(9)).pack(anchor="w")
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", pady=(2, 10))
        RoundEntry(row, self.dest).pack(side="left", fill="x", expand=True)
        RoundButton(row, "Browse", self.pick_folder, 90, 40, bg=FIELD, hover=ACC,
                    font=f(10, True), r=12).pack(side="left", padx=(8, 0))
        tk.Label(box, text="Password (only if it has one)", bg=CARD, fg=MUTED,
                 font=f(9)).pack(anchor="w")
        RoundEntry(box, self.pw, show="*").pack(fill="x", pady=(2, 8))
        self.info = tk.Label(box, text="", bg=CARD, fg=TEAL, font=f(10, True))
        self.info.pack(anchor="w")
        self.dest.trace_add("write", lambda *_: self.refresh_info())

        self.start = RoundButton(win, "Extract and free space", self.run, 616, 50, outer=BG,
                                 font=f(14, True), r=18)
        self.start.pack(padx=22, pady=(14, 10))
        self.bar = RoundBar(win)
        self.bar.pack(fill="x", padx=22)
        self.msg = tk.Label(win, text="Choose a file to begin.", bg=BG, fg=FG, anchor="w",
                            justify="left", wraplength=600, font=f(10))
        self.msg.pack(fill="x", padx=22, pady=(8, 0))
        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=22, pady=(6, 16))
        tk.Label(foot, text="The original file is deleted as it is extracted.", bg=BG,
                 fg=MUTED, font=f(9)).pack(side="left")
        self.menu_btn = tk.Label(foot, text="", bg=BG, fg=ACC, cursor="hand2",
                                 font=(FONT, 9, "underline"))
        self.menu_btn.pack(side="right")
        self.menu_btn.bind("<Button-1>", lambda e: self.toggle_menu())
        self.refresh_menu_label()
        win.update_idletasks()
        self.style_window()
        if preset:
            self.set_file(preset)

    def style_window(self):
        try:                                   # Windows 11: round corners, dark title bar
            hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id())
            for attr, val in ((33, 2), (20, 1)):
                v = ctypes.c_int(val)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
        except Exception:
            pass

    def refresh_info(self):
        try:
            a, d = self.archive.get(), self.dest.get()
            size = sum(os.path.getsize(x) for x in rar_parts(a)) if re.search(
                r"\.part\d+\.rar$", a, re.I) else os.path.getsize(a)
            probe = d
            while probe and not os.path.exists(probe):
                probe = os.path.dirname(probe)
            free = shutil.disk_usage(probe or a).free
            self.info.config(text=f"Archive: {size / GB:.1f} GB     Free on that drive: {free / GB:.1f} GB")
        except Exception:
            self.info.config(text="")

    def set_file(self, p):
        if self.busy:
            return
        p = os.path.normpath(p)
        if not os.path.isfile(p):
            return messagebox.showinfo("VoidExtract", "Please choose a file, not a folder.")
        m = re.match(r"(.*\.part)0*(\d+)(\.rar)$", p, re.I)
        if m and m.group(2) != "1":                       # always start from part 1
            for first in (f"{m.group(1)}1{m.group(3)}", f"{m.group(1)}01{m.group(3)}",
                          f"{m.group(1)}001{m.group(3)}"):
                if os.path.isfile(first):
                    p = first
                    break
        self.archive.set(p)
        self.dest.set(default_folder(p))
        self.zone.show(os.path.basename(p), "click to choose a different file")
        self.msg.config(text="Ready when you are.")

    def pick_file(self):
        if p := filedialog.askopenfilename(filetypes=[("Archives", " ".join("*" + e for e in MENU_EXTS))]):
            self.set_file(p)

    def pick_folder(self):
        if p := filedialog.askdirectory():
            self.dest.set(os.path.normpath(p))

    def toggle_menu(self):
        try:
            on = not menu_installed()
            set_menu(on)
            self.refresh_menu_label()
            messagebox.showinfo("VoidExtract", "Added. Right-click an archive and choose "
                                "'Extract with VoidExtract' (on Windows 11: Show more options)."
                                if on else "Removed from the right-click menu.")
        except Exception as e:
            messagebox.showerror("VoidExtract", f"Could not change the menu: {e}")

    def refresh_menu_label(self):
        self.menu_btn.config(text="Remove from right-click menu" if menu_installed()
                             else "Add to right-click menu")

    def run(self):
        a, d, pw = self.archive.get(), self.dest.get(), self.pw.get()
        if not os.path.isfile(a) or not d:
            return messagebox.showinfo("VoidExtract", "Drop or choose a file first.")
        if not messagebox.askyesno("Please read", "The compressed file will be PERMANENTLY "
                "deleted while extracting.\n\nIf the power goes out or you stop halfway, you "
                "may need to download it again. Plug in your charger.\n\nContinue?"):
            return
        self.busy = True
        self.start.enable(False)

        def work():
            try:
                os.makedirs(d, exist_ok=True)
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)   # no sleep
                pick_engine(a)(a, d, pw, lambda t, p: self.q.put((t, p, False)))
                self.q.put(("Done! Your files are in " + d, 100, True))
            except Exception as e:
                self.q.put((f"Stopped: {e or type(e).__name__}", 0, True))
        threading.Thread(target=work, daemon=True).start()
        self.poll()

    def poll(self):
        while not self.q.empty():
            text, pct, finished = self.q.get()
            self.msg.config(text=text if finished else f"{pct:.0f}%   {text}")
            self.bar.set(pct)
            if finished:
                self.busy = False
                self.start.enable(True)
                self.zone.show("Drop your archive here", "or click to browse")
                self.archive.set("")
                self.info.config(text="")
                messagebox.showinfo("VoidExtract", text)
        if self.busy:
            self.win.after(200, self.poll)

    def close(self):
        if self.busy:
            messagebox.showwarning("Still working", "Please wait until extraction finishes.")
        else:
            self.win.destroy()


if __name__ == "__main__":
    load_fonts()
    root = TkinterDnD.Tk() if DND else tk.Tk()
    if "Chakra Petch" in tkfont.families(root):
        FONT = "Chakra Petch"
    App(root, sys.argv[1] if len(sys.argv) > 1 else "")
    root.mainloop()
