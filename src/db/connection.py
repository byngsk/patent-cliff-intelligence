"""Database connection and session management."""
import os
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, declarative_base
from loguru import logger

Base = declarative_base()

def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "postgresql+psycopg2://byngsk@localhost/patent_cliff")
    return url

def create_db_engine():
    url = get_database_url()
    engine = create_engine(url, echo=False, pool_pre_ping=True)
    return engine

engine = create_db_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Create all tables and enable pgvector extension."""
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    logger.info("Database initialized successfully")
