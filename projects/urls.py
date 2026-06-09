from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from projects.views import (
    DashboardView,
    FormulaCreateView,
    FormulaListView,
    KPIMeasurementCreateView,
    KPIMeasurementListView,
    ProjectChartDataView,
    ProjectCreateView,
    ProjectDataEntryCancelView,
    ProjectDataEntryConfirmView,
    ProjectDataEntryStatusView,
    ProjectDataEntryView,
    ProjectDashboardView,
    ProjectDataEntryMappingView,
    ProjectDataEntryPreviewView,
    ProjectDetailView,
    ProjectListView,
    ProjectManageView,
)

app_name = "projects"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="projects:dashboard", permanent=False), name="root"),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html",
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("app/dashboard/", DashboardView.as_view(), name="dashboard"),
    path("app/projects/", ProjectListView.as_view(), name="project-list"),
    path("app/projects/new/", ProjectCreateView.as_view(), name="project-create"),
    path("app/projects/<slug:slug>/", ProjectDetailView.as_view(), name="project-detail"),
    path(
        "app/projects/<slug:slug>/dashboard/",
        ProjectDashboardView.as_view(),
        name="project-dashboard",
    ),
    path(
        "app/projects/<slug:slug>/chart-data/",
        ProjectChartDataView.as_view(),
        name="project-chart-data",
    ),
    path(
        "app/projects/<slug:slug>/manage/",
        ProjectManageView.as_view(),
        name="project-manage",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/",
        ProjectDataEntryView.as_view(),
        name="project-data-entry",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/<int:job_id>/mapping/",
        ProjectDataEntryMappingView.as_view(),
        name="project-data-entry-mapping",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/<int:job_id>/preview/",
        ProjectDataEntryPreviewView.as_view(),
        name="project-data-entry-preview",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/<int:job_id>/confirm/",
        ProjectDataEntryConfirmView.as_view(),
        name="project-data-entry-confirm",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/<int:job_id>/cancel/",
        ProjectDataEntryCancelView.as_view(),
        name="project-data-entry-cancel",
    ),
    path(
        "app/projects/<slug:slug>/data-entry/<int:job_id>/status/",
        ProjectDataEntryStatusView.as_view(),
        name="project-data-entry-status",
    ),
    path("app/formulas/", FormulaListView.as_view(), name="formula-list"),
    path("app/formulas/new/", FormulaCreateView.as_view(), name="formula-create"),
    path(
        "app/projects/<slug:slug>/kpis/",
        KPIMeasurementListView.as_view(),
        name="kpi-measurement-list",
    ),
    path(
        "app/projects/<slug:slug>/kpis/new/",
        KPIMeasurementCreateView.as_view(),
        name="kpi-measurement-create",
    ),
]
