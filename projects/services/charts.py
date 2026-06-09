from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from django.db.models import Avg, Count, F, FloatField, Max, Min, Sum
from django.db.models.functions import Cast

from projects.models import DataRecord, FieldDefinition, KPIMeasurement


NUMERIC_FIELD_TYPES = {
    FieldDefinition.FieldType.INTEGER,
    FieldDefinition.FieldType.DECIMAL,
}

RAW_FIELD_PREFIX = "raw:"


def _chart_json_serializer(obj):
    """Custom JSON serializer for Decimal and date objects."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


class KPIChartService:
    AGGREGATIONS = {
        "sum": ("Sum", lambda expression: Sum(expression)),
        "avg": ("Average", lambda expression: Avg(expression)),
        "min": ("Minimum", lambda expression: Min(expression)),
        "max": ("Maximum", lambda expression: Max(expression)),
        "count": ("Count", lambda expression: Count("id")),
    }

    CORE_X_FIELDS = {
        "period": {
            "key": "period",
            "label": "Period",
            "source": "core",
            "field_type": FieldDefinition.FieldType.DATE,
            "is_numeric": False,
            "is_date": True,
            "expression": F("period"),
        },
        "entity_id": {
            "key": "entity_id",
            "label": "Entity",
            "source": "core",
            "field_type": FieldDefinition.FieldType.TEXT,
            "is_numeric": False,
            "is_date": False,
            "expression": F("entity_id"),
        },
    }

    CORE_Y_FIELDS = {
        "calculated_value": {
            "key": "calculated_value",
            "label": "Calculated Value",
            "source": "core",
            "field_type": FieldDefinition.FieldType.DECIMAL,
            "is_numeric": True,
            "is_date": False,
            "expression": F("calculated_value"),
        }
    }

    def get_dashboard_fields(self, kpi_measurement: KPIMeasurement) -> dict:
        field_definitions = list(self._field_definitions_queryset(kpi_measurement))

        x_fields = [
            self._serialize_field_config(self.CORE_X_FIELDS["period"]),
            self._serialize_field_config(self.CORE_X_FIELDS["entity_id"]),
        ]
        y_fields = [
            self._serialize_field_config(self.CORE_Y_FIELDS["calculated_value"])
        ]

        for field_definition in field_definitions:
            if not field_definition.is_entity_id and not field_definition.is_period:
                x_fields.append(self._serialize_field_config(self._raw_field_config(field_definition)))

            if field_definition.field_type in NUMERIC_FIELD_TYPES:
                y_fields.append(self._serialize_field_config(self._raw_field_config(field_definition)))

        return {
            "x_fields": x_fields,
            "y_fields": y_fields,
        }

    def build_series(
        self,
        kpi_measurement: KPIMeasurement,
        *,
        x_field: str,
        y_field: str,
        y_agg: str = "avg",
        start_period: date | None = None,
        end_period: date | None = None,
        entity_id: str | None = None,
    ) -> dict:
        x_config = self._resolve_x_field(kpi_measurement, x_field)
        y_config = self._resolve_y_field(kpi_measurement, y_field)
        aggregation_key = self._normalize_aggregation(y_agg)
        aggregation_label, aggregation_builder = self.AGGREGATIONS[aggregation_key]

        queryset = self._base_queryset(
            kpi_measurement,
            start_period=start_period,
            end_period=end_period,
            entity_id=entity_id,
        ).annotate(chart_x=x_config["expression"])

        queryset = queryset.exclude(chart_x__isnull=True)

        if aggregation_key == "count":
            aggregates = list(
                queryset.values("chart_x")
                .annotate(
                    y_value=aggregation_builder(None),
                    record_count=Count("id"),
                )
                .order_by("chart_x")
            )
        else:
            queryset = queryset.annotate(chart_y_source=y_config["expression"])
            queryset = queryset.exclude(chart_y_source__isnull=True)
            aggregates = list(
                queryset.values("chart_x")
                .annotate(
                    y_value=aggregation_builder(F("chart_y_source")),
                    record_count=Count("id"),
                )
                .order_by("chart_x")
            )

        series = []
        for item in aggregates:
            series_item = {
                "x": item["chart_x"],
                "y": item["y_value"],
                "record_count": item["record_count"],
            }
            _sanitize_chart_item(series_item)
            series.append(series_item)

        return {
            "kpi": kpi_measurement.name,
            "unit": kpi_measurement.unit,
            "targets": kpi_measurement.targets,
            "x_field": self._serialize_field_config(x_config),
            "y_field": self._serialize_field_config(y_config),
            "y_agg": aggregation_key,
            "y_agg_label": aggregation_label,
            "series": series,
            "table": series,
            "stats": self._build_series_stats(series),
            "has_series": len(series) > 0,
        }

    def build_entity_series(
        self,
        kpi_measurement: KPIMeasurement,
        start_period: date | None = None,
        end_period: date | None = None,
    ) -> dict:
        queryset = DataRecord.objects.filter(
            kpi_measurement=kpi_measurement,
            status=DataRecord.Status.VALIDATED,
        )

        if start_period:
            queryset = queryset.filter(period__gte=start_period)

        if end_period:
            queryset = queryset.filter(period__lte=end_period)

        aggregates = list(
            queryset.values("entity_id")
            .annotate(
                total_value=Sum("calculated_value"),
                average_value=Avg("calculated_value"),
                record_count=Count("id"),
            )
            .order_by("entity_id")
        )

        # Convert Decimal and date values for JSON safety
        for item in aggregates:
            _sanitize_chart_item(item)

        return {
            "kpi": kpi_measurement.name,
            "unit": kpi_measurement.unit,
            "targets": kpi_measurement.targets,
            "series": json.dumps(aggregates, default=_chart_json_serializer),
            "has_series": len(aggregates) > 0,
        }

    def _base_queryset(
        self,
        kpi_measurement: KPIMeasurement,
        *,
        start_period: date | None = None,
        end_period: date | None = None,
        entity_id: str | None = None,
    ):
        queryset = DataRecord.objects.filter(
            kpi_measurement=kpi_measurement,
            status=DataRecord.Status.VALIDATED,
        )

        if start_period:
            queryset = queryset.filter(period__gte=start_period)

        if end_period:
            queryset = queryset.filter(period__lte=end_period)

        if entity_id:
            queryset = queryset.filter(entity_id=entity_id)

        return queryset

    def _resolve_x_field(self, kpi_measurement: KPIMeasurement, field_key: str) -> dict:
        if field_key in self.CORE_X_FIELDS:
            return self.CORE_X_FIELDS[field_key]

        return self._resolve_raw_field(kpi_measurement, field_key, allow_numeric=True)

    def _resolve_y_field(self, kpi_measurement: KPIMeasurement, field_key: str) -> dict:
        if field_key in self.CORE_Y_FIELDS:
            return self.CORE_Y_FIELDS[field_key]

        return self._resolve_raw_field(kpi_measurement, field_key, numeric_only=True)

    def _resolve_raw_field(
        self,
        kpi_measurement: KPIMeasurement,
        field_key: str,
        *,
        allow_numeric: bool = False,
        numeric_only: bool = False,
    ) -> dict:
        raw_key = field_key
        if raw_key.startswith(RAW_FIELD_PREFIX):
            raw_key = raw_key[len(RAW_FIELD_PREFIX) :]

        try:
            field_definition = self._field_definitions_queryset(kpi_measurement).get(
                name=raw_key
            )
        except FieldDefinition.DoesNotExist as exc:
            raise ValueError(f"Unknown field '{field_key}'.") from exc

        if numeric_only and field_definition.field_type not in NUMERIC_FIELD_TYPES:
            raise ValueError(f"Field '{field_key}' is not numeric.")

        if not allow_numeric and not numeric_only and field_definition.field_type not in {
            FieldDefinition.FieldType.TEXT,
            FieldDefinition.FieldType.INTEGER,
            FieldDefinition.FieldType.DECIMAL,
            FieldDefinition.FieldType.BOOLEAN,
            FieldDefinition.FieldType.DATE,
        }:
            raise ValueError(f"Field '{field_key}' cannot be charted.")

        return self._raw_field_config(field_definition)

    def _raw_field_config(self, field_definition: FieldDefinition) -> dict:
        raw_lookup = f"raw_data__{field_definition.name}"
        expression = F(raw_lookup)

        if field_definition.field_type in NUMERIC_FIELD_TYPES:
            expression = Cast(expression, output_field=FloatField())

        return {
            "key": f"{RAW_FIELD_PREFIX}{field_definition.name}",
            "label": field_definition.label,
            "source": "raw",
            "field_type": field_definition.field_type,
            "is_numeric": field_definition.field_type in NUMERIC_FIELD_TYPES,
            "is_date": field_definition.field_type == FieldDefinition.FieldType.DATE,
            "expression": expression,
        }

    def _field_definitions_queryset(self, kpi_measurement: KPIMeasurement):
        return FieldDefinition.objects.filter(kpi_measurement=kpi_measurement).order_by(
            "sort_order", "id"
        )

    def _serialize_field_config(self, config: dict) -> dict:
        return {
            "key": config["key"],
            "label": config["label"],
            "source": config["source"],
            "field_type": config["field_type"],
            "is_numeric": config["is_numeric"],
            "is_date": config["is_date"],
        }

    def _normalize_aggregation(self, y_agg: str) -> str:
        normalized = (y_agg or "avg").lower()
        if normalized not in self.AGGREGATIONS:
            raise ValueError(f"Unsupported aggregation '{y_agg}'.")
        return normalized

    def _build_series_stats(self, series: list[dict]) -> dict:
        values = [item["y"] for item in series if item.get("y") is not None]
        record_total = sum(item.get("record_count", 0) for item in series)

        if not values:
            return {
                "point_count": len(series),
                "record_total": record_total,
                "min": None,
                "max": None,
                "avg": None,
                "total": None,
            }

        total_value = sum(values)
        return {
            "point_count": len(series),
            "record_total": record_total,
            "min": min(values),
            "max": max(values),
            "avg": total_value / len(values),
            "total": total_value,
        }

    def build_period_series(
        self,
        kpi_measurement: KPIMeasurement,
        start_period: date | None = None,
        end_period: date | None = None,
    ) -> dict:
        """Build time-series data aggregated by period."""
        queryset = DataRecord.objects.filter(
            kpi_measurement=kpi_measurement,
            status=DataRecord.Status.VALIDATED,
        )

        if start_period:
            queryset = queryset.filter(period__gte=start_period)

        if end_period:
            queryset = queryset.filter(period__lte=end_period)

        aggregates = list(
            queryset.values("period")
            .annotate(
                average_value=Avg("calculated_value"),
                total_value=Sum("calculated_value"),
                record_count=Count("id"),
            )
            .order_by("period")
        )

        # Convert Decimal and date values for JSON safety
        for item in aggregates:
            if isinstance(item.get("period"), date):
                item["period"] = item["period"].isoformat()
            for key in ("average_value", "total_value"):
                if isinstance(item.get(key), Decimal):
                    item[key] = float(item[key])

        return {
            "kpi": kpi_measurement.name,
            "unit": kpi_measurement.unit,
            "targets": kpi_measurement.targets,
            "series": json.dumps(aggregates, default=_chart_json_serializer),
            "has_series": len(aggregates) > 0,
        }


def _sanitize_chart_item(item: dict) -> dict:
    """Convert Decimal and date values in-place for JSON safety."""
    for key, value in item.items():
        if isinstance(value, Decimal):
            item[key] = float(value)
        elif isinstance(value, date):
            item[key] = value.isoformat()
    return item
