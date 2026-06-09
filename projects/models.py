from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify


def _build_unique_slug(queryset, value: str, instance_pk=None) -> str:
	base_slug = slugify(value) or "item"
	slug = base_slug
	counter = 2

	while queryset.filter(slug=slug).exclude(pk=instance_pk).exists():
		slug = f"{base_slug}-{counter}"
		counter += 1

	return slug


class TimestampedModel(models.Model):
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		abstract = True


class Project(TimestampedModel):
	class Status(models.TextChoices):
		ACTIVE = "active", "Active"
		ARCHIVED = "archived", "Archived"
		DRAFT = "draft", "Draft"

	name = models.CharField(max_length=255, unique=True)
	slug = models.SlugField(max_length=255, unique=True, blank=True)
	description = models.TextField(blank=True)
	status = models.CharField(
		max_length=16,
		choices=Status.choices,
		default=Status.DRAFT,
		db_index=True,
	)
	members = models.ManyToManyField(
		settings.AUTH_USER_MODEL,
		through="ProjectMembership",
		related_name="assigned_projects",
		blank=True,
	)

	class Meta:
		ordering = ["name"]

	def save(self, *args, **kwargs):
		if not self.slug:
			self.slug = _build_unique_slug(Project.objects.all(), self.name, self.pk)
		super().save(*args, **kwargs)

	def __str__(self):
		return self.name


class ProjectMembership(TimestampedModel):
	project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
	user = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		on_delete=models.CASCADE,
		related_name="project_memberships",
	)

	class Meta:
		constraints = [
			models.UniqueConstraint(
				fields=("project", "user"),
				name="unique_project_membership",
			)
		]
		ordering = ["project__name", "user__username"]

	def __str__(self):
		return f"{self.user} -> {self.project}"


class KPIFormula(TimestampedModel):
	name = models.CharField(max_length=255, unique=True)
	logic = models.JSONField(default=dict)
	description = models.TextField(blank=True)

	class Meta:
		ordering = ["name"]

	def clean(self):
		super().clean()
		if not isinstance(self.logic, dict):
			raise ValidationError({"logic": "Formula logic must be a JSON object."})

	def __str__(self):
		return self.name


class KPIMeasurement(TimestampedModel):
	project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="kpis")
	formula = models.ForeignKey(
		KPIFormula,
		on_delete=models.PROTECT,
		related_name="kpi_measurements",
	)
	name = models.CharField(max_length=255)
	slug = models.SlugField(max_length=255, blank=True)
	description = models.TextField(blank=True)
	targets = models.JSONField(default=dict, blank=True)
	unit = models.CharField(max_length=64, blank=True)
	category = models.CharField(max_length=128, blank=True)

	class Meta:
		ordering = ["project__name", "name"]
		constraints = [
			models.UniqueConstraint(
				fields=("project", "slug"),
				name="unique_project_kpi_slug",
			)
		]

	def save(self, *args, **kwargs):
		if not self.slug:
			scoped_queryset = KPIMeasurement.objects.filter(project=self.project)
			self.slug = _build_unique_slug(scoped_queryset, self.name, self.pk)
		super().save(*args, **kwargs)

	def __str__(self):
		return f"{self.project.name} / {self.name}"


class FieldDefinition(TimestampedModel):
	class FieldType(models.TextChoices):
		TEXT = "text", "Text"
		INTEGER = "integer", "Integer"
		DECIMAL = "decimal", "Decimal"
		BOOLEAN = "boolean", "Boolean"
		DATE = "date", "Date"

	kpi_measurement = models.ForeignKey(
		KPIMeasurement,
		on_delete=models.CASCADE,
		related_name="field_definitions",
	)
	name = models.CharField(max_length=100)
	label = models.CharField(max_length=255)
	field_type = models.CharField(max_length=16, choices=FieldType.choices)
	is_required = models.BooleanField(default=False)
	is_entity_id = models.BooleanField(default=False)
	is_period = models.BooleanField(default=False)
	sort_order = models.PositiveIntegerField(default=0)

	class Meta:
		ordering = ["sort_order", "id"]
		constraints = [
			models.UniqueConstraint(
				fields=("kpi_measurement", "name"),
				name="unique_kpi_field_name",
			)
		]

	def clean(self):
		super().clean()
		errors = {}

		if self.is_entity_id and self.is_period:
			errors["is_entity_id"] = "A field cannot be both entity and period."

		if self.kpi_measurement_id and self.is_entity_id:
			duplicate_entity = FieldDefinition.objects.filter(
				kpi_measurement_id=self.kpi_measurement_id,
				is_entity_id=True,
			).exclude(pk=self.pk)
			if duplicate_entity.exists():
				errors["is_entity_id"] = "Only one entity identifier field is allowed per KPI."

		if self.kpi_measurement_id and self.is_period:
			duplicate_period = FieldDefinition.objects.filter(
				kpi_measurement_id=self.kpi_measurement_id,
				is_period=True,
			).exclude(pk=self.pk)
			if duplicate_period.exists():
				errors["is_period"] = "Only one period field is allowed per KPI."

		if errors:
			raise ValidationError(errors)

	def __str__(self):
		return f"{self.kpi_measurement.name} / {self.label}"


