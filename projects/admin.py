from django.contrib import admin

from projects.models import (
	DataRecord,
	FieldDefinition,
	ImportJob,
	KPIFormula,
	KPIMeasurement,
	Project,
	ProjectMembership,
)


class ProjectMembershipInline(admin.TabularInline):
	model = ProjectMembership
	extra = 0
	autocomplete_fields = ("user",)


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
	list_display = ("name", "slug", "status", "created_at", "updated_at")
	list_filter = ("status",)
	search_fields = ("name", "slug", "description")
	readonly_fields = ("created_at", "updated_at")
	inlines = [ProjectMembershipInline]


@admin.register(ProjectMembership)
class ProjectMembershipAdmin(admin.ModelAdmin):
	list_display = ("project", "user", "created_at")
	list_filter = ("project",)
	search_fields = ("project__name", "user__username", "user__email")
	readonly_fields = ("created_at", "updated_at")
	autocomplete_fields = ("project", "user")


@admin.register(KPIFormula)
class KPIFormulaAdmin(admin.ModelAdmin):
	list_display = ("name", "created_at", "updated_at")
	search_fields = ("name", "description")
	readonly_fields = ("created_at", "updated_at")


class FieldDefinitionInline(admin.TabularInline):
	model = FieldDefinition
	extra = 0


@admin.register(KPIMeasurement)
class KPIMeasurementAdmin(admin.ModelAdmin):
	list_display = ("name", "project", "category", "unit", "created_at")
	list_filter = ("project", "category")
	search_fields = ("name", "slug", "project__name", "description")
	readonly_fields = ("created_at", "updated_at")
	autocomplete_fields = ("project", "formula")
	inlines = [FieldDefinitionInline]


@admin.register(FieldDefinition)
class FieldDefinitionAdmin(admin.ModelAdmin):
	list_display = (
		"label",
		"kpi_measurement",
		"field_type",
		"is_required",
		"is_entity_id",
		"is_period",
		"sort_order",
	)
	list_filter = ("field_type", "is_required", "is_entity_id", "is_period")
	search_fields = ("label", "name", "kpi_measurement__name")
	readonly_fields = ("created_at", "updated_at")
	autocomplete_fields = ("kpi_measurement",)


@admin.register(DataRecord)
class DataRecordAdmin(admin.ModelAdmin):
	list_display = (
		"kpi_measurement",
		"entity_id",
		"period",
		"calculated_value",
		"status",
		"source",
	)
	list_filter = ("status", "source", "kpi_measurement__project")
	search_fields = ("entity_id", "kpi_measurement__name", "kpi_measurement__project__name")
	readonly_fields = ("created_at", "updated_at")
	autocomplete_fields = ("kpi_measurement", "created_by")


@admin.register(ImportJob)
class ImportJobAdmin(admin.ModelAdmin):
	list_display = (
		"id",
		"project",
		"kpi_measurement",
		"file_type",
		"status",
		"processed_rows",
		"total_rows",
		"completed_at",
		"created_at",
	)
	list_filter = ("status", "file_type", "project")
	search_fields = ("task_id", "project__name", "kpi_measurement__name")
	readonly_fields = (
		"task_id",
		"field_mappings",
		"dry_run_payload",
		"processed_rows",
		"total_rows",
		"error_message",
		"result_summary",
		"completed_at",
		"created_at",
		"updated_at",
	)
	autocomplete_fields = ("project", "kpi_measurement", "created_by")

