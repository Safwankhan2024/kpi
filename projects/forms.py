from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from projects.models import FieldDefinition, KPIFormula, KPIMeasurement, Project


def validate_kpi_import_configuration(kpi_measurement: KPIMeasurement) -> None:
    field_definitions = list(
        kpi_measurement.field_definitions.order_by("sort_order", "id")
    )
    entity_fields = [field.name for field in field_definitions if field.is_entity_id]
    period_fields = [field.name for field in field_definitions if field.is_period]

    issues = []
    if len(entity_fields) == 0:
        issues.append("missing an Entity ID field")
    elif len(entity_fields) > 1:
        issues.append("has multiple Entity ID fields")

    if len(period_fields) == 0:
        issues.append("missing a Period field")
    elif len(period_fields) > 1:
        issues.append("has multiple Period fields")

    if not issues:
        return

    raise ValidationError(
        "Selected KPI is not import-ready: "
        + "; ".join(issues)
        + ". Configure Field Definitions so exactly one field is marked Entity ID and exactly one field is marked Period."
    )


class CSVUploadForm(forms.Form):
    kpi_measurement = forms.ModelChoiceField(
        queryset=KPIMeasurement.objects.none(),
        label="KPI measurement",
        empty_label="Select a KPI",
    )
    source_file = forms.FileField(label="CSV file")

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kpi_measurement"].queryset = project.kpis.order_by("name")

    def clean_kpi_measurement(self):
        kpi_measurement = self.cleaned_data["kpi_measurement"]
        validate_kpi_import_configuration(kpi_measurement)
        return kpi_measurement

    def clean_source_file(self):
        uploaded_file = self.cleaned_data["source_file"]
        file_name = (uploaded_file.name or "").lower()
        if not file_name.endswith(".csv"):
            raise forms.ValidationError("Please upload a CSV file.")
        return uploaded_file


class CSVFieldMappingForm(forms.Form):
    def __init__(
        self,
        *args,
        field_definitions,
        headers,
        initial_mappings=None,
        **kwargs,
    ):
        self.field_definitions = list(field_definitions)
        self.headers = [header for header in headers if header]
        self.initial_mappings = initial_mappings or {}
        self.cleaned_mappings: dict[str, str] = {}
        super().__init__(*args, **kwargs)

        header_choices = [("", "Select a CSV column")]
        header_choices.extend((header, header) for header in self.headers)

        for field_definition in self.field_definitions:
            field_key = self._field_key(field_definition)
            self.fields[field_key] = forms.ChoiceField(
                choices=header_choices,
                required=False,
                label=f"{field_definition.label} ({field_definition.name})",
                initial=self.initial_mappings.get(field_definition.name, ""),
                help_text=self._build_help_text(field_definition),
            )

    def clean(self):
        cleaned_data = super().clean()
        mappings: dict[str, str] = {}
        missing_required = []

        for field_definition in self.field_definitions:
            field_key = self._field_key(field_definition)
            mapped_header = (cleaned_data.get(field_key) or "").strip()

            if mapped_header:
                mappings[field_definition.name] = mapped_header
            elif (
                field_definition.is_required
                or field_definition.is_entity_id
                or field_definition.is_period
            ):
                missing_required.append(field_definition.name)

        duplicate_headers = []
        seen_headers = set()
        for mapped_header in mappings.values():
            if mapped_header in seen_headers and mapped_header not in duplicate_headers:
                duplicate_headers.append(mapped_header)
            seen_headers.add(mapped_header)

        if missing_required:
            raise forms.ValidationError(
                "Missing mappings for required fields: " + ", ".join(sorted(missing_required))
            )

        if duplicate_headers:
            raise forms.ValidationError(
                "Each CSV column can only be mapped once. Duplicate columns: "
                + ", ".join(sorted(duplicate_headers))
            )

        self.cleaned_mappings = mappings
        return cleaned_data

    def get_mappings(self) -> dict[str, str]:
        return dict(self.cleaned_mappings)

    @staticmethod
    def _field_key(field_definition: FieldDefinition) -> str:
        return f"map__{field_definition.name}"

    @staticmethod
    def _build_help_text(field_definition: FieldDefinition) -> str:
        flags = []
        if field_definition.is_entity_id:
            flags.append("entity id")
        if field_definition.is_period:
            flags.append("period")
        if field_definition.is_required:
            flags.append("required")

        if not flags:
            return "Optional"

        return "Required: " + ", ".join(flags)


class ProjectCreationForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description", "status"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["status"].initial = Project.Status.DRAFT
        self.fields["status"].help_text = (
            "Draft hides the project from general views. "
            "Set to Active when the project is ready."
        )


KPI_FORMULA_JSON_HELP = (
    "Enter the formula logic as a JSON tree. "
    "Nodes use 'op' (mul, div, add, sub), 'field' (field reference by name), "
    "and 'const' (fixed value). Example: "
    '{"op":"div","left":{"op":"field","name":"total_time_used"},'
    '"right":{"op":"field","name":"total_time_available"}}'
)


class KPIFormulaForm(forms.ModelForm):
    class Meta:
        model = KPIFormula
        fields = ["name", "description", "logic"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "logic": forms.Textarea(attrs={"rows": 10, "placeholder": '{"op":"div","left":{...},"right":{...}}'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["logic"].help_text = KPI_FORMULA_JSON_HELP
        self.fields["logic"].required = False

    def clean_logic(self):
        logic = self.cleaned_data.get("logic") or {}
        if isinstance(logic, str):
            import json
            try:
                logic = json.loads(logic)
            except json.JSONDecodeError as exc:
                raise forms.ValidationError(f"Invalid JSON: {exc}")
        if not isinstance(logic, dict):
            raise forms.ValidationError("Formula logic must be a JSON object (dict).")
        return logic


class KPIMeasurementForm(forms.ModelForm):
    class Meta:
        model = KPIMeasurement
        fields = ["name", "description", "category", "unit", "formula"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["formula"].queryset = KPIFormula.objects.order_by("name")
        self.fields["formula"].empty_label = "Select a formula"


FieldDefinitionFormSet = forms.inlineformset_factory(
    KPIMeasurement,
    FieldDefinition,
    fields=["name", "label", "field_type", "is_required", "is_entity_id", "is_period"],
    extra=1,
    can_delete=False,
    widgets={
        "is_required": forms.CheckboxInput(),
        "is_entity_id": forms.CheckboxInput(),
        "is_period": forms.CheckboxInput(),
    },
)
