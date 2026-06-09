from __future__ import annotations

import json

from celery import shared_task
from django.utils import timezone

from projects.models import ImportJob
from projects.services.importer import CSVImporter, JSONImporter


def _mark_job_running(job: ImportJob, task_id: str):
    job.task_id = task_id
    job.status = ImportJob.Status.RUNNING
    job.error_message = ""
    job.completed_at = None
    job.save(
        update_fields=[
            "task_id",
            "status",
            "error_message",
            "completed_at",
            "updated_at",
        ]
    )


@shared_task(bind=True)
def process_json_import(self, import_job_id: int) -> dict:
    job = ImportJob.objects.select_related("kpi_measurement", "created_by").get(pk=import_job_id)
    _mark_job_running(job, self.request.id or "")

    def update_progress(processed_rows: int, total_rows: int):
        ImportJob.objects.filter(pk=job.pk).update(
            status=ImportJob.Status.RUNNING,
            processed_rows=processed_rows,
            total_rows=total_rows,
        )

    try:
        if not job.source_file:
            raise ValueError("Import job does not have a source JSON file.")

        with job.source_file.open("r") as source:
            payload = json.load(source)

        records = payload.get("records", payload) if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            raise ValueError(
                "JSON payload must be a list of records or an object with a 'records' list."
            )

        job.total_rows = len(records)
        job.processed_rows = 0
        job.save(update_fields=["total_rows", "processed_rows", "updated_at"])

        importer = JSONImporter(
            kpi_measurement=job.kpi_measurement,
            created_by=job.created_by,
            progress_callback=update_progress,
        )
        result = importer.import_records(records)

        job.status = ImportJob.Status.SUCCEEDED
        job.file_type = ImportJob.FileType.JSON
        job.processed_rows = result.total_rows
        job.result_summary = result.as_dict()
        job.completed_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "file_type",
                "processed_rows",
                "result_summary",
                "completed_at",
                "updated_at",
            ]
        )
        return result.as_dict()
    except Exception as exc:
        job.status = ImportJob.Status.FAILED
        job.error_message = str(exc)
        job.completed_at = timezone.now()
        job.save(
            update_fields=["status", "error_message", "completed_at", "updated_at"]
        )
        raise


@shared_task(bind=True)
def process_csv_dry_run(self, import_job_id: int) -> dict:
    job = ImportJob.objects.select_related("kpi_measurement", "created_by").get(pk=import_job_id)
    _mark_job_running(job, self.request.id or "")

    try:
        if job.file_type != ImportJob.FileType.CSV:
            raise ValueError("Import job is not configured for CSV processing.")

        if not job.source_file:
            raise ValueError("Import job does not have a source CSV file.")

        importer = CSVImporter(
            kpi_measurement=job.kpi_measurement,
            created_by=job.created_by,
        )
        dry_run_result = importer.dry_run_from_file(job.source_file, job.field_mappings)
        payload = dry_run_result.as_dict()

        job.total_rows = dry_run_result.total_rows
        job.processed_rows = dry_run_result.total_rows
        job.dry_run_payload = payload
        job.completed_at = timezone.now()
        job.status = (
            ImportJob.Status.DRY_RUN_COMPLETE
            if dry_run_result.error_count
            else ImportJob.Status.PENDING_CONFIRMATION
        )
        job.save(
            update_fields=[
                "status",
                "total_rows",
                "processed_rows",
                "dry_run_payload",
                "completed_at",
                "updated_at",
            ]
        )
        return payload
    except Exception as exc:
        job.status = ImportJob.Status.FAILED
        job.error_message = str(exc)
        job.completed_at = timezone.now()
        job.save(
            update_fields=["status", "error_message", "completed_at", "updated_at"]
        )
        raise


@shared_task(bind=True)
def process_csv_import(self, import_job_id: int) -> dict:
    job = ImportJob.objects.select_related("kpi_measurement", "created_by").get(pk=import_job_id)

    try:
        if job.status not in (ImportJob.Status.PENDING_CONFIRMATION, ImportJob.Status.RUNNING):
            raise ValueError("CSV import can only run from pending confirmation state.")

        if (job.dry_run_payload or {}).get("error_count", 1):
            raise ValueError("CSV import cannot run while dry-run errors still exist.")

        _mark_job_running(job, self.request.id or "")

        def update_progress(processed_rows: int, total_rows: int):
            ImportJob.objects.filter(pk=job.pk).update(
                status=ImportJob.Status.RUNNING,
                processed_rows=processed_rows,
                total_rows=total_rows,
            )

        if job.file_type != ImportJob.FileType.CSV:
            raise ValueError("Import job is not configured for CSV processing.")

        if not job.source_file:
            raise ValueError("Import job does not have a source CSV file.")

        importer = CSVImporter(
            kpi_measurement=job.kpi_measurement,
            created_by=job.created_by,
            progress_callback=update_progress,
        )
        result = importer.import_from_file(job.source_file, job.field_mappings)

        job.status = ImportJob.Status.SUCCEEDED
        job.processed_rows = result.total_rows
        job.total_rows = result.total_rows
        job.result_summary = result.as_dict()
        job.completed_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "processed_rows",
                "total_rows",
                "result_summary",
                "completed_at",
                "updated_at",
            ]
        )
        return result.as_dict()
    except Exception as exc:
        job.status = ImportJob.Status.FAILED
        job.error_message = str(exc)
        job.completed_at = timezone.now()
        job.save(
            update_fields=["status", "error_message", "completed_at", "updated_at"]
        )
        raise