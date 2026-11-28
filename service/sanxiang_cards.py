"""In-process oracle draw primitives for M5 World Omen and Sandbox Emergence."""
from __future__ import annotations

from copy import deepcopy
import secrets

from . import spirit_tools

# 81 张三相牌数据：(牌号, 牌名, 英文名, 集, 相位, 九星, 关键词)
CARDS = [
    (1, "菩提", "Bodhi", "空集", "空空空", "月亮", "觉悟、觉醒；心流、直觉力；认知提升；清晰明了"),
    (2, "哲思", "Sophia", "空集", "空灰空", "水星", "观察；哲学思辨；沉思；推导；琢磨、反复推敲"),
    (3, "领悟", "Comprehension", "空集", "空满空", "木星", "融会贯通；理解本质；深层理解"),
    (4, "求索", "Quest", "空集", "空空灰", "冥王星", "探索；寻觅；追寻未知；好奇心"),
    (5, "迷途", "Bewilderment", "空集", "空灰灰", "太阳", "困惑；迷失方向；信息过载"),
    (6, "回溯", "Retrospect", "空集", "空满灰", "金星", "回顾；反思；追溯根源"),
    (7, "瓶颈", "Bottleneck", "空集", "空空满", "土星", "停滞；受限；思维阻塞"),
    (8, "犬儒", "Cynicism", "空集", "空灰满", "火星", "对一切都失望以后的提前否定和返璞归真"),
    (9, "泯灭", "Extinction", "空集", "空满满", "地球", "消亡；遗忘；认知封闭"),
    (10, "正见", "Samyag-dṛṣṭi", "空集", "灰空空", "月亮", "内化；融会贯通；理解；求真；体验、体悟"),
    (11, "指引", "Beacon", "空集", "灰灰空", "水星", "明灯；引导、引路；希望出现、曙光；点醒"),
    (12, "顿悟", "Epiphany", "空集", "灰满空", "木星", "灵光一现、醍醐灌顶；破解迷思；巧合；隐性联结"),
    (13, "隐现", "Gleam", "空集", "灰空灰", "冥王星", "若隐若现；一瞥、恍见；瞬间；触动；窥见"),
    (14, "不明", "Unclear", "空集", "灰灰灰", "太阳", "不清楚、不明朗；混乱、模糊；迷糊"),
    (15, "萦扰", "Entangle", "空集", "灰满灰", "金星", "内耗、迷茫；情绪低潮；灵感枯竭；困扰"),
    (16, "闪念", "Flash of thought", "空集", "灰空满", "土星", "瞬时、一闪即逝、稍纵即逝；瞬时遗忘；落空；电光石火"),
    (17, "放弃", "Forfeit", "空集", "灰灰满", "火星", "中止；终结；自暴自弃；罢休、止步；清除"),
    (18, "回避", "Avoidance", "空集", "灰满满", "地球", "退却、知难而退；厌倦思考；自我设限；望而却步"),
    (19, "启示", "Revelation", "空集", "满空空", "月亮", "启发、洞见；受到感召、神启；思维跃迁"),
    (20, "转念", "Shift", "空集", "满灰空", "水星", "祛魅；思维觉醒；思辨；认知重塑；意识转向"),
    (21, "惊觉", "Awakening", "空集", "满满空", "木星", "转变；顿悟；破局；开窍、开智；恍然大悟"),
    (22, "萌发", "Germination", "空集", "满空灰", "冥王星", "启蒙；萌芽；觉醒；认知重构；新奇"),
    (23, "认知失调", "Cognitive dissonance", "空集", "满灰灰", "太阳", "信念动摇、信念崩解；矛盾；纠结、两难"),
    (24, "发觉", "Realization", "空集", "满满灰", "金星", "动摇；起疑；新念初起；初步察觉；重新开始"),
    (25, "局限", "Limitation", "空集", "满空满", "土星", "屏障；限制；桎梏；瓶颈；困扰；卡顿"),
    (26, "未竟", "Unfinished", "空集", "满灰满", "火星", "遗憾；未及、未完成；浅尝辄止；犹豫不决"),
    (27, "无明", "Avidya", "空集", "满满满", "地球", "误识、误解；坐井观天；信息茧房；盲目"),
    (28, "法执", "Attachment to dharma", "灰集", "空空空", "月亮", "追问、追根究底；执念、执取心；迷信"),
    (29, "推演", "Deduction", "灰集", "空灰空", "水星", "演绎；统筹规划；推理；设想；预判"),
    (30, "钻研", "Study", "灰集", "空满空", "木星", "学习过程；研究；推导；探讨；分析；深挖"),
    (31, "出离", "Detachment", "灰集", "空空灰", "冥王星", "停止执着；释怀、释然；挂离、祛魅；课题分离"),
    (32, "无为", "Wu Wei", "灰集", "空灰灰", "太阳", "不干预；顺势而为；无为而治"),
    (33, "新锐", "Avant-garde", "灰集", "空满灰", "金星", "灵活性；去中心化；创新；前卫；反传统叙事"),
    (34, "偏见", "Bias", "灰集", "空空满", "土星", "以偏概全；断章取义；误判；片面"),
    (35, "先验", "A priori", "灰集", "空灰满", "火星", "先入为主；预判；潜移默化；原型；本能"),
    (36, "卫道", "Orthodoxy", "灰集", "空满满", "地球", "路径依赖；因循守旧；墨守成规；捍卫"),
    (37, "偏执", "Obsession", "灰集", "灰空空", "月亮", "痴迷；固执、执拗；执念；躁动；走火入魔"),
    (38, "聚焦", "Focus", "灰集", "灰灰空", "水星", "集中、专注；提炼、选择性注意；裁剪"),
    (39, "转达", "Relay", "灰集", "灰满空", "木星", "接收；象征；感应；表达；转述、转译"),
    (40, "无我", "Anatta", "灰集", "灰空灰", "冥王星", "非我；去标签化；身份流动；随机应变"),
    (41, "万象", "All dharmas", "灰集", "灰灰灰", "太阳", "不定式；顺其自然；随遇而安；多变；瞬息万变"),
    (42, "出新", "Innovation", "灰集", "灰满灰", "金星", "求新；无定法；重新定义；通达；推陈出新"),
    (43, "共识", "Consensus", "灰集", "灰空满", "土星", "探讨、讨论、辩论；整合；沟通；思辨"),
    (44, "节律", "Rhythm", "灰集", "灰灰满", "火星", "规律、节奏；周期性；汇聚、整合、总结"),
    (45, "业力", "Karma", "灰集", "灰满满", "地球", "认知惯性；习惯；路径依赖"),
    (46, "着相", "Attachment to form", "灰集", "满空空", "月亮", "执相；轻率总结；幻象、幻觉；自我投射"),
    (47, "关注", "Attention", "灰集", "满灰空", "水星", "注意、注视、凝视；在意、重视；观察"),
    (48, "比较", "Comparison", "灰集", "满满空", "木星", "斟酌、考虑；权衡利弊；抉择、评估"),
    (49, "离相", "Beyond form", "灰集", "满空灰", "冥王星", "突破；破相；守破离；觉醒；超脱"),
    (50, "多元", "Pluralism", "灰集", "满灰灰", "太阳", "求同存异；多样化；发散；并存"),
    (51, "革新", "Reform", "灰集", "满满灰", "金星", "破执；认知扩展；破除定式；突破；创新"),
    (52, "苛求", "Perfectionism", "灰集", "满空满", "土星", "挑剔；完美主义；严苛、严谨；高标准"),
    (53, "范式转移", "Paradigm shift", "灰集", "满灰满", "火星", "典范转移；认知跃迁、认知重构；新潮流"),
    (54, "排异", "Exclusion", "灰集", "满满满", "地球", "排斥；惩罚；孤立；否定；审判；边缘化"),
    (55, "虚无", "Nothingness", "满集", "空空空", "月亮", "空虚；缺失；物质匮乏；欲求不满"),
    (56, "困局", "Deadlock", "满集", "空灰空", "水星", "翻身未果；无用功；徒劳；进退两难"),
    (57, "轮回", "Samsara", "满集", "空满空", "木星", "大起大落；反复、重蹈覆辙；回归旧道"),
    (58, "挣扎", "Struggle", "满集", "空空灰", "冥王星", "等待转机；孤注一掷；争取；不服输"),
    (59, "陷阱", "Trap", "满集", "空灰灰", "太阳", "网套；僵局；骗局；困顿；循环"),
    (60, "失衡", "Imbalance", "满集", "空满灰", "金星", "动摇；根基不稳；轻率决策；虚假的繁荣"),
    (61, "甘霖", "Relief", "满集", "空空满", "土星", "及时雨；意外收获；否极泰来；绝处逢生"),
    (62, "积累", "Accumulation", "满集", "空灰满", "火星", "循序渐进；积少成多；延迟满足；储蓄"),
    (63, "银弹", "Silver bullet", "满集", "空满满", "地球", "关键点；偶然发现；破解、解救；神来之笔"),
    (64, "无力", "Powerless", "满集", "灰空空", "月亮", "欲振乏力、有心无力；无能为力；筋疲力尽"),
    (65, "错过", "Miss", "满集", "灰灰空", "水星", "求而不得；欲求不满；事与愿违"),
    (66, "失控", "Out of control", "满集", "灰满空", "木星", "前功尽弃；杀鸡取卵；资源过载"),
    (67, "徒劳", "In vain", "满集", "灰空灰", "冥王星", "徒劳无功；屡败屡战；白费力气"),
    (68, "无常", "Impermanence", "满集", "灰灰灰", "太阳", "动态随机性；混沌、无序；前途未卜"),
    (69, "维系", "Sustain", "满集", "灰满灰", "金星", "维持、保持、维护；流变"),
    (70, "峰回路转", "Turnaround", "满集", "灰空满", "土星", "转机；触底反弹；意外之喜；失而复得"),
    (71, "寻获", "Found", "满集", "灰满空", "木星", "获得；如愿以偿；找到、寻得；显化"),
    (72, "万利", "Huge profit", "满集", "灰满满", "地球", "一本万利、一劳永逸；价值延续；水到渠成"),
    (73, "遗忘", "Forgotten", "满集", "满空空", "月亮", "失落；繁华落尽；败落、没落；被忽视；凋零"),
    (74, "沉沦", "Decline", "满集", "满灰空", "水星", "沦陷、式微；迟暮；由盛转衰；活在当下"),
    (75, "微瑕", "Flaw", "满集", "满满空", "木星", "疏漏；瑕玷；美中不足；减损；自然损耗"),
    (76, "不屈", "Revive", "满集", "满空灰", "冥王星", "争取；重振旗鼓；振作；重建"),
    (77, "隐忧", "Latent worry", "满集", "满灰灰", "太阳", "隐患；居安思危；担忧；动摇；未雨绸缪"),
    (78, "节律", "Natural rhythm", "满集", "满满空", "木星", "节律、规律；顺应自然；按部就班"),
    (79, "复苏", "Recordarse", "满集", "满空满", "土星", "恢复；失而复得；破镜重圆；东山再起"),
    (80, "安定", "Settle", "满集", "满灰满", "火星", "势在必得；内在秩序；心不随境动"),
    (81, "归藏", "Treasure basin", "满集", "满满满", "地球", "蓄能；保留、保护；持久、稳定；增值"),
]

