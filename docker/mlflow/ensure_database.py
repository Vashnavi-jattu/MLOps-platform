"""Create a PostgreSQL database for MLflow if it is missing.

Usage: python ensure_database.py NAME

Connects to the server in MLFLOW_BACKEND_STORE_URI (using its maintenance
database "postgres") and creates NAME. In Azure, Terraform creates the
databases, so this does nothing there.
"""

import os
import sys
from urllib.parse import urlsplit, urlunsplit

import psycopg

name = sys.argv[1]
parts = urlsplit(os.environ["MLFLOW_BACKEND_STORE_URI"].replace("+psycopg", ""))
admin_url = urlunsplit(parts._replace(path="/postgres"))
with psycopg.connect(admin_url, autocommit=True) as connection:
    exists = connection.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
    ).fetchone()
    if not exists:
        connection.execute(f'CREATE DATABASE "{name}"')
        print(f"Created database '{name}'.")
    else:
        print(f"Database '{name}' exists.")
