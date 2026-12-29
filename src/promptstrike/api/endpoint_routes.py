"""External integration interfaces from SRS 3.4.3.5 and 3.4.3.6.

These routes store endpoint metadata; they do not initiate network requests.
"""
from datetime import datetime
from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from .db import get_connection

router = APIRouter(prefix="/api/projects/{project_id}/endpoints", tags=["External project endpoints"])
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]


class EndpointInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ip_address: str = Field(min_length=1, max_length=45)
    url: AnyHttpUrl

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.username or value.password or value.fragment:
            raise ValueError("Endpoint URL cannot include credentials or fragment")
        if len(str(value)) > 2048:
            raise ValueError("Endpoint URL exceeds 2048 characters")
        return value

    @field_validator("ip_address")
    @classmethod
    def validate_ip(cls, value: str) -> str:
        return str(ip_address(value))


class EndpointResponse(BaseModel):
    endpoint_id: UUID
    project_id: str
    ip_address: str
    url: str
    created_at: datetime


def _project_exists(cur, project_id: int) -> bool:
    cur.execute("SELECT 1 FROM projects WHERE project_id = %s", (project_id,))
    return cur.fetchone() is not None


@router.post("", status_code=201, response_model=EndpointResponse)
def add_project_endpoint(project_id: ProjectID, data: EndpointInput):
    try:
        with get_connection() as connection:
            with connection.cursor(row_factory=dict_row) as cur:
                if not _project_exists(cur, project_id):
                    raise HTTPException(404, "Project not found")
                cur.execute(
                    """INSERT INTO project_endpoints(project_id, ip_address, url)
                    VALUES (%s, %s::inet, %s)
                    RETURNING endpoint_id, project_id::text AS project_id,
                              host(ip_address) AS ip_address, url, created_at""",
                    (project_id, data.ip_address, str(data.url)),
                )
                return cur.fetchone()
    except UniqueViolation as error:
        raise HTTPException(409, "Endpoint is already registered for this project") from error


@router.get("", response_model=list[EndpointResponse])
def list_project_endpoints(project_id: ProjectID):
    with get_connection() as connection:
        with connection.cursor(row_factory=dict_row) as cur:
            if not _project_exists(cur, project_id):
                raise HTTPException(404, "Project not found")

            cur.execute(
                """SELECT endpoint_id, project_id::text AS project_id,
                          host(ip_address) AS ip_address, url, created_at
                   FROM project_endpoints
                   WHERE project_id = %s
                   ORDER BY created_at, endpoint_id""",
                (project_id,),
            )

            return cur.fetchall()