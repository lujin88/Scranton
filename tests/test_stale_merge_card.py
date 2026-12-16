import scranton_merges as m


def test_pages_changed_on_main_make_the_card_stale():
    files = ["app/lab/party-planner/party-planner-page.tsx", "app/index/page.tsx", "app/globals.css"]
    assert "app/lab/party-planner" in m.stale_pictures("https://github.com/o/r/pull/1", files, (28, ["app/lab/party-planner/party-planner-page.tsx"]))
    assert m.stale_pictures("https://github.com/o/r/pull/1", files, (3, ["docs/x.md", "scripts/y.sh"])) == ""
    assert m.stale_pictures("https://github.com/o/r/pull/1", files, (0, [])) == ""
    assert m.stale_pictures("https://github.com/o/r/pull/1", files, None) == ""
