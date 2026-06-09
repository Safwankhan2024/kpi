from __future__ import annotations

from projects.models import FieldDefinition, KPIMeasurement


class JSONTemplateGenerator:
    def build_template(self, kpi_measurement: KPIMeasurement) -> dict:
        field_definitions = kpi_measurement.field_definitions.order_by("sort_order", "id")

        return {
            "project": kpi_measurement.project.slug,
            "kpi": kpi_measurement.slug,
            "fields": [self._serialize_definition(field) for field in field_definitions],
            "records": [
                {
                    field.name: self._sample_value(field.field_type)
                    for field in field_definitions
                }
            ],
        }

    @staticmethod
    def _serialize_definition(field_definition: FieldDefinition) -> dict:
        return {
            "name": field_definition.name,
            "label": field_definition.label,
            "field_type": field_definition.field_type,
            "is_required": field_definition.is_required,
            "is_entity_id": field_definition.is_entity_id,
            "is_period": field_definition.is_period,
            "sort_order": field_definition.sort_order,
        }

    @staticmethod
    def _sample_value(field_type: str):
        if field_type == FieldDefinition.FieldType.INTEGER:
            return 0
        if field_type == FieldDefinition.FieldType.DECIMAL:
            return 0.0
        if field_type == FieldDefinition.FieldType.BOOLEAN:
            return False
        if field_type == FieldDefinition.FieldType.DATE:
            return "2026-01-01"
        return "sample"
