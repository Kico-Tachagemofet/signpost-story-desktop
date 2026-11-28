# dice.py — D&D 骰子（真随机·数值层）
# ─────────────────────────────────────────────────────────────
# 引擎唯一的 RNG 源：dnd5e.py `import dice` 用 roll()。
# 真随机源: random.SystemRandom (os.urandom)，非伪随机种子。
# 2026-07-15 vendor 进仓（原在仓库外共享脚本目录，公开克隆会断 import——发布地基修复）。
#
# 用法:
#   python dice.py d20                 → 单骰
#   python dice.py 2d6+1               → 多骰带修正
#   python dice.py d20 2d8 d100        → 一次多组
#   python dice.py 1d10 --mult 0.5     → 乘倍率, 出 scaled 值
#   python dice.py d8 --json           → JSON 输出
# ─────────────────────────────────────────────────────────────

import sys, json, re, math

try:                                   # Windows 控制台默认 GBK, emoji/中文会崩——强制 utf-8
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_rng = __import__("random").SystemRandom()
_SPEC = re.compile(r"^\s*(\d*)\s*[dD]\s*(\d+)\s*([+-]\s*\d+)?\s*$")


def roll(notation):
    m = _SPEC.match(notation)
    if not m:
        raise ValueError(f"看不懂的骰子写法: {notation!r} (要 d20 / 2d6 / d10+3 这种)")
    n = int(m.group(1) or 1)
    faces = int(m.group(2))
    mod = int((m.group(3) or "0").replace(" ", ""))
    if n < 1 or n > 100 or faces < 2 or faces > 1000:
        raise ValueError(f"骰子范围越界: {notation!r}")
    rolls = [_rng.randint(1, faces) for _ in range(n)]
    return {"notation": notation.strip(), "rolls": rolls, "modifier": mod,
            "total": sum(rolls) + mod}


def main():
    args = sys.argv[1:]
    as_json = "--json" in args
    mult = None
    if "--mult" in args:
        i = args.index("--mult")
        mult = float(args[i + 1])
        del args[i:i + 2]
    specs = [a for a in args if a != "--json"]
    if not specs:
        specs = ["d20"]

    out = []
    for s in specs:
        r = roll(s)
        if mult is not None:
            r["mult"] = mult
            r["scaled"] = math.floor(r["total"] * mult)
        out.append(r)

    if as_json:
        print(json.dumps({"draws": out}, ensure_ascii=False))
    else:
        for r in out:
            line = f"🎲 {r['notation']}: {r['rolls']}"
            if r["modifier"]:
                line += f" {'+' if r['modifier'] >= 0 else ''}{r['modifier']}"
            line += f" = {r['total']}"
            if "scaled" in r:
                line += f"  ×{r['mult']} → {r['scaled']}"
            print(line)


if __name__ == "__main__":
    main()
