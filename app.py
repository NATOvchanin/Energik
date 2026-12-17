"""Окно Энергика: монитор на ковре. Запуск: pythonw app.py (или Energik.exe)."""
import ctypes, os, subprocess, sys, threading, time, urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
os.chdir(ROOT)
WIN = os.name == "nt"
NOWIN = 0x08000000 if WIN else 0
RUN = ROOT / "logs" / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
RUN.mkdir(parents=True, exist_ok=True)
chat_file = open(RUN / "beseda.txt", "w", encoding="utf-8", buffering=1)
load_file = open(RUN / "nagruzka.txt", "w", encoding="utf-8", buffering=1)

VOL_FILE = ROOT / "volume.txt"
SLIDER = (486, 800, 234)  # x, y, длина на макете 1920x1080
lines = deque(maxlen=60)
S = {"mode": "ЗАГРУЗКА", "muted": False, "quiet": False, "stop": False, "fun": False,
     "level": 0.0, "ram": 0, "cpu": 0, "vram": 0, "gpu": 0, "vtotal": 0, "volume": 1.0}
try:
    S["volume"] = min(1.5, max(0.0, float(VOL_FILE.read_text())))
except (OSError, ValueError):
    pass


class Tee:
    """Всё, что Энергик печатает, идёт и на экран, и в файл."""
    encoding = "utf-8"

    def __init__(self):
        self.buf = ""
        self.lock = threading.Lock()

    def write(self, s):
        with self.lock:
            self.buf += s.replace("\r", "\n")
            *done, self.buf = self.buf.split("\n")
            for line in filter(str.strip, done):
                chat_file.write(f"[{datetime.now():%H:%M:%S}] {line}\n")
                lines.append(line.strip())
                if "[ИНТЕРНЕТ]" in line or "[ЛЮБОПЫТСТВО]" in line:
                    S["mode"] = "В СЕТИ"
                if line.startswith("Энергик: Молчу. Сам"):
                    S["quiet"] = True
                if line.startswith("Энергик: Наконец-то. Теперь"):
                    S["quiet"] = False
        return len(s)

    def flush(self):
        pass

    def isatty(self):
        return False


sys.stdout = sys.stderr = Tee()


# ---------- Ollama ----------
def ollama_alive():
    try:
        urllib.request.urlopen("http://127.0.0.1:11434", timeout=1)
        return True
    except Exception:
        return False


def start_ollama():
    if ollama_alive():
        return None
    print("[ЗАПУСК] Поднимаю Ollama...")
    proc = subprocess.Popen(["ollama", "serve"], creationflags=NOWIN,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if ollama_alive():
            break
        time.sleep(0.5)
    return proc


# ---------- нагрузка ----------
def cpu_times():
    v = [ctypes.c_ulonglong() for _ in range(3)]
    ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, v))
    idle, kernel, user = (x.value for x in v)
    return idle, kernel + user


def ram_load():
    class M(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("x", ctypes.c_ulonglong * 7)]
    m = M()
    m.len = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.load


def monitor():
    peak = {"ram": 0, "cpu": 0, "vram": 0, "gpu": 0}
    total, n, prev = dict(peak), 0, None
    load_file.write("время;режим;ОЗУ %;CPU %;VRAM МБ;GPU %\n")
    while not S["stop"]:
        try:
            if WIN:
                S["ram"] = ram_load()
                now = cpu_times()
                if prev and now[1] > prev[1]:
                    S["cpu"] = round(100 * (1 - (now[0] - prev[0]) / (now[1] - prev[1])))
                prev = now
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, creationflags=NOWIN).stdout
            S["vram"], S["vtotal"], S["gpu"] = (int(x) for x in out.split(","))
        except Exception:
            pass
        n += 1
        for k in peak:
            peak[k] = max(peak[k], S[k])
            total[k] += S[k]
        load_file.write(f"{datetime.now():%H:%M:%S};{S['mode']};{S['ram']};{S['cpu']};{S['vram']};{S['gpu']}\n")
        load_file.flush()
        for _ in range(50):
            if S["stop"]:
                break
            time.sleep(0.1)
    if n:
        load_file.write("\nИТОГ (среднее / пик)\n" + "".join(
            f"{k}: {total[k] / n:.0f} / {peak[k]}\n" for k in peak))


