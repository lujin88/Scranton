"""make_image: Nano Banana 3 with Lu's key, daily limit, ledger (Lu, 12-10)."""
import base64
import io
import json
import urllib.error

import pytest

import scranton_image as im

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.setattr(im, "KEY_FILE", tmp_path / "keys" / "google-image")
    monkeypatch.setattr(im, "SETTINGS_FILE", tmp_path / "image-gen.json")
    monkeypatch.setattr(im, "LEDGER", tmp_path / "image-spend.jsonl")
    monkeypatch.setattr(im, "OUT_DIR", tmp_path / "images")
    return tmp_path


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake(monkeypatch, replies):
    """replies: list of (code, dict). Records each request."""
    sent = []

    def urlopen(req, timeout=0):
        sent.append({"url": req.full_url, "headers": dict(req.header_items()), "body": json.loads(req.data)})
        code, data = replies.pop(0)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(json.dumps(data).encode()))
        return _Resp(json.dumps(data).encode())
    monkeypatch.setattr(im.urllib.request, "urlopen", urlopen)
    return sent


OK = (200, {"candidates": [{"content": {"parts": [{"text": "here"}, {"inlineData": {"mimeType": "image/png", "data": PNG}}]}}]})
KEY = "AIza" + "x" * 35


def test_key_saved_private_and_checked(here):
    assert im.set_key("short")
    assert im.set_key(KEY) == ""
    assert im.get_key() == KEY
    assert oct(im.KEY_FILE.stat().st_mode & 0o777) == "0o600"
    assert im.summary()["last4"] == KEY[-4:] and "key" not in json.dumps(im.summary()).lower().replace("last4", "")
    assert im.set_key("") == "" and not im.get_key()


def test_makes_picture_sends_key_in_header_and_counts(here, monkeypatch):
    im.set_key(KEY)
    sent = _fake(monkeypatch, [OK])
    ref = here / "ref.png"
    ref.write_bytes(b"\x89PNG....")
    r = im.make("visual", "只把标题改成 AI Teams，其他不动", [str(ref)], size="2K", aspect="16:9", background="transparent", name="row90 v3")
    assert r["ok"] and r["usd"] == im.PRICE["2K"]
    assert open(r["path"], "rb").read().startswith(b"\x89PNG")
    req = sent[0]
    assert KEY not in req["url"] and req["headers"].get("X-goog-api-key") == KEY
    assert "gemini-nano-banana-3" in req["url"]
    cfg = req["body"]["generationConfig"]["imageConfig"]
    assert cfg == {"imageSize": "2K", "aspectRatio": "16:9", "background": "transparent"}
    assert len(req["body"]["contents"][0]["parts"]) == 2
    assert im.spent() == pytest.approx(im.PRICE["2K"])
    assert im.summary()["today_images"] == 1


def test_daily_limit_refuses_before_calling(here, monkeypatch):
    im.set_key(KEY)
    im.save_settings(daily_usd=0.05)
    sent = _fake(monkeypatch, [OK, OK])
    assert im.make("visual", "a", size="1K")["ok"]
    r = im.make("visual", "b", size="1K")
    assert not r["ok"] and "limit" in r["error"] and len(sent) == 1


def test_failed_call_costs_nothing(here, monkeypatch):
    im.set_key(KEY)
    _fake(monkeypatch, [(500, {"error": {"message": "boom"}})])
    r = im.make("visual", "a")
    assert not r["ok"] and "boom" in r["error"]
    assert im.spent() == 0


def test_bad_key_and_429_say_stop(here, monkeypatch):
    im.set_key(KEY)
    _fake(monkeypatch, [(403, {"error": {"message": "nope"}}), (429, {"error": {"message": "slow"}})])
    assert "Don't retry" in im.make("visual", "a")["error"]
    assert "don't retry" in im.make("visual", "a")["error"]


