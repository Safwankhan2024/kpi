# Tutorial: Creating Your First KPI Project

This tutorial will guide you through setting up a new KPI monitoring project in the KPI Tracker application. We'll use the example of monitoring Operating Theatre KPIs.

## Prerequisites

Before you begin, ensure you have the application running locally by following the "Quick Start" guide in the main [README.md](../README.md).

## Step 1: Create a New Project

First, we need a project to hold our KPIs and data. Projects can be created either through the user-facing application (recommended for Project Managers) or via the Django admin.

### Option A: User-Facing "New Project" Page (Recommended)

1.  Log in with an **Admin** or **Project Manager** account.
2.  From the top navigation bar, click **"New Project"**, or from the Projects list page (`/app/projects/`), click the **"New Project"** button.
3.  Fill in the form:
    *   **Project Name**: `Operating Theatre Performance`
    *   **Description**: `Monitoring key performance indicators for the General Hospital operating theatre.`
    *   **Status**: `Draft` (projects start hidden; set to `Active` when ready)
4.  Click **"Create Project"** — you'll be redirected to the new project's detail page.

> **Note**: The project slug is auto-generated from the name. Data Entry and Viewer roles cannot create projects.

### Option B: Django Admin (Superusers Only)

1.  Navigate to the admin dashboard at `http://127.0.0.1:8000/admin/`.
2.  Log in with the superuser account you created.
3.  Go to the "Projects" section and click "Add project".
4.  Fill in the details (same fields as above) and save.

## Step 2: Define Your KPIs

Now, we will define the KPIs you want to track. This involves three concepts for each KPI:

*   **KPIFormula**: The reusable calculation logic stored as JSON.
*   **KPIMeasurement**: The specific KPI's metadata — name, category, unit, and which formula it uses.
*   **FieldDefinition**: The data columns that power the KPI (entity identifier, period, raw values).

We will set up one KPI as an example: **Operating Room (OR) Utilization Rate**.

### 2.1. Create the Formula

Formulas are shared across projects and accessed from the **Formulas** link in the top navigation bar (available to Project Managers and Admins).

1.  From the nav bar, click **Formulas** (or navigate to `/app/formulas/`).
2.  Click **New Formula**.
3.  Fill in the details:
    *   **Formula Name**: `Percentage Utilization`
    *   **Description**: `Calculates the percentage of used time vs. available time.`
    *   **Formula Logic (JSON)**:
        ```json
        {
          "op": "mul",
          "operands": [
            {
              "op": "div",
              "left": { "op": "field", "name": "total_time_used" },
              "right": { "op": "field", "name": "total_time_available" }
            },
            { "op": "const", "value": "100" }
          ]
        }
        ```
4.  Click **Create Formula**.

*Note: Formula JSON nodes use `"op"` (mul, div, add, sub), `"field"` (reference by field name), and `"const"` (fixed numeric value).*

### 2.2. Create the KPI Measurement with Field Definitions

KPIs are created per-project with their field definitions in one form.

1.  Go to your project's detail page: `/app/projects/operating-theatre-performance/`.
2.  In the **KPI Measurements** section, click **Add KPI** (or navigate to `/app/projects/<slug>/kpis/new/`).
3.  Fill in the **KPI Metadata**:
    *   **KPI Name**: `Operating Room (OR) Utilization Rate`
    *   **Description**: `Indicates the percentage of available operating room time that is actually used for surgical procedures.`
    *   **Category**: `Efficiency & Operations`
    *   **Unit**: `%`
    *   **Formula**: Select `Percentage Utilization` from the dropdown.
4.  In the **Field Definitions** table, fill in four rows:
    | Field Name | Label | Type | Required | Entity ID | Period |
    |---|---|---|---|---|---|
    | `hospital_id` | Hospital ID | Text | ☑ | ☑ | ☐ |
    | `period` | Period | Date | ☑ | ☐ | ☑ |
    | `total_time_used` | Total Time Used | Decimal | ☑ | ☐ | ☐ |
    | `total_time_available` | Total Time Available | Decimal | ☑ | ☐ | ☐ |
5.  Click **Create KPI**. You'll be returned to the KPI list for this project.

> **Important**: CSV import requires exactly one field marked **Entity ID** and exactly one field marked **Period** per KPI measurement. This validation is enforced at import time.

### 2.3. Option B: Django Admin (Superusers Only)

If you prefer, you can still create formulas, KPI measurements, and field definitions through the Django admin at `/admin/`. However, the user-facing pages described above are the recommended path for Project Managers and Admins, and do not require superuser access.

You would repeat this process for the other KPIs you want to track.

## Step 3: Prepare Your Data for Import

The application supports importing data from CSV files using a CSV-first workflow (upload, mapping, dry run, and confirm). Based on your CSV file, map its columns to the KPI fields you defined.

For the **OR Utilization Rate**, prepare CSV columns that can map to `total_time_used` and `total_time_available`. During dry run and final import, the shared importer path handles coercion, formula evaluation, and upsert rules.

A simplified CSV for import might look like this, where each row represents a data point for a specific KPI:

```csv
hospital_id,period,total_time_used,total_time_available
"HOSP-01","2026-03-31",550,720
```
*In this example, `hospital_id` is the entity field, `period` is the period field, 550 is `total_time_used`, and 720 is `total_time_available`.*

## Step 4: Import Your Data

CSV import processing is asynchronous through Celery, but the setup workflow is server-rendered in the app.

1.  Navigate to the project's data entry page: `/app/projects/operating-theatre-performance/data-entry/`.
2.  Upload a CSV file and select the target KPI measurement.
3.  In the mapping step, map CSV headers to KPI field definitions.
4.  Start the dry run. The system validates rows and stores preview errors and samples on the `ImportJob`.
5.  If dry run reports errors, fix the mapping (or file) and rerun dry run.
6.  When dry run has zero errors, confirm final import. The system runs the same validation path again and writes `DataRecord` rows.
7.  You can cancel a job before final confirmation.

## Step 5: View Your Dashboards

Once the data is imported, you can view the results.

1.  Go to the project detail page: `/app/projects/operating-theatre-performance/`.
2.  Here you will see charts and tables displaying the data for each KPI you have defined, such as the "Operating Room (OR) Utilization Rate".
3.  The `charts.py` service provides the aggregations to render these visualizations.

This completes the basic workflow for setting up and populating a new KPI project. Project Managers can now create projects, define formulas, build KPI measurements with field definitions, import data, and view dashboards — all without needing Django admin access. As features evolve, more capabilities like chart drill-downs and advanced data analysis will be added.
