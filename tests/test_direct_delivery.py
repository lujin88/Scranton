"""Lu, 11-18: finished work reaches her from whoever did it; the board follows what happens."""
import app
import mcp_bridge
import scranton_board


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "config", {"team": {"mentions_from": "pm"}, "agents": {"pm": {}, "dev": {}, "visualqa": {}}})
    monkeypatch.setitem(app.room_settings, "username", "Lu")
    b = scranton_board.Board(tmp_path / "board.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", b)
    return b


PIC = [{"name": "p7.png", "url": "/uploads/p7.png"}]


def test_a_delivery_with_a_picture_is_not_passed_to_the_pm(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    done = {"id": 5, "sender": "dev", "type": "chat", "text": "@Lu 第 7 页四个标签加好了（Lu #17410，行 3），改前｜改后见图。", "attachments": PIC}
    assert app._is_delivery(done)
    assert app._lu_ask_for_pm("dev", done["text"], "slides", done) is False      # hers directly, the PM isn't woken
    ask = {"id": 6, "sender": "dev", "type": "chat", "text": "@Lu 这页标题要不要再小一点？", "attachments": PIC}
    assert not app._is_delivery(ask)
    assert app._lu_ask_for_pm("dev", ask["text"], "slides", ask) is True          # a question still goes to the PM
    bare = {"id": 7, "sender": "dev", "type": "chat", "text": "@Lu 改好了。", "attachments": []}
    assert app._lu_ask_for_pm("dev", bare["text"], "slides", bare) is True        # nothing to look at: not a delivery


def test_board_follows_the_delivery_and_her_answer(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("slides", "pm", ask="第 7 页加四个短标签", state="doing", who="dev")
    done = {"id": 50, "sender": "dev", "type": "chat", "text": f"@Lu 第 7 页标签加好了，行 {row['id']}，见图。", "attachments": PIC}
    app._sc_board_follow(done, "dev", done["text"], "slides", "chat", False)
    r = b.rows("slides")[0]
    assert r["state"] == "waiting_lu" and r["msg"] == 50
    reply = {"id": 51, "sender": "Lu", "type": "chat", "text": "标签再小一号", "reply_to": 50}
    app._sc_board_follow(reply, "Lu", reply["text"], "slides", "chat", True)
    r = b.rows("slides")[0]
    assert r["state"] == "doing" and "Lu 回了（#51）" in r["note"] and "再小一号" in r["note"]


def test_her_answer_to_a_question_named_in_the_note_also_counts(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    b.upsert("portfolio", "pm", ask="Gratula 视觉稿", state="waiting_lu", who="research", note="等 Lu 挑参考（#18329）")
    b.upsert("portfolio", "pm", ask="别的事", state="waiting_lu", who="dev", note="等 Lu 选 #99")
    reply = {"id": 18400, "sender": "Lu", "type": "chat", "text": "@pm B：Duolingo", "reply_to": 18329}
    app._sc_board_follow(reply, "Lu", reply["text"], "portfolio", "chat", True)
    states = {r["ask"]: r["state"] for r in b.rows("portfolio")}
    assert states == {"Gratula 视觉稿": "doing", "别的事": "waiting_lu"}


def test_her_thumbs_up_closes_the_row_that_was_waiting_for_her(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    b.upsert("slides", "pm", ask="文案 review", state="waiting_lu", who="webdev", msg=18346, note="改前|改后图已发 Lu")
    b.upsert("slides", "pm", ask="Hub 布局", state="waiting_lu", who="dev", note="等她选 #18334")
    assert app._sc_board_seen({"channel": "slides"}, 18346, "👍") == 1
    rows = {r["ask"]: r for r in b.rows("slides")}
    assert rows["文案 review"]["state"] == "live" and "看过了" in rows["文案 review"]["note"]
    assert rows["Hub 布局"]["state"] == "waiting_lu"          # a different message: still hers to answer


def test_a_row_she_was_doing_herself_leaves_her_list_once_she_answers_it(monkeypatch, tmp_path):
    """11-19: row 69 (who = Lu) came back as "yours" right after she wrote 行 69：这个可以删掉了."""
    b = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    monkeypatch.setattr(mcp_bridge, "store", None)
    row = b.upsert("p", "pm", ask="Concept 组新布局", state="doing", who="Lu", note="Lu 自己用 ChatGPT 出模型")
    assert mcp_bridge.board_view("p")[0].get("yours")
    said = {"id": 90, "sender": "Lu", "type": "chat", "text": f"@pm 行 {row['id']}：这个你可以删掉了，我们的 research 已经做完了"}
    app._sc_board_follow(said, "Lu", said["text"], "p", "chat", True)
    after = mcp_bridge.board_view("p")[0]
    assert after["state"] == "doing" and after["who"] == "pm" and not after.get("yours")
    assert after["note"].startswith("Lu 回了（#90）")


def test_one_answer_can_name_several_rows(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(mcp_bridge, "store", None)
    for ask in ("手机版菜单", "ETF 页开头", "四季"):
        b.upsert("p", "pm", ask=ask, state="waiting_lu", who="pm", msg=50)
    assert app._row_ids("@pm 行 1、2 和 3：都用 A") == {1, 2, 3} and app._row_ids("行 12") == {12}
    said = {"id": 91, "sender": "Lu", "type": "chat", "text": "@pm 行 1、2、3：第一题 A，第二题 B，四季就按现在的"}
    app._sc_board_follow(said, "Lu", said["text"], "p", "chat", True)
    assert [r["state"] for r in b.rows("p")] == ["doing", "doing", "doing"]


def test_needs_changes_that_mentions_another_row_does_not_answer_that_row(monkeypatch, tmp_path):
    """12-02 Activity 'Needs changes' starts with 「还不行：」 and she types what to change.
    Referring to another row in that sentence used to close it as if she had answered it."""
    b = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(mcp_bridge, "store", None)
    a = b.upsert("p", "pm", ask="首页描边", state="waiting_lu", who="visual")
    other = b.upsert("p", "pm", ask="封面方向", state="waiting_lu", who="visual2")
    said = {"id": 92, "sender": "Lu", "type": "chat",
            "text": f"@pm 行 {a['id']}：还不行：跟行 {other['id']} 一样加描边"}
    app._sc_board_follow(said, "Lu", said["text"], "p", "chat", True)
    states = {r["id"]: r["state"] for r in b.rows("p")}
    assert states[a["id"]] == "doing" and "Lu 回了（#92）" in [r for r in b.rows("p") if r["id"] == a["id"]][0]["note"]
    assert states[other["id"]] == "waiting_lu"


def test_the_visual_designers_card_reaches_her_directly(monkeypatch):
    import app
    monkeypatch.setattr(app, "config", {"team": {"mentions_from": "pm", "asks_owner": ["visual"]},
                                        "agents": {"pm": {}, "dev": {}, "visual": {}}})
    monkeypatch.setattr(app, "room_settings", {**app.room_settings, "username": "Lu"})
    card = {"id": 1, "sender": "visual", "type": "decision", "text": "@Lu 首屏两版选哪个", "attachments": [{"url": "/u/a.png"}],
            "metadata": {"choices": ["A（推荐）", "B"]}}
    assert app._lu_ask_for_pm("visual", card["text"], "p", card) is False         # hers to answer, the PM is not woken
    plain = {"id": 2, "sender": "visual", "type": "chat", "text": "@Lu 我先做 A 了", "attachments": []}
    assert app._lu_ask_for_pm("visual", plain["text"], "p", plain) is True        # no options: not hers
    same = {**card, "sender": "dev"}
    assert app._lu_ask_for_pm("dev", same["text"], "p", same) is True             # only who she named


def test_one_row_at_a_time_for_the_visual_designer(tmp_path, monkeypatch):
    import app, mcp_bridge, scranton_board as B
    b = B.Board(tmp_path / "board.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", b)
    monkeypatch.setattr(app, "config", {"team": {"one_at_a_time": ["visual"]}, "agents": {"visual": {}, "dev": {}}})
    r1 = b.upsert("p", "pm", ask="BMW 首屏", who="visual", state="doing")
    r2 = b.upsert("q", "pm", ask="Concept 卡片", who="visual", state="todo")
    assert "already doing row" in mcp_bridge._one_at_a_time("q", r2["id"], "doing", "")       # second one waits
    assert mcp_bridge._one_at_a_time("p", r1["id"], "doing", "visual") == ""                   # the same row may be updated
    assert mcp_bridge._one_at_a_time("q", 0, "doing", "dev") == ""                              # only who she named
    b.upsert("p", "pm", id=r1["id"], state="later", note="等 Lu 选参考")
    assert mcp_bridge._one_at_a_time("q", r2["id"], "doing", "") == ""


def test_pm_does_not_retell_what_she_told_a_teammate_herself(monkeypatch):
    import time, app

    class S:
        def get_by_id(self, i):
            return {20387: {"id": 20387, "sender": "Lu", "timestamp": time.time(), "text": "@visual @pm 我想让你用图一的感觉，重新渲染一下图二"},
                    20300: {"id": 20300, "sender": "Lu", "timestamp": time.time(), "text": "@pm deck 第三页看不到"}}.get(i)
    monkeypatch.setattr(app, "store", S())
    monkeypatch.setattr(app, "config", {"team": {"mentions_from": "pm"}, "agents": {"pm": {}, "visual": {}, "dev": {}}})
    monkeypatch.setattr(app, "room_settings", {**app.room_settings, "username": "Lu"})
    long = "@visual Lu #20387：按图一的感觉重渲图二男人和背景的融合，先出一张静态视觉稿（两张图都先打开看）。只改人物与背景交界，屏幕/UI/双手不动。出稿 @pm，我转 Lu"
    assert "told @visual this herself" in app.sc_retold("pm", long)
    assert app.sc_retold("pm", "@visual #20387 先做这个，22:40 前") == ""          # order and time only
    assert app.sc_retold("pm", "@dev Lu #20300：第三页翻到才加载导致空白，改回一次加载全部，交改前改后图给我，我转 Lu，22:20 前") == ""   # she told the PM, not dev
    assert app.sc_retold("visual", long) == ""


def test_a_promised_time_on_the_board_is_a_real_time(tmp_path):
    import time, scranton_board as B
    b = B.Board(tmp_path / "board.json")
    at = time.mktime((2026, 11, 20, 0, 51, 0, 0, 0, -1))
    r = b.upsert("p", "pm", ask="Team setup 重排", who="dev", due="03:00", now=at)
    assert time.strftime("%m-%d %H:%M", time.localtime(B.due_ts(r))) == "11-20 03:00"
    late = b.upsert("p", "pm", ask="明天的事", who="dev", due="交 10:00", now=time.mktime((2026, 11, 20, 14, 0, 0, 0, 0, -1)))
    assert time.strftime("%m-%d %H:%M", time.localtime(B.due_ts(late))) == "11-21 10:00"     # 10:00 already gone: tomorrow's
    assert B.due_ts(b.upsert("p", "pm", ask="没有钟点", who="dev", due="今晚")) == 0
    again = b.upsert("p", "pm", id=r["id"], note="在做", now=at + 7200)                          # touching the row keeps the promise
    assert B.due_ts(again) == B.due_ts(r)


def test_a_restarted_teammate_is_handed_its_row_back(tmp_path, monkeypatch):
    import app, mcp_bridge, scranton_board as B
    b = B.Board(tmp_path / "board.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", b)
    monkeypatch.setattr(app, "_quiet_channel", lambda ch: ch == "paused")
    b.upsert("p", "pm", ask="响应式：所有页铺满", who="dev", state="doing", due="18:00")
    b.upsert("p", "pm", ask="Trading menu 重排", who="dev", state="todo", due="09:00")
    b.upsert("paused", "pm", ask="别的项目", who="dev", state="doing")
    ch, text, _ = app._sc_resume_text("dev")
    assert ch == "p" and "接着做行 1「响应式：所有页铺满」" in text and "行 2" in text and "别的项目" not in text
    assert app._sc_resume_text("copy") is None            # holds nothing: not woken


def test_only_the_row_a_delivery_opens_with_and_not_an_acknowledgement():
    import app
    assert app._ACK_RE.match("行 146 收到：Marco 视频往右移，让男人整个露出来。")
    assert app._ACK_RE.match("收到，接着做")
    assert not app._ACK_RE.match("行 146（#21442）：Marco 的视频往右移了，男人整个在画面里")
    body = "行 146（#21442）：Marco 的视频往右移了。另外行 144 的边距没动。"
    import re
    assert app._row_ids(re.split(r"[：:。\n]", body, maxsplit=1)[0][:40]) == {146}


def test_two_things_in_one_message_to_her_get_a_hint(monkeypatch):
    import mcp_bridge
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    two = "@Lu #20625–#20628：\n1. 静态图：第 14 页换成你批过的那张，可以吗？\n2. 叹气：这次先不重生成，还是现在重做？"
    assert "one reply box" in mcp_bridge._two_asks_hint(two)
    assert mcp_bridge._two_asks_hint("@Lu 行 146：Marco 的视频往右移了，图左改前右改后。") == ""
    assert mcp_bridge._two_asks_hint("@dev 1. 先修边距？ 2. 再修翻页？") == ""       # not to her


def test_her_answers_to_cards_are_the_decisions(monkeypatch):
    import threading, time, app
    now = time.time()
    msgs = [
        {"id": 1, "sender": "pm", "channel": "p", "timestamp": now - 500, "type": "decision", "text": "@Lu Team setup 标签要不要跟着动？", "metadata": {"choices": ["A 跟着动", "B 不动"]}},
        {"id": 2, "sender": "Lu", "channel": "p", "timestamp": now - 400, "reply_to": 1, "text": "@pm A：跟着动"},
        {"id": 3, "sender": "Lu", "channel": "p", "timestamp": now - 300, "reply_to": 1, "text": "> 项目经理: …\n@pm B：不动，只有圆圈漂"},
        {"id": 4, "sender": "Lu", "channel": "p", "timestamp": now - 200, "text": "@pm 响应式做完了吗"},
        {"id": 5, "sender": "Lu", "channel": "q", "timestamp": now - 100, "reply_to": 1, "text": "@pm A"},
    ]

    class S:
        _lock = threading.Lock(); _messages = msgs
        def get_by_id(self, i): return next((m for m in msgs if m["id"] == i), None)
    monkeypatch.setattr(app, "store", S())
    monkeypatch.setattr(app, "room_settings", {**app.room_settings, "username": "Lu"})
    d = app._sc_decisions("p")
    assert len(d) == 1 and d[0]["msg"] == 3 and d[0]["decided"] == "B：不动，只有圆圈漂" and d[0]["asked"].startswith("Team setup")


def test_her_question_about_a_waiting_row_is_not_an_answer(monkeypatch, tmp_path):
    """11-28: "@pm 行 94：…我不知道你需要我干什么" took row 94 off her list; the PM put it back a
    minute later and to her the same card came back with nothing new."""
    import scranton_said
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("p", "pm", ask="设计系统 linter", state="waiting_lu", who="pm", note="#250 只能 Lu 在 GitHub 点 Merge")
    for i, text in enumerate([f"@pm 行 {row['id']}：不好意思，现在我有些回答了，有些没回答，我不知道你需要我干什么",
                              f"@dev 行 {row['id']}：这个有什么我可以帮忙的吗？",
                              f"> 开发工程师: @Lu 回 #1 行 {row['id']}：现在不需要你做什么。\n@dev 就跟我没什么关系，是这个意思"]):
        m = {"id": 900 + i, "sender": "Lu", "type": "chat", "text": text}
        app._sc_board_follow(m, "Lu", text, "p", "chat", True)
        r = b.rows("p")[0]
        assert r["state"] == "waiting_lu", text
        assert f"Lu 问了（#{900 + i}）" in r["note"] and "只能 Lu 在 GitHub 点 Merge" in r["note"]
    # A decision still answers it, also when a question follows.
    for text in (f"@pm 行 {row['id']}：A，这样可以吗？", f"@pm 行 {row['id']}：合"):
        b.upsert("p", "pm", id=row["id"], state="waiting_lu")
        m = {"id": 950, "sender": "Lu", "type": "chat", "text": text}
        app._sc_board_follow(m, "Lu", text, "p", "chat", True)
        assert b.rows("p")[0]["state"] == "doing", text
    assert not scranton_said.asks_back("标签再小一号") and not scranton_said.asks_back("@pm B：Duolingo")
    assert scranton_said.asks_back("@pm 你的意思是要我合，还是你可以自己")


def test_result_posted_after_her_answer_goes_back_to_her_without_a_ping(monkeypatch, tmp_path):
    """11-28: she answered row 12 at 22:33; visual posted v10 with pictures at 22:44 as "行 12 已出
    v10：…", not @-ing her at night. The row stayed 在做 · "Lu 回了…" and showed as "No update"."""
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("p", "pm", ask="BMW 整页按 v13 落版", state="waiting_lu", who="visual", msg=40)
    ans = {"id": 41, "sender": "Lu", "type": "chat", "text": f"@visual 行 {row['id']}：最后一张手机有点 boring，看看参考"}
    app._sc_board_follow(ans, "Lu", ans["text"], "p", "chat", True)
    assert b.rows("p")[0]["state"] == "doing"
    ack = {"id": 42, "sender": "visual", "type": "chat", "text": f"行 {row['id']} 收到，先找参考。", "attachments": PIC}
    app._sc_board_follow(ack, "visual", ack["text"], "p", "chat", False)
    going = {"id": 43, "sender": "visual", "type": "chat", "text": f"行 {row['id']}：参考找到了，接着做，23:30 交。", "attachments": PIC}
    app._sc_board_follow(going, "visual", going["text"], "p", "chat", False)
    words = {"id": 44, "sender": "visual", "type": "chat", "text": f"行 {row['id']} 已出 v10，稍后贴图。"}
    app._sc_board_follow(words, "visual", words["text"], "p", "chat", False)
    assert b.rows("p")[0]["state"] == "doing"                     # none of these is the result
    done = {"id": 45, "sender": "visual", "type": "chat", "text": f"行 {row['id']} 已出 v10：参考 VanMoof，改前｜改后见图。", "attachments": PIC}
    app._sc_board_follow(done, "visual", done["text"], "p", "chat", False)
    r = b.rows("p")[0]
    assert r["state"] == "waiting_lu" and r["msg"] == 45 and "visual 按她的回复改好了（#45）" in r["note"]


def test_a_picture_naming_a_row_she_did_not_answer_changes_nothing(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("p", "pm", ask="别的事", state="doing", who="dev", note="dev 在做")
    m = {"id": 60, "sender": "dev", "type": "chat", "text": f"行 {row['id']} 做到一半的截图。", "attachments": PIC}
    app._sc_board_follow(m, "dev", m["text"], "p", "chat", False)
    assert b.rows("p")[0]["state"] == "doing"


def test_her_question_on_a_stuck_row_and_the_answer_that_asks_her_for_things(monkeypatch, tmp_path):
    """11-29 ai-pet row 2: blocked. "@copy 行 2：有什么需要我做的吗？" made it 在做 · "Lu 回了"; copy's
    answer "无图：文案稿。@Lu 行 2 …要你给 4 样东西才能上线" reached nothing."""
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("ai-pet", "pm", ask="家长告知＋勾选文案", state="blocked", who="copy", note="缺运营方名字+邮箱")
    q = {"id": 26891, "sender": "Lu", "type": "chat", "text": f"@copy 行 {row['id']}：有什么需要我做的吗？"}
    app._sc_board_follow(q, "Lu", q["text"], "ai-pet", "chat", True)
    r = b.rows("ai-pet")[0]
    assert r["state"] == "blocked" and r["note"].startswith("Lu 问了（#26891）") and "缺运营方名字" in r["note"]
    a = {"id": 26892, "sender": "copy", "type": "chat", "reply_to": 26891,
         "text": f"无图：文案稿。@Lu 行 {row['id']} 家长告知稿 v2 写完了，要你给 4 样东西才能上线：①运营方名字＋联系邮箱…"}
    app._sc_board_follow(a, "copy", a["text"], "ai-pet", "chat", False)
    r = b.rows("ai-pet")[0]
    assert r["state"] == "waiting_lu" and r["msg"] == 26892 and "copy 回了她的提问，要她做事（#26892）" in r["note"]


def test_an_answer_that_wants_nothing_from_her_raises_no_card(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("p", "pm", ask="ETF 第三章", state="doing", who="dev", note="在等审查")
    q = {"id": 500, "sender": "Lu", "type": "chat", "text": f"@dev 行 {row['id']}：这个有什么我可以帮忙的吗？"}
    app._sc_board_follow(q, "Lu", q["text"], "p", "chat", True)
    a = {"id": 501, "sender": "dev", "type": "chat", "reply_to": 500, "text": "@Lu 回 #500：现在不需要你做什么，过了 pm 会发合并卡。"}
    app._sc_board_follow(a, "dev", a["text"], "p", "chat", False)
    r = b.rows("p")[0]
    assert r["state"] == "doing" and "dev 回了她的提问（#501），不用她做事" in r["note"]


def test_lead_mention_after_the_no_picture_clause():
    m = app._LEAD_RE.match("无图：文案稿。@Lu 行 2 家长告知稿")
    assert m and "@Lu" in m.group(0)
    assert app._LEAD_RE.match("@Lu 无图：回 #1").group(0).strip() == "@Lu"
    assert app._LEAD_RE.match("无图：这里提到了 @Lu 但不是开头。行 2") is None


# ---- 12-01: "我已经回复了，但它还在 Activity 里面" (two real cases) ----
class _Msgs:
    def __init__(self, by_id): self.by_id = by_id
    def get_by_id(self, i): return self.by_id.get(i)


def test_her_answer_filed_under_the_thread_start_still_answers_the_question_in_it(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    # her own #27745 started the thread; the PM's A/B question #27749 is a reply in it
    monkeypatch.setattr(app, "store", _Msgs({27749: {"id": 27749, "reply_to": 27745}}))
    row = b.upsert("ai-pet", "pm", ask="家长告知＋勾选文案", state="waiting_lu", who="copy", msg=27749, note="等 Lu #27749 A/B")
    ans = {"id": 28015, "sender": "Lu", "type": "chat", "text": "@pm B：照 #26848，也给别人家孩子用", "reply_to": 27745}
    app._sc_board_follow(ans, "Lu", ans["text"], "ai-pet", "chat", True)
    r = b.rows("ai-pet")[0]
    assert r["state"] == "doing" and "Lu 回了（#28015）" in r["note"]
    # a row that waits on some other message in the channel is left alone
    other = b.upsert("ai-pet", "pm", ask="别的事", state="waiting_lu", who="dev", msg=30000)
    app._sc_board_follow({**ans, "id": 28016}, "Lu", ans["text"], "ai-pet", "chat", True)
    assert [x for x in b.rows("ai-pet") if x["id"] == other["id"]][0]["state"] == "waiting_lu"


def test_her_answer_under_the_list_in_dm_pm_reaches_the_row_in_its_own_channel(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(app, "store", _Msgs({27970: {"id": 27970, "text": "@Lu 早上好，有 3 件要你定：\n1. Gratula 行 11 …\nA. 就用这版\n2. Agent Monitor …\n3. Lumi 行 15 …"}}))
    g = b.upsert("gratula", "pm", ask="Pip 动起来", state="waiting_lu", who="motion", msg=27970, note="已放进 09:00 清单第 1 件（dm-pm #27970）")
    l = b.upsert("lumin-sotry-telling", "pm", ask="Lumi 引导互动", state="waiting_lu", who="visual2", msg=27970, note="已放进 09:00 清单第 3 件（dm-pm #27970），等 Lu 定方向")
    a3 = {"id": 27979, "sender": "Lu", "type": "chat", "text": "@pm 3C：但是 Lumi 要动起来哦", "reply_to": 27970}
    app._sc_board_follow(a3, "Lu", a3["text"], "dm-pm", "chat", True)
    assert b.rows("lumin-sotry-telling")[0]["state"] == "doing" and "Lu 回了（#27979）" in b.rows("lumin-sotry-telling")[0]["note"]
    assert b.rows("gratula")[0]["state"] == "waiting_lu"            # item 1 is not answered by "3C"
    # a remark under the list that names no item moves nothing: it could be about any of them
    free = {"id": 27989, "sender": "Lu", "type": "chat", "text": "@pm 小浣熊的手有问题", "reply_to": 27970}
    app._sc_board_follow(free, "Lu", free["text"], "dm-pm", "chat", True)
    assert b.rows("gratula")[0]["state"] == "waiting_lu"
    a1 = {"id": 27977, "sender": "Lu", "type": "chat", "text": "@pm 1C：换 Lottie/Rive 重做", "reply_to": 27970}
    app._sc_board_follow(a1, "Lu", a1["text"], "dm-pm", "chat", True)
    assert b.rows("gratula")[0]["state"] == "doing"


def test_a_list_with_one_row_needs_no_item_number(monkeypatch, tmp_path):
    b = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(app, "store", _Msgs({}))
    b.upsert("ai-pet", "pm", ask="x", state="waiting_lu", who="copy", msg=500, note="已放进 18:00 清单第 1 件（dm-pm #500）")
    a = {"id": 501, "sender": "Lu", "type": "chat", "text": "@pm 可以，就这样", "reply_to": 500}
    app._sc_board_follow(a, "Lu", a["text"], "dm-pm", "chat", True)
    assert b.rows("ai-pet")[0]["state"] == "doing"
