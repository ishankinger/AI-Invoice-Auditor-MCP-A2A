"""
SQLAlchemy engine/session setup for the Postgres-backed invoice data.

Reads the connection string from the DATABASE_URL env var so credentials
never need to be hard-coded or committed.
"""

import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

DATABASE_URL= os.environ["DATABASE_URL"]

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)
