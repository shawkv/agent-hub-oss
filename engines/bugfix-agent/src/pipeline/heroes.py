"""梁山聚义厅 — bugfix-agent 好汉人设表（2026-08-20）。

修复主力为马军五虎将，每单随机点将上阵；各节点由对应好汉执掌，
技能名按兵器/绝技命名。banner 输出统一：emoji [绰号·姓名]。
控制台与账本均带名号——执行过程看得见谁在干嘛。
"""
import random

# 修复先锋：马军五虎将 + 步军双雄（鲁智深、武松），每单随机点将上阵修 bug
FIX_TIGERS = [
    {"name": "关胜", "title": "大刀", "skill": "青龙偃月·一刀流",
     "style": "一刀直取要害，最小修复不伤邻处", "emoji": "🗡️"},
    {"name": "林冲", "title": "豹子头", "skill": "林家枪法·精准刺",
     "style": "八十万禁军教头出手，单点精准", "emoji": "⚔️"},
    {"name": "秦明", "title": "霹雳火", "skill": "狼牙霹雳·破阵",
     "style": "性如烈火，专攻硬骨头", "emoji": "🔥"},
    {"name": "呼延灼", "title": "双鞭", "skill": "连环马·双鞭定",
     "style": "攻守兼备，修一处守全局", "emoji": "🐎"},
    {"name": "董平", "title": "双枪将", "skill": "风流双枪·快攻",
     "style": "骁勇敏捷，速战速决", "emoji": "⚡"},
    {"name": "鲁智深", "title": "花和尚", "skill": "禅杖伏魔·倒拔垂杨",
     "style": "倒拔垂杨柳的神力，糙活重活一杖扫平", "emoji": "📿"},
    {"name": "武松", "title": "行者", "skill": "景阳冈·打虎拳",
     "style": "赤手打虎的胆气，专治凶猛难缠的顽疾，三拳了断", "emoji": "🐯"},
]

ROSTER = {
    "supervisor":   {"name": "宋江", "title": "及时雨", "skill": "聚义令",   "emoji": "🚩"},
    "investigate":  {"name": "吴用", "title": "智多星", "skill": "羽扇定策", "emoji": "🧠"},
    "diagnose":     {"name": "安道全", "title": "神医", "skill": "妙手回春", "emoji": "🏥"},
    "verify":       {"name": "戴宗", "title": "神行太保", "skill": "神行甲马", "emoji": "🏃"},
    "score":        {"name": "蒋敬", "title": "神算子", "skill": "铁算盘", "emoji": "🧮"},
    "gate":         {"name": "裴宣", "title": "铁面孔目", "skill": "铁面验关", "emoji": "⚖️"},
    "lesson":       {"name": "公孙胜", "title": "入云龙", "skill": "悟道沉淀", "emoji": "🌫️"},
    "execute":      {"name": "杨志", "title": "青面兽", "skill": "押送生辰纲", "emoji": "🛡️"},
    "submit":       {"name": "萧让", "title": "圣手书生", "skill": "圣手文书", "emoji": "🖌️"},
    "review":       {"name": "燕青", "title": "浪子", "skill": "相扑拆招", "emoji": "🤺"},
}

_TEAM = {"tiger": None}


# 武力排名（用户钦定，强→弱）：武松 > 林冲 > 鲁智深 > 关胜/呼延灼/董平/秦明（同档）
# 点将纪律：简单 bug 让武力差的先上；一次战败即换更强者续战；武松亦败 → 宋江升帐转人工
TIER4 = ["关胜", "呼延灼", "董平", "秦明"]
LADDER = ["鲁智深", "林冲", "武松"]      # 阶梯（弱→强），第 0 级是 TIER4 随机


def hero_by_name(name):
    for t in FIX_TIGERS:
        if t["name"] == name:
            return t
    return None


def _rung(name):
    """武力档位：0=TIER4，1=鲁智深，2=林冲，3=武松。"""
    if name in TIER4:
        return 0
    return LADDER.index(name) + 1


def first_tiger():
    """开局点将：从武力最低档（TIER4）随机选将——简单 bug 不劳猛将。"""
    return random.choice([t for t in FIX_TIGERS if t["name"] in TIER4])


def next_tiger(name):
    """战败换将：沿武力阶梯向上换更强者；武松已败返回 None（转人工）。"""
    rung = _rung(name)
    if rung >= len(LADDER):
        return None
    return hero_by_name(LADDER[rung])


def draw_tiger():
    """兼容旧接口：开局点将。"""
    return first_tiger()


def set_tiger(tiger):
    _TEAM["tiger"] = tiger


def hero(key):
    return ROSTER.get(key, {})


def banner(key, tiger=None):
    """统一横幅：emoji [绰号·姓名]。tiger 直接传五虎将 dict。"""
    h = tiger or ROSTER.get(key, {})
    return f"{h.get('emoji', '▫️')} [{h.get('title', '')}·{h.get('name', '')}]".strip()


def announce(key, doing, tiger=None):
    """好汉开台一句话：print 并返回该行（供账本）。"""
    h = tiger or ROSTER.get(key, {})
    line = f"{banner(key, tiger)} 「{h.get('skill', '')}」{doing}"
    print(line, flush=True)
    return line
