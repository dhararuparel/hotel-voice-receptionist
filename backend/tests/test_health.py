from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.database import init_db
from app.main import app


def test_health_endpoint_returns_expected_payload() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "Hotel AI Voice Receptionist",
    }


def test_cors_allows_localhost_3000() -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/health",
            headers={"Origin": "http://localhost:3000"},
        )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_sqlite_initialization(tmp_path: Path) -> None:
    db_file = tmp_path / "test_hotel.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        init_db(test_engine)
        assert db_file.exists()
        with test_engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar_one()
        assert result == 1
    finally:
        test_engine.dispose()
