"""Merges that wait for Lu: GitHub-only PRs, and cards that were never sent (11-28/29)."""
import asyncio, time

import app, mcp_bridge as B, scranton_merges as M

U250 = "https://github.com/lujin88/LuJin-Portfolio/pull/250"
U257 = "https://github.com/lujin88/LuJin-Portfolio/pull/257"
NOW = time.time()


def test_which_prs_only_lu_can_finish():
    assert "workflows" in M.lu_only(U250, files=[".github/workflows/ds-lint.yml", "scripts/ds-lint.mjs"], title="DS lint")
    assert M.lu_only(U250, files=["ca/AGENTS.md"], title="x") and M.lu_only(U250, files=[".claude/skills/a/SKILL.md"], title="x")
    assert "Approve" in M.lu_only(U250, files=["app/page.tsx"], title="执行：更新固定 Prototype Link")
    assert M.lu_only(U257, files=["app/etf/Moment.css"], title="ETF ch3") == ""


def _bridge(monkeypatch, why):
    monkeypatch.setattr(B, "_owner_name", lambda: "Lu")
    monkeypatch.setattr(M, "lu_only", lambda url, files=None, title=None: why)


def test_card_for_a_github_only_pr_may_not_offer_merge(monkeypatch):
    _bridge(monkeypatch, "it changes .github/workflows/ds-lint.yml, which only Lu may merge, on GitHub")
    card = f"@Lu 行 94 合并卡：PR #250 {U250} 上线的是：网站画面不变。\n撤回：还原 PR。\n没验：无"
    err = B._github_only_card("pm", card, ["A：合", "B：先不合"])
    assert err.startswith("Not sent.") and "Take the 「合」 choice out" in err and "Merge pull request" in err
    err = B._github_only_card("pm", card, ["我点了", "先不合"])
    assert err.startswith("Not sent.") and "Take the" not in err                 # steps still missing
    ok = card + "\n步骤：用 lujin88 登录 GitHub，打开链接，拉到底点「Merge pull request」→「Confirm merge」。"
    assert B._github_only_card("pm", ok, ["我点了", "先不合"]) == ""
    _bridge(monkeypatch, "")
    assert B._github_only_card("pm", card, ["A：合", "B：先不合"]) == ""          # an ordinary PR: not this check's business


def test_her_reply_does_not_clear_a_row_that_needs_her_click(monkeypatch, tmp_path):
    from tests.test_direct_delivery import _setup
    b = _setup(monkeypatch, tmp_path)
    row = b.upsert("p", "pm", ask="设计系统 linter", state="waiting_lu", who="pm", note=f"只能 Lu 在 GitHub 点 Merge {U250}")
    monkeypatch.setattr(M, "lu_only", lambda url, files=None, title=None: "only Lu")
    merged = {"v": False}
    monkeypatch.setattr(app._sc_report, "pr_state", lambda url: merged["v"])
    m = {"id": 700, "sender": "Lu", "type": "chat", "text": f"@pm 行 {row['id']}：A：合"}
    app._sc_board_follow(m, "Lu", m["text"], "p", "chat", True)
    r = b.rows("p")[0]
    assert r["state"] == "waiting_lu" and "还差她在 GitHub 上点" in r["note"] and "#700" in r["note"]
    merged["v"] = True                                                            # she clicked: now an answer is an answer
    b.upsert("p", "pm", id=row["id"], note=f"x {U250}")
    app._sc_board_follow({**m, "id": 701}, "Lu", m["text"], "p", "chat", True)
    assert b.rows("p")[0]["state"] == "doing"


def _m(id, sender, text, hours_ago):
    return {"id": id, "sender": sender, "text": text, "timestamp": NOW - hours_ago * 3600}


def test_all_reviews_passed_and_no_card_for_two_hours():
    base = [_m(1, "review", f"初审通过 192d231（#257）｜{U257}", 26), _m(2, "qa", f"行 98 #257 QA 通过 192d231｜{U257}", 25),
            _m(3, "visualqa", f"#257 视觉通过 192d231｜{U257}", 24)]
    got = M.unsent_cards(base, NOW)
    assert [g["number"] for g in got] == ["257"] and got[0]["msg"] == 3 and 23 < got[0]["hours"] < 25
    assert "还没给 Lu 发合并卡" in M.nudge_text("pm", got[0], "") and "不给「合」的选项" in M.nudge_text("pm", got[0], "only Lu")
    assert M.unsent_cards(base + [_m(4, "pm", f"@Lu 行 98 合并卡｜{U257}", 23)], NOW) == []          # the card went out
    assert M.unsent_cards(base + [_m(4, "pm", f"#257 先不合，排进明早 08:00 的清单｜{U257}", 5)], NOW) == []    # PM said when
    assert M.unsent_cards(base + [_m(4, "visualqa", f"#257 视觉要改 aaa｜{U257}", 1)], NOW) == []    # something came back
    stale = [_m(1, "qa", f"#257 QA 通过 192d231｜{U257}", 40), _m(4, "pm", f"#257 明早 08:00 后发合并卡｜{U257}", 39)]
    assert len(M.unsent_cards(stale, NOW)) == 1                                                     # "明早" does not hold for ever
    assert M.unsent_cards(base[:1], NOW) == []                                                      # QA has not passed
    assert M.unsent_cards([_m(2, "qa", f"QA 通过｜{U257}", 1)], NOW) == []                           # under two hours
    late = base + [_m(9, "dev", f"@Lu 回 #1 行 98：现在不需要你做什么｜{U257}", 30)]                 # said before the passes: no card
    assert len(M.unsent_cards(late, NOW)) == 1


def test_tick_tells_the_pm_once(monkeypatch, tmp_path):
    posted = []
    msgs = [_m(2, "qa", f"行 98 #257 QA 通过 192d231｜{U257}", 5), _m(3, "visualqa", f"视觉通过 192d231｜{U257}", 4),
            _m(5, "qa", "QA 通过 abc｜https://github.com/lujin88/Party-Planner/pull/96", 4)]
    class _Store:
        def get_recent(self, n, channel=None): return msgs if channel == "lu-portfolio" else []
        def add(self, sender, text, **k): posted.append((sender, text, k))
    monkeypatch.setattr(app, "store", _Store())
    monkeypatch.setattr(app, "room_settings", {"channels": ["lu-portfolio", "gratula"], "username": "Lu"})
    monkeypatch.setattr(app, "config", {"team": {"lead": "pm"}})
    monkeypatch.setattr(app, "_MERGE_NUDGED", {})
    monkeypatch.setattr(app, "_MERGE_NUDGED_FILE", tmp_path / "n.json")
    monkeypatch.setattr(app, "_quiet_channel", lambda ch: False)
    monkeypatch.setattr(M, "lu_only", lambda url, files=None, title=None: "")
    monkeypatch.setattr(app._sc_report, "pr_state", lambda url: False)
    sent = asyncio.run(app._sc_merge_card_tick(NOW))
    assert sent == [U257]                                # the Party-Planner PR is QA's to merge: no card owed
    assert posted[0][0] == "Scranton" and posted[0][1].startswith("@pm PR #257") and posted[0][2]["reply_to"] == 3
    assert asyncio.run(app._sc_merge_card_tick(NOW + 600)) == [] and len(posted) == 1
