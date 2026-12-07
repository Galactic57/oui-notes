import io
import json
import zipfile

import pytest

from app import security
from app.config import Settings
from app.main import create_app
from helpers import ADMIN_PASSWORD, USER_PASSWORD, Api

# Cheap Argon2 parameters keep the suite fast; production uses the library defaults.
security.configure_hasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def settings(tmp_path):
  return Settings(
    storage_root=tmp_path / "storage",
    admin_initial_password=ADMIN_PASSWORD,
    background_jobs=False,
    max_upload_mb=5,
  )


@pytest.fixture
def app(settings):
  return create_app(settings)


@pytest.fixture
def admin(app):
  api = Api(app)
  assert api.login("oui", ADMIN_PASSWORD).status_code == 200
  return api


@pytest.fixture
def make_user(app, admin):
  def factory(username, password=USER_PASSWORD):
    response = admin.post("/api/admin/users", json={"username": username, "password": password})
    assert response.status_code == 201, response.text
    api = Api(app)
    assert api.login(username, password).status_code == 200
    return api

  return factory


@pytest.fixture
def alice(make_user):
  return make_user("alice")


@pytest.fixture
def bob(make_user):
  return make_user("bob")


@pytest.fixture
def make_zip():
  """Build an in-memory ZIP from {name: bytes | str | dict | list}."""

  def build(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
      for name, content in members.items():
        if isinstance(content, (dict, list)):
          content = json.dumps(content)
        if isinstance(content, str):
          content = content.encode()
        archive.writestr(name, content)
    return buffer.getvalue()

  return build
