"""File secret configuration: synthetic values only."""
import pytest
from app.config import Settings

def test_mandatory_file_secret_missing(monkeypatch):
    monkeypatch.delenv('SECRET_KEY_FILE',raising=False)
    with pytest.raises(ValueError,match='JWT secret file'):
        Settings(_env_file=None,REQUIRE_FILE_SECRETS=True)

def test_runtime_files_take_precedence(tmp_path):
    key=tmp_path/'jwt'; key.write_text('synthetic-file-secret-at-least-32-characters')
    ai=tmp_path/'ai'; ai.write_text('synthetic-ai-key-never-used')
    s=Settings(_env_file=None,REQUIRE_FILE_SECRETS=True,SECRET_KEY_FILE=str(key),GOOGLE_API_KEY_FILE=str(ai))
    assert s.SECRET_KEY==key.read_text() and s.GOOGLE_API_KEY==ai.read_text()
