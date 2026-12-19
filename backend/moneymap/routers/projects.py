from fastapi import APIRouter, Depends, Request

from moneymap.adapters.sqlite import projects
from moneymap.dependencies import request_connection
from moneymap.domain.project import Command

router = APIRouter(prefix="/api/projects", dependencies=[Depends(request_connection)])


@router.get("")
def report(request: Request):
    return projects.report(request.state.conn)


@router.post("")
def save(request: Request, body: Command):
    return projects.save(request.state.conn, body)
