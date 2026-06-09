from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count
from django.http import HttpResponseRedirect
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView

from projects.forms import (
	CSVFieldMappingForm,
	CSVUploadForm,
	FieldDefinitionFormSet,
	KPIFormulaForm,
	KPIMeasurementForm,
	ProjectCreationForm,
	validate_kpi_import_configuration,
)
from projects.models import DataRecord, FieldDefinition, ImportJob, KPIFormula, KPIMeasurement, Project
from projects.services.charts import KPIChartService
from projects.services.importer import CSVImporter
from projects.tasks import process_csv_dry_run, process_csv_import
from users.models import UserRole


def _is_admin(user) -> bool:
	return bool(user.is_superuser or getattr(user, "role", None) == UserRole.ADMIN)


class RoleContextMixin:
	def get_role_context(self) -> dict:
		user = self.request.user
		role = getattr(user, "role", UserRole.VIEWER)
		is_admin = _is_admin(user)
		can_manage_projects = is_admin or role == UserRole.PROJECT_MANAGER
		can_submit_data = can_manage_projects or role == UserRole.DATA_ENTRY

		return {
			"user_role": role,
			"user_role_label": user.get_role_display() if user.is_authenticated else "Guest",
			"is_admin": is_admin,
			"can_manage_projects": can_manage_projects,
			"can_submit_data": can_submit_data,
			"is_viewer": role == UserRole.VIEWER and not is_admin,
		}

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context.update(self.get_role_context())
		return context


class RoleRequiredMixin:
	allowed_roles: tuple[str, ...] = ()

	def user_has_allowed_role(self, user) -> bool:
		if _is_admin(user):
			return True
		return getattr(user, "role", None) in self.allowed_roles

	def dispatch(self, request, *args, **kwargs):
		if self.allowed_roles and not self.user_has_allowed_role(request.user):
			raise PermissionDenied("You do not have permission to access this section.")
		return super().dispatch(request, *args, **kwargs)


class ProjectContextMixin:
	project = None

	def get_project(self) -> Project:
		if self.project is None:
			project = get_object_or_404(
				Project.objects.prefetch_related("members"),
				slug=self.kwargs["slug"],
			)
			if not _is_admin(self.request.user) and not project.members.filter(
				pk=self.request.user.pk
			).exists():
				raise PermissionDenied("You do not have access to this project.")
			self.project = project
		return self.project

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["project"] = self.get_project()
		return context


class DashboardView(LoginRequiredMixin, RoleContextMixin, TemplateView):
	template_name = "projects/dashboard.html"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		user = self.request.user
		projects_queryset = (
			Project.objects.all()
			if _is_admin(user)
			else Project.objects.filter(members=user).distinct()
		)
		kpis_queryset = KPIMeasurement.objects.filter(project__in=projects_queryset).distinct()
		records_queryset = DataRecord.objects.filter(kpi_measurement__project__in=projects_queryset)
		imports_queryset = ImportJob.objects.filter(project__in=projects_queryset)

		context.update(
			{
				"project_count": projects_queryset.count(),
				"active_project_count": projects_queryset.filter(
					status=Project.Status.ACTIVE
				).count(),
				"kpi_count": kpis_queryset.count(),
				"pending_record_count": records_queryset.filter(
					status=DataRecord.Status.PENDING
				).count(),
				"running_import_count": imports_queryset.filter(
					status=ImportJob.Status.RUNNING
				).count(),
				"recent_projects": projects_queryset.order_by("-updated_at")[:5],
			}
		)
		return context


class ProjectCreateView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	CreateView,
):
	template_name = "projects/project_create.html"
	form_class = ProjectCreationForm
	allowed_roles = (UserRole.PROJECT_MANAGER,)

	def form_valid(self, form):
		messages.success(self.request, f'Project "{form.instance.name}" was created successfully.')
		return super().form_valid(form)

	def get_success_url(self):
		return reverse("projects:project-detail", kwargs={"slug": self.object.slug})


class FormulaListView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ListView,
):
	template_name = "projects/formula_list.html"
	context_object_name = "formulas"
	allowed_roles = (UserRole.PROJECT_MANAGER,)

	def get_queryset(self):
		return KPIFormula.objects.order_by("name")


class FormulaCreateView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	CreateView,
):
	template_name = "projects/formula_create.html"
	form_class = KPIFormulaForm
	allowed_roles = (UserRole.PROJECT_MANAGER,)

	def form_valid(self, form):
		messages.success(self.request, f'Formula "{form.instance.name}" was created successfully.')
		return super().form_valid(form)

	def get_success_url(self):
		return reverse("projects:formula-list")


