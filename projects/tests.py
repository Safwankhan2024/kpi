import json
import shutil
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from projects.models import (
	DataRecord,
	FieldDefinition,
	ImportJob,
	KPIFormula,
	KPIMeasurement,
	Project,
	ProjectMembership,
)
from projects.services.charts import KPIChartService
from projects.tasks import process_csv_dry_run, process_csv_import, process_json_import
from users.models import UserRole


class ChartServiceTests(TestCase):
	@classmethod
	def setUpTestData(cls):
		user_model = get_user_model()
		cls.user = user_model.objects.create_user(
			username="chartviewer",
			password="pass12345",
			role=UserRole.VIEWER,
		)
		cls.project = Project.objects.create(name="Interactive Chart Project")
		ProjectMembership.objects.create(project=cls.project, user=cls.user)

		cls.formula = KPIFormula.objects.create(
			name="Chart Service Formula",
			logic={"op": "const", "value": "1"},
		)
		cls.kpi = KPIMeasurement.objects.create(
			project=cls.project,
			formula=cls.formula,
			name="Emergency Throughput",
		)

		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="facility_code",
			label="Facility Code",
			field_type=FieldDefinition.FieldType.TEXT,
			is_required=True,
			is_entity_id=True,
			sort_order=1,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="period",
			label="Period",
			field_type=FieldDefinition.FieldType.DATE,
			is_required=True,
			is_period=True,
			sort_order=2,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="department",
			label="Department",
			field_type=FieldDefinition.FieldType.TEXT,
			is_required=True,
			sort_order=3,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="patients_seen",
			label="Patients Seen",
			field_type=FieldDefinition.FieldType.DECIMAL,
			is_required=True,
			sort_order=4,
		)

		DataRecord.objects.create(
			kpi_measurement=cls.kpi,
			entity_id="JGH-01",
			period="2026-01-31",
			raw_data={
				"facility_code": "JGH-01",
				"period": "2026-01-31",
				"department": "ER",
				"patients_seen": "120",
			},
			calculated_value=Decimal("12.5"),
			status=DataRecord.Status.VALIDATED,
			source=DataRecord.Source.MANUAL,
		)
		DataRecord.objects.create(
			kpi_measurement=cls.kpi,
			entity_id="JGH-02",
			period="2026-02-28",
			raw_data={
				"facility_code": "JGH-02",
				"period": "2026-02-28",
				"department": "ER",
				"patients_seen": "180",
			},
			calculated_value=Decimal("18.5"),
			status=DataRecord.Status.VALIDATED,
			source=DataRecord.Source.MANUAL,
		)
		DataRecord.objects.create(
			kpi_measurement=cls.kpi,
			entity_id="JGH-03",
			period="2026-02-28",
			raw_data={
				"facility_code": "JGH-03",
				"period": "2026-02-28",
				"department": "ICU",
				"patients_seen": "90",
			},
			calculated_value=Decimal("9.0"),
			status=DataRecord.Status.VALIDATED,
			source=DataRecord.Source.MANUAL,
		)

	def test_build_series_aggregates_numeric_raw_data_by_raw_category(self):
		payload = KPIChartService().build_series(
			self.kpi,
			x_field="raw:department",
			y_field="raw:patients_seen",
			y_agg="sum",
		)

		self.assertTrue(payload["has_series"])
		self.assertEqual(
			payload["series"],
			[
				{"x": "ER", "y": 300.0, "record_count": 2},
				{"x": "ICU", "y": 90.0, "record_count": 1},
			],
		)
		self.assertEqual(payload["stats"]["min"], 90.0)
		self.assertEqual(payload["stats"]["max"], 300.0)
		self.assertEqual(payload["stats"]["avg"], 195.0)
		self.assertEqual(payload["stats"]["total"], 390.0)

	def test_project_dashboard_page_renders_for_project_member(self):
		self.client.force_login(self.user)

		response = self.client.get(
			reverse("projects:project-dashboard", args=[self.project.slug])
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "Interactive KPI Dashboard")

	def test_chart_data_api_returns_filtered_dynamic_series(self):
		self.client.force_login(self.user)

		response = self.client.get(
			reverse("projects:project-chart-data", args=[self.project.slug]),
			{
				"kpi_id": self.kpi.pk,
				"x_field": "raw:department",
				"y_field": "raw:patients_seen",
				"y_agg": "sum",
				"start_period": "2026-02-01",
			},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			response.json()["series"],
			[
				{"x": "ER", "y": 180.0, "record_count": 1},
				{"x": "ICU", "y": 90.0, "record_count": 1},
			],
		)


