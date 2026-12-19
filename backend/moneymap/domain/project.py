"""One project is a versioned plan. Funding columns align with its own sources."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from .allocation import Amount, Id
from .errors import DomainConflictError
from .loan import Day
from .money import PositiveMinor

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Won = Annotated[PositiveMinor, PlainSerializer(str, return_type=str)]
OptionalWon = Annotated[Amount, PlainSerializer(str, return_type=str)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Input):
    name: Name
    limit: Won


class Schedule(Input):
    id: Id
    version: Id


class Payment(Input):
    posting_id: Id
    transaction_id: Id
    transaction_version: Name
    amount: Won
    source: str = Field(default="", max_length=100)
    purpose: str = Field(default="", max_length=100)
    reference: str = Field(default="", max_length=250)

    @property
    def key(self):
        return self.posting_id, self.transaction_id, self.transaction_version


class Stage(Input):
    payments: list[Payment] = []
    name: Name
    due_date: Day
    required: Won
    funding: list[OptionalWon]
    schedule: Schedule | None = None


class Project(Input):
    title: Name
    stages: list[Stage] = Field(min_length=1)
    sources: list[Source]

    def validate_plan(self, schedules):
        if len({s.name for s in self.sources}) != len(self.sources):
            raise DomainConflictError("조달원 이름을 구분하세요")
        for stage in self.stages:
            if len(stage.funding) != len(self.sources):
                raise DomainConflictError("각 조달원의 배정액을 입력하세요")
            if (
                stage.schedule
                and schedules.get(stage.schedule.id) != stage.schedule.version
            ):
                raise DomainConflictError("일정이 바뀌었습니다. 다시 연결하세요")
        for i, source in enumerate(self.sources):
            if sum(stage.funding[i] for stage in self.stages) > source.limit:
                raise DomainConflictError(f"{source.name} 조달 한도를 넘었습니다")


class Command(Input):
    request_id: UUID
    version: int = Field(strict=True, ge=0, lt=2**53)
    id: Id | None = None
    project: Project


def totals(stage, schedules, postings):
    schedule = stage.schedule
    recheck = []
    missing = set()
    paid = 0
    for i, payment in enumerate(stage.payments):
        if payment.key not in postings:
            recheck.append(i)
            continue
        paid += payment.amount
        if not all(
            x.strip() for x in (payment.source, payment.purpose, payment.reference)
        ):
            missing.add(payment.transaction_id)
    return dict(
        shortfall=str(max(0, stage.required - sum(stage.funding))),
        paid=str(paid),
        remaining=str(max(0, stage.required - paid)),
        missing=len(missing),
        recheck=recheck,
        schedule_changed=bool(
            schedule and schedules.get(schedule.id) != schedule.version
        ),
    )
