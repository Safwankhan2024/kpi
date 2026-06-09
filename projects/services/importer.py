from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable

from django.core.exceptions import ValidationError
from django.db import transaction

from projects.models import DataRecord, FieldDefinition, KPIMeasurement
from projects.services.evaluator import SafeKPIEvaluator


@dataclass(slots=True)
class ImportResult:
    total_rows: int
    created_count: int
    updated_count: int

    def as_dict(self) -> dict[str, int]:
        return {
            "total_rows": self.total_rows,
            "created_count": self.created_count,
            "updated_count": self.updated_count,
        }


@dataclass(slots=True)
class CSVDryRunResult:
    total_rows: int
    valid_rows: int
    error_count: int
    headers: list[str]
    errors: list[dict[str, Any]]
    sample_rows: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_rows": self.total_rows,
            "valid_rows": self.valid_rows,
            "error_count": self.error_count,
            "headers": self.headers,
            "errors": self.errors,
            "sample_rows": self.sample_rows,
        }


class _RecordPreparer:
    def __init__(
        self,
        kpi_measurement: KPIMeasurement,
        evaluator: SafeKPIEvaluator | None = None,
    ):
        self.kpi_measurement = kpi_measurement
        self.evaluator = evaluator or SafeKPIEvaluator()
        self.field_definitions = list(
            kpi_measurement.field_definitions.order_by("sort_order", "id")
        )
        self.entity_field = next(
            (field for field in self.field_definitions if field.is_entity_id),
            None,
        )
        self.period_field = next(
            (field for field in self.field_definitions if field.is_period),
            None,
        )

        if not self.entity_field or not self.period_field:
            raise ValidationError(
                "A KPI must define one entity field and one period field before importing."
            )

    def prepare_rows(
        self,
        records: Iterable[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        prepared_records: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        for index, record in enumerate(records, start=1):
            try:
                prepared_records.append(self.prepare_record(record))
            except ValidationError as exc:
                message = "; ".join(exc.messages)
                errors.append({"row_number": index, "message": message})

        return prepared_records, errors

    def prepare_record(self, record: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(record, dict):
            raise ValidationError("Each record must be a JSON object.")

        normalized = {}

        for field_definition in self.field_definitions:
            value = record.get(field_definition.name)
            if value in (None, ""):
                if field_definition.is_required:
                    raise ValidationError(f"Field '{field_definition.name}' is required.")
                normalized[field_definition.name] = None
                continue

            normalized[field_definition.name] = self._coerce_value(field_definition, value)

        entity_value = normalized.get(self.entity_field.name)
        period_value = normalized.get(self.period_field.name)

        if entity_value in (None, ""):
            raise ValidationError("Entity identifier is required.")

        if period_value is None:
            raise ValidationError("Period is required.")

        calculated_value = self.evaluator.evaluate(self.kpi_measurement.formula.logic, normalized)

        return {
            "entity_id": str(entity_value),
            "period": period_value,
            "raw_data": {
                key: self._serialize_value(value)
                for key, value in normalized.items()
                if value is not None
            },
            "calculated_value": calculated_value,
        }

    def _coerce_value(self, field_definition: FieldDefinition, value: Any) -> Any:
        field_type = field_definition.field_type

        if field_type == FieldDefinition.FieldType.TEXT:
            return str(value).strip()

        if field_type == FieldDefinition.FieldType.INTEGER:
            try:
                return int(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    f"Field '{field_definition.name}' must be an integer."
                ) from exc

        if field_type == FieldDefinition.FieldType.DECIMAL:
            try:
                return Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValidationError(
                    f"Field '{field_definition.name}' must be a decimal number."
                ) from exc

        if field_type == FieldDefinition.FieldType.BOOLEAN:
            if isinstance(value, bool):
                return value
            normalized = str(value).strip().lower()
            if normalized in {"true", "1", "yes", "y"}:
                return True
            if normalized in {"false", "0", "no", "n"}:
                return False
            raise ValidationError(f"Field '{field_definition.name}' must be a boolean.")

        if field_type == FieldDefinition.FieldType.DATE:
            if isinstance(value, date):
                return value

            if isinstance(value, datetime):
                return value.date()

            try:
                return date.fromisoformat(str(value))
            except ValueError as exc:
                raise ValidationError(
                    f"Field '{field_definition.name}' must be an ISO date (YYYY-MM-DD)."
                ) from exc

        raise ValidationError(f"Unsupported field type: {field_type}")

    @staticmethod
    def _serialize_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, date):
            return value.isoformat()
        return value

    def upsert_records(
        self,
        prepared_records: list[dict[str, Any]],
        *,
        created_by=None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> ImportResult:
        created_count = 0
        updated_count = 0
        total_rows = len(prepared_records)

        with transaction.atomic():
            for index, prepared in enumerate(prepared_records, start=1):
                record, created = DataRecord.objects.update_or_create(
                    kpi_measurement=self.kpi_measurement,
                    entity_id=prepared["entity_id"],
                    period=prepared["period"],
                    defaults={
                        "raw_data": prepared["raw_data"],
                        "calculated_value": prepared["calculated_value"],
                        "status": DataRecord.Status.VALIDATED,
                        "source": DataRecord.Source.UPLOAD,
                    },
                )

                if created and created_by and record.created_by_id is None:
                    record.created_by = created_by
                    record.save(update_fields=["created_by"])

                if created:
                    created_count += 1
                else:
                    updated_count += 1

                if progress_callback:
                    progress_callback(index, total_rows)

        return ImportResult(
            total_rows=total_rows,
            created_count=created_count,
            updated_count=updated_count,
        )

    def format_errors(self, errors: Iterable[dict[str, Any]]) -> list[str]:
        return [
            f"Row {error['row_number']}: {error['message']}"
            for error in errors
        ]


class JSONImporter:
    def __init__(
        self,
        kpi_measurement: KPIMeasurement,
        created_by=None,
        evaluator: SafeKPIEvaluator | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ):
        self.kpi_measurement = kpi_measurement
        self.created_by = created_by
        self.progress_callback = progress_callback
        self.preparer = _RecordPreparer(kpi_measurement, evaluator=evaluator)

    def import_records(self, records: Iterable[dict[str, Any]]) -> ImportResult:
        prepared_records, errors = self.preparer.prepare_rows(records)

        if errors:
            raise ValidationError(self.preparer.format_errors(errors))

        return self.preparer.upsert_records(
            prepared_records,
            created_by=self.created_by,
            progress_callback=self.progress_callback,
        )


class CSVImporter:
    def __init__(
        self,
        kpi_measurement: KPIMeasurement,
        created_by=None,
        evaluator: SafeKPIEvaluator | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ):
        self.kpi_measurement = kpi_measurement
        self.created_by = created_by
        self.progress_callback = progress_callback
        self.preparer = _RecordPreparer(kpi_measurement, evaluator=evaluator)

    def read_headers(self, source_file) -> list[str]:
        headers, _ = self._read_csv_rows(source_file)
        return headers

    def dry_run_from_file(
        self,
        source_file,
        field_mappings: dict[str, str],
        *,
        sample_size: int = 25,
    ) -> CSVDryRunResult:
        headers, rows = self._read_csv_rows(source_file)
        normalized_mappings = self._validate_field_mappings(field_mappings, headers)
        mapped_rows = self._map_rows(rows, normalized_mappings)
        prepared_records, errors = self.preparer.prepare_rows(mapped_rows)

        sample_rows = [
            {
                "row_number": index,
                "values": row,
            }
            for index, row in enumerate(mapped_rows[:sample_size], start=1)
        ]

        return CSVDryRunResult(
            total_rows=len(mapped_rows),
            valid_rows=len(prepared_records),
            error_count=len(errors),
            headers=headers,
            errors=errors,
            sample_rows=sample_rows,
        )

    def import_from_file(self, source_file, field_mappings: dict[str, str]) -> ImportResult:
        headers, rows = self._read_csv_rows(source_file)
        normalized_mappings = self._validate_field_mappings(field_mappings, headers)
        mapped_rows = self._map_rows(rows, normalized_mappings)
        prepared_records, errors = self.preparer.prepare_rows(mapped_rows)

        if errors:
            raise ValidationError(self.preparer.format_errors(errors))

        return self.preparer.upsert_records(
            prepared_records,
            created_by=self.created_by,
            progress_callback=self.progress_callback,
        )

    def _validate_field_mappings(
        self,
        field_mappings: dict[str, str],
        headers: list[str],
    ) -> dict[str, str]:
        if not isinstance(field_mappings, dict):
            raise ValidationError("Field mappings must be provided as an object.")

        known_field_names = {field.name for field in self.preparer.field_definitions}
        unknown_fields = sorted(set(field_mappings) - known_field_names)
        if unknown_fields:
            raise ValidationError(
                f"Unknown mapped fields: {', '.join(unknown_fields)}"
            )

        normalized_mappings: dict[str, str] = {}
        for field_name, header_name in field_mappings.items():
            if not isinstance(header_name, str):
                continue

            normalized_header = header_name.strip()
            if not normalized_header:
                continue

            normalized_mappings[field_name] = normalized_header

        missing_required_mappings = [
            field.name
            for field in self.preparer.field_definitions
            if (field.is_required or field.is_entity_id or field.is_period)
            and field.name not in normalized_mappings
        ]
        if missing_required_mappings:
            raise ValidationError(
                "Missing mappings for required fields: "
                + ", ".join(sorted(missing_required_mappings))
            )

        unknown_headers = sorted(
            set(normalized_mappings.values()) - set(headers)
        )
        if unknown_headers:
            raise ValidationError(
                "Mapped headers were not found in CSV file: "
                + ", ".join(unknown_headers)
            )

        duplicate_headers = []
        header_usage: dict[str, int] = {}
        for mapped_header in normalized_mappings.values():
            header_usage[mapped_header] = header_usage.get(mapped_header, 0) + 1
            if header_usage[mapped_header] == 2:
                duplicate_headers.append(mapped_header)

        if duplicate_headers:
            raise ValidationError(
                "CSV columns can only be mapped once. Duplicate mappings: "
                + ", ".join(sorted(duplicate_headers))
            )

        return normalized_mappings

    def _map_rows(
        self,
        rows: Iterable[dict[str, Any]],
        field_mappings: dict[str, str],
    ) -> list[dict[str, Any]]:
        mapped_rows = []
        for row in rows:
            mapped_row = {}
            for field_definition in self.preparer.field_definitions:
                source_header = field_mappings.get(field_definition.name)
                value = row.get(source_header) if source_header else None
                mapped_row[field_definition.name] = value
            mapped_rows.append(mapped_row)

        return mapped_rows

    def _read_csv_rows(self, source_file) -> tuple[list[str], list[dict[str, Any]]]:
        if not source_file:
            raise ValidationError("Import job does not have a source CSV file.")

        with source_file.open("rb") as binary_source:
            with io.TextIOWrapper(binary_source, encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                if not reader.fieldnames:
                    raise ValidationError("CSV file must include a header row.")

                raw_headers = list(reader.fieldnames)
                headers = [self._normalize_header_name(name) for name in raw_headers]

                if any(not name for name in headers):
                    raise ValidationError("CSV header names cannot be empty.")

                if len(set(headers)) != len(headers):
                    raise ValidationError("CSV header names must be unique.")

                rows = []
                for row_index, row in enumerate(reader, start=1):
                    if row.get(None):
                        raise ValidationError(
                            f"Row {row_index} has more values than the declared CSV headers."
                        )

                    normalized_row = {}
                    for raw_header, normalized_header in zip(raw_headers, headers):
                        value = row.get(raw_header)
                        if isinstance(value, str):
                            value = value.strip()
                        normalized_row[normalized_header] = value

                    rows.append(normalized_row)

        return headers, rows

    @staticmethod
    def _normalize_header_name(name: str | None) -> str:
        return str(name or "").strip()
