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
    monkeypatch.setattr(im, "CHAIN_FILE", tmp_path / "chain.json")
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
    r = im.make("visual", "只把标题改成 AI Teams，其他不动", [str(ref)], size="2K", aspect="16:9", name="row90 v3")
    assert r["ok"] and r["usd"] == im.PRICE["2K"]
    assert open(r["path"], "rb").read().startswith(b"\x89PNG")
    req = sent[0]
    assert KEY not in req["url"] and req["headers"].get("X-goog-api-key") == KEY
    assert "gemini-nano-banana-3" in req["url"]
    assert req["body"]["generationConfig"]["imageConfig"] == {"imageSize": "2K", "aspectRatio": "16:9"}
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


def test_unknown_field_tries_v1beta_then_words(here, monkeypatch):
    """Live 12-11: v1 refused imageConfig.background."""
    im.set_key(KEY)
    bad = (400, {"error": {"message": 'Invalid JSON payload received. Unknown name "background" at \'generation_config.image_config\': Cannot find field.'}})
    sent = _fake(monkeypatch, [bad, bad, bad, OK])     # interactions, v1, v1beta, then in words
    r = im.make("visual", "cut out the laptop", background="transparent")
    assert r["ok"] and sent[0]["url"].endswith("/interactions") and "/v1beta/" in sent[3]["url"]
    assert "background" not in sent[3]["body"]["generationConfig"]["imageConfig"]
    assert "transparent background" in sent[3]["body"]["contents"][0]["parts"][0]["text"]
    assert im.spent() == pytest.approx(im.PRICE["1K"])


def test_v1beta_alone_fixes_it(here, monkeypatch):
    im.set_key(KEY)
    bad = (400, {"error": {"message": 'Unknown name "background"'}})
    sent = _fake(monkeypatch, [bad, bad, OK])
    assert im.make("visual", "a", background="transparent")["ok"]
    assert sent[2]["body"]["generationConfig"]["imageConfig"]["background"] == "transparent"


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


def test_layer_split_keeps_every_picture_and_bills_each(here, monkeypatch):
    im.set_key(KEY)
    parts = [{"text": "layers"}] + [{"inlineData": {"mimeType": "image/png", "data": PNG}} for _ in range(4)]
    _fake(monkeypatch, [(200, {"candidates": [{"content": {"parts": parts}}]})])
    r = im.make("visual", "Split into layers: background, girl, title", name="row8")
    assert r["ok"] and len(r["paths"]) == 4 and r["paths"][0].endswith("-layer1.png")
    assert r["usd"] == pytest.approx(4 * im.PRICE["1K"]) and im.spent() == pytest.approx(4 * im.PRICE["1K"])


def test_used_up_prepaid_credit_says_so(here, monkeypatch):
    im.set_key(KEY)
    _fake(monkeypatch, [(429, {"error": {"message": "Your prepayment credits are depleted. Please go to AI Studio"}})])
    assert "prepaid Google credit is used up" in im.make("visual", "a")["error"]


IOK = (200, {"id": "int_1", "outputs": [{"type": "text", "text": "done"}, {"type": "image", "mime_type": "image/png", "data": PNG}]})


def test_transparent_goes_to_interactions(here, monkeypatch):
    im.set_key(KEY)
    sent = _fake(monkeypatch, [IOK])
    r = im.make("visual", "cut out the laptop", background="transparent", size="2K")
    assert r["ok"] and sent[0]["url"].endswith("/v1beta/interactions")
    assert sent[0]["headers"].get("Api-revision") == "2026-05-20"
    assert sent[0]["body"]["response_format"] == {"type": "image", "mime_type": "image/png", "image_size": "2K", "background": "transparent"}


def test_mask_edit_sends_base_then_mask(here, monkeypatch):
    im.set_key(KEY)
    base, mask, ref = here / "base.png", here / "mask.png", here / "ref.png"
    for f, b in ((base, b"\x89PNGbase"), (mask, b"\x89PNGmask"), (ref, b"\x89PNGref")):
        f.write_bytes(b)
    sent = _fake(monkeypatch, [IOK])
    r = im.make("visual", "make her shorter", [str(base), str(ref)], mask=str(mask))
    assert r["ok"]
    parts = sent[0]["body"]["input"]
    assert [p.get("annotations", [{}])[0].get("reference_type") for p in parts[1:]] == ["base_image", "mask", None]
    assert "previous_interaction_id" not in sent[0]["body"]
    assert "A mask needs" in im.make("visual", "x", mask=str(mask))["error"]


def test_continue_from_remembers_the_turn_and_falls_back(here, monkeypatch):
    im.set_key(KEY)
    sent = _fake(monkeypatch, [IOK])
    first = im.make("visual", "a hero picture", background="transparent")
    # Lu's chat copy of the same picture has another path but the same bytes
    copy = here / "copy.png"
    copy.write_bytes(open(first["path"], "rb").read())
    sent2 = _fake(monkeypatch, [IOK])
    assert im.make("visual", "only the title: Scranton", continue_from=str(copy))["ok"]
    assert sent2[0]["body"]["previous_interaction_id"] == "int_1"
    assert len([p for p in sent2[0]["body"]["input"] if p["type"] == "image"]) == 0
    # Google forgot that turn: the picture itself is sent instead
    sent3 = _fake(monkeypatch, [(404, {"error": {"message": "Interaction not found"}}), IOK])
    r3 = im.make("visual", "again", continue_from=str(copy))
    assert r3["ok"], r3
    assert "previous_interaction_id" not in sent3[1]["body"]
    assert sent3[1]["body"]["input"][1]["type"] == "image"


def test_our_own_input_is_never_taken_as_output(here, monkeypatch):
    im.set_key(KEY)
    base = here / "b.png"
    base.write_bytes(base64.b64decode(PNG))
    echo = (200, {"id": "x", "input": [{"type": "image", "data": PNG}], "steps": [{"type": "user_input", "content": [{"type": "image", "data": "QUJD"}]}],
                  "outputs": [{"type": "image", "data": base64.b64encode(b"new").decode()}]})
    _fake(monkeypatch, [echo])
    r = im.make("visual", "x", [str(base)], background="transparent")
    assert r["ok"] and len(r["paths"]) == 1 and open(r["path"], "rb").read() == b"new"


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
    """Layer-split keeps every picture; a thought sketch must not become path or a billed extra layer."""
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
    assert not r["path"].endswith("-layer1.png")
    assert r["usd"] == pytest.approx(im.PRICE["1K"]) and im.spent() == pytest.approx(im.PRICE["1K"])


def test_refund_uses_reservation_day_across_midnight(here, monkeypatch):
    im.set_key(KEY)
    days = iter(["2026-12-10", "2026-12-11"])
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
    monkeypatch.setattr(im, "_safe_name", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("disk")))
    r = im.make("visual", "a")
    assert not r["ok"] and "disk" in r["error"]
    assert im.spent() == 0
