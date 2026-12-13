import json
import threading

import safe_io
import scranton_approved
import scranton_due


def test_load_json_quarantines_half_written_file(tmp_path):
    p = tmp_path / "index.json"
    p.write_text('[{"approval": 1}, {"appro', "utf-8")
    assert safe_io.load_json(p, []) == []
    assert not p.exists()
    kept = list(tmp_path.glob("index.json.corrupt-*"))
    assert len(kept) == 1 and "appro" in kept[0].read_text("utf-8")


def test_load_json_missing_is_default(tmp_path):
    assert safe_io.load_json(tmp_path / "nope.json", {}) == {}


def test_shelf_broken_index_is_not_overwritten(tmp_path):
    root = tmp_path / "approved"
    root.mkdir()
    (root / "index.json").write_text("[{", "utf-8")
    shelf = scranton_approved.Shelf(root, tmp_path, tmp_path / "uploads")
    assert shelf.items == []
    assert list(root.glob("index.json.corrupt-*"))


def test_shelf_parallel_adds_keep_every_item(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    up.mkdir()
    (up / "p.png").write_bytes(b"png")
    shelf = scranton_approved.Shelf(tmp_path / "approved", tmp_path, up)

    def add(i):
        shelf.add({"id": i, "sender": "Lu", "text": "可以", "timestamp": i},
                  {"id": 1000 + i, "sender": "visual", "text": f"v{i}", "channel": "general",
                   "attachments": [{"url": "/uploads/p.png", "name": "p.png"}]})

    ts = [threading.Thread(target=add, args=(i,)) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    saved = json.loads((tmp_path / "approved" / "index.json").read_text("utf-8"))
    assert len(shelf.items) == len(saved) == 20
    assert len({i["approval"] for i in shelf.items}) == len(shelf.items)


def test_duebook_survives_broken_file(tmp_path):
    p = tmp_path / "due.json"
    p.write_text("{", "utf-8")
    book = scranton_due.DueBook(p)
    assert book.items == {}
