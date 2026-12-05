"""add semester fields for subjects and faculty assignments

Revision ID: a41b2c9d7e60
Revises: e7f3a921b6d4
Create Date: 2026-11-14
"""
from alembic import op
import sqlalchemy as sa


revision = "a41b2c9d7e60"
down_revision = "e7f3a921b6d4"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "semester" not in {column["name"] for column in inspector.get_columns("subjects")}:
        op.add_column("subjects", sa.Column("semester", sa.String(length=20), nullable=True))

    inspector = sa.inspect(op.get_bind())
    if "semester" not in {
        column["name"] for column in inspector.get_columns("faculty_subject_assignments")
    }:
        op.add_column(
            "faculty_subject_assignments",
            sa.Column("semester", sa.String(length=20), nullable=True),
        )


def downgrade():
    raise RuntimeError(
        "This migration is intentionally non-destructive; preserve imported semester data."
    )
