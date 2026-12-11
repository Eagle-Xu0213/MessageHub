from fastapi.testclient import TestClient

from messagehub.app import app


def test_mira_full_workbench_keeps_embed_mode_through_navigation():
    client = TestClient(app)
    workbench = client.get("/?embed=mira")
    assert workbench.status_code == 200
    assert "data-embedded-workbench" in workbench.text
    assert 'id="dsh-switch"' not in workbench.text
    assert 'data-dsh-mode=""' in workbench.text
    assert 'href="/select?embed=mira"' in workbench.text
    assert 'href="/live?embed=mira"' in workbench.text
    assert 'href="/brief?embed=mira"' in workbench.text

    for route in ("/select", "/live"):
        page = client.get(route + "?embed=mira")
        assert page.status_code == 200
        assert 'href="/?embed=mira"' in page.text
        assert 'href="/?embed=mira"' not in client.get(route).text

    assert client.get("/brief?embed=mira", follow_redirects=False).headers["location"] == "/?embed=mira"
    assert client.get("/brief", follow_redirects=False).headers["location"] == "/"
