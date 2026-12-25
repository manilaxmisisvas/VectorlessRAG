from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute(
        "CREATE TABLE drafts(doc TEXT PRIMARY KEY REFERENCES docs ON DELETE CASCADE, body TEXT NOT NULL)"
    )