PHASE_SYMBOLS = {"空": "◯", "灰": "◍", "满": "●"}

LENORMAND_CARDS = [
    (1, "1-Rider", "骑手"), (2, "2-Clover", "三叶草"), (3, "3-Ship", "船"), (4, "4-House", "房子"),
    (5, "5-Tree", "树"), (6, "6-Clouds", "云"), (7, "7-Snake", "蛇"), (8, "8-Coffin", "棺材"),
    (9, "9-Bouquet", "花束"), (10, "10-Scythe", "镰刀"), (11, "11-Whip", "鞭子"), (12, "12-Birds", "鸟"),
    (13, "13-Child", "小孩"), (14, "14-Fox", "狐狸"), (15, "15-Bear", "熊"), (16, "16-Stars", "星星"),
    (17, "17-Stork", "鹳"), (18, "18-Dog", "狗"), (19, "19-Tower", "塔"), (20, "20-Garden", "花园"),
    (21, "21-Mountain", "山"), (22, "22-Crossroads", "十字路口"), (23, "23-Mice", "老鼠"),
    (24, "24-Heart", "心"), (25, "25-Ring", "戒指"), (26, "26-Book", "书"), (27, "27-Letter", "信"),
    (28, "28-Gentleman", "男人"), (29, "29-Lady", "女人"), (30, "30-Lily", "百合"), (31, "31-Sun", "太阳"),
    (32, "32-Moon", "月亮"), (33, "33-Key", "钥匙"), (34, "34-Fish", "鱼"), (35, "35-Anchor", "锚"),
    (36, "36-Cross", "十字架"),
]

