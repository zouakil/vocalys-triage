import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="triage_test_")
_db = f"sqlite:///{_tmp}/t.db".replace("\\", "/")
if os.getenv("TEST_POSTGRES"):  # same engine as the real application; needs: python -m stress.stack infra
    from stress.stack import database
    _db = database("pytest")
os.environ.update(DATABASE_URL=_db, DATA_DIR=_tmp, TRIAGE_BACKGROUND="0", DEMO="1")

import pytest
from fastapi.testclient import TestClient

from app import ai, service
from app.main import app


@pytest.fixture(scope="session")
def api():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def as_user(api):
    def login(name):
        t = api.post("/api/login", json={"username": name, "password": "demo"}).json()["token"]
        return {"headers": {"Authorization": f"Bearer {t}"}}
    return login


def analysis(level="4", **over):
    return {"triage_level": level, "complaint": "test", "symptoms": [], "justification": "test", "pathway": "doctor",
            "red_flags": [], "imaging": [], "trauma": {}, "questions": [], "atmist": {}} | over


@pytest.fixture
def fake_ai(monkeypatch):
    def install(result=None, error=None):
        def structure(*a):
            if error:
                raise error
            return result or analysis()
        monkeypatch.setattr(ai, "structure", structure)
    return install


@pytest.fixture
def drain():
    def run():
        while service.process_next():
            pass
    return run
