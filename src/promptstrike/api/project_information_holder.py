
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ProjectInformationHolder:
    project_name: str
    start_date: datetime
    analyst_initials: str
    assessment_name: str
    assessment_type: str
    end_date: datetime
    description: str | None = None

    # Project configuration
    target_environment: str = "Production"
    risk_level: str = "Medium"
    attack_mode: str = "Moderate"
    report_format: str = "PDF and HTML"

    project_id: int | None = None
    created_at: datetime | None = None
