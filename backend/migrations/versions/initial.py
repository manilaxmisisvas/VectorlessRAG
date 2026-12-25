from pathlib import Path

from alembic import op

revision = "001"
down_revision = None


def upgrade():
    if not op.get_bind().exec_driver_sql("pragma user_version").scalar():
        for statement in Path("schema.sql").read_text().split(";"):
            if statement.strip():
                op.execute(statement)
