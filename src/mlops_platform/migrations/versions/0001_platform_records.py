"""Platform records as of MF-070.

Creates every table the platform keeps. Databases created by earlier
versions, which built tables on start-up, already have some of them: those
tables are kept and only missing columns are added, so upgrading needs no
manual step.

Revision ID: 0001
Revises:
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TEXT, INT, FLOAT = sa.Text, sa.Integer, sa.Float


def col(
    name: str,
    kind: type[sa.types.TypeEngine[Any]] = TEXT,
    *,
    null: bool = True,
    default: str | None = None,
    **kw: Any,
) -> sa.Column[Any]:
    return sa.Column(name, kind(), nullable=null, server_default=default, **kw)


TABLES = {
    "projects": [
        col("id", primary_key=True, null=False),
        col("description", null=False, default=""),
        col("config_path", null=False),
        col("created_at", null=False),
    ],
    "operations": [
        col("id", primary_key=True, null=False),
        col("kind", null=False),
        col("status", null=False),
        col("project_id"),
        col("created_at", null=False),
        col("started_at"),
        col("finished_at"),
        col("result"),
        col("error"),
    ],
    "api_tokens": [
        col("name", primary_key=True, null=False),
        col("role", null=False),
        col("token_hash", null=False, unique=True),
        col("created_at", null=False),
        col("revoked_at"),
    ],
    "audit_log": [
        col("id", INT, primary_key=True, autoincrement=True, null=False),
        col("at", null=False),
        col("actor", null=False),
        col("role"),
        col("method", null=False),
        col("path", null=False),
        col("status_code", INT, null=False),
        col("outcome", null=False),
        col("request_id", null=False),
    ],
    "deployment_events": [
        col("id", INT, primary_key=True, autoincrement=True, null=False),
        col("deployment_id", null=False),
        col("status", null=False),
        col("message"),
        col("at", null=False),
    ],
    "deployments": [
        col("id", primary_key=True, null=False),
        col("model_name", null=False),
        col("model_version", null=False),
        col("status", null=False),
        col("endpoint"),
        col("container_name"),
        col("port", INT),
        col("error"),
        col("created_at", null=False),
        col("updated_at", null=False),
        col("backend", null=False, default="docker"),
    ],
    "releases": [
        col("id", primary_key=True, null=False),
        col("model_name", null=False),
        col("model_version", null=False),
        col("model_run_id", null=False),
        col("environment", null=False),
        col("image", null=False),
        col("image_digest", null=False),
        col("image_ref", null=False),
        col("state", null=False),
        col("requested_by", null=False),
        col("requested_at", null=False),
        col("notes", null=False, default=""),
        col("decided_by"),
        col("decided_at"),
        col("decision"),
        col("decision_reason"),
        col("deployment_id"),
        col("history", null=False, default="[]"),
        col("role", null=False, default="champion"),
        col("deploy_config", null=False, default="{}"),
    ],
    "release_slots": [
        col("environment", primary_key=True, null=False),
        col("model_name", primary_key=True, null=False),
        col("role", primary_key=True, null=False),
        col("release_id", null=False),
        col("model_version", null=False),
        col("image_digest", null=False),
        col("deployment_id", null=False),
        col("registry_alias", null=False),
        col("previous_release_id"),
        col("updated_at", null=False),
    ],
    "canary_runs": [
        col("id", primary_key=True, null=False),
        col("champion_deployment", null=False),
        col("challenger_deployment", null=False),
        col("status", null=False),
        col("policy", null=False),
        col("stages", null=False, default="[]"),
        col("failure_reason"),
        col("recovery_seconds", FLOAT),
        col("started_at", null=False),
        col("finished_at"),
    ],
    "drift_checks": [
        col("id", primary_key=True, null=False),
        col("deployment_id", null=False),
        col("model_name", null=False),
        col("model_version", null=False),
        col("checked_at", null=False),
        col("window_hours", INT, null=False),
        col("rows", INT, null=False),
        col("status", null=False),
        col("features", null=False),
        col("reference", null=False),
    ],
}

INDEXES = [
    ("ix_deployment_events_deployment", "deployment_events", ["deployment_id"]),
    ("ix_operations_project", "operations", ["project_id"]),
    ("ix_drift_checks_deployment", "drift_checks", ["deployment_id", "checked_at"]),
]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    for name, columns in TABLES.items():
        if name not in existing:
            op.create_table(name, *columns)
            continue
        present = {c["name"] for c in inspector.get_columns(name)}
        for column in columns:
            if column.name not in present:
                op.add_column(name, column.copy())
    for index, table, index_columns in INDEXES:
        present = {str(i["name"]) for i in sa.inspect(op.get_bind()).get_indexes(table)}
        if index not in present:
            op.create_index(index, table, index_columns)


def downgrade() -> None:
    for name in reversed(list(TABLES)):
        op.drop_table(name)
