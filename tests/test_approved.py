"""The approved shelf (Lu 12-07: finished work kept getting redone because nobody could find it)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scranton_approved as ap


def test_what_counts_as_yes():
    for t in ("可以，就这样", "@pm A：A. 可以，往下走（推荐）", "@pm 2A：可以（推荐）", "就用这个", "定稿",
              "好，就这版", "OK", "@motion A：原速节奏可以，保留这版", "@pm A：A. 就用这版，网页静图也换成视频第一帧"):
        assert ap.is_approval(t), t
    assert ap.is_approval("@video 行 90：可以，就这样。")
    for t in ("可以吗？", "还不行", "可以，但是左边再改一下", "不是这个", "为什么没动", "有点慢",
              "@pm D：定帧我不满意。它的弹跳感觉没有做出来", "> 项目经理: A 可以\n@pm 这个还不行",
              "@pm D：可以快一点", "@pm D：BMW 会有新的页面。你觉得小标题要去掉的话是可以去掉的",
              "@visual2 C：我觉得主要内容还是要用白色的 highlight"):
        assert not ap.is_approval(t), t


def test_files_named_in_a_message_are_kept(tmp_path):
    home = tmp_path / "home"
    out = home / "LuJin-Portfolio-worktrees" / "video" / "OUTBOX" / "row90-render"
    out.mkdir(parents=True)
    (out / "final-8s-v7.mp4").write_bytes(b"mp4")
    up = tmp_path / "uploads"; up.mkdir(); (up / "abc.gif").write_bytes(b"gif")
    shelf = ap.Shelf(tmp_path / "approved", home, up)
    msgs = {
        10: {"id": 10, "sender": "video", "channel": "lu-portfolio", "timestamp": time.time(),
             "text": "@Lu 行 90：8 秒动图做好了 video/OUTBOX/row90-render/final-8s-v7.mp4｜预览见附件",
             "attachments": [{"url": "/uploads/abc.gif", "name": "preview.gif"}]},
        11: {"id": 11, "sender": "Lu", "reply_to": 10, "text": "可以，就这样", "timestamp": time.time()},
        12: {"id": 12, "sender": "Lu", "reply_to": 10, "text": "还不行", "timestamp": time.time()},
    }
    item = ap.consider(shelf, msgs[11], msgs.get, "Lu", {"video", "pm"})
    assert item and item["row"] == 90 and len(item["files"]) == 2
    assert all(Path(f).is_file() for f in item["files"])
    assert ap.consider(shelf, msgs[11], msgs.get, "Lu", {"video"}) is None        # once
    assert ap.consider(shelf, msgs[12], msgs.get, "Lu", {"video"}) is None        # not a yes
    idx = (tmp_path / "approved" / "INDEX.md").read_text("utf-8")
    assert "行 90" in idx and "final-8s-v7.mp4" in idx and "可以，就这样" in idx
    assert ap.Shelf(tmp_path / "approved", home, up).search("90")[0]["target"] == 10   # kept on disk


def test_a_yes_to_the_pms_card_keeps_the_teammates_file(tmp_path):
    home = tmp_path / "h"; (home / ".scranton" / "OUTBOX").mkdir(parents=True)
    (home / ".scranton" / "OUTBOX" / "a.png").write_bytes(b"png")
    shelf = ap.Shelf(tmp_path / "ap", home, tmp_path / "up")
    msgs = {1: {"id": 1, "sender": "visual", "channel": "c", "text": "图在 OUTBOX/a.png"},
            2: {"id": 2, "sender": "pm", "channel": "c", "reply_to": 1, "text": "@Lu A 用 B 改"},
            3: {"id": 3, "sender": "Lu", "reply_to": 2, "text": "A：可以", "timestamp": time.time()}}
    assert ap.consider(shelf, msgs[3], msgs.get, "Lu", {"visual", "pm"})["by"] == "visual"


def test_at_teammate_with_a_row_finds_its_delivery(tmp_path):
    home = tmp_path / "h"; d = home / "X-worktrees" / "video" / "OUTBOX"; d.mkdir(parents=True)
    (d / "v7.mp4").write_bytes(b"x")
    shelf = ap.Shelf(tmp_path / "ap", home, tmp_path / "up")
    chan = [{"id": 5, "sender": "video", "channel": "c", "text": "行 90 v6 OUTBOX/v6.mp4"},
            {"id": 6, "sender": "video", "channel": "c", "text": "行 90 定稿 OUTBOX/v7.mp4"},
            {"id": 7, "sender": "pm", "channel": "c", "text": "行 91 OUTBOX/v7.mp4"}]
    lu = {"id": 8, "sender": "Lu", "channel": "c", "text": "@video 行 90：可以，就这样。", "timestamp": time.time()}
    item = ap.consider(shelf, lu, {m["id"]: m for m in chan}.get, "Lu", {"video", "pm"}, recent=lambda ch: chan)
    assert item and item["target"] == 6 and item["row"] == 90


def test_named_path_that_is_not_on_disk_does_not_block_the_real_file(tmp_path):
    """A later '行 90 OUTBOX/v8.mp4' while v8 is still exporting used to return None and skip v7,
    so the shelf stayed empty and the approved cut was redone (the 12-07 E.ON case)."""
    home = tmp_path / "h"
    d = home / "X-worktrees" / "video" / "OUTBOX"
    d.mkdir(parents=True)
    (d / "v7.mp4").write_bytes(b"keep-me")
    shelf = ap.Shelf(tmp_path / "ap", home, tmp_path / "up")
    chan = [{"id": 5, "sender": "video", "channel": "c", "text": "行 90 定稿 OUTBOX/v7.mp4"},
            {"id": 6, "sender": "video", "channel": "c", "text": "行 90 还在导出 OUTBOX/v8.mp4"}]
    lu = {"id": 8, "sender": "Lu", "channel": "c", "text": "@video 行 90：可以，就这样。", "timestamp": time.time()}
    item = ap.consider(shelf, lu, {m["id"]: m for m in chan}.get, "Lu", {"video"}, recent=lambda ch: chan)
    assert item and item["target"] == 5
    assert Path(item["files"][0]).read_bytes() == b"keep-me"


def test_over_cap_file_is_not_recorded_as_an_empty_yes(tmp_path, monkeypatch):
    home = tmp_path / "h"
    d = home / "X-worktrees" / "video" / "OUTBOX"
    d.mkdir(parents=True)
    (d / "huge.mp4").write_bytes(b"x" * 100)
    monkeypatch.setattr(ap, "MAX_BYTES", 10)
    shelf = ap.Shelf(tmp_path / "ap", home, tmp_path / "up")
    target = {"id": 1, "sender": "video", "channel": "c", "text": "行 90 OUTBOX/huge.mp4"}
    yes = {"id": 2, "sender": "Lu", "reply_to": 1, "text": "可以，就这样", "timestamp": time.time()}
    assert ap.consider(shelf, yes, {1: target}.get, "Lu", {"video"}) is None
    assert shelf.items == []
    assert list((tmp_path / "ap").glob("*-row90*")) == []
