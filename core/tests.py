import json

from django.test import Client, TestCase
from django.urls import reverse

from core.models import (
    AcademicYear,
    ActivitySubmission,
    FacultyProfile,
    InteractiveActivity,
    Section,
    StudentProfile,
    SubjectContainer,
    User,
)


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

    def test_partial_match_does_not_complete_or_award_xp(self):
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
        self.assertFalse(data["completed"])
        self.assertEqual(data["score"], 1)
        self.assertEqual(data["lives_remaining"], 4)
        self.assertEqual(data["status"], "ACTIVE")
        self.assertFalse(ActivitySubmission.objects.filter(activity=self.activity).exists())

        self.student.refresh_from_db()
        self.assertEqual(self.student.xp, 0)

    def test_full_match_completes_and_awards_xp_once(self):
        correct = {pair["id"]: pair["right"] for pair in self.pairs}

        first = self._student_match(correct)
        self.assertEqual(first.status_code, 200)
        first_data = first.json()
        self.assertTrue(first_data["completed"])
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