class FrontendAccessTests(TestCase):
	@classmethod
	def setUpTestData(cls):
		user_model = get_user_model()

		cls.viewer = user_model.objects.create_user(
			username="viewer",
			password="pass12345",
			role=UserRole.VIEWER,
		)
		cls.data_entry = user_model.objects.create_user(
			username="dataentry",
			password="pass12345",
			role=UserRole.DATA_ENTRY,
		)
		cls.project_manager = user_model.objects.create_user(
			username="manager",
			password="pass12345",
			role=UserRole.PROJECT_MANAGER,
		)
		cls.role_admin = user_model.objects.create_user(
			username="roleadmin",
			password="pass12345",
			role=UserRole.ADMIN,
		)

		cls.primary_project = Project.objects.create(name="PHC Operations")
		cls.secondary_project = Project.objects.create(name="Hospital Network")

		ProjectMembership.objects.create(project=cls.primary_project, user=cls.viewer)
		ProjectMembership.objects.create(project=cls.primary_project, user=cls.data_entry)
		ProjectMembership.objects.create(project=cls.primary_project, user=cls.project_manager)

	def test_dashboard_redirects_to_login_when_anonymous(self):
		response = self.client.get(reverse("projects:dashboard"))
		self.assertRedirects(response, f"{reverse('projects:login')}?next=/app/dashboard/")

	def test_login_page_renders(self):
		response = self.client.get(reverse("projects:login"))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "KPI Tracker Portal")

	def test_viewer_cannot_access_manager_or_data_entry_routes(self):
		self.client.force_login(self.viewer)

		detail_response = self.client.get(
			reverse("projects:project-detail", args=[self.primary_project.slug])
		)
		manage_response = self.client.get(
			reverse("projects:project-manage", args=[self.primary_project.slug])
		)
		data_entry_response = self.client.get(
			reverse("projects:project-data-entry", args=[self.primary_project.slug])
		)

		self.assertEqual(detail_response.status_code, 200)
		self.assertEqual(manage_response.status_code, 403)
		self.assertEqual(data_entry_response.status_code, 403)

	def test_data_entry_can_access_data_entry_but_not_manage(self):
		self.client.force_login(self.data_entry)

		data_entry_response = self.client.get(
			reverse("projects:project-data-entry", args=[self.primary_project.slug])
		)
		manage_response = self.client.get(
			reverse("projects:project-manage", args=[self.primary_project.slug])
		)

		self.assertEqual(data_entry_response.status_code, 200)
		self.assertEqual(manage_response.status_code, 403)

	def test_project_manager_can_access_manage_and_data_entry(self):
		self.client.force_login(self.project_manager)

		manage_response = self.client.get(
			reverse("projects:project-manage", args=[self.primary_project.slug])
		)
		data_entry_response = self.client.get(
			reverse("projects:project-data-entry", args=[self.primary_project.slug])
		)

		self.assertEqual(manage_response.status_code, 200)
		self.assertEqual(data_entry_response.status_code, 200)

	def test_non_member_cannot_access_project_detail(self):
		self.client.force_login(self.viewer)

		response = self.client.get(
			reverse("projects:project-detail", args=[self.secondary_project.slug])
		)

		self.assertEqual(response.status_code, 403)

	def test_role_admin_can_access_all_project_views_without_membership(self):
		self.client.force_login(self.role_admin)

		detail_response = self.client.get(
			reverse("projects:project-detail", args=[self.secondary_project.slug])
		)
		manage_response = self.client.get(
			reverse("projects:project-manage", args=[self.secondary_project.slug])
		)
		data_entry_response = self.client.get(
			reverse("projects:project-data-entry", args=[self.secondary_project.slug])
		)

		self.assertEqual(detail_response.status_code, 200)
		self.assertEqual(manage_response.status_code, 200)
		self.assertEqual(data_entry_response.status_code, 200)