# ---------- подключаемся к Энергику, не переписывая его ----------
def patch_and_run():
    try:
        server.append(start_ollama())
        print(f"[ЗАПУСК] Python: {sys.executable}")
        import main
        import ears
        import voice

        old_audio, old_listen, old_play = ears.Ears._on_audio, ears.Ears.listen, voice.Voice.play

        def on_audio(self, indata, *a):
            old_audio(self, indata * 0 if S["muted"] else indata, *a)

        def listen(self, idle_cb=None):
            def idle():
                if S["stop"]:
                    raise KeyboardInterrupt  # main.py сам сохранит память и выйдет
                return bool(idle_cb and idle_cb())
            S["mode"] = "СЛУШАЮ"
            if S["stop"]:
                raise KeyboardInterrupt
            text = old_listen(self, idle)
            S["mode"] = "ДУМАЮ"
            return text

        def play(self, audio):
            step = max(1, self.sr // 25)
            S["mode"] = "ГОВОРЮ"
            for i in range(0, len(audio), step):
                part = (audio[i:i + step] * S["volume"]).clip(-1, 1).astype(audio.dtype)
                S["level"] = float(abs(part).max())
                old_play(self, part)
            S["level"] = 0.0

        ears.Ears._on_audio, ears.Ears.listen, voice.Voice.play = on_audio, listen, play
        main.gpu_memory = lambda: f"{S['vram']} из {S['vtotal']} МБ"
        import chat
        chat.install(S)
        main.main()
        S["stop"] = True
    except BaseException as e:
        if not isinstance(e, KeyboardInterrupt):
            S["mode"] = "ОШИБКА"
            print(f"[ОШИБКА] {e}")
            if isinstance(e, ModuleNotFoundError):
                print("[ПОДСКАЗКА] Запусти build_exe.bat: он доставит библиотеки.")


server = []

# ---------- окно ----------
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame

if WIN:
    ctypes.windll.user32.SetProcessDPIAware()
pygame.init()
pygame.display.set_caption("Мистер Энергик")
window = pygame.display.set_mode((1280, 720), pygame.RESIZABLE)
info = pygame.display.Info()
window = pygame.display.set_mode((min(1600, info.current_w), min(900, info.current_h - 80)), pygame.RESIZABLE)
original = pygame.image.load("assets/monitor.png").convert()
GREEN, DIM, RED, SEL = (60, 255, 100), (20, 90, 40), (255, 70, 50), (20, 110, 55)
BUTTON = pygame.Rect(478, 838, 250, 38)
CHAT = pygame.Rect(760, 150, 708, 728)
wave = deque([0.0] * 60, maxlen=60)


class View:
    """Фон масштабируется плавно, а всё на экране рисуется сразу в пикселях окна: без мыла."""

    def __init__(self):
        self.size = None
        self.rows, self.top, self.row_h, self.cw = [], 0, 1, 1
        self.start = self.end = None  # выделение: (строка, символ)
        self.frozen = None            # снимок беседы, пока идёт выделение
        self.scroll = 0

    def fit(self, size):
        if size == self.size:
            return
        self.size = size
        self.s = min(size[0] / 1920, size[1] / 1080)
        w, h = int(1920 * self.s), int(1080 * self.s)
        self.ox, self.oy = (size[0] - w) // 2, (size[1] - h) // 2
        self.bg = pygame.transform.smoothscale(original, (w, h))
        k = max(1, int(18 * self.s / 8 + 0.25))  # шрифт только кратный 8 пикселям
        self.font = pygame.font.Font("assets/PressStart2P-Regular.ttf", 8 * k)
        self.cw, self.row_h = 8 * k, int(8 * k * 1.6)
        self.clear()

    def pt(self, x, y):
        return self.ox + round(x * self.s), self.oy + round(y * self.s)

    def rect(self, x, y, w, h):
        return pygame.Rect(*self.pt(x, y), round(w * self.s), round(h * self.s))

    def text(self, s, x, y, color=GREEN):
        window.blit(self.font.render(s, False, color), self.pt(x, y))

    def clear(self):
        self.start = self.end = self.frozen = None

    def cell(self, pos):
        x, y = self.pt(766, 155)
        row = max(0, min(len(self.rows) - 1, (pos[1] - y) // self.row_h + self.top))
        return row, max(0, round((pos[0] - x) / self.cw))

    def span(self):
        return sorted((self.start, self.end)) if self.start and self.end else None

    def selected(self):
        sel, out = self.span(), ""
        if not sel or sel[0] == sel[1]:
            return ""
        (r1, c1), (r2, c2) = sel
        for r in range(r1, r2 + 1):
            s, _, joined = self.rows[r]
            if r > r1:
                out += " " if joined else "\n"
            out += s[c1 if r == r1 else 0:c2 if r == r2 else len(s)]
        return out

    def wrap(self, line, width):
        out, cur = [], ""
        for word in line.split():
            while len(word) > width:
                if cur:
                    out.append(cur)
                    cur = ""
                out.append(word[:width])
                word = word[width:]
            new = f"{cur} {word}".strip()
            if len(new) > width:
                out.append(cur)
                cur = word
            else:
                cur = new
        return out + [cur] if cur else out


view = View()


def set_clipboard(s):
    """Буфер обмена Windows напрямую, без pygame.scrap."""
    from ctypes import wintypes as w
    u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    k.GlobalAlloc.argtypes, k.GlobalAlloc.restype = [w.UINT, ctypes.c_size_t], w.HGLOBAL
    k.GlobalLock.argtypes, k.GlobalLock.restype = [w.HGLOBAL], ctypes.c_void_p
    k.GlobalUnlock.argtypes = [w.HGLOBAL]
    u.OpenClipboard.argtypes = [w.HWND]
    u.SetClipboardData.argtypes, u.SetClipboardData.restype = [w.UINT, w.HANDLE], w.HANDLE
    data = ctypes.create_unicode_buffer(s.replace("\n", "\r\n"))
    handle = k.GlobalAlloc(0x0002, ctypes.sizeof(data))  # GMEM_MOVEABLE
    ctypes.memmove(k.GlobalLock(handle), data, ctypes.sizeof(data))
    k.GlobalUnlock(handle)
    if not u.OpenClipboard(pygame.display.get_wm_info()["window"]):
        raise OSError("буфер занят другой программой")
    try:
        u.EmptyClipboard()
        if not u.SetClipboardData(13, handle):  # CF_UNICODETEXT
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        u.CloseClipboard()


def copy(s):
    if not s:
        return
    try:
        set_clipboard(s)
        print(f"[КОПИРОВАНИЕ] скопировано символов: {len(s)}")
    except Exception as e:
        print(f"[КОПИРОВАНИЕ] не вышло: {e}")


def draw(frame):
    view.fit(window.get_size())
    window.fill((0, 0, 0))
    window.blit(view.bg, (view.ox, view.oy))
    line_w = max(1, round(2 * view.s))
    mode = "НЕ СЛЫШУ" if S["muted"] and S["mode"] == "СЛУШАЮ" else S["mode"]
    active = {mode} | ({"НЕ СЛЫШУ"} if S["muted"] else set()) | ({"ТИХИЙ"} if S["quiet"] else set()) | ({"РАЗВЛЕКАЮ"} if S["fun"] else set())
    names = ["ЗАГРУЗКА", "СЛУШАЮ", "ДУМАЮ", "В СЕТИ", "ГОВОРЮ", "ТИХИЙ", "РАЗВЛЕКАЮ", "НЕ СЛЫШУ", "ОШИБКА"]
    for i, name in enumerate(names):
        y, on = 158 + i * 34, name in active
        color = RED if on and name in ("НЕ СЛЫШУ", "ОШИБКА") else GREEN if on else DIM
        pygame.draw.rect(window, color, view.rect(482, y, 18, 18), 0 if on else line_w)
        view.text(name, 516, y, color)
    box = view.rect(478, 462, 250, 134)
    pygame.draw.rect(window, GREEN, box, line_w + 1)
    wave.append(S["level"])
    pts = [view.pt(484 + i * 4, 529 + (1 if (i + frame) % 2 else -1) * min(1, v) * 60)
           for i, v in enumerate(wave)]
    pygame.draw.lines(window, GREEN, False, pts, line_w)
    for i, (label, pct) in enumerate((("ОЗУ", S["ram"]), ("CPU", S["cpu"]), ("GPU", S["gpu"]),
                                      ("VRM", 100 * S["vram"] // max(1, S["vtotal"])))):
        y = 612 + i * 34
        view.text(label, 478, y)
        pygame.draw.rect(window, DIM, view.rect(548, y, 100, 18), line_w)
        pygame.draw.rect(window, GREEN, view.rect(548, y, pct, 18))
        view.text(f"{pct}%", 656, y)
    x, y, length = SLIDER
    view.text(f"ГРОМК. {round(S['volume'] * 100)}%", 478, 758)
    pygame.draw.rect(window, DIM, view.rect(x, y - 3, length, 6))
    pygame.draw.rect(window, GREEN, view.rect(x, y - 3, length * S["volume"] / 1.5, 6))
    pygame.draw.rect(window, GREEN, view.rect(x + length * S["volume"] / 1.5 - 8, y - 14, 16, 28))
    color = RED if S["muted"] else GREEN
    pygame.draw.rect(window, color, view.rect(*BUTTON), line_w + 1)
    view.text("F12 ГЛУХ" if S["muted"] else "F12 СЛЫШУ", 492, 848, color)
    pygame.draw.line(window, DIM, view.pt(748, 150), view.pt(748, 870), line_w)
    width = int(690 * view.s / view.cw)
    view.rows = []
    for line in (view.frozen if view.frozen is not None else list(lines)):
        c = GREEN if line.startswith(("Ты:", "Энергик:", "[YT]")) else DIM
        view.rows += [(r, c, n > 0) for n, r in enumerate(view.wrap(line, width))]
    count = max(1, int(710 * view.s) // view.row_h)
    view.scroll = max(0, min(view.scroll, len(view.rows) - count))
    view.top = max(0, len(view.rows) - count - view.scroll)
    sel = view.span()
    x, y = view.pt(766, 155)
    for i, (row, c, _) in enumerate(view.rows[view.top:view.top + count]):
        r = view.top + i
        if sel and sel[0][0] <= r <= sel[1][0]:
            a = sel[0][1] if r == sel[0][0] else 0
            b = min(sel[1][1], len(row)) if r == sel[1][0] else len(row)
            if b > a:
                pygame.draw.rect(window, SEL, (x + a * view.cw, y + i * view.row_h - 2,
                                               (b - a) * view.cw, view.cw + 4))
        window.blit(view.font.render(row, False, c), (x, y + i * view.row_h))


def set_volume(pos):
    x, _, length = SLIDER
    left, width = view.pt(x, 0)[0], length * view.s
    S["volume"] = round(min(1.0, max(0.0, (pos[0] - left) / width)) * 1.5, 2)


def run():
    global window
    worker = threading.Thread(target=patch_and_run, daemon=True)
    stats = threading.Thread(target=monitor, daemon=True)
    worker.start()
    stats.start()
    sliding = False
    clock, frame, was_down, closing, drag = pygame.time.Clock(), 0, False, 0.0, False
    while True:
        toggle = False
        for e in pygame.event.get():
            if e.type == pygame.QUIT and not closing:
                closing, S["stop"] = time.time(), True
                print("[ВЫХОД] Сохраняю память, подожди...")
            elif e.type == pygame.KEYDOWN:
                ctrl = e.mod & pygame.KMOD_CTRL
                if e.key == pygame.K_F12 and not WIN:
                    toggle = True
                elif ctrl and e.scancode in (pygame.KSCAN_C, pygame.KSCAN_INSERT):
                    copy(view.selected())
                elif ctrl and e.scancode == pygame.KSCAN_A:
                    copy("\n".join(lines))  # вся беседа на экране разом
                elif e.key == pygame.K_ESCAPE:
                    view.clear()
            elif e.type == pygame.MOUSEWHEEL:
                view.scroll += e.y * 3
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                if view.rect(470, 780, 266, 40).collidepoint(e.pos):
                    sliding = True
                    set_volume(e.pos)
                elif view.rect(*BUTTON).collidepoint(e.pos):
                    toggle = True
                elif view.rect(*CHAT).collidepoint(e.pos) and view.rows:
                    view.frozen = view.frozen if view.frozen is not None else list(lines)
                    view.start = view.end = view.cell(e.pos)
                    drag = True
                else:
                    view.clear()
            elif e.type == pygame.MOUSEMOTION and sliding:
                set_volume(e.pos)
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 1 and sliding:
                sliding = False
                VOL_FILE.write_text(f"{S['volume']:.2f}")
            elif e.type == pygame.MOUSEMOTION and drag and view.start:
                view.end = view.cell(e.pos)
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 1 and drag:
                drag = False
                if view.start == view.end:
                    view.clear()
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 3:
                copy(view.selected())
                view.clear()
        if WIN:  # F12 ловится, даже когда активна игра или OBS
            down = bool(ctypes.windll.user32.GetAsyncKeyState(0x7B) & 0x8000)
            toggle |= down and not was_down
            was_down = down
            f10 = bool(ctypes.windll.user32.GetAsyncKeyState(0x79) & 0x8000)
            if f10 and not S.get("f10"):
                S["fun"] = not S["fun"]
                print("[ЧАТ] развлекаю" if S["fun"] else "[ЧАТ] развлечение выключено")
            S["f10"] = f10
            # F11: выход, как голосовое «стоп» (память и логи сохраняются)
            if ctypes.windll.user32.GetAsyncKeyState(0x7A) & 0x8000 and not closing:
                closing, S["stop"] = time.time(), True
                print("[ВЫХОД] F11: сохраняю память, подожди...")
        if toggle:
            S["muted"] = not S["muted"]
            print("[МИКРОФОН] выключен" if S["muted"] else "[МИКРОФОН] включён")
        if S["stop"] and not closing:
            closing = time.time()
        if closing and (not worker.is_alive() or time.time() - closing > 40):
            break
        window = pygame.display.get_surface()
        draw(frame)
        pygame.display.flip()
        frame += 1
        clock.tick(25)
    S["stop"] = True
    stats.join(8)
    if server and server[0]:
        server[0].terminate()  # гасим только ту Ollama, что запустили сами
    pygame.quit()


if __name__ == "__main__":
    run()
