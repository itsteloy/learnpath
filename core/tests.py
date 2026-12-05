import json

from django.contrib.messages import get_messages
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import (
    AcademicYear,
    ActivitySubmission,
    FacultyProfile,
    InteractiveActivity,
    PhaserGameSession,
    Section,
    StudentProfile,
    SubjectContainer,
    User,
)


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
        self.assertIn("matching-game.js?v=3", html)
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
        self.assertContains(page, "phaser-activity-game.js?v=5")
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
