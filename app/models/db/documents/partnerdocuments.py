from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey, Float, REAL, Date
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.session_manager import Base

class Partnerdocuments(Base):
    __tablename__ = 'partner_documents'
    document_id = Column(Text, primary_key=True, nullable=False)
    partner_id = Column(String, ForeignKey('partners.partner_id', ondelete='CASCADE'))
    document_name = Column(String)
    file_path_relative = Column(Text, nullable=False)
    document_type = Column(String)
    description = Column(Text)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)


    def __repr__(self):
        return f'<Partnerdocuments document_id={self.document_id}>'
