import io
import json
import random
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
random.seed()

as_json = "--json" in sys.argv
nums = [a for a in sys.argv[1:] if a != "--json"]
n = int(nums[0]) if nums else 1

draws = []
for _ in range(n):
    cup1 = random.choice(["Yin", "Yang"])
    cup2 = random.choice(["Yin", "Yang"])
    if cup1 != cup2:
        result, code, label = "HOLY CUP (Yes/Confirmed)", "HOLY_CUP", "圣杯"
    elif cup1 == "Yang":
        result, code, label = "LAUGHING CUP (Reserved)", "LAUGHING_CUP", "笑杯"
    else:
        result, code, label = "YIN CUP (No/Deviation)", "YIN_CUP", "阴杯"
    draws.append({"cups": f"{cup1}/{cup2}", "result": result, "code": code, "label": label})

if as_json:
    print(json.dumps({"draws": draws}, ensure_ascii=False))
else:
    for i, draw in enumerate(draws):
        prefix = f"#{i + 1}: " if n > 1 else ""
        print(f"{prefix}{draw['cups']} -- {draw['result']}")
