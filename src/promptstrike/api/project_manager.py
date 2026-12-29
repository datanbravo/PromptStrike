
from datetime import datetime
from uuid import UUID

from .project_information_holder import ProjectInformationHolder
from .project_repository import ProjectRepository


class ProjectManager:
    ENVIRONMENTS = {"Production", "Testing", "Development"}
    RISK_LEVELS = {"Low", "Medium", "High"}
    ATTACK_MODES = {"Conservative", "Moderate", "Aggressive"}
    REPORT_FORMATS = {"PDF", "HTML", "PDF and HTML", "XML"}

    def __init__(self):
        self.repository = ProjectRepository()

    def _make_holder(self, data: dict) -> ProjectInformationHolder:
        required = ("project_name", "start_date", "end_date", "analyst_initials",
                    "assessment_name", "assessment_type")

        if any(not data.get(field) for field in required):
            raise ValueError(
                "Project name, assessment name/type, start/end dates, and analyst initials are required"
            )

        name = str(data["project_name"]).strip()
        initials = str(data["analyst_initials"]).strip()
        assessment_name = str(data["assessment_name"]).strip()
        assessment_type = str(data["assessment_type"]).strip()

        if not all((name, initials, assessment_name, assessment_type)):
            raise ValueError(
                "Project name, assessment name/type, and analyst initials cannot be blank"
            )

        try:
            start_value = data["start_date"]
            end_value = data["end_date"]

            start = datetime.fromisoformat(
                start_value.replace("Z", "+00:00")
            )

            end = datetime.fromisoformat(end_value.replace("Z", "+00:00"))

        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(
                "Dates must be valid ISO 8601 strings"
            ) from exc

        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError(
                "Dates must include a timezone offset"
            )

        if end < start:
            raise ValueError(
                "End date cannot be earlier than start date"
            )

        environment = data.get(
            "target_environment", "Production"
        )
        risk = data.get("risk_level", "Medium")
        mode = data.get("attack_mode", "Moderate")
        report_format = data.get(
            "report_format", "PDF and HTML"
        )

        if environment not in self.ENVIRONMENTS:
            raise ValueError("Invalid target environment")

        if risk not in self.RISK_LEVELS:
            raise ValueError("Invalid risk level")

        if mode not in self.ATTACK_MODES:
            raise ValueError("Invalid attack mode")

        if report_format not in self.REPORT_FORMATS:
            raise ValueError("Invalid report format")

        return ProjectInformationHolder(
            project_name=name,
            start_date=start,
            analyst_initials=initials,
            assessment_name=assessment_name,
            assessment_type=assessment_type,
            end_date=end,
            description=data.get("description"),
            target_environment=environment,
            risk_level=risk,
            attack_mode=mode,
            report_format=report_format,
        )

    def _validate_llm_count(self, llms):
        if len(llms) > 20:
            raise ValueError(
                "A project can contain at most 20 LLM entries"
            )

    def _validate_llms(self, data: dict):
        # Missing "llms" means preserve existing links on update.
        if "llms" not in data:
            return None

        llms = data["llms"]

        if not isinstance(llms, list):
            raise ValueError("LLMs must be a list")

        self._validate_llm_count(llms)

        result = []
        seen_ids = set()

        for item in llms:
            if not isinstance(item, dict):
                raise ValueError(
                    "Each LLM entry must be an object"
                )

            name = str(item.get("name") or "").strip()
            provider = str(item.get("provider") or "").strip()
            model = str(item.get("model") or "").strip()
            url = str(item.get("connection_url") or "").strip()

            if not all((name, provider, model, url)):
                raise ValueError(
                    "LLM name, provider, model, and URL are required"
                )

            if not url.startswith(("http://", "https://")):
                raise ValueError(
                    "LLM connection URL must begin with http:// or https://"
                )

            if any(
                len(value) > 2048
                for value in (name, provider, model, url)
            ):
                raise ValueError("LLM field is too long")

            llm_id = item.get("llm_id")

            if llm_id:
                try:
                    llm_id = UUID(str(llm_id))
                except (ValueError, TypeError) as exc:
                    raise ValueError("Invalid LLM ID") from exc

                if llm_id in seen_ids:
                    raise ValueError("Duplicate LLM ID")

                seen_ids.add(llm_id)
            else:
                llm_id = None

            result.append({
                "llm_id": llm_id,
                "name": name,
                "provider": provider,
                "model": model,
                "connection_url": url,
            })

        return result

    def create_project(self, data: dict):
        holder = self._make_holder(data)
        llms = self._validate_llms(data)

        return self.repository.create_project(
            holder, llms or []
        )

    def list_projects(self):
        return self.repository.list_projects()

    def get_project(self, project_id: int):
        return self.repository.get_project(project_id)

    def read_archive(self, project_id: int):
        return self.repository.read_archive(project_id)

    def import_archive(self, metadata, llms, attacks, assessments):
        self._validate_llm_count(llms)
        project = self._make_holder(metadata)
        return self.repository.import_archive(project, llms, attacks, assessments)

    def update_project(self, project_id: int, data: dict):
        holder = self._make_holder(data)
        llms = self._validate_llms(data)

        return self.repository.update_project(
            project_id, holder, llms
        )

    def delete_project(self, project_id: int):
        return self.repository.delete_project(project_id)
