from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey, Float
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import uuid
from app.db.session_manager import Base

class Employee(Base):
    __tablename__ = 'employees'

    # ``id`` is a String primary key with no server-side generator, and the
    # migration declares no default either. Without a Python-side default every
    # INSERT sent NULL and SQLite rejected it, so **creating an employee always
    # failed** with a 500. The default is what makes the row insertable.
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    first_name = Column(String, nullable=False)
    last_name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False, index=True)
    phone_number = Column(String)
    position = Column(String)
    department = Column(String)
    salary = Column(Float)
    start_date = Column(DateTime, nullable=False)
    end_date = Column(DateTime)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    def __repr__(self):
        return f"<Employee(id='{self.id}', email='{self.email}')>"
