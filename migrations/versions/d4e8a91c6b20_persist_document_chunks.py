"""persist normalized document chunks

Revision ID: d4e8a91c6b20
Revises: 8d6acb9f2e41
Create Date: 2026-12-21 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8a91c6b20"
down_revision: str | Sequence[str] | None = "8d6acb9f2e41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_document_versions_id_organization", "document_versions", ["id", "organization_id"]
    )
    op.create_table(
        "document_chunks",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("start_char", sa.Integer(), nullable=False),
        sa.Column("end_char", sa.Integer(), nullable=False),
        sa.Column("word_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("chunk_index >= 0", name="ck_document_chunks_chunk_index_nonnegative"),
        sa.CheckConstraint("start_char >= 0", name="ck_document_chunks_start_char_nonnegative"),
        sa.CheckConstraint("end_char > start_char", name="ck_document_chunks_end_char_after_start"),
        sa.CheckConstraint("word_count > 0", name="ck_document_chunks_word_count_positive"),
        sa.ForeignKeyConstraint(
            ["document_id", "organization_id"],
            ["documents.id", "documents.organization_id"],
            name="fk_document_chunks_document_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "organization_id"],
            ["document_versions.id", "document_versions.organization_id"],
            name="fk_document_chunks_version_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_document_chunks_organization_id_organizations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_chunks"),
        sa.UniqueConstraint(
            "document_version_id", "chunk_index", name="uq_document_chunks_version_index"
        ),
    )
    op.create_index(
        "ix_document_chunks_document_version",
        "document_chunks",
        ["document_version_id", "chunk_index"],
    )
    op.create_index(
        "ix_document_chunks_organization_document",
        "document_chunks",
        ["organization_id", "document_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_organization_document", table_name="document_chunks")
    op.drop_index("ix_document_chunks_document_version", table_name="document_chunks")
    op.drop_table("document_chunks")
    op.drop_constraint(
        "uq_document_versions_id_organization", "document_versions", type_="unique"
    )
