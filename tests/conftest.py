from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db, get_session_factory
from app.main import app


@pytest.fixture(scope="session")
def test_engine() -> Generator[Engine, None, None]:
    settings = get_settings()
    test_engine = create_engine(
        settings.test_database_url,
        pool_pre_ping=True,
    )

    with test_engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        Base.metadata.drop_all(connection)
        Base.metadata.create_all(connection)

    yield test_engine

    with test_engine.begin() as connection:
        Base.metadata.drop_all(connection)
    test_engine.dispose()


@pytest.fixture(autouse=True)
def clean_catalog(test_engine: Engine) -> Generator[None, None, None]:
    with test_engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE notification_jobs, push_installations, "
                "notification_preferences, data_source_records, performances, venues "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture
def db_session(test_engine: Engine) -> Generator[Session, None, None]:
    testing_session = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )
    with testing_session() as session:
        yield session


@pytest.fixture
def client(test_engine: Engine) -> Generator[TestClient, None, None]:
    testing_session = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        with testing_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: testing_session
    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
