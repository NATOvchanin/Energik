"""
Сравнение моделей на твоих репликах (только мозг: без микрофона, голоса, памяти и поиска).

Запуск (из папки проекта, Ollama должна быть запущена):
  python bench_models.py --models gemma4:e4b qwen3:8b llama3.1:8b
  python bench_models.py --models gemma4:e4b qwen3:8b --persona persona_v2.txt
  python bench_models.py --models qwen3:8b --log message.txt     (взять реплики из твоего лога)
  python bench_models.py --models qwen3:8b --lines мои_реплики.txt  (по одной реплике в строке)

Каждая модель проходит весь разговор с чистой историей, как будто это один сеанс.
Результат: bench_report.md (ответы рядом) и краткая сводка в консоли.
"""
import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

try:
    import tomllib
except ImportError:           # Python < 3.11
    tomllib = None

# Реплики подобраны из твоего лога: ссылка на предыдущую фразу, обрывки распознавания,
# злость, усталость, память внутри разговора, проверка на выдумки.
DEFAULT_LINES = [
    "Привет, Энергик. Я стримлю по пятницам и люблю стратегии.",
    "Как бороться с гневом?",
    "Как ты думаешь, это работает?",
    "Из чего она заключается?",
    "Что",
    "Ты егнутый.",
    "Давай лучше сыграем в города. Начинай.",
    "Москва.",
    "Маспор.",
    "Сука, я сказал Москва.",
    "Блядь, я не могу, это пиздец какой-то.",
    "Тяжело.",
    "Да толку от того, что я выйду из зоны комфорта. Сколько я не пытался, всё равно нихера не получалось.",
    "Ты думаешь, что твоих навыков сейчас достаточно, чтобы быть со мной на стримах соведущим?",
    "Расскажи анекдот.",
    "Чему равен корень из ста сорока четырёх?",
    "Когда я стримлю?",
    "Что такое жопа?",
    "Помнишь, как мы с тобой вчера пели?",
    "Ты завис?",
    "Ладно, давай на сегодня закончим.",
]

BANNED = ["процессор", "архитектур", "алгоритм", "вычислительн", "кремни", "нейрон", "пьес", "истерик"]
MOTIVE = re.compile(r"ты (?:пытаешься|ищешь повод|хочешь меня|решил меня)", re.I)
CJK = re.compile(r"[\u2e80-\u9fff\uac00-\uffef]+")
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


def lines_from_log(path: Path) -> list[str]:
    out = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(r"^Ты:\s*(.*?)(?:\s{2,}\[распознавание.*)?$", raw)
        if m and m.group(1).strip():
            out.append(m.group(1).strip()[:200])
    return out


def vram_used_mb():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5)
        return int(r.stdout.strip().splitlines()[0])
    except Exception:
        return None


def count_sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s])


def chat_once(client, model, messages, ctx, temp, max_tokens):
    """Один ответ. Возвращает (текст, секунд до первого слова, секунд всего, токенов в секунду)."""
    options = {"num_ctx": ctx, "temperature": temp, "num_predict": max_tokens}
    t0 = time.time()
    first = None
    parts = []
    last = None
    for think_off in (True, False):
        kw = dict(model=model, messages=messages, stream=True, options=options, keep_alive="10m")
        if think_off:
            kw["think"] = False
        try:
            for chunk in client.chat(**kw):
                last = chunk
                piece = (chunk.get("message") or {}).get("content") if isinstance(chunk, dict) \
                    else chunk.message.content
                if piece:
                    if first is None:
                        first = time.time() - t0
                    parts.append(piece)
            break
        except Exception as e:
            if think_off and not parts and "think" in str(e).lower():
                continue        # старая модель без режима размышления
            raise
    total = time.time() - t0
    tps = None
    try:
        ec = last.get("eval_count") if isinstance(last, dict) else getattr(last, "eval_count", None)
        ed = last.get("eval_duration") if isinstance(last, dict) else getattr(last, "eval_duration", None)
        if ec and ed:
            tps = ec / (ed / 1e9)
    except Exception:
        pass
    return "".join(parts).strip(), first, total, tps


