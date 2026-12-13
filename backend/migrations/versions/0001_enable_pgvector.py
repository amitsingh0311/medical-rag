"""Enable pgvector extension for upcoming tenant-scoped embedding tables."""

from alembic import op

revision = "0001_enable_pgvector"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Enable the vector extension; domain tables arrive in later stages."""

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    """Keep the shared extension installed when rolling back this foundation revision."""

    # Extensions may be shared by other schemas in a database; do not drop it here.
    pass
