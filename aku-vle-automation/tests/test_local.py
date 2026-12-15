"""Checks that do not need a Moodle login."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config import Config
from modules import initial_activity_type, interpret_completion
from progress import ProgressStore, merge_status
from quiz_handler import relevant_passages
from util import activity_key, normalize_activity_url, normalize_course_url


class UrlTests(unittest.TestCase):
    def test_course_url_drops_extra_query(self):
        url = "https://vle.aku.edu/course/view.php?id=42&section=3"
        self.assertEqual(normalize_course_url(url), "https://vle.aku.edu/course/view.php?id=42")

    def test_activity_key_uses_module_id(self):
        url = "https://vle.aku.edu/mod/quiz/view.php?id=99&sesskey=abc"
        self.assertEqual(activity_key(url, "Week 1", "Quiz"), normalize_activity_url(url))
        self.assertIn("id=99", activity_key(url, "Week 1", "Quiz"))
        self.assertNotIn("sesskey", activity_key(url, "Week 1", "Quiz"))


class CompletionTests(unittest.TestCase):
    def test_not_completed_is_not_treated_as_completed(self):
        self.assertEqual(interpret_completion("Not completed: Video", "", ""), "incomplete")

    def test_completed_label(self):
        self.assertEqual(interpret_completion("Completed: Video", "", ""), "completed")

    def test_mark_as_not_done_means_already_done(self):
        self.assertEqual(interpret_completion("Mark as not done", "", ""), "completed")

    def test_mark_as_done_means_incomplete(self):
        self.assertEqual(interpret_completion("Mark as done", "", ""), "incomplete")

    def test_blank_is_untracked(self):
        self.assertEqual(interpret_completion("", "activity quiz", ""), "none")

    def test_video_url_is_classified_before_opening(self):
        self.assertEqual(
            initial_activity_type("url", "Lecture", "https://aku.hosted.panopto.com/Panopto/Pages/Viewer.aspx"),
            "video",
        )
        self.assertEqual(initial_activity_type("resource", "Syllabus.pdf", "https://vle.aku.edu/mod/resource/view.php?id=5"), "pdf")
        self.assertEqual(initial_activity_type("quiz", "Check", "https://vle.aku.edu/mod/quiz/view.php?id=8"), "quiz")


class ProgressTests(unittest.TestCase):
    def test_moodle_complete_wins_and_needs_user_is_kept(self):
        self.assertEqual(merge_status("pending", "completed", False), "completed")
        self.assertEqual(merge_status("needs_user", "incomplete", False), "needs_user")
        self.assertEqual(merge_status("completed", "none", False), "completed")
        self.assertEqual(merge_status("completed", "incomplete", False), "needs_user")
        self.assertEqual(merge_status("pending", "incomplete", True), "locked")

    def test_database_round_trip(self):
        store_dir = tempfile.TemporaryDirectory()
        self.addCleanup(store_dir.cleanup)
        cfg = Config()

        class TempConfig(Config):
            @property
            def data_dir(self) -> Path:
                return Path(store_dir.name)

            @property
            def db_path(self) -> Path:
                return self.data_dir / "progress.db"

        store = ProgressStore(TempConfig())
        store.upsert_course("Anatomy", "https://vle.aku.edu/course/view.php?id=9")
        status = store.sync_activity(
            {
                "course_url": "https://vle.aku.edu/course/view.php?id=9",
                "course_name": "Anatomy",
                "section": "Week 1",
                "name": "Intro",
                "activity_type": "link",
                "modtype": "url",
                "url": "https://vle.aku.edu/mod/url/view.php?id=3",
                "activity_key": "https://vle.aku.edu/mod/url/view.php?id=3",
                "position": 0,
                "moodle_completion": "incomplete",
                "locked": False,
            }
        )
        self.assertEqual(status, "pending")
        store.mark(
            "https://vle.aku.edu/course/view.php?id=9",
            "https://vle.aku.edu/mod/url/view.php?id=3",
            "completed",
            activity_type="video",
            note="Video ended and Moodle shows completed.",
        )
        kept = store.sync_activity(
            {
                "course_url": "https://vle.aku.edu/course/view.php?id=9",
                "course_name": "Anatomy",
                "section": "Week 1",
                "name": "Intro",
                "activity_type": "link",
                "modtype": "url",
                "url": "https://vle.aku.edu/mod/url/view.php?id=3",
                "activity_key": "https://vle.aku.edu/mod/url/view.php?id=3",
                "position": 0,
                "moodle_completion": "none",
                "locked": False,
            }
        )
        self.assertEqual(kept, "completed")
        row = store.get_activity("https://vle.aku.edu/course/view.php?id=9", "https://vle.aku.edu/mod/url/view.php?id=3")
        self.assertEqual(row["activity_type"], "video")
        self.assertEqual(store.counts()["videos_completed"], 1)
        store.close()


class ScormQuizTests(unittest.TestCase):
    def test_parse_storyline_review_screen(self):
        from scorm_quiz import parse_quiz_screen

        blob = """
        Let's Review
        Who can give informed consent for a patient who is unconscious or under 18 years of age?
        1. Any hospital staff member
        2. The patient only
        3. Next of kin or legally authorized surrogate aged 18 years or above
        4. Another patient
        Submit
        """
        parsed = parse_quiz_screen(blob)
        self.assertIsNotNone(parsed)
        question, options = parsed
        self.assertIn("consent", question.lower())
        self.assertEqual(len(options), 4)

    def test_informed_consent_question_picks_surrogate(self):
        from scorm_quiz import pick_best_option

        question = "Who can give informed consent for a patient who is unconscious or under 18 years of age?"
        options = [
            "Any hospital staff member",
            "The patient only",
            "Next of kin or legally authorized surrogate aged 18 years or above",
            "Another patient",
        ]
        self.assertEqual(pick_best_option(question, options), 2)

    def test_site_marking_still_required_skips_exemptions(self):
        from scorm_quiz import parse_quiz_screen, pick_best_option

        question = "In which situation is site marking still required?"
        options = [
            "Premature infants, where the mark may cause a permanent tattoo",
            "Teeth",
            "Cardiac catheterization with non-predetermined insertion site",
            "A procedure involving laterality, such as left versus right",
        ]
        self.assertEqual(pick_best_option(question, options), 3)
        self.assertNotEqual(pick_best_option(question, options, exclude=[options[2]]), 2)

        menu = """
        MENU
        Exemptions for Site Marking
        Multiple Choice Question
        1. Premature infants
        2. Teeth
        Site marking is not required for single-organ cases.
        """
        self.assertIsNone(parse_quiz_screen(menu))
        feedback = """
        Let's Review
        Incorrect
        That is incorrect. Please try again.
        Try Again
        """
        self.assertIsNone(parse_quiz_screen(feedback))

    def test_second_timeout_is_same_patient_different_surgeons(self):
        from scorm_quiz import merge_wrapped_options, pick_best_option

        question = "When is a Second Time-Out required?"
        options = [
            "When the same surgeon performs multiple procedures on different patients",
            "When multiple procedures are performed on the same patient by different surgeons",
            "Only for emergency procedures",
            "For outpatient procedures without anesthesia",
        ]
        self.assertEqual(pick_best_option(question, options), 1)
        wrapped = merge_wrapped_options(
            [
                "When multiple procedures are performed on the same patient by different",
                "surgeons",
                "Only for emergency procedures",
            ]
        )
        self.assertEqual(wrapped[0], options[1])


class QuizHelpTests(unittest.TestCase):
    def test_related_passage_is_a_source_excerpt_not_a_chosen_option(self):
        materials = [
            {
                "activity_name": "Reading",
                "excerpt": "The pancreas secretes insulin from the islets of Langerhans. "
                "Insulin lowers the level of glucose in the blood.",
            }
        ]
        found = relevant_passages(
            "Which cells secrete insulin from the islets of Langerhans?",
            materials,
        )
        self.assertEqual(len(found), 1)
        self.assertIn("insulin", found[0][1].lower())


class CatalogueTests(unittest.TestCase):
    def test_zero_percent_starts_and_any_progress_does_not(self):
        from catalogue import pick_search_hit, should_start

        self.assertTrue(should_start(0, False))
        self.assertFalse(should_start(15, False))
        self.assertFalse(should_start(None, False))
        self.assertTrue(should_start(None, True))
        self.assertFalse(should_start(40, True))
        links = [
            {"href": "https://vle.aku.edu/course/view.php?id=1", "text": "Fire Safety"},
            {"href": "https://vle.aku.edu/course/view.php?id=2", "text": "Personal Security Awareness (PSA)"},
        ]
        self.assertEqual(
            pick_search_hit("Personal Security Awareness", links),
            "https://vle.aku.edu/course/view.php?id=2",
        )


class ConfigSafetyTests(unittest.TestCase):
    def test_config_file_has_no_password_field(self):
        text = (Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8").lower()
        self.assertNotIn("password:" , text.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
