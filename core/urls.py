"""
core/urls.py
============
Clean URL-to-view mapping for the LDM Learn Path application.
"""

from django.urls import path
from . import views

urlpatterns = [
    # ------------------------------------------------------------------
    # Landing
    # ------------------------------------------------------------------
    path("", views.index, name="index"),
    path("realtime/state/", views.realtime_state, name="realtime_state"),
    path("logout/", views.logout_user, name="logout_user"),
    path(
        "notifications/<int:notification_id>/open/",
        views.notification_open,
        name="notification_open",
    ),
    path("admin-portal/login/", views.admin_portal_login, name="admin_portal_login"),
    path("admin-portal/", views.admin_portal, name="admin_portal"),
    path(
        "admin-portal/admissions/<int:student_id>/decision/",
        views.admin_admission_decision,
        name="admin_admission_decision",
    ),
    path(
        "admin-portal/faculty/create/",
        views.admin_faculty_create,
        name="admin_faculty_create",
    ),
    path(
        "admin-portal/faculty/<int:faculty_id>/update/",
        views.admin_faculty_update,
        name="admin_faculty_update",
    ),
    path(
        "admin-portal/generate-report/pdf/",
        views.admin_generate_report_pdf,
        name="admin_generate_report_pdf",
    ),
    path(
        "admin-portal/academic-years/add/",
        views.admin_academic_year_add,
        name="admin_academic_year_add",
    ),
    path(
        "admin-portal/academic-years/<int:year_id>/activate/",
        views.admin_academic_year_set_active,
        name="admin_academic_year_set_active",
    ),
    path(
        "academic-year/select/",
        views.select_academic_year,
        name="select_academic_year",
    ),
    path(
        "strand/select/",
        views.select_working_strand,
        name="select_working_strand",
    ),
    # ------------------------------------------------------------------
    # Student Auth
    # ------------------------------------------------------------------
    path("student/login/", views.student_login, name="student_login"),
    path("student/register/", views.student_register, name="student_register"),
    path(
        "student/forgot-password/",
        views.student_forgot_password,
        name="student_forgot_password",
    ),
    path(
        "student/reset-password/<str:token>/",
        views.student_reset_password,
        name="student_reset_password",
    ),
    # ------------------------------------------------------------------
    # Student Dashboard
    # ------------------------------------------------------------------
    path("student/dashboard/", views.student_dashboard, name="student_dashboard"),
    path(
        "student/pet-reward/seen/",
        views.mark_pet_reward_seen,
        name="mark_pet_reward_seen",
    ),
    path("student/lessons/", views.student_lessons, name="student_lessons"),
    path(
        "student/lessons/<int:lesson_id>/complete/",
        views.mark_lesson_complete,
        name="mark_lesson_complete",
    ),
    path(
        "student/lessons/<int:lesson_id>/quick-check/",
        views.submit_lesson_quick_check,
        name="submit_lesson_quick_check",
    ),
    path(
        "student/lessons/<int:lesson_id>/document-viewed/",
        views.mark_lesson_document_viewed,
        name="mark_lesson_document_viewed",
    ),
    path(
        "student/lessons/<int:lesson_id>/file-preview/",
        views.student_lesson_file_preview,
        name="student_lesson_file_preview",
    ),
    path(
        "student/lessons/<int:lesson_id>/watched/",
        views.mark_lesson_video_watched,
        name="mark_lesson_video_watched",
    ),
    path("student/quizzes/", views.student_quizzes, name="student_quizzes"),
    path(
        "student/quizzes/activities/<int:activity_id>/submit/",
        views.student_activity_submit,
        name="student_activity_submit",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/match/",
        views.student_activity_match,
        name="student_activity_match",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/play/",
        views.student_activity_play,
        name="student_activity_play",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/session/start/",
        views.student_matching_session_start,
        name="student_matching_session_start",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/session/reset/",
        views.student_matching_session_reset,
        name="student_matching_session_reset",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/session/save/",
        views.student_matching_session_save,
        name="student_matching_session_save",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/game/",
        views.student_phaser_game_play,
        name="student_phaser_game_play",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/game/session/start/",
        views.student_phaser_game_session_start,
        name="student_phaser_game_session_start",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/game/session/reset/",
        views.student_phaser_game_session_reset,
        name="student_phaser_game_session_reset",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/game/session/save/",
        views.student_phaser_game_session_save,
        name="student_phaser_game_session_save",
    ),
    path(
        "student/quizzes/activities/<int:activity_id>/game/submit/",
        views.student_phaser_game_submit,
        name="student_phaser_game_submit",
    ),
    path("student/quizzes/<int:quiz_id>/take/", views.quiz_take, name="quiz_take"),
    path(
        "student/quizzes/<int:quiz_id>/session/sync/",
        views.quiz_session_sync,
        name="quiz_session_sync",
    ),
    path(
        "student/quizzes/<int:quiz_id>/session/save/",
        views.quiz_session_save,
        name="quiz_session_save",
    ),
    path(
        "student/quizzes/<int:quiz_id>/session/check/",
        views.quiz_session_check_answer,
        name="quiz_session_check_answer",
    ),
    path(
        "student/quizzes/<int:quiz_id>/submit/", views.quiz_submit, name="quiz_submit"
    ),
    path("student/progress/", views.student_progress, name="student_progress"),
    path(
        "student/recommendation/",
        views.student_recommendation,
        name="student_recommendation",
    ),
    path("student/settings/", views.student_settings, name="student_settings"),
    # ------------------------------------------------------------------
    # Faculty Auth
    # ------------------------------------------------------------------
    path("faculty/login/", views.faculty_login, name="faculty_login"),
    # ------------------------------------------------------------------
    # Faculty Dashboard
    # ------------------------------------------------------------------
    path("faculty/dashboard/", views.faculty_dashboard, name="faculty_dashboard"),
    path("faculty/performance/", views.faculty_performance, name="faculty_performance"),
    path(
        "faculty/generate-report/",
        views.faculty_generate_report,
        name="faculty_generate_report",
    ),
    path(
        "faculty/generate-report/pdf/",
        views.faculty_generate_report_pdf,
        name="faculty_generate_report_pdf",
    ),
    path(
        "faculty/performance/students/<int:student_id>/report/",
        views.faculty_student_performance_report,
        name="faculty_student_performance_report",
    ),
    # Lesson CRUD
    path("faculty/lessons/", views.faculty_lessons, name="faculty_lessons"),
    path(
        "faculty/subjects/create/",
        views.faculty_create_subject,
        name="faculty_create_subject",
    ),
    path(
        "faculty/subjects/<int:subject_id>/archive/",
        views.faculty_archive_subject,
        name="faculty_archive_subject",
    ),
    path(
        "faculty/lessons/create/",
        views.faculty_lesson_create,
        name="faculty_lesson_create",
    ),
    path(
        "faculty/lessons/<int:lesson_id>/edit/",
        views.faculty_lesson_edit,
        name="faculty_lesson_edit",
    ),
    path(
        "faculty/lessons/<int:lesson_id>/delete/",
        views.faculty_lesson_delete,
        name="faculty_lesson_delete",
    ),
    # Interactive activities (open-ended: writing, drawing upload, etc.)
    path("faculty/activities/", views.faculty_activities, name="faculty_activities"),
    path(
        "faculty/activities/create/",
        views.faculty_activity_create,
        name="faculty_activity_create",
    ),
    path(
        "faculty/activities/<int:activity_id>/edit/",
        views.faculty_activity_edit,
        name="faculty_activity_edit",
    ),
    path(
        "faculty/activities/<int:activity_id>/delete/",
        views.faculty_activity_delete,
        name="faculty_activity_delete",
    ),
    path(
        "faculty/activities/<int:activity_id>/toggle/",
        views.faculty_activity_toggle,
        name="faculty_activity_toggle",
    ),
    path(
        "faculty/activities/ai/generate/",
        views.faculty_ai_activity_generate,
        name="faculty_ai_activity_generate",
    ),
    # Student submissions
    path("faculty/submissions/", views.faculty_submissions, name="faculty_submissions"),
    # Multiple-choice quizzes
    path("faculty/quizzes/", views.faculty_quizzes, name="faculty_quizzes"),
    path(
        "faculty/quizzes/create/", views.faculty_quiz_create, name="faculty_quiz_create"
    ),
    path(
        "faculty/quizzes/ai/generate/",
        views.faculty_ai_quiz_generate,
        name="faculty_ai_quiz_generate",
    ),
    path(
        "faculty/quizzes/<int:quiz_id>/edit/",
        views.faculty_quiz_edit,
        name="faculty_quiz_edit",
    ),
    path(
        "faculty/quizzes/<int:quiz_id>/delete/",
        views.faculty_quiz_delete,
        name="faculty_quiz_delete",
    ),
    path(
        "faculty/quizzes/<int:quiz_id>/toggle/",
        views.faculty_quiz_toggle,
        name="faculty_quiz_toggle",
    ),
    path("faculty/settings/", views.faculty_settings, name="faculty_settings"),
    # ------------------------------------------------------------------
    # Shared (legacy redirect)
    # ------------------------------------------------------------------
    path("quiz/", views.quiz_interface, name="quiz_interface"),
]
