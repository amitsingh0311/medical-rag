"""Hospital feedback and reviewer-authored regression cases."""

from alembic import op

revision = "0008_feedback"
down_revision = "0007_conversations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO permissions (id,code,description)
        VALUES ('00000000-0000-4000-8000-000000000811','feedback.review','Review hospital feedback')
    """)
    op.execute("""
        INSERT INTO role_permissions(role_id,permission_id)
        SELECT id,'00000000-0000-4000-8000-000000000811' FROM roles
        WHERE scope='hospital' AND name='hospital_admin'
    """)
    op.execute("""
        CREATE TABLE answer_feedback (
          message_id uuid PRIMARY KEY, hospital_id uuid NOT NULL, membership_id uuid NOT NULL,
          user_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          category text NOT NULL, comment text NOT NULL, outcome text NOT NULL,
          model text, prompt_version text NOT NULL, retrieval_version text NOT NULL,
          state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','resolved','approved')),
          reviewer_id uuid, reviewed_at timestamptz, resolution text, test_case jsonb,
          FOREIGN KEY(hospital_id,membership_id) REFERENCES hospital_memberships(hospital_id,id),
          FOREIGN KEY(hospital_id,reviewer_id) REFERENCES hospital_memberships(hospital_id,id),
          CHECK ((state='approved') = (test_case IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_feedback_tenant ON answer_feedback(hospital_id,created_at)")
    op.execute("ALTER TABLE answer_feedback ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE answer_feedback FORCE ROW LEVEL SECURITY")
    tenant = """hospital_id=NULLIF(current_setting('app.current_hospital_id',true),'')::uuid"""
    actor = """NULLIF(current_setting('app.current_user_id',true),'')::uuid"""
    reviewer = f"""{tenant} AND EXISTS (
        SELECT 1 FROM hospital_memberships m
        JOIN membership_roles mr ON m.id=mr.membership_id AND mr.hospital_id=m.hospital_id
        JOIN role_permissions rp ON rp.role_id=mr.role_id
        WHERE m.hospital_id=answer_feedback.hospital_id AND m.user_id={actor}
        AND m.status='active' AND rp.permission_id='00000000-0000-4000-8000-000000000811')"""
    op.execute(f"""CREATE POLICY feedback_submit ON answer_feedback FOR INSERT WITH CHECK (
        {tenant} AND user_id={actor} AND state='open' AND EXISTS (
        SELECT 1 FROM hospital_memberships m WHERE m.id=answer_feedback.membership_id
        AND m.hospital_id=answer_feedback.hospital_id AND m.user_id={actor} AND m.status='active')
        )""")
    op.execute(f"CREATE POLICY feedback_read ON answer_feedback FOR SELECT USING ({reviewer})")
    op.execute(f"""CREATE POLICY feedback_review ON answer_feedback FOR UPDATE
        USING ({reviewer} AND state='open' AND user_id<>{actor}) WITH CHECK ({reviewer})""")


def downgrade() -> None:
    op.execute("DROP TABLE answer_feedback")
    op.execute("DELETE FROM permissions WHERE code='feedback.review'")
