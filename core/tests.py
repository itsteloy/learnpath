import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicYear,
    ActivitySubmission,
    FacultyProfile,
    InteractiveActivity,
    Lesson,
    MatchingSession,
    PhaserGameSession,
    Section,
    StudentProfile,
    SubjectContainer,
    User,
)
from core.services.activity_ai import (
    AiActivityGenerationError,
    GeneratedActivity,
    normalize_generated_activity,
    normalize_item_count,
)
from core.services.pdf_text import ExtractedPdfText


class FacultyStrandSelectionTests(TestCase):
    def setUp(self):
        self.faculty_user = User.objects.create_user(
            username="strand-faculty",
            password="test-pass-123",
            is_faculty=True,
        )
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user,
            employee_id="STRAND-FAC-1",
            department="HUMSS",
        )
        self.humss_section = Section.objects.create(
            strand="HUMSS",
            year_level="11",
            name="STRAND-HUMSS",
        )
        self.stem_section = Section.objects.create(
            strand="STEM",
            year_level="11",
            name="STRAND-STEM",
        )
        self.humss_section.subject_teachers.add(self.faculty)
        self.client.force_login(self.faculty_user)

    def test_only_assigned_strands_are_enabled_and_unassigned_switch_is_rejected(self):
        response = self.client.get(reverse("faculty_dashboard"))

        self.assertEqual(response.context["available_working_strands"], ["HUMSS"])
        self.assertContains(
            response,
            'title="No active class assignment available for this strand."',
        )
        self.assertIn('value="STEM"', response.content.decode("utf-8"))
        self.assertIn("disabled title=", response.content.decode("utf-8"))
        self.assertEqual(
            self.client.session.get("selected_working_strand"),
            "HUMSS",
        )

        response = self.client.post(
            reverse("select_working_strand"),
            {"strand": "STEM", "next": reverse("faculty_dashboard")},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.session.get("selected_working_strand"),
            "HUMSS",
        )
        self.assertIn(
            "No active class assignment is available for that strand.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )

    def test_removed_assignment_revokes_a_previously_selected_strand(self):
        self.stem_section.subject_teachers.add(self.faculty)
        response = self.client.post(
            reverse("select_working_strand"),
            {"strand": "STEM", "next": reverse("faculty_dashboard")},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.session.get("selected_working_strand"),
            "STEM",
        )

        self.stem_section.subject_teachers.remove(self.faculty)
        response = self.client.get(reverse("faculty_dashboard"))

        self.assertEqual(response.context["working_strand"], "HUMSS")
        self.assertEqual(response.context["available_working_strands"], ["HUMSS"])
        self.assertEqual(
            self.client.session.get("selected_working_strand"),
            "HUMSS",
        )

    def test_faculty_with_no_section_assignments_gets_empty_state_and_no_roster(self):
        self.humss_section.subject_teachers.remove(self.faculty)
        student_user = User.objects.create_user(
            username="unassigned-strand-student",
            is_student=True,
        )
        StudentProfile.objects.create(
            user=student_user,
            year_level="11",
            strand="HUMSS",
            section=self.humss_section,
        )

        response = self.client.get(reverse("faculty_dashboard"))

        self.assertEqual(response.context["available_working_strands"], [])
        self.assertEqual(response.context["working_strand"], "")
        self.assertEqual(response.context["dashboard_total_students"], 0)
        self.assertContains(
            response,
            "No active class assignment available for any strand.",
        )


class AuthBrandingTests(TestCase):
    def test_login_registration_and_recovery_pages_share_school_header(self):
        for route_name in (
            "student_login",
            "faculty_login",
            "admin_portal_login",
            "student_register",
            "student_forgot_password",
        ):
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<header class="header-banner auth-brand">')
                self.assertContains(response, "Letran de Davao of Maco")


@override_settings(ADMIN_NOTIFICATION_EMAIL="")
class StudentRegistrationGenderTests(TestCase):
    def registration_data(self, gender=None):
        data = {
            "student_id": "123456789012",
            "first_name": "Taylor",
            "middle_name": "A",
            "last_name": "Learner",
            "email": "taylor@example.com",
            "strand": "HUMSS",
            "year_level": "11",
            "section": "ASSH",
            "password": "Registration-Test-123!",
            "confirm_password": "Registration-Test-123!",
            "privacy_agreement": "1",
        }
        if gender is not None:
            data["gender"] = gender
        return data

    def test_registration_form_requires_supported_gender_values(self):
        response = self.client.get(reverse("student_register"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="reg-gender" name="gender" required')
        self.assertContains(response, '<option value="Male"')
        self.assertContains(response, '<option value="Female"')

    def test_registration_saves_supported_gender_choices(self):
        for student_id, gender in (
            ("123456789012", "Male"),
            ("123456789013", "Female"),
        ):
            with self.subTest(gender=gender):
                data = self.registration_data(gender)
                data["student_id"] = student_id
                response = self.client.post(reverse("student_register"), data)

                self.assertRedirects(response, reverse("student_login"))
                profile = StudentProfile.objects.get(user__username=student_id)
                self.assertEqual(profile.gender, gender)
                self.assertEqual(
                    profile.admission_status,
                    StudentProfile.ADMISSION_PENDING,
                )

    def test_registration_requires_gender_and_preserves_entered_values(self):
        data = self.registration_data()

        response = self.client.post(reverse("student_register"), data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please select your gender.")
        self.assertEqual(response.context["form_data"]["first_name"], "Taylor")
        self.assertEqual(response.context["form_data"]["strand"], "HUMSS")
        self.assertContains(response, 'value="123456789012"')
        self.assertContains(response, 'value="taylor@example.com"')
        self.assertFalse(User.objects.filter(username="123456789012").exists())

    def test_registration_rejects_modified_gender_values(self):
        data = self.registration_data("Other")

        response = self.client.post(reverse("student_register"), data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please select either Male or Female.")
        self.assertEqual(response.context["form_data"]["first_name"], "Taylor")
        self.assertFalse(User.objects.filter(username="123456789012").exists())


class AdminDashboardAnalyticsTests(TestCase):
    def test_dashboard_analytics_only_include_approved_students(self):
        admin = User.objects.create_user(
            username="dashboard-admin",
            password="test-pass-123",
            is_staff=True,
        )
        grade_11_section = Section.objects.create(
            strand="HUMSS",
            year_level="11",
            name="DASHBOARD-11",
        )
        grade_12_section = Section.objects.create(
            strand="STEM",
            year_level="12",
            name="DASHBOARD-12",
        )
        for username, year_level, strand, section, gender, status in (
            (
                "dashboard-student-1",
                "11",
                "HUMSS",
                grade_11_section,
                "Male",
                StudentProfile.ADMISSION_APPROVED,
            ),
            (
                "dashboard-student-2",
                "11",
                "HUMSS",
                grade_11_section,
                "Female",
                StudentProfile.ADMISSION_APPROVED,
            ),
            (
                "dashboard-student-3",
                "12",
                "STEM",
                grade_12_section,
                "Male",
                StudentProfile.ADMISSION_APPROVED,
            ),
            (
                "dashboard-pending",
                "12",
                "STEM",
                grade_12_section,
                "Female",
                StudentProfile.ADMISSION_PENDING,
            ),
        ):
            student_user = User.objects.create_user(
                username=username,
                password="test-pass-123",
                is_student=True,
            )
            StudentProfile.objects.create(
                user=student_user,
                year_level=year_level,
                strand=strand,
                section=section,
                gender=gender,
                admission_status=status,
            )

        self.client.force_login(admin)
        response = self.client.get(reverse("admin_portal"))

        self.assertEqual(response.status_code, 200)
        analytics = response.context["dashboard_analytics"]
        self.assertEqual(analytics["total"], 3)
        self.assertEqual(analytics["grade"]["values"], [2, 1])
        self.assertEqual(analytics["male_students"], 2)
        self.assertEqual(analytics["female_students"], 1)
        self.assertEqual(analytics["gender"]["values"], [2, 1])
        self.assertEqual(analytics["sections"]["values"], [2, 1])
        self.assertEqual(analytics["strands"]["values"], [2, 1])
        self.assertContains(response, "Dashboard Overview")
        self.assertContains(response, "Gender")
        self.assertContains(response, "<td>Male</td>", html=False)
        self.assertContains(response, "<td>Female</td>", html=False)


class MatchingActivityTests(TestCase):
    """Covers the matching-type activity authoring and grading flow."""

    def setUp(self):
        self.academic_year = AcademicYear.get_active()

        self.faculty_user = User.objects.create_user(
            username="matching-faculty",
            password="test-pass-123",
            is_faculty=True,
        )
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user,
            employee_id="MATCH-EMP-1",
            department="HUMSS",
        )

        self.section = Section.objects.create(
            strand="HUMSS",
            year_level="11",
            name="MATCH-TEST",
        )
        self.section.subject_teachers.add(self.faculty)

        self.subject = SubjectContainer.objects.create(
            academic_year=self.academic_year,
            strand="HUMSS",
            year_level="11",
            quarter=SubjectContainer.QUARTER_FIRST,
            name="Matching Test Subject",
        )
        self.subject.assigned_faculty.add(self.faculty)

        self.student_user = User.objects.create_user(
            username="matching-student",
            password="test-pass-123",
            is_student=True,
        )
        self.student = StudentProfile.objects.create(
            user=self.student_user,
            year_level="11",
            section=self.section,
            strand="HUMSS",
        )

        self.pairs = [
            {"id": "pair-1", "left": "Alpha", "right": "First letter"},
            {"id": "pair-2", "left": "Beta", "right": "Second letter"},
            {"id": "pair-3", "left": "Gamma", "right": "Third letter"},
        ]
        self.activity = InteractiveActivity.objects.create(
            faculty=self.faculty,
            academic_year=self.academic_year,
            subject=self.subject,
            title="Greek Letters Matching",
            activity_type="MATCHING",
            status="ACTIVE",
            target_year_level="11",
            xp_reward=50,
            activity_config={"version": 1, "pairs": self.pairs},
        )
        self.activity.sections.add(self.section)

    def _faculty_post(self, **overrides):
        data = {
            "title": "New Matching Activity",
            "description": "Match the items.",
            "instructions": "",
            "activity_type": "MATCHING",
            "subject_id": self.subject.id,
            "year_level": "11",
            "section_ids": [self.section.id],
            "xp_reward": "25",
            "required_xp_to_unlock": "0",
            "status": "DRAFT",
            "matching_left": ["One", "Two", "Three"],
            "matching_right": ["Uno", "Dos", "Tres"],
        }
        data.update(overrides)
        self.client.force_login(self.faculty_user)
        return self.client.post(reverse("faculty_activity_create"), data)

    def _student_match(self, matches, activity=None):
        self.client.force_login(self.student_user)
        activity = activity or self.activity
        self.client.post(
            reverse("student_matching_session_start", args=[activity.id])
        )
        return self.client.post(
            reverse("student_activity_match", args=[activity.id]),
            data=json.dumps({"matches": matches}),
            content_type="application/json",
        )

    def test_faculty_can_create_matching_activity(self):
        before = InteractiveActivity.objects.filter(
            faculty=self.faculty, activity_type="MATCHING"
        ).count()
        response = self._faculty_post()
        self.assertEqual(response.status_code, 302)

        created = (
            InteractiveActivity.objects.filter(
                faculty=self.faculty, title="New Matching Activity"
            )
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(created)
        self.assertEqual(created.activity_type, "MATCHING")
        self.assertEqual(len(created.activity_config["pairs"]), 3)
        self.assertEqual(
            [pair["left"] for pair in created.activity_config["pairs"]],
            ["One", "Two", "Three"],
        )
        self.assertTrue(all(pair.get("id") for pair in created.activity_config["pairs"]))
        self.assertEqual(
            InteractiveActivity.objects.filter(
                faculty=self.faculty, activity_type="MATCHING"
            ).count(),
            before + 1,
        )

    def test_faculty_create_rejects_too_few_pairs(self):
        before = InteractiveActivity.objects.count()
        response = self._faculty_post(
            matching_left=["Only one", "Only two"],
            matching_right=["First", "Second"],
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(InteractiveActivity.objects.count(), before)

    def test_faculty_create_rejects_duplicate_right_matches(self):
        before = InteractiveActivity.objects.count()
        response = self._faculty_post(
            matching_left=["One", "Two", "Three"],
            matching_right=["Same", "Same", "Different"],
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(InteractiveActivity.objects.count(), before)

    def test_partial_match_is_submitted_and_awards_proportional_xp(self):
        response = self._student_match(
            {
                "pair-1": "First letter",
                "pair-2": "Third letter",
                "pair-3": "Second letter",
            }
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["completed"])
        self.assertTrue(data["submitted"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["xp_awarded"], 16)
        self.assertIn("submitted to your faculty", data["message"])
        self.assertEqual(data["lives_remaining"], 5)
        self.assertEqual(data["status"], "COMPLETED")

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 1)
        self.assertEqual(submission.xp_awarded, 16)
        self.student.refresh_from_db()
        self.assertEqual(self.student.xp, 16)

    def test_full_match_completes_and_awards_xp_once(self):
        correct = {pair["id"]: pair["right"] for pair in self.pairs}

        first = self._student_match(correct)
        self.assertEqual(first.status_code, 200)
        first_data = first.json()
        self.assertTrue(first_data["completed"])
        self.assertTrue(first_data["submitted"])
        self.assertEqual(first_data["score"], 3)
        self.assertEqual(first_data["total"], 3)
        self.assertEqual(first_data["xp_awarded"], 50)

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 3)
        self.assertEqual(submission.max_score, 3)
        self.assertEqual(submission.xp_awarded, 50)
        self.assertEqual(submission.answers_json["score"], 3)

        self.student.refresh_from_db()
        self.assertEqual(self.student.xp, 50)

        # Replaying must not award XP a second time.
        second = self._student_match(correct)
        self.assertEqual(second.status_code, 200)
        second_data = second.json()
        self.assertTrue(second_data["completed"])
        self.assertFalse(second_data["submitted"])
        self.assertEqual(second_data["xp_awarded"], 0)

        self.student.refresh_from_db()
        self.assertEqual(self.student.xp, 50)
        submission.refresh_from_db()
        self.assertEqual(submission.xp_awarded, 50)

    def test_locked_matching_activity_returns_403(self):
        self.activity.required_xp_to_unlock = 9999
        self.activity.save(update_fields=["required_xp_to_unlock"])

        response = self._student_match({pair["id"]: pair["right"] for pair in self.pairs})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ActivitySubmission.objects.filter(activity=self.activity).exists())

    def test_non_matching_activity_is_rejected(self):
        self.activity.activity_type = "CREATIVE_WRITING"
        self.activity.save(update_fields=["activity_type"])

        response = self._student_match({pair["id"]: pair["right"] for pair in self.pairs})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "not_matching")

    def test_generic_submit_rejects_matching_activity(self):
        self.client.force_login(self.student_user)
        response = self.client.post(
            reverse("student_activity_submit", args=[self.activity.id]),
            {"response_text": "Trying to bypass the matching game."},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ActivitySubmission.objects.filter(activity=self.activity).exists())

    def test_student_page_renders_matching_widget(self):
        self.client.force_login(self.student_user)
        url = (
            reverse("student_quizzes")
            + f"?grade=11&quarter=FIRST&subject={self.subject.id}"
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("matching-launch-panel", html)
        self.assertIn("Play Matching", html)
        self.assertNotIn("data-matching-widget", html)
        self.assertIn("Greek Letters Matching", html)

    def test_matching_play_page_and_session_lifecycle(self):
        self.client.force_login(self.student_user)
        previous_page = (
            "/student/quizzes/?grade=11&quarter=FIRST&subject={}".format(
                self.subject.id
            )
        )
        response = self.client.get(
            reverse("student_activity_play", args=[self.activity.id]),
            HTTP_REFERER="http://testserver{}".format(previous_page),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertEqual(response.context["matching_back_url"], "http://testserver{}".format(previous_page))
        self.assertIn('href="http://testserver/student/quizzes/?grade=11&amp;quarter=FIRST&amp;subject=', html)
        self.assertIn("data-match-board", html)
        self.assertIn("data-match-time", html)
        self.assertIn("data-match-lives", html)
        self.assertIn("Submit Answers", html)
        self.assertIn(".matching-focus .main-content > header", html)
        self.assertIn("Start Mission", html)
        self.assertIn(
            "You're done answering. Your activity has been submitted to your faculty.",
            html,
        )
        self.assertIn("matching-game.js?v=4", html)
        self.assertNotIn("First letter</button>", html)

        start = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(start.status_code, 200)
        start_data = start.json()
        self.assertTrue(start_data["ok"])
        self.assertEqual(start_data["lives_remaining"], 5)
        self.assertGreater(start_data["remaining_seconds"], 590)

        resume = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(resume.json()["resume"], True)

    def test_matching_session_allows_only_one_reset(self):
        self.client.force_login(self.student_user)
        start = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(start.status_code, 200)
        self.assertFalse(start.json()["reset_used"])

        reset_url = reverse("student_matching_session_reset", args=[self.activity.id])
        first_reset = self.client.post(reset_url)
        self.assertEqual(first_reset.status_code, 200)
        self.assertTrue(first_reset.json()["reset_used"])

        second_reset = self.client.post(reset_url)
        self.assertEqual(second_reset.status_code, 409)
        self.assertEqual(second_reset.json()["error"], "reset_already_used")

        resumed = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertTrue(resumed.json()["reset_used"])

    def test_completed_matching_activity_can_start_practice_session(self):
        ActivitySubmission.objects.create(
            student=self.student,
            activity=self.activity,
            score=3,
            max_score=3,
            xp_awarded=50,
        )
        self.client.force_login(self.student_user)

        response = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ACTIVE")
        self.assertFalse(response.json()["resume"])

    def test_matching_start_accepts_page_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student_user)
        page = client.get(reverse("student_activity_play", args=[self.activity.id]))
        self.assertEqual(page.status_code, 200)
        html = page.content.decode("utf-8")
        token = html.split('name="csrfmiddlewaretoken" value="', 1)[1].split('"', 1)[0]

        response = client.post(
            reverse("student_matching_session_start", args=[self.activity.id]),
            HTTP_X_CSRFTOKEN=token,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def _start_and_save_matching(self, matches):
        self.client.force_login(self.student_user)
        start = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(start.status_code, 200)
        saved = self.client.post(
            reverse("student_matching_session_save", args=[self.activity.id]),
            data=json.dumps({"matches": matches}),
            content_type="application/json",
        )
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["ok"])
        return MatchingSession.objects.get(student=self.student, activity=self.activity)

    def _expire_matching(self, session, seconds_ago=1):
        session.ends_at = timezone.now() - timedelta(seconds=seconds_ago)
        session.save(update_fields=["ends_at"])

    def test_expired_matching_session_records_only_answered_pairs(self):
        answered = {"pair-1": "First letter", "pair-2": "Third letter"}
        session = self._start_and_save_matching(answered)
        session.refresh_from_db()
        self.assertEqual(session.answers_json, {"matches": answered})

        self._expire_matching(session)
        response = self.client.post(
            reverse("student_activity_match", args=[self.activity.id]),
            data=json.dumps({"matches": answered, "timed_out": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["timed_out"])
        self.assertTrue(data["submitted"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["xp_awarded"], 16)
        self.assertEqual(data["status"], "EXPIRED")

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 1)
        self.assertEqual(submission.max_score, 3)
        self.assertTrue(submission.answers_json["timed_out"])
        self.assertEqual(submission.answers_json["answered_count"], 2)
        self.assertEqual(len(submission.answers_json["matches"]), 2)

        session.refresh_from_db()
        self.assertEqual(session.status, MatchingSession.STATUS_EXPIRED)
        self.assertEqual(session.submission, submission)

        # A timed-out submission is final: no new session may be started.
        restart = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(restart.status_code, 409)
        self.assertEqual(restart.json()["error"], "already_submitted")

    def test_expired_matching_ignores_tampered_post_answers(self):
        session = self._start_and_save_matching({"pair-1": "First letter"})
        # Past the submit grace window: only server-saved answers count.
        self._expire_matching(session, seconds_ago=120)

        tampered = {pair["id"]: pair["right"] for pair in self.pairs}
        response = self.client.post(
            reverse("student_activity_match", args=[self.activity.id]),
            data=json.dumps({"matches": tampered}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["timed_out"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["total"], 3)

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 1)
        self.assertEqual(submission.answers_json["answered_count"], 1)

    def test_zero_answered_matching_expiry_records_zero_submission(self):
        self.client.force_login(self.student_user)
        start = self.client.post(
            reverse("student_matching_session_start", args=[self.activity.id])
        )
        self.assertEqual(start.status_code, 200)
        session = MatchingSession.objects.get(student=self.student, activity=self.activity)
        self._expire_matching(session)

        # Revisiting the play page lazily finalizes the expired session.
        response = self.client.get(
            reverse("student_activity_play", args=[self.activity.id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["matching_timed_out"])

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 0)
        self.assertEqual(submission.max_score, 3)
        self.assertEqual(submission.answers_json["answered_count"], 0)
        self.assertTrue(submission.answers_json["timed_out"])
        session.refresh_from_db()
        self.assertEqual(session.status, MatchingSession.STATUS_EXPIRED)

    def test_incomplete_matching_submit_before_deadline_still_rejected(self):
        self._start_and_save_matching({"pair-1": "First letter"})
        response = self.client.post(
            reverse("student_activity_match", args=[self.activity.id]),
            data=json.dumps({"matches": {"pair-1": "First letter"}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "incomplete_matches")
        self.assertFalse(ActivitySubmission.objects.filter(activity=self.activity).exists())

    def test_student_page_reinitializes_after_live_refresh(self):
        self.client.force_login(self.student_user)
        url = (
            reverse("student_quizzes")
            + f"?grade=11&quarter=FIRST&subject={self.subject.id}"
        )
        response = self.client.get(url)
        html = response.content.decode("utf-8")
        # realtime-sync.js swaps .main-content; the quest log must re-run its
        # page script so the trail and matching widget stay functional.
        self.assertIn("ldm:realtime-updated", html)
        self.assertIn("initQuestLog", html)
        # Stops are visible by default; JS opts into the hidden reveal state.
        self.assertIn(".path-stop.is-reveal-pending", html)


class PhaserActivityTests(TestCase):
    def setUp(self):
        self.academic_year = AcademicYear.get_active()
        self.faculty_user = User.objects.create_user(
            username="phaser-faculty",
            password="test-pass-123",
            is_faculty=True,
        )
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user,
            employee_id="PHASER-EMP-1",
            department="STEM",
        )
        self.section = Section.objects.create(
            strand="STEM",
            year_level="11",
            name="PHASER-TEST",
        )
        self.section.subject_teachers.add(self.faculty)
        self.subject = SubjectContainer.objects.create(
            academic_year=self.academic_year,
            strand="STEM",
            year_level="11",
            quarter=SubjectContainer.QUARTER_FIRST,
            name="Phaser Test Subject",
        )
        self.subject.assigned_faculty.add(self.faculty)
        self.student_user = User.objects.create_user(
            username="phaser-student",
            password="test-pass-123",
            is_student=True,
        )
        self.student = StudentProfile.objects.create(
            user=self.student_user,
            year_level="11",
            section=self.section,
            strand="STEM",
        )
        self.activity = self._create_activity(
            "WORD_SCRAMBLE",
            {"answer": "ecosystem", "hint": "A community in nature."},
        )
        self.client.force_login(self.student_user)

    def _create_activity(self, activity_type, config):
        activity = InteractiveActivity.objects.create(
            faculty=self.faculty,
            academic_year=self.academic_year,
            subject=self.subject,
            title=f"Test {activity_type}",
            activity_type=activity_type,
            status="ACTIVE",
            target_year_level="11",
            xp_reward=50,
            activity_config=config,
        )
        activity.sections.add(self.section)
        return activity

    def _submit(self, activity, payload):
        return self.client.post(
            reverse("student_phaser_game_submit", args=[activity.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_student_page_hides_word_answer_and_starts_one_reset_session(self):
        page = self.client.get(
            reverse("student_phaser_game_play", args=[self.activity.id])
        )
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"answer":"ecosystem"')
        self.assertContains(page, "phaser.min.js")
        self.assertContains(page, "phaser-activity-game.js?v=10")
        self.assertContains(page, "realtime-sync.js?v=2")
        self.assertContains(
            page,
            "You're done answering. Your activity has been submitted to your faculty.",
        )

        started = self.client.post(
            reverse("student_phaser_game_session_start", args=[self.activity.id])
        )
        self.assertEqual(started.status_code, 200)
        self.assertGreater(started.json()["remaining_seconds"], 590)
        self.assertEqual(started.json()["lives_remaining"], 5)

        reset_url = reverse("student_phaser_game_session_reset", args=[self.activity.id])
        self.assertTrue(self.client.post(reset_url).json()["reset_used"])
        second_reset = self.client.post(reset_url)
        self.assertEqual(second_reset.status_code, 409)
        self.assertEqual(second_reset.json()["error"], "reset_already_used")
        self.assertTrue(PhaserGameSession.objects.filter(activity=self.activity).exists())

    def _start_and_save_phaser(self, activity, payload):
        start = self.client.post(
            reverse("student_phaser_game_session_start", args=[activity.id])
        )
        self.assertEqual(start.status_code, 200)
        saved = self.client.post(
            reverse("student_phaser_game_session_save", args=[activity.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["ok"])
        return PhaserGameSession.objects.get(student=self.student, activity=activity)

    def _expire_phaser(self, session, seconds_ago=1):
        session.ends_at = timezone.now() - timedelta(seconds=seconds_ago)
        session.save(update_fields=["ends_at"])

    def test_expired_word_scramble_records_only_answered_and_ignores_tamper(self):
        activity = self._create_activity(
            "WORD_SCRAMBLE",
            {
                "words": [
                    {"id": "word-1", "answer": "solid", "hint": "Hard."},
                    {"id": "word-2", "answer": "liquid", "hint": "Flows."},
                ]
            },
        )
        session = self._start_and_save_phaser(activity, {"answers": {"word-1": "solid"}})
        session.refresh_from_db()
        self.assertEqual(session.answers_json, {"answers": {"word-1": "solid"}})

        # Past the submit grace window: only server-saved answers count.
        self._expire_phaser(session, seconds_ago=120)
        response = self._submit(
            activity, {"answers": {"word-1": "solid", "word-2": "liquid"}}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["timed_out"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["xp_awarded"], 25)
        self.assertEqual(data["status"], "EXPIRED")

        submission = ActivitySubmission.objects.get(activity=activity)
        self.assertEqual(submission.score, 1)
        self.assertEqual(submission.max_score, 2)
        self.assertTrue(submission.answers_json["timed_out"])
        self.assertEqual(submission.answers_json["answered_count"], 1)
        self.assertEqual(len(submission.answers_json["answers"]), 1)

        session.refresh_from_db()
        self.assertEqual(session.status, PhaserGameSession.STATUS_EXPIRED)
        self.assertEqual(session.submission, submission)

        restart = self.client.post(
            reverse("student_phaser_game_session_start", args=[activity.id])
        )
        self.assertEqual(restart.status_code, 409)
        self.assertEqual(restart.json()["error"], "already_submitted")

    def test_expired_categorization_records_only_answered(self):
        activity = self._create_activity(
            "CATEGORIZATION",
            {
                "items": [
                    {"id": "item-1", "text": "Apple", "category": "Fruit"},
                    {"id": "item-2", "text": "Carrot", "category": "Vegetable"},
                ],
                "categories": ["Fruit", "Vegetable"],
            },
        )
        session = self._start_and_save_phaser(
            activity, {"assignments": {"item-1": "Fruit"}}
        )
        self._expire_phaser(session)
        response = self._submit(
            activity,
            {"assignments": {"item-1": "Fruit"}, "timed_out": True},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["timed_out"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["total"], 2)

        submission = ActivitySubmission.objects.get(activity=activity)
        self.assertEqual(submission.answers_json["answered_count"], 1)
        self.assertEqual(len(submission.answers_json["answers"]), 1)

    def test_zero_answered_phaser_expiry_records_zero_submission(self):
        start = self.client.post(
            reverse("student_phaser_game_session_start", args=[self.activity.id])
        )
        self.assertEqual(start.status_code, 200)
        session = PhaserGameSession.objects.get(
            student=self.student, activity=self.activity
        )
        self._expire_phaser(session)

        # Revisiting the play page lazily finalizes and redirects back.
        response = self.client.get(
            reverse("student_phaser_game_play", args=[self.activity.id])
        )
        self.assertEqual(response.status_code, 302)

        submission = ActivitySubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.score, 0)
        self.assertEqual(submission.max_score, 1)
        self.assertEqual(submission.answers_json["answered_count"], 0)
        self.assertTrue(submission.answers_json["timed_out"])
        session.refresh_from_db()
        self.assertEqual(session.status, PhaserGameSession.STATUS_EXPIRED)

    def test_incomplete_phaser_submit_before_deadline_still_rejected(self):
        self._start_and_save_phaser(self.activity, {"answers": {"word-1": "eco"}})
        response = self._submit(self.activity, {"answers": {"word-1": ""}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "incomplete_answers")
        self.assertFalse(
            ActivitySubmission.objects.filter(activity=self.activity).exists()
        )

    def test_faculty_can_create_word_scramble_with_multiple_words(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "STEM"
        session.save()
        form_page = self.client.get(reverse("faculty_activities"))
        self.assertEqual(form_page.status_code, 200)
        self.assertContains(form_page, "Add word")
        response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Multiple Word Scramble",
                "description": "Unscramble each word.",
                "instructions": "",
                "activity_type": "WORD_SCRAMBLE",
                "subject_id": str(self.subject.id),
                "year_level": "11",
                "section_ids": [str(self.section.id)],
                "xp_reward": "50",
                "required_xp_to_unlock": "0",
                "status": "DRAFT",
                "scramble_answer": ["solid", "liquid"],
                "scramble_hint": ["Fixed shape and volume", "Flows and takes its container's shape"],
            },
        )
        self.assertEqual(response.status_code, 302)
        created = InteractiveActivity.objects.get(title="Multiple Word Scramble")
        self.assertEqual(len(created.activity_config["words"]), 2)
        self.assertEqual(
            [word["answer"] for word in created.activity_config["words"]],
            ["solid", "liquid"],
        )

    def test_faculty_can_create_multiple_number_patterns(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "STEM"
        session.save()
        response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Multiple Number Patterns",
                "activity_type": "NUMBER_PATTERN",
                "subject_id": str(self.subject.id),
                "section_ids": [str(self.section.id)],
                "status": "DRAFT",
                "xp_reward": "50",
                "required_xp_to_unlock": "0",
                "pattern_sequence": ["2, 4, 6, ?", "3, 6, 12, ?"],
                "pattern_missing": ["4", "4"],
                "pattern_answer": ["8", "24"],
                "pattern_choices": ["6, 8, 10", "18, 24, 30"],
                "pattern_explanation": ["Add 2.", "Multiply by 2."],
                "pattern_points": ["1", "2"],
            },
        )
        self.assertEqual(response.status_code, 302)
        created = InteractiveActivity.objects.get(title="Multiple Number Patterns")
        self.assertEqual(len(created.activity_config["questions"]), 2)
        self.assertEqual(
            [question["answer"] for question in created.activity_config["questions"]],
            ["8", "24"],
        )

    def test_faculty_can_create_graph_activity_from_repeatable_rows(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "STEM"
        session.save()
        response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Plant Growth Graph",
                "activity_type": "GRAPH_INTERPRETATION",
                "subject_id": str(self.subject.id),
                "section_ids": [str(self.section.id)],
                "status": "DRAFT",
                "xp_reward": "50",
                "required_xp_to_unlock": "0",
                "graph_type": "LINE",
                "graph_title": "Plant Height",
                "graph_x_label": "Week",
                "graph_y_label": "Height",
                "graph_x_value": ["Week 1", "Week 2", "Week 3"],
                "graph_y_value": ["2", "4", "7"],
                "graph_question": [
                    "What was the height in Week 3?",
                    "What is the overall trend?",
                ],
                "graph_answer": ["7 cm", "The plant grew taller"],
                "graph_choices": ["4 cm\n7 cm\n11 cm", "The plant grew taller\nThe plant shrank"],
                "graph_explanation": ["Week 3 is 7 cm.", "Height increases each week."],
                "graph_points": ["1", "2"],
            },
        )
        self.assertEqual(response.status_code, 302)
        activity = InteractiveActivity.objects.get(title="Plant Growth Graph")
        self.assertEqual(
            activity.activity_config["dataset"],
            [
                {"x": "Week 1", "y": "2"},
                {"x": "Week 2", "y": "4"},
                {"x": "Week 3", "y": "7"},
            ],
        )
        self.assertEqual(len(activity.activity_config["questions"]), 2)
        self.assertEqual(
            activity.activity_config["questions"][0]["choices"],
            ["4 cm", "7 cm", "11 cm"],
        )
        self.assertEqual(activity.activity_config["questions"][1]["points"], 2)

    def test_faculty_can_create_categorization_with_structured_rows(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "STEM"
        session.save()
        form_page = self.client.get(reverse("faculty_activities"))
        self.assertEqual(form_page.status_code, 200)
        self.assertContains(form_page, "Add item")
        self.assertContains(form_page, 'name="category_item"')
        self.assertContains(form_page, 'name="category_category"')

        response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Structured Categorization",
                "description": "Sort each item.",
                "instructions": "",
                "activity_type": "CATEGORIZATION",
                "subject_id": str(self.subject.id),
                "year_level": "11",
                "section_ids": [str(self.section.id)],
                "xp_reward": "50",
                "required_xp_to_unlock": "0",
                "status": "DRAFT",
                "category_item": ["Oak", "Rose", "Pine", "Tulip"],
                "category_category": ["Tree", "Flower", "Tree", "Flower"],
            },
        )
        self.assertEqual(response.status_code, 302)
        created = InteractiveActivity.objects.get(title="Structured Categorization")
        self.assertEqual(created.activity_config["categories"], ["Tree", "Flower"])
        self.assertEqual(len(created.activity_config["items"]), 4)

        legacy_response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Legacy Categorization Format",
                "activity_type": "CATEGORIZATION",
                "subject_id": str(self.subject.id),
                "year_level": "11",
                "section_ids": [str(self.section.id)],
                "status": "DRAFT",
                "category_items": "Oak | Tree\nRose | Flower\nPine | Tree\nTulip | Flower",
            },
        )
        self.assertEqual(legacy_response.status_code, 302)
        legacy = InteractiveActivity.objects.get(title="Legacy Categorization Format")
        self.assertEqual(len(legacy.activity_config["items"]), 4)

    def test_word_scramble_cannot_replay_after_submission(self):
        self.client.post(
            reverse("student_phaser_game_session_start", args=[self.activity.id])
        )
        wrong = self._submit(self.activity, {"answer": "notit"})
        self.assertEqual(wrong.status_code, 200)
        self.assertTrue(wrong.json()["completed"])
        self.assertEqual(wrong.json()["score"], 0)
        self.assertIn("submitted to your faculty", wrong.json()["message"])
        self.assertEqual(wrong.json()["xp_awarded"], 0)
        submission = ActivitySubmission.objects.get(student=self.student, activity=self.activity)
        self.assertEqual(submission.score, 0)
        self.assertEqual(StudentProfile.objects.get(pk=self.student.pk).xp, 0)

        game_page = self.client.get(
            reverse("student_phaser_game_play", args=[self.activity.id])
        )
        self.assertRedirects(game_page, reverse("student_quizzes"))
        start_again = self.client.post(
            reverse("student_phaser_game_session_start", args=[self.activity.id])
        )
        self.assertEqual(start_again.status_code, 409)
        self.assertEqual(start_again.json()["error"], "already_submitted")
        reset_again = self.client.post(
            reverse("student_phaser_game_session_reset", args=[self.activity.id])
        )
        self.assertEqual(reset_again.status_code, 409)
        self.assertEqual(reset_again.json()["error"], "already_submitted")
        submit_again = self._submit(self.activity, {"answer": "ecosystem"})
        self.assertEqual(submit_again.status_code, 409)
        self.assertEqual(submit_again.json()["error"], "already_submitted")
        self.assertEqual(StudentProfile.objects.get(pk=self.student.pk).xp, 0)

        trail_url = (
            reverse("student_quizzes")
            + f"?grade=11&quarter=FIRST&subject={self.subject.id}"
        )
        trail = self.client.get(trail_url)
        self.assertEqual(trail.status_code, 200)
        self.assertContains(trail, "Submitted")
        self.assertNotContains(
            trail, reverse("student_phaser_game_play", args=[self.activity.id])
        )

    def test_perfect_phaser_submission_awards_xp(self):
        self.client.post(
            reverse("student_phaser_game_session_start", args=[self.activity.id])
        )
        response = self._submit(self.activity, {"answer": "ecosystem"})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["completed"])
        self.assertEqual(response.json()["score"], 1)
        self.assertEqual(response.json()["xp_awarded"], 50)
        self.assertEqual(StudentProfile.objects.get(pk=self.student.pk).xp, 50)

    def test_word_scramble_grades_multiple_words_in_one_session(self):
        activity = self._create_activity(
            "WORD_SCRAMBLE",
            {
                "version": 1,
                "words": [
                    {"id": "word-1", "answer": "solid", "hint": "Fixed shape and volume"},
                    {"id": "word-2", "answer": "liquid", "hint": "Flows and takes its container's shape"},
                    {"id": "word-3", "answer": "gas", "hint": "Fills its container"},
                ],
            },
        )
        activity.xp_reward = 300
        activity.save(update_fields=["xp_reward"])
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"answer": "solid"')
        self.assertContains(page, "Fixed shape and volume")

        self.client.post(
            reverse("student_phaser_game_session_start", args=[activity.id])
        )
        partial = self._submit(
            activity,
            {"answers": {"word-1": "solid", "word-2": "liquid", "word-3": "steam"}},
        )
        self.assertTrue(partial.json()["completed"])
        self.assertEqual(partial.json()["score"], 2)
        self.assertEqual(partial.json()["total"], 3)
        self.assertEqual(partial.json()["lives_remaining"], 5)
        self.assertEqual(partial.json()["xp_awarded"], 200)
        self.assertIn("You earned 200 XP.", partial.json()["message"])
        submission = ActivitySubmission.objects.get(student=self.student, activity=activity)
        self.assertEqual(submission.score, 2)
        self.assertEqual(submission.xp_awarded, 200)
        self.assertEqual(StudentProfile.objects.get(pk=self.student.pk).xp, 200)

    def test_categorization_grades_all_items_without_exposing_categories(self):
        items = [
            {"id": "item-1", "text": "Oak", "category": "Tree"},
            {"id": "item-2", "text": "Rose", "category": "Flower"},
            {"id": "item-3", "text": "Pine", "category": "Tree"},
            {"id": "item-4", "text": "Tulip", "category": "Flower"},
        ]
        activity = self._create_activity(
            "CATEGORIZATION",
            {"categories": ["Tree", "Flower"], "items": items},
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"category": "Tree"')

        self.client.post(
            reverse("student_phaser_game_session_start", args=[activity.id])
        )
        response = self._submit(
            activity,
            {
                "assignments": {
                    "item-1": "Tree",
                    "item-2": "Flower",
                    "item-3": "Flower",
                    "item-4": "Flower",
                }
            },
        )
        self.assertTrue(response.json()["completed"])
        self.assertEqual(response.json()["score"], 3)
        self.assertEqual(response.json()["lives_remaining"], 5)

    def test_scenario_challenge_keeps_correct_choice_server_side(self):
        activity = self._create_activity(
            "SCENARIO_CHALLENGE",
            {
                "scenario": "A classmate is being excluded from a group.",
                "question": "What is the best first response?",
                "options": [
                    {"id": "A", "text": "Ignore the situation."},
                    {"id": "B", "text": "Invite them to join."},
                ],
                "correct_option": "B",
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"correct_option"')

        self.client.post(
            reverse("student_phaser_game_session_start", args=[activity.id])
        )
        response = self._submit(activity, {"choice": "B"})
        self.assertTrue(response.json()["completed"])
        self.assertEqual(response.json()["score"], 1)

    def test_equation_puzzle_grades_answers_server_side(self):
        activity = self._create_activity(
            "EQUATION_PUZZLE",
            {
                "questions": [{
                    "id": "equation-1",
                    "prompt": "6 + ? = 10",
                    "answer": "4",
                    "choices": ["2", "4", "6"],
                    "points": 2,
                }],
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"answer":"4"')
        self.client.post(reverse("student_phaser_game_session_start", args=[activity.id]))
        response = self._submit(activity, {"answers": {"equation-1": "4"}})
        self.assertEqual(response.json()["score"], 2)
        self.assertEqual(response.json()["xp_awarded"], 50)

    def test_number_pattern_grades_answers_without_exposing_answer(self):
        activity = self._create_activity(
            "NUMBER_PATTERN",
            {
                "questions": [{
                    "id": "pattern-1",
                    "sequence": "3, 6, 12, ?",
                    "missing_position": "4",
                    "answer": "24",
                    "choices": ["18", "24", "30"],
                    "explanation": "Each term doubles.",
                    "points": 1,
                }],
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"answer":"24"')
        self.client.post(reverse("student_phaser_game_session_start", args=[activity.id]))
        response = self._submit(activity, {"answers": {"pattern-1": "24"}})
        self.assertEqual(response.json()["score"], 1)

    def test_scientific_classification_grades_categories_server_side(self):
        activity = self._create_activity(
            "SCIENTIFIC_CLASSIFICATION",
            {
                "categories": ["Plant", "Animal"],
                "items": [
                    {"id": "item-1", "text": "Oak", "category": "Plant"},
                    {"id": "item-2", "text": "Cat", "category": "Animal"},
                    {"id": "item-3", "text": "Rose", "category": "Plant"},
                    {"id": "item-4", "text": "Dog", "category": "Animal"},
                ],
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"category":"Plant"')
        self.client.post(reverse("student_phaser_game_session_start", args=[activity.id]))
        response = self._submit(activity, {"assignments": {
            "item-1": "Plant",
            "item-2": "Animal",
            "item-3": "Plant",
            "item-4": "Animal",
        }})
        self.assertEqual(response.json()["score"], 4)

    def test_graph_interpretation_grades_server_side(self):
        activity = self._create_activity(
            "GRAPH_INTERPRETATION",
            {
                "graph_type": "LINE",
                "title": "Growth",
                "x_label": "Day",
                "y_label": "Height",
                "dataset": [{"x": "1", "y": "10"}, {"x": "2", "y": "20"}],
                "questions": [{
                    "id": "graph-1",
                    "question": "What is the height on Day 2?",
                    "answer": "20",
                    "choices": ["10", "20"],
                    "explanation": "The Day 2 point is 20.",
                    "points": 1,
                }],
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '"answer":"20"')
        self.client.post(reverse("student_phaser_game_session_start", args=[activity.id]))
        response = self._submit(activity, {"answers": {"graph-1": "20"}})
        self.assertEqual(response.json()["score"], 1)

    def test_label_diagram_grades_normalized_placements_server_side(self):
        activity = self._create_activity(
            "LABEL_DIAGRAM",
            {
                "targets": [
                    {"id": "target-1", "label": "Nucleus", "x": 0.5, "y": 0.5, "points": 1},
                    {"id": "target-2", "label": "Membrane", "x": 0.8, "y": 0.8, "points": 1},
                ],
            },
        )
        page = self.client.get(reverse("student_phaser_game_play", args=[activity.id]))
        self.assertEqual(page.status_code, 200)
        self.client.post(reverse("student_phaser_game_session_start", args=[activity.id]))
        response = self._submit(activity, {"placements": {
            "target-1": "target-1",
            "target-2": "target-2",
        }})
        self.assertEqual(response.json()["score"], 2)


class AiActivityNormalizerTests(TestCase):
    def test_matching_normalizer_dedupes_and_caps(self):
        payload = {
            "title": "Terms",
            "pairs": [
                {"left": "Alpha", "right": "First", "source_snippet": "Alpha is first."},
                {"left": "alpha", "right": "Duplicate left"},
                {"left": "Beta", "right": "First"},
                {"left": "Gamma", "right": "Third"},
                {"left": "Delta", "right": "Fourth"},
            ],
        }
        normalized = normalize_generated_activity(payload, "MATCHING", 3)
        self.assertEqual(normalized["item_count"], 3)
        self.assertEqual(
            [pair["left"] for pair in normalized["payload"]["pairs"]],
            ["Alpha", "Gamma", "Delta"],
        )

    def test_matching_normalizer_rejects_too_few_valid_pairs(self):
        with self.assertRaises(AiActivityGenerationError):
            normalize_generated_activity(
                {"pairs": [{"left": "Only", "right": "One"}]}, "MATCHING", 8
            )

    def test_word_scramble_normalizer_requires_single_alpha_words(self):
        payload = {
            "words": [
                {"answer": "democracy", "hint": "Rule by the people"},
                {"answer": "civil-rights", "hint": "Hyphenated answers are dropped"},
                {"answer": "DEMOCRACY", "hint": "Duplicate"},
                {"answer": "freedom", "hint": "Liberty"},
                {"answer": "justice", "hint": "Fairness"},
            ]
        }
        normalized = normalize_generated_activity(payload, "WORD_SCRAMBLE", 8)
        self.assertEqual(
            [word["answer"] for word in normalized["payload"]["words"]],
            ["democracy", "freedom", "justice"],
        )

    def test_categorization_normalizer_canonicalizes_categories_and_drops_singletons(self):
        payload = {
            "categories": ["Democracy", "Authoritarianism", "Monarchy"],
            "items": [
                {"text": "Free elections", "category": "democracy"},
                {"text": "Separation of powers", "category": "Democracy"},
                {"text": "One-party rule", "category": "Authoritarianism"},
                {"text": "Suppressed opposition", "category": "authoritarianism"},
                {"text": "Power seized by a junta", "category": "Monarchy"},
            ],
        }
        normalized = normalize_generated_activity(payload, "CATEGORIZATION", 12, 3)
        self.assertEqual(normalized["payload"]["categories"], ["Democracy", "Authoritarianism"])
        self.assertEqual(len(normalized["payload"]["items"]), 4)
        self.assertTrue(
            all(item["category"] in {"Democracy", "Authoritarianism"} for item in normalized["payload"]["items"])
        )

    def test_scenario_normalizer_requires_exactly_four_options(self):
        payload = {
            "scenario": "A student leader notices voter registration is low.",
            "question": "What is the best first step?",
            "options": [
                {"id": "A", "text": "Ignore the issue."},
                {"id": "B", "text": "Organize a registration drive."},
                {"id": "C", "text": "Blame classmates."},
                {"id": "D", "text": "Cancel future elections."},
            ],
            "correct_option": "b",
            "source_snippet": "Registration drives increase participation.",
        }
        normalized = normalize_generated_activity(payload, "SCENARIO_CHALLENGE", 1)
        self.assertEqual(normalized["payload"]["correct_option"], "B")
        self.assertEqual(len(normalized["payload"]["options"]), 4)

        payload["options"] = payload["options"][:3]
        with self.assertRaises(AiActivityGenerationError):
            normalize_generated_activity(payload, "SCENARIO_CHALLENGE", 1)

    def test_item_counts_are_clamped_per_type_and_stem_types_rejected(self):
        self.assertEqual(normalize_item_count("MATCHING", 99), 15)
        self.assertEqual(normalize_item_count("WORD_SCRAMBLE", 0), 3)
        self.assertEqual(normalize_item_count("CATEGORIZATION", 99), 20)
        self.assertEqual(normalize_item_count("SCENARIO_CHALLENGE", 9), 1)
        with self.assertRaises(AiActivityGenerationError):
            normalize_generated_activity({"questions": []}, "EQUATION_PUZZLE", 5)


class FacultyAiActivityGenerateTests(TestCase):
    def setUp(self):
        self.academic_year = AcademicYear.get_active()
        self.faculty_user = User.objects.create_user(
            username="ai-activity-faculty",
            password="test-pass-123",
            is_faculty=True,
        )
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user,
            employee_id="AI-ACT-EMP-1",
            department="HUMSS",
        )
        self.section = Section.objects.create(
            strand="HUMSS",
            year_level="11",
            name="AI-ACT-TEST",
        )
        self.section.subject_teachers.add(self.faculty)
        self.subject = SubjectContainer.objects.create(
            academic_year=self.academic_year,
            strand="HUMSS",
            year_level="11",
            quarter=SubjectContainer.QUARTER_FIRST,
            name="AI Activity Test Subject",
        )
        self.subject.assigned_faculty.add(self.faculty)
        self.lesson = Lesson.objects.create(
            faculty=self.faculty,
            academic_year=self.academic_year,
            subject=self.subject,
            title="Civics Module",
            lesson_type="PDF",
            file_attachment="lessons/files/civics.pdf",
        )
        self.generated = GeneratedActivity(
            title="Civics Matching",
            description="Match the terms.",
            instructions="Match each term with its definition.",
            activity_type="MATCHING",
            difficulty="MEDIUM",
            year_level="11",
            item_count=3,
            payload={
                "pairs": [
                    {"left": "Democracy", "right": "Rule by the people", "source_snippet": "Democracy is rule by the people."},
                    {"left": "Freedom", "right": "Liberty", "source_snippet": "Freedom means liberty."},
                    {"left": "Justice", "right": "Fairness", "source_snippet": "Justice is fairness."},
                ]
            },
        )

    def _post_generate(self, **overrides):
        data = {
            "subject_id": str(self.subject.id),
            "lesson_id": str(self.lesson.id),
            "activity_type": "MATCHING",
            "item_count": "3",
            "category_count": "3",
            "difficulty": "MEDIUM",
            "topic": "civics",
        }
        data.update(overrides)
        extracted = ExtractedPdfText(text="Module text about democracy.", page_count=4, character_count=1200)
        with patch("core.views.extract_text_from_pdf", return_value=extracted), patch(
            "core.views.generate_activity_from_text", return_value=self.generated
        ) as mock_generate:
            response = self.client.post(reverse("faculty_ai_activity_generate"), data)
        return response, mock_generate

    def test_activities_page_shows_ai_panel_for_selected_humss_subject(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "HUMSS"
        session.save()
        url = (
            reverse("faculty_activities")
            + f"?grade=11&quarter=FIRST&subject={self.subject.id}&open=create"
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["ai_humss_subject"])
        self.assertIn(self.lesson, list(response.context["ai_pdf_modules"]))
        self.assertContains(response, 'id="ai-activity-panel"')
        self.assertContains(response, "Generate Activity From Uploaded Modules")
        self.assertContains(response, "generateAiActivity()")

    def test_anonymous_request_is_rejected(self):
        response = self.client.post(reverse("faculty_ai_activity_generate"), {})
        self.assertEqual(response.status_code, 401)

    def test_student_request_is_rejected(self):
        student_user = User.objects.create_user(username="ai-activity-student", is_student=True)
        self.client.force_login(student_user)
        response = self.client.post(reverse("faculty_ai_activity_generate"), {})
        self.assertEqual(response.status_code, 403)

    def test_faculty_can_generate_matching_preview_from_owned_module(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "HUMSS"
        session.save()
        response, mock_generate = self._post_generate()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["activity_type"], "MATCHING")
        self.assertEqual(data["year_level"], "11")
        self.assertEqual(len(data["pairs"]), 3)
        self.assertEqual(data["source"]["page_count"], 4)
        mock_generate.assert_called_once()
        self.assertEqual(mock_generate.call_args.kwargs["topic"], "civics")

    def test_stem_activity_type_is_rejected_for_ai_generation(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "HUMSS"
        session.save()
        response, _ = self._post_generate(activity_type="EQUATION_PUZZLE")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["ok"])

    def test_other_faculty_module_is_rejected(self):
        other_user = User.objects.create_user(username="ai-activity-other", is_faculty=True)
        other_faculty = FacultyProfile.objects.create(
            user=other_user, employee_id="AI-ACT-EMP-2", department="HUMSS"
        )
        other_lesson = Lesson.objects.create(
            faculty=other_faculty,
            academic_year=self.academic_year,
            subject=self.subject,
            title="Other Module",
            lesson_type="PDF",
            file_attachment="lessons/files/other.pdf",
        )
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "HUMSS"
        session.save()
        response, _ = self._post_generate(lesson_id=str(other_lesson.id))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["ok"])

    def test_generated_payload_saves_as_draft_through_existing_create_flow(self):
        self.client.force_login(self.faculty_user)
        session = self.client.session
        session["selected_working_strand"] = "HUMSS"
        session.save()
        response, _ = self._post_generate()
        self.assertEqual(response.status_code, 200)
        pairs = response.json()["pairs"]

        create_response = self.client.post(
            reverse("faculty_activity_create"),
            {
                "title": "Civics Matching",
                "description": "Match the terms.",
                "instructions": "Match each term with its definition.",
                "activity_type": "MATCHING",
                "subject_id": str(self.subject.id),
                "section_ids": [str(self.section.id)],
                "xp_reward": "50",
                "required_xp_to_unlock": "0",
                "status": "DRAFT",
                "matching_left": [pair["left"] for pair in pairs],
                "matching_right": [pair["right"] for pair in pairs],
            },
        )
        self.assertEqual(create_response.status_code, 302)
        created = InteractiveActivity.objects.get(title="Civics Matching")
        self.assertEqual(created.status, "DRAFT")
        self.assertEqual(created.activity_type, "MATCHING")
        self.assertEqual(len(created.activity_config["pairs"]), 3)
        self.assertTrue(all(pair.get("id") for pair in created.activity_config["pairs"]))
