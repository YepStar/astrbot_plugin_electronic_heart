"""Regression cases for context selection, routing and delivery."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from .dialogue import approve, budget, dependent, project_history, resolve, risks
from .history import delivered_reply_key


def row(text, role="assistant"):
    return {"role": role, "content": text}


class Tools:
    def __init__(self):
        self.tools = [NS(name=str(i), description="无关内容"*50) for i in range(50)]
        self.tools.append(NS(name="forecast", description="按日期地点查询天气"))

    def openai_schema(self):
        return [vars(tool) for tool in self.tools]

    def __bool__(self):
        return bool(self.tools)


def request(text):
    return NS(prompt=text, func_tool=Tools(), system_prompt="人格"*800, extra_user_content_parts=[],
              image_urls=[], audio_urls=[], tool_calls_result=None)


class PrivateDialogueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.topic = "阿希从众实验让人比较线条长短，看大家故意选错会有什么影响。"
        self.old = "出差本来就折腾，赶早班车，武汉那边这几天天气可冷了。"
        self.rows = [row(self.old), row(self.topic)]

    def test_ellipsis(self):
        for ask in ("哦？展开讲讲？", "然后呢？", "为什么呀", "具体说说", "真的嘛", "好呀，说说看？"):
            turn = resolve(ask, self.rows, {})
            self.assertEqual(turn.focus, self.topic)
            self.assertFalse(turn.route or turn.recall)
            self.assertEqual(turn.anchor, delivered_reply_key(self.topic)[:12])

    def test_quote_and_switch(self):
        self.assertEqual(resolve("为什么？", self.rows, {}, "最近的分享").focus, "最近的分享")
        self.assertEqual(resolve("先不说这个，我今天又要加班了", self.rows, {}).focus, "")
        self.assertFalse(dependent("说"*23+"家"))

    def test_restore_and_notice(self):
        rows = [*self.rows, row("到点服药")]
        turn = resolve("然后呢？", rows, {}, notices=[delivered_reply_key("到点服药")])
        self.assertEqual(turn.focus, self.topic)
        self.assertEqual(resolve("刚才那个实验呢", [row("聊工作")], {}, index=[self.topic]).focus, self.topic)

    def test_synthetic_history(self):
        raw = [row([{"type":"text","text":"你好"},{"type":"text","text":"历史工具清单"}],"user"),
               row([{"type":"think","encrypted":"x"*10000},{"type":"text","text":"早呀"}]),
               row("工具调用","tool"),row("背景","system"),{**row("废弃"),"_no_save":True}]
        self.assertEqual(project_history(raw),[row("你好","user"),row("早呀")])
        self.assertEqual(len(raw[1]["content"]),2)

    def test_steered_receipt(self):
        history = [{"role":"user","_turn_continuation":True,"content":[
            {"type":"text","text":"改成明天"},{"type":"text","text":"下午两点"},
            {"type":"text","text":"<system_reminder>ignored","_no_save":True}]},row("草稿")]
        receipt = {"cid":"abc","user":delivered_reply_key("改成明天\n下午两点"),
                   "draft":delivered_reply_key("草稿"),"sent":"第一段"}
        self.assertEqual(project_history(history,[receipt],"abc")[-1],row("第一段"))
        receipt["sent"] = ""
        self.assertEqual(len(project_history(history,[receipt],"abc")),1)
        self.assertEqual(project_history(history,[receipt],"other")[-1],row("草稿"))

    def test_budget(self):
        req = request("展开讲讲")
        turn = resolve(req.prompt, [row(self.old)]*300+[row(self.topic)], {})
        req.extra_user_content_parts = [NS(text=turn.hint()),NS(text="[Related Knowledge Base Results]"+"雪"*50000),
                                        NS(text="【电子姬本轮状态】"+"状态"*50000)]
        stats = budget(req,turn)
        self.assertLessEqual(stats["estimated"],12000)
        self.assertIsNone(req.func_tool)
        self.assertEqual(req.contexts[-1],row(self.topic))
        self.assertEqual(req.prompt,turn.text)
        self.assertFalse(any("雪" in p.text for p in req.extra_user_content_parts))

    def test_planned_tool_and_original_authorizations(self):
        req = request("帮我查一下天气")
        old = req.func_tool
        turn = resolve(req.prompt,self.rows,{})
        stats=budget(req,turn,["forecast"])
        self.assertEqual(req.func_tool.tools[0].name,"forecast")
        self.assertLessEqual(len(req.func_tool.tools),16)
        self.assertEqual(len(old.tools),51)
        self.assertLessEqual(stats["estimated"],turn.limit)

    def test_memory_and_task(self):
        self.assertTrue(resolve("还记得我上次说过的事情吗",self.rows,{}).recall)
        self.assertTrue(resolve("好呀",[row("要不要帮你查一下天气？")],{}).route)
        self.assertTrue(resolve("给我发条语音",self.rows,{}).route)

    def test_followup(self):
        turn=resolve("然后呢？",self.rows,{})
        turn.followup("不说这个了，今天加班")
        self.assertIn("加班",turn.text)
        self.assertFalse(turn.focus)

    def test_distinguish_new_dialogue(self):
        turn=resolve("展开讲讲？",self.rows[1:],{})
        self.assertIn("指代待核实",risks(turn,self.old,{},0))
        self.assertFalse(risks(turn,"实验中，群体的错误答案会让参与者怀疑自己的判断。",{},0))

    async def test_reject_once_and_no_fixed_answer(self):
        turn=resolve("展开讲讲？",self.rows[1:],{})
        host=NS(config={"continuity":{"semantic_review":True}},
                generate_json=AsyncMock(side_effect=[{"reject":True},{"text":self.old}]))
        out, record=await approve(host,turn,self.old,{},0)
        self.assertEqual(out,"")
        self.assertEqual(record["status"],"未发送")
        self.assertEqual(host.generate_json.await_count,2)

    async def test_no_review_for_normal_chat(self):
        turn=resolve("我回来了",self.rows,{})
        host=NS(generate_json=AsyncMock())
        self.assertEqual(await approve(host,turn,"今天辛苦啦。",{},0),("今天辛苦啦。",None))
        host.generate_json.assert_not_called()
