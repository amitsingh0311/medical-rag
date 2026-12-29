"""Allow hospital administrators to approve completed document versions."""

import sqlalchemy as sa
from alembic import op

revision = "0005_admin_doc_approval"
down_revision = "0004_documents"
branch_labels = None
depends_on = None

HOSPITAL_ADMIN_ROLE_ID = "00000000-0000-4000-8000-000000000002"
DOCUMENT_APPROVE_PERMISSION_ID = "00000000-0000-4000-8000-000000000112"


def upgrade() -> None:
    """Assign the existing approval permission to the hospital administrator role."""

    op.get_bind().execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
        ),
        {
            "role_id": HOSPITAL_ADMIN_ROLE_ID,
            "permission_id": DOCUMENT_APPROVE_PERMISSION_ID,
        },
    )


def downgrade() -> None:
    """Remove only the role assignment introduced by this revision."""

    op.get_bind().execute(
        sa.text(
            "DELETE FROM role_permissions WHERE role_id = :role_id "
            "AND permission_id = :permission_id"
        ),
        {
            "role_id": HOSPITAL_ADMIN_ROLE_ID,
            "permission_id": DOCUMENT_APPROVE_PERMISSION_ID,
        },
    )