def test_falls_back_to_response_format(here, monkeypatch):
    im.set_key(KEY)
    sent = _fake(monkeypatch, [(400, {"error": {"message": "Unknown name \"imageConfig\""}}), OK])
    assert im.make("visual", "a", aspect="1:1")["ok"]
    assert sent[1]["body"]["generationConfig"]["responseFormat"] == {"image": {"imageSize": "1K", "aspectRatio": "1:1"}}


def test_only_picture_makers_and_checks_inputs(here, monkeypatch):
    im.set_key(KEY)
    assert "picture makers" in im.make("visualqa", "a")["error"]
    assert "picture makers" in im.make("dev", "a")["error"]
    sent = _fake(monkeypatch, [OK])
    assert im.make("visual-2", "a")["ok"] and len(sent) == 1
    assert "not found" in im.make("visual", "a", ["/nope.png"])["error"]
    assert "size" in im.make("visual", "a", size="3K")["error"]
    txt = here / "a.txt"
    txt.write_text("x")
    assert "only PNG" in im.make("visual", "a", [str(txt)])["error"]


def test_no_key_says_who_adds_it(here):
    assert "Settings" in im.make("visual", "a")["error"]


def test_truncated_google_body_refunds(here, monkeypatch):
    """A dropped 4K/8K body is truncated JSON. Raising from json.loads used to keep the reservation."""
    im.set_key(KEY)

    def urlopen(req, timeout=0):
        return _Resp(b'{"candidates":[{"content":{"parts":[{"inlineData":{"data":"')

    monkeypatch.setattr(im.urllib.request, "urlopen", urlopen)
    r = im.make("visual", "a")
    assert not r["ok"] and "not JSON" in r["error"]
    assert im.spent() == 0


def test_skips_thought_sketch_keeps_finished_picture(here, monkeypatch):
    im.set_key(KEY)
    sketch = base64.b64encode(b"SKETCH").decode()
    _fake(monkeypatch, [(200, {"candidates": [{"content": {"parts": [
        {"thought": True, "inlineData": {"mimeType": "image/png", "data": sketch}},
        {"text": "done"},
        {"inlineData": {"mimeType": "image/png", "data": PNG}},
    ]}}]})])
    r = im.make("visual", "a")
    assert r["ok"]
    body = open(r["path"], "rb").read()
    assert body.startswith(b"\x89PNG") and b"SKETCH" not in body
    assert r["path"].endswith(".png")


def test_jpeg_uses_jpg_extension(here, monkeypatch):
    im.set_key(KEY)
    jpg = base64.b64encode(b"\xff\xd8\xfffake").decode()
    _fake(monkeypatch, [(200, {"candidates": [{"content": {"parts": [
        {"inlineData": {"mimeType": "image/jpeg", "data": jpg}},
    ]}}]})])
    r = im.make("visual", "a", name="cover")
    assert r["ok"] and r["path"].endswith(".jpg")
    assert open(r["path"], "rb").read().startswith(b"\xff\xd8\xff")


def test_refund_uses_reservation_day_across_midnight(here, monkeypatch):
    im.set_key(KEY)
    days = iter(["2026-12-10", "2026-12-11", "2026-12-11", "2026-12-11"])
    monkeypatch.setattr(im, "_day", lambda *_a, **_k: next(days, "2026-12-11"))
    _fake(monkeypatch, [(500, {"error": {"message": "boom"}})])
    r = im.make("visual", "a")
    assert not r["ok"]
    rows = [json.loads(line) for line in im.LEDGER.read_text().splitlines() if line.strip()]
    assert [row["day"] for row in rows] == ["2026-12-10", "2026-12-10"]
    assert im.spent("2026-12-10") == 0
    assert im.spent("2026-12-11") == 0


def test_unexpected_error_after_reserve_refunds(here, monkeypatch):
    im.set_key(KEY)
    _fake(monkeypatch, [OK])
    monkeypatch.setattr(im, "_picture_from", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("disk")))
    r = im.make("visual", "a")
    assert not r["ok"] and "disk" in r["error"]
    assert im.spent() == 0