class KPIMeasurementListView(
	LoginRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	ListView,
):
	template_name = "projects/kpi_measurement_list.html"
	context_object_name = "kpis"

	def get_queryset(self):
		project = self.get_project()
		return project.kpis.select_related("formula").order_by("name")


class KPIMeasurementCreateView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	TemplateView,
):
	allowed_roles = (UserRole.PROJECT_MANAGER,)
	template_name = "projects/kpi_measurement_create.html"

	def get(self, request, *args, **kwargs):
		form = KPIMeasurementForm()
		formset = FieldDefinitionFormSet()
		return self._render(form, formset)

	def post(self, request, *args, **kwargs):
		project = self.get_project()
		form = KPIMeasurementForm(data=request.POST)
		formset = FieldDefinitionFormSet(data=request.POST)

		if form.is_valid() and formset.is_valid():
			measurement = form.save(commit=False)
			measurement.project = project
			measurement.save()
			formset.instance = measurement
			formset.save()
			messages.success(
				request,
				f'KPI "{measurement.name}" was created successfully.',
			)
			return HttpResponseRedirect(
				reverse("projects:kpi-measurement-list", kwargs={"slug": project.slug})
			)

		return self._render(form, formset)

	def _render(self, form, formset):
		context = self.get_context_data()
		context.update({"form": form, "formset": formset})
		return self.render_to_response(context)


class ProjectListView(LoginRequiredMixin, RoleContextMixin, ListView):
	template_name = "projects/project_list.html"
	context_object_name = "projects"

	def get_queryset(self):
		user = self.request.user
		queryset = (
			Project.objects.all()
			if _is_admin(user)
			else Project.objects.filter(members=user).distinct()
		)
		return queryset.annotate(
			kpi_total=Count("kpis", distinct=True),
			member_total=Count("memberships", distinct=True),
		).order_by("name")


class ProjectDetailView(
	LoginRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	TemplateView,
):
	template_name = "projects/project_detail.html"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		project = self.get_project()
		kpis = project.kpis.select_related("formula").order_by("name")
		
		# Build chart data for each KPI
		chart_service = KPIChartService()
		chart_data = []
		for kpi in kpis:
			entity_series = chart_service.build_entity_series(kpi)
			period_series = chart_service.build_period_series(kpi)
			chart_data.append({
				"kpi": kpi,
				"entity_series": entity_series,
				"period_series": period_series,
			})
		
		context.update(
			{
				"kpis": kpis,
				"chart_data": chart_data,
				"data_record_count": DataRecord.objects.filter(
					kpi_measurement__project=project
				).count(),
				"validated_record_count": DataRecord.objects.filter(
					kpi_measurement__project=project,
					status=DataRecord.Status.VALIDATED,
				).count(),
				"import_job_count": project.import_jobs.count(),
			}
		)
		return context


def _parse_chart_date_param(value: str | None, field_name: str) -> date | None:
	if not value:
		return None

	try:
		return date.fromisoformat(value)
	except ValueError as exc:
		raise ValidationError({field_name: f"{field_name} must use YYYY-MM-DD format."}) from exc


class ProjectDashboardView(
	LoginRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	TemplateView,
):
	template_name = "projects/project_dashboard.html"
	chart_types = [
		{"key": "line", "label": "Line"},
		{"key": "bar", "label": "Bar"},
		{"key": "pie", "label": "Pie"},
		{"key": "doughnut", "label": "Doughnut"},
		{"key": "scatter", "label": "Scatter"},
		{"key": "radar", "label": "Radar"},
	]

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		project = self.get_project()
		chart_service = KPIChartService()
		kpis = list(
			KPIMeasurement.objects.filter(project=project)
			.select_related("formula")
			.order_by("name")
		)
		validated_records = DataRecord.objects.filter(
			kpi_measurement__project=project,
			status=DataRecord.Status.VALIDATED,
		)
		entity_options_by_kpi = {}
		for row in (
			validated_records.values("kpi_measurement_id", "entity_id")
			.order_by("kpi_measurement_id", "entity_id")
			.distinct()
		):
			entity_options_by_kpi.setdefault(row["kpi_measurement_id"], []).append(
				row["entity_id"]
			)

		dashboard_kpis = []
		for kpi in kpis:
			field_options = chart_service.get_dashboard_fields(kpi)
			dashboard_kpis.append(
				{
					"id": kpi.pk,
					"name": kpi.name,
					"slug": kpi.slug,
					"category": kpi.category,
					"description": kpi.description,
					"unit": kpi.unit,
					"x_fields": field_options["x_fields"],
					"y_fields": field_options["y_fields"],
					"entity_options": entity_options_by_kpi.get(kpi.pk, []),
					"default_x_field": "period",
					"default_y_field": "calculated_value",
					"default_y_agg": "avg",
				}
			)

		context.update(
			{
				"dashboard_config": {
					"apiUrl": reverse(
						"projects:project-chart-data",
						kwargs={"slug": project.slug},
					),
					"chartTypes": self.chart_types,
					"aggregations": [
						{"key": key, "label": label}
						for key, (label, _builder) in chart_service.AGGREGATIONS.items()
					],
					"kpis": dashboard_kpis,
					"initialKpiId": dashboard_kpis[0]["id"] if dashboard_kpis else None,
				},
				"dashboard_kpi_count": len(dashboard_kpis),
				"validated_record_count": validated_records.count(),
			}
		)
		return context