class CSVImportWorkflowTests(TestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._temp_media_dir = tempfile.mkdtemp(prefix="kpi-tracker-tests-media-")
		cls.enterClassContext(override_settings(MEDIA_ROOT=cls._temp_media_dir))

	@classmethod
	def tearDownClass(cls):
		shutil.rmtree(cls._temp_media_dir, ignore_errors=True)
		super().tearDownClass()

	@classmethod
	def setUpTestData(cls):
		user_model = get_user_model()
		cls.data_entry = user_model.objects.create_user(
			username="csv_dataentry",
			password="pass12345",
			role=UserRole.DATA_ENTRY,
		)
		cls.project_manager = user_model.objects.create_user(
			username="csv_manager",
			password="pass12345",
			role=UserRole.PROJECT_MANAGER,
		)
		cls.viewer = user_model.objects.create_user(
			username="csv_viewer",
			password="pass12345",
			role=UserRole.VIEWER,
		)

		cls.project = Project.objects.create(name="Operating Theatre Import Project")
		ProjectMembership.objects.create(project=cls.project, user=cls.data_entry)
		ProjectMembership.objects.create(project=cls.project, user=cls.project_manager)
		ProjectMembership.objects.create(project=cls.project, user=cls.viewer)

		cls.formula = KPIFormula.objects.create(
			name="Utilization Formula",
			logic={
				"op": "mul",
				"operands": [
					{
						"op": "div",
						"left": {"op": "field", "name": "total_time_used"},
						"right": {"op": "field", "name": "total_time_available"},
					},
					{"op": "const", "value": "100"},
				],
			},
		)
		cls.kpi = KPIMeasurement.objects.create(
			project=cls.project,
			formula=cls.formula,
			name="OR Utilization",
		)

		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="hospital_id",
			label="Hospital ID",
			field_type=FieldDefinition.FieldType.TEXT,
			is_required=True,
			is_entity_id=True,
			sort_order=1,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="period",
			label="Period",
			field_type=FieldDefinition.FieldType.DATE,
			is_required=True,
			is_period=True,
			sort_order=2,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="total_time_used",
			label="Used Time",
			field_type=FieldDefinition.FieldType.DECIMAL,
			is_required=True,
			sort_order=3,
		)
		FieldDefinition.objects.create(
			kpi_measurement=cls.kpi,
			name="total_time_available",
			label="Available Time",
			field_type=FieldDefinition.FieldType.DECIMAL,
			is_required=True,
			sort_order=4,
		)

	def _upload_url(self):
		return reverse("projects:project-data-entry", kwargs={"slug": self.project.slug})

	def _mapping_url(self, import_job: ImportJob):
		return reverse(
			"projects:project-data-entry-mapping",
			kwargs={"slug": self.project.slug, "job_id": import_job.pk},
		)

	def _preview_url(self, import_job: ImportJob):
		return reverse(
			"projects:project-data-entry-preview",
			kwargs={"slug": self.project.slug, "job_id": import_job.pk},
		)

	def _confirm_url(self, import_job: ImportJob):
		return reverse(
			"projects:project-data-entry-confirm",
			kwargs={"slug": self.project.slug, "job_id": import_job.pk},
		)

	def _status_url(self, import_job: ImportJob):
		return reverse(
			"projects:project-data-entry-status",
			kwargs={"slug": self.project.slug, "job_id": import_job.pk},
		)

	def _cancel_url(self, import_job: ImportJob):
		return reverse(
			"projects:project-data-entry-cancel",
			kwargs={"slug": self.project.slug, "job_id": import_job.pk},
		)

	def _create_csv_job(self, *, status=ImportJob.Status.PENDING_MAPPING, csv_content=None):
		csv_content = csv_content or (
			"hospital,day,used,available\n"
			"JGH-01,2026-03-31,550,720\n"
		)
		csv_file = SimpleUploadedFile(
			"operating.csv",
			csv_content.encode("utf-8"),
			content_type="text/csv",
		)
		return ImportJob.objects.create(
			project=self.project,
			kpi_measurement=self.kpi,
			source_file=csv_file,
			file_type=ImportJob.FileType.CSV,
			status=status,
			created_by=self.data_entry,
		)

	def test_data_entry_user_can_upload_csv_job(self):
		self.client.force_login(self.data_entry)
		response = self.client.post(
			self._upload_url(),
			{
				"kpi_measurement": self.kpi.pk,
				"source_file": SimpleUploadedFile(
					"upload.csv",
					b"hospital,day,used,available\nJGH-01,2026-03-31,550,720\n",
					content_type="text/csv",
				),
			},
		)

		self.assertEqual(response.status_code, 302)
		job = ImportJob.objects.latest("id")
		self.assertEqual(job.file_type, ImportJob.FileType.CSV)
		self.assertEqual(job.status, ImportJob.Status.PENDING_MAPPING)
		self.assertEqual(job.created_by, self.data_entry)
		self.assertIn("/mapping/", response["Location"])

	def test_upload_rejects_kpi_missing_entity_or_period_flags(self):
		self.client.force_login(self.data_entry)
		misconfigured_formula = KPIFormula.objects.create(
			name="Misconfigured Formula",
			logic={"op": "const", "value": "1"},
		)
		misconfigured_kpi = KPIMeasurement.objects.create(
			project=self.project,
			formula=misconfigured_formula,
			name="Missing Entity Period KPI",
		)
		FieldDefinition.objects.create(
			kpi_measurement=misconfigured_kpi,
			name="value_only",
			label="Value",
			field_type=FieldDefinition.FieldType.DECIMAL,
			is_required=True,
			sort_order=1,
		)

		response = self.client.post(
			self._upload_url(),
			{
				"kpi_measurement": misconfigured_kpi.pk,
				"source_file": SimpleUploadedFile(
					"upload.csv",
					b"value_only\n100\n",
					content_type="text/csv",
				),
			},
		)

		self.assertEqual(response.status_code, 400)
		self.assertContains(response, "Selected KPI is not import-ready", status_code=400)
		self.assertEqual(
			ImportJob.objects.filter(kpi_measurement=misconfigured_kpi).count(),
			0,
		)

	def test_mapping_validation_rejects_missing_required_fields(self):
		self.client.force_login(self.data_entry)
		job = self._create_csv_job()

		with patch("projects.views.process_csv_dry_run.delay") as dry_run_delay:
			response = self.client.post(
				self._mapping_url(job),
				{
					"map__hospital_id": "hospital",
					"map__period": "",
					"map__total_time_used": "used",
					"map__total_time_available": "available",
				},
			)

		job.refresh_from_db()
		self.assertEqual(response.status_code, 400)
		self.assertEqual(job.status, ImportJob.Status.PENDING_MAPPING)
		dry_run_delay.assert_not_called()
		self.assertContains(
			response,
			"Missing mappings for required fields",
			status_code=400,
		)

	def test_viewer_cannot_access_mapping_route(self):
		self.client.force_login(self.viewer)
		job = self._create_csv_job()

		response = self.client.get(self._mapping_url(job))

		self.assertEqual(response.status_code, 403)

	def test_mapping_redirects_with_helpful_error_for_misconfigured_kpi_job(self):
		self.client.force_login(self.data_entry)
		misconfigured_formula = KPIFormula.objects.create(
			name="Misconfigured Mapping Formula",
			logic={"op": "const", "value": "1"},
		)
		misconfigured_kpi = KPIMeasurement.objects.create(
			project=self.project,
			formula=misconfigured_formula,
			name="Misconfigured Mapping KPI",
		)
		FieldDefinition.objects.create(
			kpi_measurement=misconfigured_kpi,
			name="value_only",
			label="Value",
			field_type=FieldDefinition.FieldType.DECIMAL,
			is_required=True,
			sort_order=1,
		)

		job = ImportJob.objects.create(
			project=self.project,
			kpi_measurement=misconfigured_kpi,
			source_file=SimpleUploadedFile(
				"bad.csv",
				b"value_only\n100\n",
				content_type="text/csv",
			),
			file_type=ImportJob.FileType.CSV,
			status=ImportJob.Status.PENDING_MAPPING,
			created_by=self.data_entry,
		)

		response = self.client.get(self._mapping_url(job), follow=True)

		self.assertEqual(response.status_code, 200)
		self.assertRedirects(response, self._upload_url())
		self.assertContains(response, "Selected KPI is not import-ready")

	def test_preview_includes_polling_script_when_job_is_running(self):
		self.client.force_login(self.data_entry)
		job = self._create_csv_job(status=ImportJob.Status.RUNNING)

		response = self.client.get(self._preview_url(job))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "/status/")
		self.assertContains(response, "pollStatus")

	def test_status_endpoint_returns_current_progress_snapshot(self):
		self.client.force_login(self.project_manager)
		job = self._create_csv_job(status=ImportJob.Status.RUNNING)
		job.total_rows = 10
		job.processed_rows = 4
		job.error_message = ""
		job.dry_run_payload = {"total_rows": 10, "valid_rows": 0, "error_count": 0}
		job.save(
			update_fields=[
				"total_rows",
				"processed_rows",
				"error_message",
				"dry_run_payload",
				"updated_at",
			]
		)

		response = self.client.get(self._status_url(job))

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload["status"], ImportJob.Status.RUNNING)
		self.assertEqual(payload["processed_rows"], 4)
		self.assertEqual(payload["total_rows"], 10)
		self.assertTrue(payload["is_processing"])

	def test_status_endpoint_rejects_viewer(self):
		self.client.force_login(self.viewer)
		job = self._create_csv_job(status=ImportJob.Status.RUNNING)

		response = self.client.get(self._status_url(job))

		self.assertEqual(response.status_code, 403)

	def test_confirm_is_blocked_when_dry_run_has_errors(self):
		self.client.force_login(self.project_manager)
		job = self._create_csv_job(status=ImportJob.Status.DRY_RUN_COMPLETE)
		job.field_mappings = {
			"hospital_id": "hospital",
			"period": "day",
			"total_time_used": "used",
			"total_time_available": "available",
		}
		job.dry_run_payload = {
			"total_rows": 1,
			"valid_rows": 0,
			"error_count": 1,
			"errors": [{"row_number": 1, "message": "Field 'period' must be an ISO date."}],
			"sample_rows": [],
		}
		job.save(update_fields=["field_mappings", "dry_run_payload", "updated_at"])

		with patch("projects.views.process_csv_import.delay") as csv_import_delay:
			response = self.client.post(self._confirm_url(job))

		job.refresh_from_db()
		self.assertEqual(response.status_code, 302)
		self.assertEqual(job.status, ImportJob.Status.DRY_RUN_COMPLETE)
		csv_import_delay.assert_not_called()

	def test_confirmation_starts_final_import_when_dry_run_is_clean(self):
		self.client.force_login(self.project_manager)
		job = self._create_csv_job(status=ImportJob.Status.PENDING_CONFIRMATION)
		job.field_mappings = {
			"hospital_id": "hospital",
			"period": "day",
			"total_time_used": "used",
			"total_time_available": "available",
		}
		job.dry_run_payload = {
			"total_rows": 1,
			"valid_rows": 1,
			"error_count": 0,
			"errors": [],
			"sample_rows": [],
		}
		job.save(update_fields=["field_mappings", "dry_run_payload", "updated_at"])

		with patch("projects.views.process_csv_import.delay") as csv_import_delay:
			response = self.client.post(self._confirm_url(job))

		job.refresh_from_db()
		self.assertEqual(response.status_code, 302)
		self.assertEqual(job.status, ImportJob.Status.RUNNING)
		csv_import_delay.assert_called_once_with(job.pk)

	def test_cancel_marks_job_as_cancelled(self):
		self.client.force_login(self.data_entry)
		job = self._create_csv_job(status=ImportJob.Status.PENDING_CONFIRMATION)

		response = self.client.post(self._cancel_url(job))

		job.refresh_from_db()
		self.assertEqual(response.status_code, 302)
		self.assertEqual(job.status, ImportJob.Status.CANCELLED)
		self.assertIsNotNone(job.completed_at)

	def test_csv_dry_run_task_sets_pending_confirmation_for_clean_file(self):
		job = self._create_csv_job(status=ImportJob.Status.PENDING_MAPPING)
		job.field_mappings = {
			"hospital_id": "hospital",
			"period": "day",
			"total_time_used": "used",
			"total_time_available": "available",
		}
		job.save(update_fields=["field_mappings", "updated_at"])

		result = process_csv_dry_run.run(job.pk)

		job.refresh_from_db()
		self.assertEqual(result["error_count"], 0)
		self.assertEqual(job.status, ImportJob.Status.PENDING_CONFIRMATION)
		self.assertEqual(job.total_rows, 1)

	def test_csv_dry_run_task_sets_dry_run_complete_when_rows_fail_validation(self):
		job = self._create_csv_job(
			status=ImportJob.Status.PENDING_MAPPING,
			csv_content=(
				"hospital,day,used,available\n"
				"JGH-01,not-a-date,550,720\n"
			),
		)
		job.field_mappings = {
			"hospital_id": "hospital",
			"period": "day",
			"total_time_used": "used",
			"total_time_available": "available",
		}
		job.save(update_fields=["field_mappings", "updated_at"])

		result = process_csv_dry_run.run(job.pk)

		job.refresh_from_db()
		self.assertEqual(result["error_count"], 1)
		self.assertEqual(job.status, ImportJob.Status.DRY_RUN_COMPLETE)

	def test_csv_import_task_commits_records_after_clean_dry_run(self):
		job = self._create_csv_job(status=ImportJob.Status.PENDING_MAPPING)
		job.field_mappings = {
			"hospital_id": "hospital",
			"period": "day",
			"total_time_used": "used",
			"total_time_available": "available",
		}
		job.save(update_fields=["field_mappings", "updated_at"])

		process_csv_dry_run.run(job.pk)
		result = process_csv_import.run(job.pk)

		job.refresh_from_db()
		record = DataRecord.objects.get(kpi_measurement=self.kpi, entity_id="JGH-01")
		self.assertEqual(job.status, ImportJob.Status.SUCCEEDED)
		self.assertEqual(result["total_rows"], 1)
		self.assertEqual(record.status, DataRecord.Status.VALIDATED)

	def test_json_import_task_regression_path_still_works(self):
		payload = [
			{
				"hospital_id": "JGH-JSON",
				"period": "2026-03-31",
				"total_time_used": "500",
				"total_time_available": "600",
			}
		]
		json_file = SimpleUploadedFile(
			"records.json",
			json.dumps(payload).encode("utf-8"),
			content_type="application/json",
		)
		job = ImportJob.objects.create(
			project=self.project,
			kpi_measurement=self.kpi,
			source_file=json_file,
			file_type=ImportJob.FileType.JSON,
			status=ImportJob.Status.PENDING,
			created_by=self.project_manager,
		)

		result = process_json_import.run(job.pk)

		job.refresh_from_db()
		record = DataRecord.objects.get(kpi_measurement=self.kpi, entity_id="JGH-JSON")
		self.assertEqual(job.status, ImportJob.Status.SUCCEEDED)
		self.assertEqual(result["total_rows"], 1)
		self.assertEqual(record.raw_data["hospital_id"], "JGH-JSON")
		self.assertGreater(record.calculated_value, Decimal("0"))
