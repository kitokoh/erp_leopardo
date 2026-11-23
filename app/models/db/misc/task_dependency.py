from sqlalchemy import Column, Integer, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func
from app.db.session_manager import Base


class TaskDependency(Base):
    """
    Directed edge between two production steps (rows of `tasks`).

    `task_id` depends on `depends_on_task_id`: the former cannot start before
    the latter is finished. The table did not exist before, so
    tasks_crud.add_task_dependency() returned a hard-coded True without
    persisting anything and the GUI reported a success that never happened.
    """
    __tablename__ = 'task_dependencies'

    dependency_id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey('tasks.task_id', ondelete='CASCADE'), nullable=False)
    depends_on_task_id = Column(Integer, ForeignKey('tasks.task_id', ondelete='CASCADE'), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('task_id', 'depends_on_task_id', name='uq_task_dependency'),
        {'extend_existing': True},
    )

    def __repr__(self):
        return f"<TaskDependency(task_id={self.task_id}, depends_on={self.depends_on_task_id})>"