JI_TO_TYPE = {
    "满集": "战斗",
    "灰集": "选择",
    "空集": "信息",
}

JIAO_TABLE = {
    "HOLY_CUP": {"code": "HOLY_CUP", "label": "圣杯", "verdict": "圣杯成功", "attitude": "友好", "mult": 1.0},
    "LAUGHING_CUP": {"code": "LAUGHING_CUP", "label": "笑杯", "verdict": "笑杯部分（有保留）", "attitude": "中立", "mult": 0.5},
    "YIN_CUP": {"code": "YIN_CUP", "label": "阴杯", "verdict": "阴杯失败", "attitude": "敌意", "mult": 0.0},
}

_DEFAULT_RNG = secrets.SystemRandom()


def format_phases(phases_str):
    return " ".join(PHASE_SYMBOLS.get(ch, ch) for ch in str(phases_str or ""))


def draw_sanxiang(count=1, rng=None):
    picker = rng or _DEFAULT_RNG
    n = max(1, min(int(count or 1), len(CARDS)))
    drawn = picker.sample(CARDS, n)
    return [
        {
            "num": c[0],
            "name": c[1],
            "name_en": c[2],
            "ji": c[3],
            "phases": c[4],
            "phase_symbols": format_phases(c[4]),
            "star": c[5],
            "keywords": c[6],
        }
        for c in drawn
    ]