class ProjectChartDataView(
	LoginRequiredMixin,
	ProjectContextMixin,
	View,
):
	def get(self, request, *args, **kwargs):
		project = self.get_project()
		kpi_id = request.GET.get("kpi_id")
		if not kpi_id:
			return JsonResponse({"error": "kpi_id is required."}, status=400)

		try:
			kpi_id = int(kpi_id)
		except (TypeError, ValueError):
			return JsonResponse({"error": "kpi_id must be an integer."}, status=400)

		try:
			start_period = _parse_chart_date_param(
				request.GET.get("start_period"),
				"start_period",
			)
			end_period = _parse_chart_date_param(
				request.GET.get("end_period"),
				"end_period",
			)
		except ValidationError as exc:
			return JsonResponse({"error": "; ".join(exc.messages)}, status=400)

		if start_period and end_period and start_period > end_period:
			return JsonResponse(
				{"error": "start_period cannot be later than end_period."},
				status=400,
			)

		kpi = get_object_or_404(KPIMeasurement.objects.filter(project=project), pk=kpi_id)
		chart_service = KPIChartService()

		try:
			payload = chart_service.build_series(
				kpi,
				x_field=request.GET.get("x_field") or "period",
				y_field=request.GET.get("y_field") or "calculated_value",
				y_agg=request.GET.get("y_agg") or "avg",
				start_period=start_period,
				end_period=end_period,
				entity_id=request.GET.get("entity_id") or None,
			)
		except ValueError as exc:
			return JsonResponse({"error": str(exc)}, status=400)

		payload["filters"] = {
			"entity_id": request.GET.get("entity_id") or "",
			"start_period": start_period.isoformat() if start_period else "",
			"end_period": end_period.isoformat() if end_period else "",
		}
		return JsonResponse(payload)


class ProjectManageView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	TemplateView,
):
	template_name = "projects/project_manage.html"
	allowed_roles = (UserRole.PROJECT_MANAGER,)


class ProjectDataEntryView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	TemplateView,
):
	template_name = "projects/project_data_entry.html"
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)

	def get_form(self, data=None, files=None):
		return CSVUploadForm(data=data, files=files, project=self.get_project())

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		project = self.get_project()
		context["upload_form"] = kwargs.get("upload_form") or self.get_form()
		context["recent_import_jobs"] = project.import_jobs.select_related(
			"kpi_measurement"
		).order_by("-created_at")[:10]
		return context

	def post(self, request, *args, **kwargs):
		project = self.get_project()
		form = self.get_form(data=request.POST, files=request.FILES)

		if not form.is_valid():
			context = self.get_context_data(upload_form=form)
			return self.render_to_response(context, status=400)

		job = ImportJob.objects.create(
			project=project,
			kpi_measurement=form.cleaned_data["kpi_measurement"],
			source_file=form.cleaned_data["source_file"],
			file_type=ImportJob.FileType.CSV,
			status=ImportJob.Status.PENDING_MAPPING,
			field_mappings={},
			dry_run_payload={},
			created_by=request.user,
		)

		messages.success(request, "CSV uploaded. Map your columns to KPI fields.")
		return HttpResponseRedirect(
			reverse(
				"projects:project-data-entry-mapping",
				kwargs={"slug": project.slug, "job_id": job.pk},
			)
		)


class ImportJobContextMixin:
	import_job = None

	def get_import_job(self) -> ImportJob:
		if self.import_job is None:
			self.import_job = get_object_or_404(
				ImportJob.objects.select_related("kpi_measurement", "created_by"),
				pk=self.kwargs["job_id"],
				project=self.get_project(),
			)
		return self.import_job

	def get_preview_url(self, import_job: ImportJob) -> str:
		return reverse(
			"projects:project-data-entry-preview",
			kwargs={"slug": self.get_project().slug, "job_id": import_job.pk},
		)


