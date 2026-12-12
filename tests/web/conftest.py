import pytest
from fastapi.testclient import TestClient

from cognia.testing.fakes import build_fake_service
from cognia.web.app import create_app

PORT = 8765
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = "test-session-token-0123456789"


class Api:
    def __init__(self, svc):
        self.svc = svc
        self.client = TestClient(create_app(svc, session_token=TOKEN, port=PORT), base_url=ORIGIN)
        self.csrf = None

    def boot(self):
        self.client.get("/")
        self.csrf = self.client.get("/api/session").json()["csrf"]
        return self

    @property
    def h(self):
        return {"Origin": ORIGIN, "X-CSRF-Token": self.csrf}

    def post(self, path, body=None, **kw):
        return self.client.post(path, json=body if body is not None else {}, headers=self.h, **kw)

    def get(self, path, **kw):
        return self.client.get(path, **kw)


@pytest.fixture
def api(tmp_path):
    return Api(build_fake_service(tmp_path)).boot()
