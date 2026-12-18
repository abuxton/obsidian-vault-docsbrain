from docsbrain.adapters.snooty import latest_folder, vote_base


def test_latest_folder_prefers_the_served_release():
    assert latest_folder(["current", "upcoming", "v6.x"]) == "current"
    assert latest_folder(["manual", "upcoming", "v7.0", "v8.0"]) == "manual"
    assert latest_folder(["v1.31", "v1.33", "v1.32"]) == "v1.33"
    assert latest_folder(["v1.9", "v1.10"]) == "v1.10"
    assert latest_folder(["upcoming"]) is None


def test_vote_base_finds_the_url_prefix():
    slugs = {"", "connect", "connect/mongoclient", "crud/insert"}
    urls = ["/docs/drivers/node/current", "/docs/drivers/node/current/connect",
            "/docs/drivers/node/current/connect/mongoclient", "/docs/elsewhere/x"]
    assert vote_base(urls, slugs) == "/docs/drivers/node/current"
