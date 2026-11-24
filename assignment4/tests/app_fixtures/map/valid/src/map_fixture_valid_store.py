"""Case store of the valid map fixture."""

from dataclasses import dataclass, field


@dataclass
class DurableCaseStore:
    """Keep case records by case id."""

    records: dict[str, str] = field(default_factory=dict)

    def save(self, case_id: str, record: str) -> None:
        """Store one record."""
        self.records[case_id] = record

    def load(self, case_id: str) -> str | None:
        """Return one record, or None."""
        return self.records.get(case_id)