def _build_import_job_preview_state(import_job: ImportJob) -> dict:
	payload = import_job.dry_run_payload if isinstance(import_job.dry_run_payload, dict) else {}
	error_count = payload.get("error_count", 0)
	can_remap = import_job.status in {
		ImportJob.Status.PENDING_MAPPING,
		ImportJob.Status.DRY_RUN_COMPLETE,
		ImportJob.Status.PENDING_CONFIRMATION,
	}
	can_confirm = (
		import_job.status == ImportJob.Status.PENDING_CONFIRMATION
		and error_count == 0
	)
	can_cancel = import_job.status in {
		ImportJob.Status.PENDING_MAPPING,
		ImportJob.Status.DRY_RUN_COMPLETE,
		ImportJob.Status.PENDING_CONFIRMATION,
	}

	return {
		"dry_run_payload": payload,
		"can_remap": can_remap,
		"can_confirm": can_confirm,
		"can_cancel": can_cancel,
		"is_processing": import_job.status == ImportJob.Status.RUNNING,
	}


class ProjectDataEntryMappingView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	ImportJobContextMixin,
	TemplateView,
):
	template_name = "projects/project_data_entry_mapping.html"
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)
	mapping_allowed_statuses = {
		ImportJob.Status.PENDING_MAPPING,
		ImportJob.Status.DRY_RUN_COMPLETE,
		ImportJob.Status.PENDING_CONFIRMATION,
	}

	def _load_headers(self, import_job: ImportJob) -> list[str]:
		validate_kpi_import_configuration(import_job.kpi_measurement)
		importer = CSVImporter(import_job.kpi_measurement)
		return importer.read_headers(import_job.source_file)

	def _build_form(self, import_job: ImportJob, headers: list[str], data=None):
		field_definitions = import_job.kpi_measurement.field_definitions.order_by(
			"sort_order", "id"
		)
		return CSVFieldMappingForm(
			data=data,
			field_definitions=field_definitions,
			headers=headers,
			initial_mappings=import_job.field_mappings,
		)

	def get(self, request, *args, **kwargs):
		import_job = self.get_import_job()
		if import_job.file_type != ImportJob.FileType.CSV:
			raise PermissionDenied("This page only supports CSV import jobs.")

		if import_job.status not in self.mapping_allowed_statuses:
			messages.error(request, "This import job can no longer be remapped.")
			return HttpResponseRedirect(self.get_preview_url(import_job))

		try:
			headers = self._load_headers(import_job)
		except ValidationError as exc:
			messages.error(request, "; ".join(exc.messages))
			return HttpResponseRedirect(
				reverse("projects:project-data-entry", kwargs={"slug": self.get_project().slug})
			)

		form = self._build_form(import_job, headers)
		context = self.get_context_data(mapping_form=form, import_job=import_job, headers=headers)
		return self.render_to_response(context)

	def post(self, request, *args, **kwargs):
		import_job = self.get_import_job()
		if import_job.file_type != ImportJob.FileType.CSV:
			raise PermissionDenied("This page only supports CSV import jobs.")

		if import_job.status not in self.mapping_allowed_statuses:
			messages.error(request, "This import job can no longer be remapped.")
			return HttpResponseRedirect(self.get_preview_url(import_job))

		try:
			headers = self._load_headers(import_job)
		except ValidationError as exc:
			messages.error(request, "; ".join(exc.messages))
			return HttpResponseRedirect(
				reverse("projects:project-data-entry", kwargs={"slug": self.get_project().slug})
			)

		form = self._build_form(import_job, headers, data=request.POST)
		if not form.is_valid():
			context = self.get_context_data(mapping_form=form, import_job=import_job, headers=headers)
			return self.render_to_response(context, status=400)

		import_job.field_mappings = form.get_mappings()
		import_job.status = ImportJob.Status.RUNNING
		import_job.task_id = ""
		import_job.error_message = ""
		import_job.completed_at = None
		import_job.dry_run_payload = {}
		import_job.total_rows = 0
		import_job.processed_rows = 0
		import_job.save(
			update_fields=[
				"field_mappings",
				"status",
				"task_id",
				"error_message",
				"completed_at",
				"dry_run_payload",
				"total_rows",
				"processed_rows",
				"updated_at",
			]
		)

		process_csv_dry_run.delay(import_job.pk)
		messages.success(request, "Mapping saved. Dry run started.")
		return HttpResponseRedirect(self.get_preview_url(import_job))

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["import_job"] = kwargs["import_job"]
		context["mapping_form"] = kwargs["mapping_form"]
		context["csv_headers"] = kwargs["headers"]
		return context


