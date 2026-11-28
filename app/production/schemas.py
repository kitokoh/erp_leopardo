"""
Pydantic schemas for the production module.

Naming convention (applied consistently across the module)
----------------------------------------------------------
* ``ProductionOrder*``  -> a won project (row of ``projects``)
* ``ProductionStep*``   -> a production step (row of ``tasks``)
* ``StepDependency*``   -> an edge of ``task_dependencies``
* ``Milestone*``        -> a row of ``milestones``
* ``ProjectKpi*``       -> a row of ``kp_is``

Field names are the *database* names (``project_name``, ``task_name``,
``status_id``, ...) so a payload can be handed to the CRUD layer without a
translation table. Two convenience aliases are accepted because the production
screens send them naturally:

* ``status``   -> the status NAME (e.g. "En cours"), resolved to ``status_id``
* ``progress`` -> the order progress percentage, stored on the parent order

Both are accepted on input and never echoed back, so the response shape stays
the raw row shape the GUI already consumes.
"""

from datetime import date
from typing import List, Optional, Union

from pydantic import BaseModel, Field, field_validator


# --------------------------------------------------------------------------- #
# Production steps
# --------------------------------------------------------------------------- #
class ProductionStepCreate(BaseModel):
    """A production step to create, optionally with its predecessors."""

    task_name: str = Field(..., min_length=1, max_length=255,
                           description="Name of the production step")
    description: Optional[str] = None
    status_id: Optional[int] = Field(default=None, description="Status id (status_type='Task')")
    status: Optional[str] = Field(default=None, description="Status NAME, e.g. 'En cours'")
    assignee_team_member_id: Optional[int] = None
    reporter_team_member_id: Optional[int] = None
    due_date: Optional[date] = None
    priority: Optional[int] = Field(default=0, ge=0, le=5)
    estimated_hours: Optional[float] = Field(default=None, ge=0)
    actual_hours_spent: Optional[float] = Field(default=0.0, ge=0)
    parent_task_id: Optional[int] = None
    depends_on_task_ids: Optional[List[int]] = Field(
        default=None,
        description="Ids of the steps that must be finished before this one starts",
    )

    @field_validator("task_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("task_name must not be blank")
        return cleaned


class ProductionStepUpdate(BaseModel):
    """Partial update of a production step."""

    task_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    status_id: Optional[int] = None
    status: Optional[str] = Field(default=None, description="Status NAME, e.g. 'En cours'")
    progress: Optional[int] = Field(default=None, ge=0, le=100,
                                    description="Progress percentage of the parent order")
    assignee_team_member_id: Optional[int] = None
    reporter_team_member_id: Optional[int] = None
    due_date: Optional[date] = None
    priority: Optional[int] = Field(default=None, ge=0, le=5)
    estimated_hours: Optional[float] = Field(default=None, ge=0)
    actual_hours_spent: Optional[float] = Field(default=None, ge=0)
    parent_task_id: Optional[int] = None
    completed_at: Optional[date] = None
    depends_on_task_ids: Optional[List[int]] = Field(
        default=None,
        description="Replaces the step's predecessors with exactly this list",
    )


class StepDependencyCreate(BaseModel):
    """Declare that a step depends on another one."""

    depends_on_task_id: int = Field(..., description="Id of the predecessor step")


# --------------------------------------------------------------------------- #
# Production orders
# --------------------------------------------------------------------------- #
class ProductionOrderCreate(BaseModel):
    """
    Everything needed to open a production order (a won project).

    ``steps`` accepts either plain names (``["Conception", "Fabrication"]``) or
    full step objects, so a caller can capture the whole order in one request.
    """

    project_name: str = Field(..., min_length=1, max_length=255,
                              description="Name / reference of the production order")
    client_id: Optional[str] = Field(default=None, description="Client the order is for")
    description: Optional[str] = None
    start_date: Optional[date] = None
    deadline_date: Optional[date] = None
    budget: Optional[float] = Field(default=None, ge=0)
    status_id: Optional[int] = None
    status: Optional[str] = Field(default=None, description="Status NAME, e.g. 'Planning'")
    manager_team_member_id: Optional[str] = None
    priority: Optional[int] = Field(default=0, ge=0, le=5)
    steps: Optional[List[Union[str, ProductionStepCreate]]] = Field(
        default=None,
        description="Ordered production steps to create with the order",
    )

    @field_validator("project_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("project_name must not be blank")
        return cleaned

    @field_validator("steps")
    @classmethod
    def _normalise_steps(cls, value):
        """Turns bare strings into step objects so the service has one shape."""
        if value is None:
            return None
        normalised: List[ProductionStepCreate] = []
        for item in value:
            if isinstance(item, str):
                name = item.strip()
                if not name:
                    raise ValueError("a production step name must not be blank")
                normalised.append(ProductionStepCreate(task_name=name))
            else:
                normalised.append(item)
        return normalised


class ProductionOrderUpdate(BaseModel):
    """Partial update of a production order."""

    project_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    client_id: Optional[str] = None
    description: Optional[str] = None
    start_date: Optional[date] = None
    deadline_date: Optional[date] = None
    budget: Optional[float] = Field(default=None, ge=0)
    status_id: Optional[int] = None
    status: Optional[str] = Field(default=None, description="Status NAME, e.g. 'En production'")
    manager_team_member_id: Optional[str] = None
    priority: Optional[int] = Field(default=None, ge=0, le=5)
    progress_percentage: Optional[int] = Field(default=None, ge=0, le=100)


# --------------------------------------------------------------------------- #
# Milestones
# --------------------------------------------------------------------------- #
class MilestoneCreate(BaseModel):
    """A dated checkpoint of a production order."""

    milestone_name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    due_date: date
    status_id: Optional[int] = None
    status: Optional[str] = Field(default=None, description="Status NAME")

    @field_validator("milestone_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("milestone_name must not be blank")
        return cleaned


class MilestoneUpdate(BaseModel):
    milestone_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    due_date: Optional[date] = None
    status_id: Optional[int] = None
    status: Optional[str] = None


# --------------------------------------------------------------------------- #
# Project KPIs
# --------------------------------------------------------------------------- #
class ProjectKpiCreate(BaseModel):
    """A measured indicator attached to a production order."""

    name: str = Field(..., min_length=1, max_length=255)
    value: Optional[float] = None
    target: Optional[float] = None
    unit: Optional[str] = Field(default=None, max_length=50)
    trend: Optional[str] = Field(default=None, max_length=50)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned


class ProjectKpiUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    value: Optional[float] = None
    target: Optional[float] = None
    unit: Optional[str] = Field(default=None, max_length=50)
    trend: Optional[str] = Field(default=None, max_length=50)


__all__ = [
    "ProductionStepCreate",
    "ProductionStepUpdate",
    "StepDependencyCreate",
    "ProductionOrderCreate",
    "ProductionOrderUpdate",
    "MilestoneCreate",
    "MilestoneUpdate",
    "ProjectKpiCreate",
    "ProjectKpiUpdate",
]
