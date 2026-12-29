"""Private, expiring, membership-owned conversation references."""

import sqlalchemy as sa
from alembic import op

revision = "0007_conversations"
down_revision = "0006_chunk_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("libraries", sa.JSON(), nullable=False),
        sa.Column("turns", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_conversation_owner", "conversations", ["hospital_id", "membership_id", "expires_at"]
    )
    op.execute("ALTER TABLE conversations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE conversations FORCE ROW LEVEL SECURITY")
    owner = """hospital_id = NULLIF(current_setting('app.current_hospital_id',true),'')::uuid
        AND EXISTS (SELECT 1 FROM hospital_memberships m
        WHERE m.hospital_id=conversations.hospital_id AND m.id=conversations.membership_id
        AND m.user_id=NULLIF(current_setting('app.current_user_id',true),'')::uuid
        AND m.status='active')"""
    op.execute(
        f"CREATE POLICY conversation_owner ON conversations USING ({owner}) WITH CHECK ({owner})"
    )


def downgrade() -> None:
    op.drop_table("conversations")