class ProjectDataEntryPreviewView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	RoleContextMixin,
	ProjectContextMixin,
	ImportJobContextMixin,
	TemplateView,
):
	template_name = "projects/project_data_entry_preview.html"
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		import_job = kwargs.get("import_job") or self.get_import_job()

		context["import_job"] = import_job
		context.update(_build_import_job_preview_state(import_job))
		return context

	def get(self, request, *args, **kwargs):
		import_job = self.get_import_job()
		context = self.get_context_data(import_job=import_job)
		return self.render_to_response(context)


class ProjectDataEntryConfirmView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	ProjectContextMixin,
	ImportJobContextMixin,
	View,
):
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)

	def dispatch(self, request, *args, **kwargs):
		if not _is_admin(request.user) and getattr(request.user, "role", None) not in self.allowed_roles:
			raise PermissionDenied("You do not have permission to access this section.")
		return super().dispatch(request, *args, **kwargs)

	def post(self, request, *args, **kwargs):
		import_job = self.get_import_job()

		if import_job.status != ImportJob.Status.PENDING_CONFIRMATION:
			messages.error(request, "Import must complete a clean dry run before confirmation.")
			return HttpResponseRedirect(self.get_preview_url(import_job))

		if (import_job.dry_run_payload or {}).get("error_count", 1):
			messages.error(request, "Dry run still contains errors. Fix mappings and retry.")
			return HttpResponseRedirect(self.get_preview_url(import_job))

		import_job.status = ImportJob.Status.RUNNING
		import_job.error_message = ""
		import_job.completed_at = None
		import_job.task_id = ""
		import_job.processed_rows = 0
		import_job.save(
			update_fields=[
				"status",
				"error_message",
				"completed_at",
				"task_id",
				"processed_rows",
				"updated_at",
			]
		)

		process_csv_import.delay(import_job.pk)
		messages.success(request, "Final CSV import started.")
		return HttpResponseRedirect(self.get_preview_url(import_job))


class ProjectDataEntryCancelView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	ProjectContextMixin,
	ImportJobContextMixin,
	View,
):
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)
	cancellable_statuses = {
		ImportJob.Status.PENDING_MAPPING,
		ImportJob.Status.DRY_RUN_COMPLETE,
		ImportJob.Status.PENDING_CONFIRMATION,
	}

	def dispatch(self, request, *args, **kwargs):
		if not _is_admin(request.user) and getattr(request.user, "role", None) not in self.allowed_roles:
			raise PermissionDenied("You do not have permission to access this section.")
		return super().dispatch(request, *args, **kwargs)

	def post(self, request, *args, **kwargs):
		import_job = self.get_import_job()

		if import_job.status in self.cancellable_statuses:
			import_job.status = ImportJob.Status.CANCELLED
			import_job.completed_at = timezone.now()
			import_job.save(update_fields=["status", "completed_at", "updated_at"])
			messages.success(request, "Import job cancelled.")
		else:
			messages.error(request, "Only unconfirmed imports can be cancelled.")

		return HttpResponseRedirect(self.get_preview_url(import_job))


class ProjectDataEntryStatusView(
	LoginRequiredMixin,
	RoleRequiredMixin,
	ProjectContextMixin,
	ImportJobContextMixin,
	View,
):
	allowed_roles = (UserRole.PROJECT_MANAGER, UserRole.DATA_ENTRY)

	def dispatch(self, request, *args, **kwargs):
		if not _is_admin(request.user) and getattr(request.user, "role", None) not in self.allowed_roles:
			raise PermissionDenied("You do not have permission to access this section.")
		return super().dispatch(request, *args, **kwargs)

	def get(self, request, *args, **kwargs):
		import_job = self.get_import_job()
		preview_state = _build_import_job_preview_state(import_job)
		dry_run_payload = preview_state["dry_run_payload"]

		response_payload = {
			"job_id": import_job.pk,
			"status": import_job.status,
			"status_label": import_job.get_status_display(),
			"processed_rows": import_job.processed_rows,
			"total_rows": import_job.total_rows,
			"error_message": import_job.error_message,
			"result_summary": import_job.result_summary if isinstance(import_job.result_summary, dict) else {},
			"dry_run_summary": {
				"total_rows": dry_run_payload.get("total_rows", 0),
				"valid_rows": dry_run_payload.get("valid_rows", 0),
				"error_count": dry_run_payload.get("error_count", 0),
			},
			"can_remap": preview_state["can_remap"],
			"can_confirm": preview_state["can_confirm"],
			"can_cancel": preview_state["can_cancel"],
			"is_processing": preview_state["is_processing"],
		}

		return JsonResponse(response_payload)
