"""参考卡 (Lu, 12-15): references and what we take from them before the first version."""
import scranton_refs as rf


REFS = "Duolingo 答对后的角色小跳 https://blog.duolingo.com/building-character/ ：0.3 秒内结束，不挡题目\nMobbin 某屏 #31501：文字先缩后弹"
LEARN = "文字先缩到 80% 再弹到 100%，约 0.3 秒（参考 1）\n角色只在完成时跳一次（参考 1）\n结尾停 1 秒再循环（参考 2）"


def test_write_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(rf, "ROOT", tmp_path)
    assert rf.write("p", "9", "research", "", LEARN)[1]                          # no refs
    assert "where" in rf.write("p", "9", "research", "好看的那个", LEARN)[1]      # no place
    assert rf.write("p", "9", "research", REFS, "一条\n两条")[1]                  # too few points
    assert "taste" in rf.write("p", "9", "research", REFS, LEARN + "\n整体更高级")[1]
    text, err = rf.write("p", "9", "research", REFS, LEARN)
    assert not err and "## 学什么" in text and rf.has("p", 9) and not rf.has("p", 10)
    assert rf.path("p", "行 9") == rf.path("p", 9) == rf.path("p", "#9")


def test_first_version_needs_a_card(tmp_path, monkeypatch):
    import mcp_bridge
    monkeypatch.setattr(rf, "ROOT", tmp_path)

    class _Store:
        def get_recent(self, n, channel=None):
            return [{"sender": "motion", "text": "行 9 v1", "attachments": [{"url": "/uploads/a.mp4"}]}]

    monkeypatch.setattr(mcp_bridge, "store", _Store())
    gate = mcp_bridge._ref_first
    assert "参考卡" in gate("visual", "@visualqa 行 12 v1", "p", "/x/a.png", "")           # new row, no card
    assert gate("motion", "@visualqa 行 9 v2", "p", "", "/x/v2.mp4") == ""                # already in progress
    assert gate("visual", "无参考：只是把定稿导出成 1080×1350，行 12", "p", "/x/a.png", "") == ""
    assert gate("visual", "无参考：原因\n行 12 导出", "p", "/x/a.png", "") == ""            # role-card wording (原因 is 2 chars)
    assert gate("visual", "无参考：导出，行 12", "p", "/x/a.png", "") == ""
    assert "参考卡" in gate("visual", "无参考：\n行 12", "p", "/x/a.png", "")               # empty reason is not a skip
    assert gate("dev", "行 12 截图", "p", "/x/a.png", "") == ""                            # not a maker
    assert gate("visual", "行 12 想法", "p", "", "") == ""                                  # nothing to show
    rf.write("p", "行 12", "research", REFS, LEARN)                                        # same card as 12
    assert gate("visual", "@visualqa 行 12 v1", "p", "/x/a.png", "") == ""
