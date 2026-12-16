"""Lu, 11-17: reminders only for the projects she picked today; none before she answers."""
import time
import scranton_today as T

CH = ["lu-portfolio", "client-advisory-slid", "contour-slide", "contour", "dm-pm", "agent-monitor"]


def _t(tmp_path):
    return T.Today(tmp_path / "today.json")


def test_nothing_is_active_before_she_answers(tmp_path):
    t = _t(tmp_path)
    assert t.chosen() is None
    assert t.quiet(CH) == set(CH)


def test_asks_once_a_day(tmp_path):
    t = _t(tmp_path)
    now = time.mktime((2026, 11, 17, 9, 0, 0, 0, 0, -1))
    assert t.need_ask(now) is True
    assert t.need_ask(now + 3600) is False
    assert t.need_ask(now + 24 * 3600) is True


def test_only_chosen_channels_get_reminders(tmp_path):
    t = _t(tmp_path)
    kind, chans = T.parse("@Scranton 今天做 client-advisory-slid、contour-slide", CH)
    assert (kind, chans) == ("set", ["client-advisory-slid", "contour-slide"])
    t.choose(chans)
    assert t.active("client-advisory-slid") and t.active("contour-slide")
    assert not t.active("lu-portfolio") and not t.active("contour") and not t.active("dm-pm")
    assert t.need_ask() is False        # answered: don't ask again today


def test_card_click_reply_is_understood(tmp_path):
    assert T.parse("@Scranton A：client-advisory-slid", CH) == ("set", ["client-advisory-slid"])
    assert T.parse("@Scranton E：全部项目", CH)[0] == "all"
    assert T.parse("@Scranton F：今天不做项目", CH)[0] == "none"


def test_add_keeps_what_was_chosen(tmp_path):
    t = _t(tmp_path)
    t.choose(["client-advisory-slid"])
    kind, chans = T.parse("@scranton 加上 lu-portfolio", CH)
    assert kind == "add"
    assert t.choose(chans, add=True) == ["client-advisory-slid", "lu-portfolio"]


def test_all_and_none(tmp_path):
    t = _t(tmp_path)
    t.choose([], all_=True)
    assert t.quiet(CH) == set()
    t.choose([])
    assert t.quiet(CH) == set(CH) and t.chosen() == (False, [])


def test_choice_lasts_through_the_night_and_ends_at_five(tmp_path):
    t = _t(tmp_path)
    day = time.mktime((2026, 11, 17, 15, 0, 0, 0, 0, -1))
    t.choose(["contour-slide"], now=day)
    assert t.active("contour-slide", time.mktime((2026, 11, 18, 3, 0, 0, 0, 0, -1)))
    assert not t.active("contour-slide", time.mktime((2026, 11, 18, 6, 0, 0, 0, 0, -1)))


def test_unclear_text_changes_nothing(tmp_path):
    assert T.parse("@Scranton 你好", CH) == ("", [])
    assert "项目名" in T.help_text(None, CH)


def test_question_offers_recent_projects_and_wakes_no_teammate():
    text, choices = T.question("Lu", ["client-advisory-slid", "lu-portfolio"])
    assert text.startswith("@Lu ") and "@pm" not in text
    assert choices[:2] == ["client-advisory-slid", "lu-portfolio"] and T.ALL in choices and T.NONE in choices


MINI = ["scranton-feedback", "lu-portfolio", "agent-monitor", "ai-pet", "eon-slide", "contour-slide",
        "client-advisory-slid", "man-screen"]


def test_names_the_way_lu_says_them():
    assert T.parse("今天主要就做 client advisory slides，然后来得及的话做 MAN screen", MINI) == \
        ("set", ["client-advisory-slid", "man-screen"])
    assert T.parse("今天做 client advisory", MINI) == ("set", ["client-advisory-slid"])
    assert T.parse("加上 portfolio 和 contour", MINI)[1] == ["contour-slide"]      # "portfolio" alone: not a first word
    assert T.parse("加上 lu portfolio", MINI) == ("add", ["lu-portfolio"])
    assert T.parse("今天做 slides", MINI) == ("", [])                              # two projects end in slide: ask


def test_the_rest_not_today_never_wipes_the_choice():
    assert T.parse("别的今天先不要做", MINI) == ("keep", [])
    assert T.parse("别的今天都不做", MINI) == ("keep", [])


def test_until_she_answers_a_channel_she_is_working_in_counts(tmp_path, monkeypatch):
    """11-18: the morning question went unseen, so nothing was chased all day."""
    import app
    monkeypatch.setattr(app, "_SC_TODAY", [T.Today(tmp_path / "t.json")])
    monkeypatch.setattr(app, "_paused_channels", lambda: {"paused-one"})
    monkeypatch.setattr(app, "_sc_lu_today", {"day": T.day_of(), "n": {"slides": 12, "portfolio": 1, "paused-one": 9}})
    assert app._quiet_channel("slides") is False          # 12 messages today: she's on it
    assert app._quiet_channel("portfolio") is True        # one stray message: not chased
    assert app._quiet_channel("paused-one") is True       # paused wins
    app._sc_today().choose(["portfolio"])                 # once she answers, her answer decides
    assert app._quiet_channel("slides") is True and app._quiet_channel("portfolio") is False


def test_lu_says_apostrophes_and_typo_names_and_questions_do_not_set():     # 11-20 #21794 / #21806
    ch = ["lu-portfolio", "client-advisory-slid", "agent-monitor", "lumin-sotry-telling", "contour-slide", "contour"]
    assert T.parse("顺序还是那个 client-advisory-slide，lu's portfolio，agent-monitor，最后是那个 lumi storytelling", ch) == \
        ("set", ["lu-portfolio", "client-advisory-slid", "agent-monitor", "lumin-sotry-telling"])
    assert T.parse("lu's portfolio 怎么没有呢…agent-monitor 不是第三位的吗？", ch) == ("", [])
    assert T.parse("今天做 contour", ch) == ("set", ["contour"])


# 12-16: "和昨天一样" got the help text, and she was asked again every morning.
def test_same_as_yesterday_is_understood():
    for said in ("和昨天一样", "@Scranton 和昨天一样呀，我不懂为什么总是问这个问题", "跟上次一样", "照旧", "一样", "A：和昨天一样"):
        assert T.parse(said, CH) == ("same", []), said
    assert T.parse("lu-portfolio 跟昨天不一样吗？", CH)[0] != "same"


def test_new_day_keeps_her_last_pick_instead_of_asking(tmp_path):
    t = _t(tmp_path)
    d1 = time.mktime((2026, 12, 15, 9, 0, 0, 0, 0, -1))
    assert t.carry_over(d1) is None                    # never picked: ask
    t.choose(["lu-portfolio", "agent-monitor"], now=d1)
    d2 = d1 + 24 * 3600
    assert t.carry_over(d2) == (False, ["lu-portfolio", "agent-monitor"])
    assert t.active("agent-monitor", d2) and not t.active("contour", d2)
    assert t.need_ask(d2) is False                     # kept, so no question today
    assert t.carry_over(d2) is None                    # once a day
    t.choose([], now=d2)                               # "今天不做" is not carried into tomorrow
    assert t.carry_over(d2 + 24 * 3600) is None
