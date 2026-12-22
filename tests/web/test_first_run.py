from unittest.mock import Mock

from fastapi.testclient import TestClient

from cognia.contracts.ports import NotFound
from cognia.web.app import COOKIE, create_app


def test_imp7_web_storage_failure_has_safe_action():
    service = Mock()
    service.doctor.side_effect = NotFound("private-detail")
    app = create_app(service, session_token="fixture")
    with TestClient(app, base_url="http://127.0.0.1:9000") as client:
        client.cookies.set(COOKIE, "fixture")
        response = client.get("/api/doctor")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "STORAGE_UNAVAILABLE"
    assert "--data-root" in error["action"]
    assert "private-detail" not in response.text


def test_web_busy_namespace_says_already_running():
    from cognia.storage.namespace import NamespaceBusy

    service = Mock()
    service.doctor.side_effect = NamespaceBusy("private-detail")
    app = create_app(service, session_token="fixture")
    with TestClient(app, base_url="http://127.0.0.1:9000") as client:
        client.cookies.set(COOKIE, "fixture")
        response = client.get("/api/doctor")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "BUSY"
    assert error["message"] == ("Cognia is already running on this data root "
                                "(another cognia command or cognia web). Close it, then retry.")
    assert error["action"] == "Close the other cognia window, or use a different --data-root."
    assert "private-detail" not in response.text
