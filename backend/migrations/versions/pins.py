from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute(
        "ALTER TABLE chats ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1))"
    )
    op.execute("CREATE INDEX chat_order ON chats(pinned DESC,updated DESC)")