def draw_lenormand(count=1, rng=None):
    picker = rng or _DEFAULT_RNG
    n = max(1, min(int(count or 1), len(LENORMAND_CARDS)))
    drawn = picker.sample(LENORMAND_CARDS, n)
    return [
        {"num": num, "en": en, "cn": cn, "label": f"{en} {cn}"}
        for num, en, cn in drawn
    ]


def draw_jiaobei(rng=None):
    picker = rng or _DEFAULT_RNG
    cup1 = picker.choice(["Yin", "Yang"])
    cup2 = picker.choice(["Yin", "Yang"])
    if cup1 != cup2:
        code = "HOLY_CUP"
    elif cup1 == "Yang":
        code = "LAUGHING_CUP"
    else:
        code = "YIN_CUP"
    row = dict(JIAO_TABLE[code])
    row["cups"] = f"{cup1}/{cup2}"
    return row


def draw_yijing_oracle(rng=None):
    picker = rng or _DEFAULT_RNG
    yijing_dir = spirit_tools.RESOURCE_ROOT / "method" / "data" / "yijing"
    raw, formatted = spirit_tools.lite.draw_yijing(yijing_dir, picker)
    orig = (raw.get("hexagram") or {}).get("name") or ""
    chg = (raw.get("changed_hexagram") or {}).get("name") or ""
    yao = raw.get("yao_name") or ""
    summary = f"{orig} 之 {chg}" if chg else orig
    if yao:
        summary += f"（变爻：{yao}）"
    return {
        "raw": raw,
        "formatted": formatted,
        "summary": summary,
        "changing_line": raw.get("changing_line") or "",
    }


def draw_astro_oracle(rng=None):
    picker = rng or _DEFAULT_RNG
    raw, formatted = spirit_tools.lite.draw_astro(picker)
    summary = f"{raw['planet']} in {raw['sign']} {raw['house']} ({raw['status']}); 上升 {raw['ascendant']}; 飞星 {raw['flying_star']}"
    return {"raw": raw, "formatted": formatted, "summary": summary}


def draw_bound_wordcards(host, count=3, rng=None):
    picker = rng or _DEFAULT_RNG
    spirit = getattr(host, "spirit", None)
    if spirit is None:
        return []
    pool = []
    try:
        with spirit.lock:
            tools = getattr(spirit, "tools", None)
            if tools is not None and getattr(tools, "ready", False):
                st = tools.status()
                entry = next((row for row in (st.get("tools") or []) if row.get("id") == "wordcards"), None)
                if entry and entry.get("available"):
                    pool = list(getattr(tools, "wordcards", None) or [])
    except Exception:
        return []
    if len(pool) < 1:
        return []
    n = min(max(1, int(count or 1)), len(pool))
    return deepcopy(picker.sample(pool, n))
