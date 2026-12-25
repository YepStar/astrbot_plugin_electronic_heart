"""Recent location and shared interaction evidence, independent of model history."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from . import itinerary

ACTION = re.compile(r"「([^」\n]{2,180})」")
DISCOURSE = re.compile(r"还在|刚才|一起|继续|接着|刚刚|上次|已经|到哪|做完|做过|怎么还")
DOMAINS = {
    "地点": re.compile(r"回家|到家|回无锡|进门|出门|离开|在家|家里|还在路上|到哪|回来|等你回"),
    "吃饭": re.compile(r"吃饭|用餐|午饭|晚饭|晚餐|午餐|早餐|做饭|吃完|开饭|吃好|厨房|喝汤|做菜|下厨|一起吃"),
    "陪伴": re.compile(r"抱住|抱着|抱抱|拥抱|搂|靠着|衣服|取暖|暖和|手.{0,4}冰|坐.{0,3}身边"),
    "休息": re.compile(r"一起睡|睡觉|起床|躺下|上床|睡着|醒来"),
    "活动": re.compile(r"一起看|一起听|一起玩|一起聊|一起散步|一起做|陪你看|陪你听|陪你玩"),
}
HOME = re.compile(r"^(?:我)?(?:已经|刚刚|刚|终于|这会儿)?(?:回到家|到家|回家|进家门)(?:了|啦|[，,。！\s]|$)")
AWAY = re.compile(r"^(?:我)?(?:已经|刚刚|刚|现在)?(?:离开家|出门|出去了|在路上|(?:回|到)(?:公司|单位|办公室|实验室|酒店|车站|机场))(?:了|啦|[，,。！\s]|$)")
SWITCH = re.compile(r"^(?:我们)?(?:换个场景|换个地方|结束场景|场景结束|退出角色扮演|不演了|跳到|切到)")
NONFACT = re.compile(r"^(?:如果|假如|假设|比如|引用|你说|他说|她说|对方)|(?:还没|没有|并未|没能|不能|明天|一会儿|待会儿|打算|准备|计划|等我|想要|要不要|能不能|要是|如果|假如|也许|可能|记得|昨天|上次)")
COMPLETED = re.compile(r"(?:我们|咱们|我跟你|我和你|一起|陪你).{0,45}(?:过|完了|完啦|好了|结束了|了$)|(?:一起|我们|咱们).{0,35}(?:吃过|看过|听过|玩过|做过)")


def domains(text):
    return {name for name, pattern in DOMAINS.items() if pattern.search(text)}


@dataclass
class Scene:
    place: str = ""
    place_source: int = 0
    activities: list = field(default_factory=list)

    def relocate(self, place, seq):
        if place != self.place:
            self.activities.clear()
        self.place, self.place_source = place, seq

    def note(self, text, category, seq, enacted):
        if not category:
            return
        self.activities = [row for row in self.activities if row[0] != text]
        self.activities.append((text[:75], category, seq, enacted))
        self.activities = self.activities[-4:]


def observe(scene, text, seq=0):
    for action in ACTION.findall(text):
        if NONFACT.search(action) or re.search(r"[？?]", action):
            continue
        if HOME.search(action):
            scene.relocate("已到家", seq)
        elif AWAY.search(action):
            scene.relocate("已离家或更换地点", seq)
        scene.note(action, domains(action) - {"地点"}, seq, True)

    # Separate statements from questions and dialogue directions.
    for clause in re.findall(r"[^\n。！？!?；]+[？?]?", ACTION.sub("", text)):
        clause = clause.strip()
        if not clause or clause.endswith(("?", "？")) or NONFACT.search(clause) or re.search(r"[“”\"《》]", clause):
            continue
        if SWITCH.search(clause):
            scene.relocate("", seq)
            scene.activities.clear()
        elif HOME.search(clause):
            scene.relocate("已到家", seq)
        elif AWAY.search(clause):
            scene.relocate("已离家或更换地点", seq)
        elif "回" in clause and itinerary.END.search(clause) and not itinerary.UNCERTAIN.search(clause):
            # Returning to a city does not by itself establish entering a home.
            scene.relocate("已返抵无锡", seq)
        elif itinerary.DESTINATION.search(clause) or itinerary.NEW.search(clause):
            scene.relocate("", seq)
            scene.activities.clear()
        elif COMPLETED.search(clause):
            scene.note(clause, domains(clause), seq, False)


def recall(database, cid, origin, now, text, focus=""):
    current = domains(text + "\n" + focus)
    if not current and not DISCOURSE.search(text):
        return ""
    scene = Scene()
    for seq, created_at, body in itinerary.user_events(database, cid, origin, now, 8):
        at = datetime.fromisoformat(created_at)
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        # Place evidence lasts longer than the details of the shared activity.
        if (now - at).total_seconds() <= 5 * 3600:
            observe(scene, body, seq)
        else:
            older = Scene(place=scene.place, place_source=scene.place_source)
            observe(older, body, seq)
            scene.place, scene.place_source = older.place, older.place_source
    observe(scene, text)

    result = []
    if scene.place and current & {"地点", "吃饭", "陪伴", "休息"}:
        if scene.place in {"已到家", "已返抵无锡"}:
            result.append(f"用户{scene.place}，勿当作还在返程，除非本轮有新变化。")
        else:
            result.append("用户已离开原地点，勿沿用此前地点。")
    for body, kinds, _, enacted in reversed(scene.activities):
        if kinds & current:
            prefix = "此前互动中用户做过" if enacted else "用户确认此前一起"
            result.append(f"{prefix}：{body}。这是已发生的互动，不代表还在进行。")
            break
    return "\n".join(result)
