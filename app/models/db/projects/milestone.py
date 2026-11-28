from sqlalchemy import Column, Integer, String, Text, Date, DateTime, ForeignKey
from sqlalchemy.sql import func
from app.db.session_manager import Base


class Milestone(Base):
    """
    A dated checkpoint of a production order (row of `projects`).

    `app/db/cruds/projects/milestones_crud.py` has always queried a `milestones`
    table, and the production screens call it, but no migration ever created it:
    every call raised `sqlite3.OperationalError: no such table: milestones` and
    the CRUD swallowed the error, so milestones silently never worked. The table
    is created by Alembic revision c8a2d3e4f5b7.
    """
    __tablename__ = 'milestones'

    milestone_id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey('projects.project_id', ondelete='CASCADE'),
                        nullable=False)
    milestone_name = Column(String, nullable=False)
    description = Column(Text)
    due_date = Column(Date, nullable=False)
    status_id = Column(Integer, ForeignKey('status_settings.status_id'))
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    __table_args__ = {'extend_existing': True}

    def __repr__(self):
        return f"<Milestone(milestone_id={self.milestone_id}, name='{self.milestone_name}')>"
