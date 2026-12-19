from collections import Counter
from hashlib import sha256

from moneymap.domain.errors import DomainConflictError
from moneymap.domain.project import Command, Project, totals

from .allocations import REPORTABLE
from .common import _account_write


def _schedules(conn):
    return [
        dict(row)
        for row in conn.execute("""SELECT id,version,title,due_date,CAST(amount AS TEXT) amount
        FROM commitments ORDER BY due_date,id""")
    ]


def _postings(conn):
    rows = conn.execute(f"""SELECT p.id posting_id,t.id transaction_id,t.edit_version transaction_version,
        t.description,t.date,a.name account,p.amount
        FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        WHERE {REPORTABLE} AND a.type in ('asset','liability') AND p.amount<0
        ORDER BY t.date DESC,p.id DESC""")
    return {
        (r["posting_id"], r["transaction_id"], r["transaction_version"]): dict(
            dict(r), amount=str(-r["amount"])
        )
        for r in rows
    }


def _check_capacity(conn, cmd):
    # An opaque transaction revision changes on edits and on row-id reuse.
    available = _postings(conn)
    used = Counter()
    for row in conn.execute("SELECT plan FROM projects WHERE id IS NOT ?", (cmd.id,)):
        for stage in Project.model_validate_json(row["plan"]).stages:
            for payment in stage.payments:
                used[payment.key] += payment.amount
    for stage in cmd.project.stages:
        for payment in stage.payments:
            if payment.key not in available:
                raise DomainConflictError(
                    "원거래가 바뀌었습니다. 분개를 다시 연결하세요"
                )
            used[payment.key] += payment.amount
            if used[payment.key] > int(available[payment.key]["amount"]):
                raise DomainConflictError(
                    "전체 프로젝트 지급액이 출금 분개 금액을 넘었습니다"
                )


def report(conn):
    postings = _postings(conn)
    schedules = _schedules(conn)
    versions = {s["id"]: s["version"] for s in schedules}
    projects = []
    for row in conn.execute("SELECT * FROM projects ORDER BY id"):
        plan = Project.model_validate_json(row["plan"])
        projects.append(
            dict(
                id=row["id"],
                version=row["version"],
                project=plan.model_dump(),
                totals=[totals(stage, versions, postings) for stage in plan.stages],
            )
        )
    return dict(
        projects=projects, schedules=schedules, postings=list(postings.values())
    )


def save(conn, cmd: Command):
    digest = sha256(cmd.model_dump_json().encode()).hexdigest()
    key = str(cmd.request_id)
    with _account_write(conn):
        receipt = conn.execute(
            "SELECT * FROM project_requests WHERE request_id=?", (key,)
        ).fetchone()
        if receipt:
            if receipt["digest"] != digest:
                raise DomainConflictError("다른 저장에 사용한 요청 번호입니다")
            return dict(id=receipt["project_id"], version=receipt["version"])
        cmd.project.validate_plan({s["id"]: s["version"] for s in _schedules(conn)})
        _check_capacity(conn, cmd)
        plan = cmd.project.model_dump_json()
        project_id = cmd.id
        if project_id is None and cmd.version == 0:
            project_id = conn.execute(
                "INSERT INTO projects(version,plan) VALUES(1,?)", (plan,)
            ).lastrowid
        elif not conn.execute(
            "UPDATE projects SET plan=?,version=version+1 WHERE id=? AND version=?",
            (plan, project_id, cmd.version),
        ).rowcount:
            raise DomainConflictError("프로젝트가 바뀌었습니다. 최신 내용을 확인하세요")
        conn.execute(
            "INSERT INTO project_requests VALUES(?,?,?,?)",
            (key, digest, project_id, cmd.version + 1),
        )
        return dict(id=project_id, version=cmd.version + 1)
