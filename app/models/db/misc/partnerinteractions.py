from sqlalchemy import Column, String, Text, DateTime, ForeignKey
from sqlalchemy.sql import func
from app.db.session_manager import Base


class PartnerInteraction(Base):
    """
    A logged interaction with a partner (call, meeting, email...).

    The table is written by ``app/db/cruds/misc/partners_crud.py``
    (``add_partner_interaction`` and its siblings) and read by the partner
    dialog's interaction table. It is created by migration
    ``d9b3e5f7a1c2_align_partners_schema``.
    """

    __tablename__ = 'partner_interactions'

    interaction_id = Column(String, primary_key=True)
    partner_id = Column(String, ForeignKey('partners.partner_id', ondelete='CASCADE'), nullable=False)
    interaction_date = Column(String, nullable=False)
    interaction_type = Column(String, nullable=False)
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime)

    def __repr__(self):
        return f"<PartnerInteraction(interaction_id='{self.interaction_id}')>"
