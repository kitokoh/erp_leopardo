from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey, Float, REAL, Date
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.session_manager import Base

class ClientTransporters(Base):
    __tablename__ = 'client__transporters'
    client_transporter_id = Column(Integer, primary_key=True, autoincrement=True, nullable=False)
    client_id = Column(String, ForeignKey('clients.client_id'), nullable=False)
    transporter_id = Column(Text, ForeignKey('transporters.transporter_id'), nullable=False)

    assigned_at = Column(DateTime)
    # Written and read by client_transporters_crud; added by migration
    # d7a2b9e4f6c3 because the table never declared them.
    transport_details = Column(Text)
    cost_estimate = Column(Float)
    email_status = Column(String(32), nullable=False, server_default="Pending")


    def __repr__(self):
        return f'<ClientTransporters client_id={self.client_id} transporter_id={self.transporter_id}>'
    client_rel = relationship('Client')
    transporter_rel = relationship('Transporter')
