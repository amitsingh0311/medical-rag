"""Keep bounded parent evidence and extraction diagnostics on the authorized chunk."""

import sqlalchemy as sa
from alembic import op

revision = "0006_chunk_context"
down_revision = "0005_admin_doc_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("parent_content", sa.Text(), nullable=True))
    op.add_column("document_chunks", sa.Column("token_count", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("text_quality", sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in ("text_quality", "token_count", "parent_content"):
        op.drop_column("document_chunks", name)