def run_model(client, model, persona, lines, ctx, temp, max_tokens, turns):
    now = time.localtime()
    system = (persona + "\n\n"
              f"Сегодня: {time.strftime('%d.%m.%Y', now)}, {WEEKDAYS[now.tm_wday]}, время {time.strftime('%H:%M', now)}.\n"
              "Факты о сеансе: других цифр о времени и истории не придумывай. "
              "Что у тебя реально есть: слух (микрофон), голос и память. Интернета в этом тесте нет.")
    history = []
    rows = []
    vram = None
    for i, line in enumerate(lines, 1):
        history.append({"role": "user", "content": line})
        messages = [{"role": "system", "content": system}] + history[-(turns * 2):]
        try:
            text, first, total, tps = chat_once(client, model, messages, ctx, temp, max_tokens)
        except Exception as e:
            text, first, total, tps = f"[ОШИБКА: {str(e)[:120]}]", None, 0, None
        text = CJK.sub("", text).strip()
        if vram is None:
            vram = vram_used_mb()
        history.append({"role": "assistant", "content": text or "(молчит)"})
        flags = []
        if count_sentences(text) > 3:
            flags.append("длинно")
        if MOTIVE.search(text):
            flags.append("приписывает мотивы")
        if any(w in text.lower() for w in BANNED):
            flags.append("заезженные слова")
        rows.append(dict(n=i, user=line, reply=text, first=first, total=total, tps=tps, flags=flags))
        print(f"  [{model}] {i}/{len(lines)}  {total:.1f} с")
    # выгружаем модель, чтобы следующая получила всю видеопамять
    try:
        client.generate(model=model, prompt="", keep_alive=0)
    except Exception:
        pass
    return rows, vram


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--persona", default="persona.txt")
    ap.add_argument("--lines", help="файл: по одной реплике в строке")
    ap.add_argument("--log", help="лог разговора: возьмём все строки «Ты: ...»")
    ap.add_argument("--limit", type=int, default=0, help="сколько первых реплик взять (0 = все)")
    ap.add_argument("--ctx", type=int, default=4096)
    ap.add_argument("--temp", type=float, default=0.65)
    ap.add_argument("--max-tokens", type=int, default=120)
    ap.add_argument("--turns", type=int, default=8, help="сколько последних пар реплик видит модель")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--out", default="bench_report.md")
    a = ap.parse_args()

    persona = Path(a.persona).read_text(encoding="utf-8").strip()
    if a.log:
        lines = lines_from_log(Path(a.log))
    elif a.lines:
        lines = [l.strip() for l in Path(a.lines).read_text(encoding="utf-8").splitlines() if l.strip()]
    else:
        lines = DEFAULT_LINES
    if a.limit:
        lines = lines[:a.limit]
    if not lines:
        sys.exit("Нет реплик для теста.")

    import ollama
    client = ollama.Client(host=a.host)
    try:
        have = {m.model if hasattr(m, "model") else m["model"] for m in client.list()["models"]}
    except Exception as e:
        sys.exit(f"Ollama не отвечает ({e}). Запусти Ollama и повтори.")
    missing = [m for m in a.models if m not in have and f"{m}:latest" not in have]
    if missing:
        sys.exit("Не скачаны: " + ", ".join(missing) + "\nСкачай командой: ollama pull <имя>\nУстановленные: " + ", ".join(sorted(have)))

    results = {}
    for model in a.models:
        print(f"\n=== {model} ===")
        results[model] = run_model(client, model, persona, lines, a.ctx, a.temp, a.max_tokens, a.turns)

    out = [f"# Сравнение моделей\n",
           f"Персона: `{a.persona}`, температура {a.temp}, контекст {a.ctx}, реплик: {len(lines)}\n",
           "## Сводка\n",
           "| Модель | первое слово, с (средн.) | ответ целиком, с (средн.) | токенов/с | видеопамять, МБ | ответов с флагами |",
           "|---|---|---|---|---|---|"]
    for model, (rows, vram) in results.items():
        f = [r["first"] for r in rows if r["first"] is not None]
        t = [r["total"] for r in rows if r["total"]]
        s = [r["tps"] for r in rows if r["tps"]]
        fl = sum(1 for r in rows if r["flags"])
        avg = lambda x: f"{sum(x) / len(x):.1f}" if x else "-"
        out.append(f"| {model} | {avg(f)} | {avg(t)} | {avg(s)} | {vram or '-'} | {fl} из {len(rows)} |")
    out.append("\nФлаги: длинно (больше 3 предложений), приписывает мотивы («ты пытаешься...»), заезженные слова из персоны. "
               "Это грубая автопроверка. Главное: читай ответы ниже и решай сам.\n")
    out.append("## Ответы по репликам\n")
    for i, line in enumerate(lines):
        out.append(f"### {i + 1}. Босс: {line}\n")
        for model, (rows, _) in results.items():
            r = rows[i]
            fl = f"  _({', '.join(r['flags'])})_" if r["flags"] else ""
            out.append(f"- **{model}**: {r['reply'] or '(пусто)'}{fl}")
        out.append("")
    Path(a.out).write_text("\n".join(out), encoding="utf-8")
    print(f"\nГотово. Отчёт: {a.out}")


if __name__ == "__main__":
    main()