class DataRecord(TimestampedModel):
	class Status(models.TextChoices):
		PENDING = "pending", "Pending"
		VALIDATED = "validated", "Validated"
		ERROR = "error", "Error"

	class Source(models.TextChoices):
		UPLOAD = "upload", "Upload"
		MANUAL = "manual", "Manual"

	kpi_measurement = models.ForeignKey(
		KPIMeasurement,
		on_delete=models.CASCADE,
		related_name="data_records",
	)
	entity_id = models.CharField(max_length=255)
	period = models.DateField()
	raw_data = models.JSONField(default=dict)
	calculated_value = models.DecimalField(
		max_digits=20,
		decimal_places=4,
		null=True,
		blank=True,
	)
	status = models.CharField(
		max_length=16,
		choices=Status.choices,
		default=Status.PENDING,
		db_index=True,
	)
	source = models.CharField(max_length=16, choices=Source.choices, db_index=True)
	created_by = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		null=True,
		blank=True,
		on_delete=models.SET_NULL,
		related_name="created_data_records",
	)

	class Meta:
		ordering = ["-period", "entity_id"]
		constraints = [
			models.UniqueConstraint(
				fields=("kpi_measurement", "entity_id", "period"),
				name="unique_kpi_entity_period_record",
			)
		]
		indexes = [
			models.Index(fields=["kpi_measurement", "entity_id"]),
			models.Index(fields=["kpi_measurement", "period"]),
		]

	def __str__(self):
		return f"{self.kpi_measurement.name} / {self.entity_id} / {self.period}"


class ImportJob(TimestampedModel):
	class Status(models.TextChoices):
		PENDING = "pending", "Pending"
		PENDING_MAPPING = "pending_mapping", "Pending Mapping"
		DRY_RUN_COMPLETE = "dry_run_complete", "Dry Run Complete"
		PENDING_CONFIRMATION = "pending_confirmation", "Pending Confirmation"
		RUNNING = "running", "Running"
		SUCCEEDED = "succeeded", "Succeeded"
		FAILED = "failed", "Failed"
		CANCELLED = "cancelled", "Cancelled"

	class FileType(models.TextChoices):
		JSON = "json", "JSON"
		CSV = "csv", "CSV"

	project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="import_jobs")
	kpi_measurement = models.ForeignKey(
		KPIMeasurement,
		on_delete=models.CASCADE,
		related_name="import_jobs",
	)
	source_file = models.FileField(upload_to="imports/%Y/%m/%d/", blank=True, null=True)
	file_type = models.CharField(
		max_length=16,
		choices=FileType.choices,
		default=FileType.JSON,
		db_index=True,
	)
	status = models.CharField(
		max_length=24,
		choices=Status.choices,
		default=Status.PENDING,
		db_index=True,
	)
	task_id = models.CharField(max_length=255, blank=True)
	field_mappings = models.JSONField(default=dict, blank=True)
	dry_run_payload = models.JSONField(default=dict, blank=True)
	total_rows = models.PositiveIntegerField(default=0)
	processed_rows = models.PositiveIntegerField(default=0)
	error_message = models.TextField(blank=True)
	result_summary = models.JSONField(default=dict, blank=True)
	completed_at = models.DateTimeField(null=True, blank=True)
	created_by = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		null=True,
		blank=True,
		on_delete=models.SET_NULL,
		related_name="created_import_jobs",
	)

	class Meta:
		ordering = ["-created_at"]

	def __str__(self):
		return f"Import {self.pk} / {self.kpi_measurement.name}"

