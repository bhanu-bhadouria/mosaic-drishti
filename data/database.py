from config.settings import settings
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.orm import sessionmaker, Session

engine = create_engine(settings.DATABASE_URL, echo=False, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def read_only_sessionmaker(bind: Engine | Connection) -> sessionmaker[Session]:
    """A session factory whose transactions Postgres refuses to write in.

    Every transaction runs as SET TRANSACTION READ ONLY, so an INSERT, UPDATE or
    DELETE fails instead of silently changing data.
    """
    return sessionmaker(
        bind=bind.execution_options(postgresql_readonly=True),
        autocommit=False,
        autoflush=False,
    )


ReadSessionLocal = read_only_sessionmaker(engine)


def get_session() -> Session:
    """Return a new database session. Caller is responsible for closing it."""
    return SessionLocal()


def get_read_session() -> Session:
    """Return a new read-only session, for agent tools. Caller closes it."""
    return ReadSessionLocal()
