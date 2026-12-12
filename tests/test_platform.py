"""Comprehensive end-to-end API and unit tests for Open Book Exam."""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import database  # noqa: E402
import parsers  # noqa: E402
import server  # noqa: E402


class _MockSocket:
    def __init__(self, raw_request: bytes):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes):
        self._wfile.write(data)


def invoke_handler(method: str, path: str, body=None, token: str | None = None):
    payload_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
    lines = [
        f"{method} {path} HTTP/1.1",
        "Host: 127.0.0.1:8080",
        "Content-Type: application/json",
        f"Content-Length: {len(payload_bytes)}",
    ]
    if token:
        lines.append(f"Authorization: Bearer {token}")
    raw_req = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + payload_bytes

    sock = _MockSocket(raw_req)
    server.ExamRequestHandler(sock, ("127.0.0.1", 0), None)
    raw_resp = sock._wfile.getvalue().decode("utf-8", errors="replace")
    header_part, _, body_part = raw_resp.partition("\r\n\r\n")
    status_line = header_part.splitlines()[0]
    status_code = int(status_line.split(" ")[1])
    try:
        data = json.loads(body_part)
    except Exception:
        data = body_part
    return status_code, data, header_part


class TestOpenBookExamPlatform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp_dir.name, "test_exam.db")
        cls._orig_env = dict(os.environ)

        os.environ["EXAM_DB_PATH"] = cls.db_path
        os.environ["ADMIN_SETUP_KEY"] = "TEST-ADMIN-KEY-999"
        os.environ["ADMIN_NAME"] = "Test Admin"
        os.environ["ADMIN_EMAIL"] = "testadmin@example.com"
        os.environ["ADMIN_PASSWORD"] = "TestAdminPass!1"
        os.environ["GOOGLE_CLIENT_ID"] = "test-google-client-id.apps.googleusercontent.com"

        database.init_db(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls._orig_env)
        cls.tmp_dir.cleanup()

    def api(self, method: str, path: str, body=None, token: str | None = None):
        status, data, _ = invoke_handler(method, path, body=body, token=token)
        return status, data

    def test_01_health_config_and_auth_flows(self):
        # Health & config endpoints + security headers
        status, health, hdrs = invoke_handler("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertIn("X-Content-Type-Options: nosniff", hdrs)
        self.assertIn("X-Frame-Options: DENY", hdrs)

        status, cfg = self.api("GET", "/api/auth/config")
        self.assertEqual(status, 200)
        self.assertTrue(cfg["google_enabled"])
        self.assertEqual(cfg["google_client_id"], "test-google-client-id.apps.googleusercontent.com")

        # 1. Gmail signup requires valid gmail + password >= 6 chars
        status, _ = self.api("POST", "/api/auth/gmail-signup", {"username": "tester", "gmail": "user@yahoo.com", "password": "secret12"})
        self.assertEqual(status, 400)
        status, _ = self.api("POST", "/api/auth/gmail-signup", {"username": "tester", "gmail": "maya.dev@gmail.com", "password": "123"})
        self.assertEqual(status, 400)

        status, gm = self.api("POST", "/api/auth/gmail-signup", {"username": "maya_dev", "gmail": "maya.dev@gmail.com", "password": "secret12"})
        self.assertEqual(status, 201)
        self.assertEqual(gm["user"]["role"], "gmail_user")

        # Wrong password rejected; right password succeeds
        status, _ = self.api("POST", "/api/auth/gmail-login", {"gmail": "maya.dev@gmail.com", "password": "wrong"})
        self.assertEqual(status, 401)
        status, gm_login = self.api("POST", "/api/auth/gmail-login", {"gmail": "maya.dev@gmail.com", "password": "secret12"})
        self.assertEqual(status, 200)
        self.assertTrue(gm_login["token"])

        # 2. Real Google OAuth verification flow (mocking Google tokeninfo HTTPS call)
        mock_google_resp = io.BytesIO(json.dumps({
            "aud": "test-google-client-id.apps.googleusercontent.com",
            "iss": "https://accounts.google.com",
            "email": "oauth.learner@gmail.com",
            "email_verified": "true",
            "name": "OAuth Learner",
            "sub": "1122334455",
            "exp": "9999999999",
        }).encode("utf-8"))
        mock_google_resp.__enter__ = lambda s: s
        mock_google_resp.__exit__ = lambda s, *a: False

        with patch("urllib.request.urlopen", return_value=mock_google_resp):
            status, g_res = self.api("POST", "/api/auth/google", {"credential": "valid.mock.jwt.token.string.here"})
        self.assertEqual(status, 201)
        self.assertEqual(g_res["user"]["email"], "oauth.learner@gmail.com")
        self.assertEqual(g_res["user"]["role"], "gmail_user")

        # Google-only account cannot log in via empty password on password form
        status, _ = self.api("POST", "/api/auth/gmail-login", {"gmail": "oauth.learner@gmail.com", "password": ""})
        self.assertEqual(status, 401)

        # 3. Admin login + Admin pre-inserts student -> Student activates without Gmail
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        # Admin inserts student ID + batch + key (without filling student name)
        status, stu_ins = self.api("POST", "/api/admin/students", {
            "student_id": "STU-TEST-101",
            "registration_key": "KEY-TEST-101",
            "class_name": "CS-1",
            "section_name": "A",
            "campus_type": "In-Campus",
        }, token=adm_token)
        self.assertEqual(status, 201)
        self.assertEqual(stu_ins["user"]["registration_key"], "KEY-TEST-101")

        # Unknown student blocked
        status, _ = self.api("POST", "/api/auth/student-signup", {
            "student_id": "UNKNOWN-999", "full_name": "Nobody", "registration_key": "KEY-TEST-101", "password": "Password1"
        })
        self.assertEqual(status, 404)

        # Wrong registration key blocked
        status, _ = self.api("POST", "/api/auth/student-signup", {
            "student_id": "STU-TEST-101", "full_name": "Student One", "registration_key": "WRONG-KEY", "password": "MyPassword1"
        })
        self.assertEqual(status, 403)

        # Pre-inserted student activates without Gmail by entering Student ID, Full Name, Key, and Password
        status, stu = self.api("POST", "/api/auth/student-signup", {
            "student_id": "STU-TEST-101",
            "full_name": "Test Student One",
            "registration_key": "KEY-TEST-101",
            "password": "MyPassword1",
        })
        self.assertEqual(status, 200)
        self.assertEqual(stu["user"]["username"], "Test Student One")
        self.assertIsNone(stu["user"]["email"])

        # Re-activating fails; login succeeds
        status, _ = self.api("POST", "/api/auth/student-signup", {
            "student_id": "STU-TEST-101", "full_name": "Test Student One", "registration_key": "KEY-TEST-101", "password": "MyPassword1"
        })
        self.assertEqual(status, 409)
        status, _ = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)

        # 4. Admin signup blocked without key; succeeds with valid key
        status, _ = self.api("POST", "/api/auth/admin-signup", {
            "username": "Hacker", "email": "h@test.com", "password": "Password123", "admin_key": "WRONG-KEY"
        })
        self.assertEqual(status, 403)
        status, adm2 = self.api("POST", "/api/auth/admin-signup", {
            "username": "Second Admin", "email": "adm2@example.com", "password": "Password123", "admin_key": "TEST-ADMIN-KEY-999"
        })
        self.assertEqual(status, 201)
        self.assertEqual(adm2["user"]["role"], "admin")

    def test_02_parsers_and_section_type_enforcement(self):
        for fmt, fname in [("json", "sample_exam.json"), ("csv", "sample_questions.csv"), ("txt", "sample_exam.txt")]:
            fpath = os.path.join(ROOT_DIR, "sample_formats", fname)
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            if fmt == "json":
                parsed = parsers.parse_json_payload(content)
            elif fmt == "csv":
                parsed = parsers.parse_csv_payload(content)
            else:
                parsed = parsers.parse_txt_payload(content)
            self.assertEqual(parsed["mode"], "full_exam")
            self.assertGreaterEqual(len(parsed["sections"]), 2)

        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        status, ex_res = self.api("POST", "/api/admin/exams", {
            "title": "Enforcement Test Exam",
            "subject": "Logic",
            "scope": "Chapter",
            "level": "Basic",
            "timing_mode": "overall",
            "total_time_seconds": 300,
            "status": "draft",
            "sections": [
                {"title": "MCQ Only", "question_type": "single_choice", "marks_per_question": 4, "negative_marks": 1}
            ],
        }, token=adm_token)
        self.assertEqual(status, 201)
        sec_id = ex_res["exam"]["sections"][0]["id"]

        status, _ = self.api("POST", f"/api/admin/sections/{sec_id}/questions", {
            "question_type": "numerical",
            "prompt": "2+2?",
            "correct_answer": "4",
        }, token=adm_token)
        self.assertEqual(status, 400)

        for fmt, fname in [("txt", "sample_exam.txt"), ("json", "sample_exam.json"), ("csv", "sample_questions.csv")]:
            with open(os.path.join(ROOT_DIR, "sample_formats", fname), "r", encoding="utf-8") as f:
                content = f.read()
            status, imp = self.api("POST", "/api/admin/import/commit", {"format": fmt, "content": content}, token=adm_token)
            self.assertEqual(status, 201)
            self.assertGreaterEqual(imp["inserted_questions"], 2)

    def test_03_exam_randomization_grading_and_analytics(self):
        status, stu = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)
        token = stu["token"]

        status, pub = self.api("GET", "/api/public/exams")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(pub["exams"]), 3)

        status, attempt = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=token)
        self.assertEqual(status, 200)
        attempt_id = attempt["attempt_id"]
        exam = attempt["exam"]
        self.assertEqual(len(exam["sections"]), 5)

        for sec in exam["sections"]:
            for q in sec["questions"]:
                self.assertNotIn("correct_answer", q)
                self.assertNotIn("solution", q)

        conn = database.get_connection(self.db_path)
        q_rows = conn.execute("SELECT id, section_id, question_type, correct_answer_json FROM questions WHERE exam_id = 1").fetchall()
        conn.close()

        answers = {}
        q_times = {}
        for qr in q_rows:
            qid = str(qr["id"])
            q_times[qid] = 25
            qt = qr["question_type"]
            corr = json.loads(qr["correct_answer_json"])
            if qt in ("single_choice", "multi_choice"):
                answers[qid] = corr
            elif qt == "numerical":
                answers[qid] = str(corr["value"])
            elif qt == "one_word":
                answers[qid] = corr[0].upper()
            elif qt == "true_false":
                answers[qid] = "False" if corr == "True" else "True"

        status, result = self.api("POST", f"/api/attempts/{attempt_id}/submit", {
            "answers": answers,
            "question_times": q_times,
            "total_time_spent_seconds": 275,
        }, token=token)
        self.assertEqual(status, 200)

        self.assertEqual(result["summary"]["total_score"], 35.0)
        self.assertEqual(result["summary"]["negative_deducted"], 1.0)
        self.assertEqual(result["summary"]["correct_count"], 9)
        self.assertEqual(result["summary"]["incorrect_count"], 2)
        self.assertEqual(len(result["solutions"]), 11)

        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        status, ana = self.api("GET", "/api/admin/analytics/exams/1?campus_type=In-Campus", token=adm["token"])
        self.assertEqual(status, 200)
        self.assertTrue(all(a["campus_type"] == "In-Campus" for a in ana["attempts"]))

    def test_04_static_homepage_serving(self):
        status, raw_resp, hdrs = invoke_handler("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Open Book", raw_resp)
        self.assertIn("X-Content-Type-Options: nosniff", hdrs)

    def test_05_partial_marking_admin_restrictions_blocking_and_recalc(self):
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        status, _ = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=adm_token)
        self.assertEqual(status, 403)

        status, ex_res = self.api("POST", "/api/admin/exams", {
            "title": "Partial & Recalc Exam",
            "subject": "CS",
            "scope": "Chapter",
            "level": "Basic",
            "timing_mode": "unrestricted",
            "status": "live",
            "sections": [
                {"title": "Multi Section", "question_type": "multi_choice", "marks_per_question": 1.0, "negative_marks": 0.25}
            ],
        }, token=adm_token)
        self.assertEqual(status, 201)
        eid = ex_res["exam"]["id"]
        sid = ex_res["exam"]["sections"][0]["id"]

        opts = [{"id": "A", "text": "Opt 1"}, {"id": "B", "text": "Opt 2"}, {"id": "C", "text": "Opt 3"}, {"id": "D", "text": "Opt 4"}]
        status, q1_res = self.api("POST", f"/api/admin/sections/{sid}/questions", {
            "question_type": "multi_choice", "prompt": "Q1", "options": opts, "correct_answer": ["A", "C"]
        }, token=adm_token)
        q1_id = q1_res["exam"]["sections"][0]["questions"][0]["id"]

        status, q2_res = self.api("POST", f"/api/admin/sections/{sid}/questions", {
            "question_type": "multi_choice", "prompt": "Q2", "options": opts, "correct_answer": ["A", "C"]
        }, token=adm_token)
        q2_id = [q["id"] for q in q2_res["exam"]["sections"][0]["questions"] if q["id"] != q1_id][0]

        status, q3_res = self.api("POST", f"/api/admin/sections/{sid}/questions", {
            "question_type": "multi_choice", "prompt": "Q3", "options": opts, "correct_answer": ["A", "C"]
        }, token=adm_token)
        q3_id = [q["id"] for q in q3_res["exam"]["sections"][0]["questions"] if q["id"] not in (q1_id, q2_id)][0]

        status, stu = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)
        stu_token = stu["token"]
        stu_uid = stu["user"]["id"]

        status, att = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=stu_token)
        att_id = att["attempt_id"]

        status, res = self.api("POST", f"/api/attempts/{att_id}/submit", {
            "answers": {str(q1_id): ["A", "C"], str(q2_id): ["A"], str(q3_id): ["A", "D"]},
            "total_time_spent_seconds": 60,
        }, token=stu_token)
        self.assertEqual(status, 200)
        self.assertEqual(res["summary"]["total_score"], 1.0)
        self.assertEqual(res["summary"]["max_score"], 3.0)

        # Admin removes Q3 -> result recalculates to 1.25 / 2.0
        status, _ = self.api("DELETE", f"/api/admin/questions/{q3_id}", token=adm_token)
        self.assertEqual(status, 200)
        status, res_after = self.api("GET", f"/api/attempts/{att_id}/result", token=stu_token)
        self.assertEqual(status, 200)
        self.assertEqual(res_after["summary"]["total_score"], 1.25)
        self.assertEqual(res_after["summary"]["max_score"], 2.0)

        # Admin blocks & unblocks student
        status, _ = self.api("PUT", f"/api/admin/students/{stu_uid}", {"is_blocked": True, "block_reason": "Rule violation"}, token=adm_token)
        self.assertEqual(status, 200)
        status, _ = self.api("GET", "/api/auth/me", token=stu_token)
        self.assertEqual(status, 401)
        status, _ = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 403)

        status, _ = self.api("PUT", f"/api/admin/students/{stu_uid}", {"is_blocked": False}, token=adm_token)
        self.assertEqual(status, 200)
        status, _ = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)

    def test_06_attempt_limits_and_proctor_logging(self):
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        status, stu = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)
        stu_token = stu["token"]
        stu_uid = stu["user"]["id"]

        # Exam 1 already has 1 submitted attempt from test_03 and default max_attempts == 1 -> second attempt MUST be blocked (403)
        status, err_res = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 403)
        self.assertIn("Attempt limit reached", err_res["error"])

        # Admin checks attempt-limits endpoint and grants selected user override = 2
        status, lim_data = self.api("GET", "/api/admin/exams/1/attempt-limits", token=adm_token)
        self.assertEqual(status, 200)
        self.assertEqual(lim_data["max_attempts"], 1)

        status, upd_ov = self.api("PUT", "/api/admin/exams/1/attempt-limits", {
            "user_ids": [stu_uid],
            "user_max_attempts": 2,
        }, token=adm_token)
        self.assertEqual(status, 200)

        # Student can now start attempt #2 and submit with proctor violation log
        status, att2 = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 200)
        att2_id = att2["attempt_id"]

        status, sub2 = self.api("POST", f"/api/attempts/{att2_id}/submit", {
            "answers": {},
            "proctor_warnings": 2,
            "auto_submitted_reason": "Proctoring violation: Repeated tab or application switch detected.",
            "total_time_spent_seconds": 12,
        }, token=stu_token)
        self.assertEqual(status, 200)
        self.assertEqual(sub2["summary"]["proctor_warnings"], 2)
        self.assertIn("Repeated tab", sub2["summary"]["auto_submitted_reason"])

        # Attempt #3 is blocked again (2/2 used)
        status, _ = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 403)

        # Admin raises global attempt limit to 0 (unlimited) -> student can start attempt #3 if override cleared
        status, _ = self.api("PUT", "/api/admin/exams/1/attempt-limits", {
            "global_max_attempts": 0,
            "clear_overrides": True,
        }, token=adm_token)
        self.assertEqual(status, 200)
        status, att3 = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 200)

    def test_07_proctoring_freeze_admin_resume_finish_and_timeout(self):
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        status, stu = self.api("POST", "/api/auth/student-login", {"student_id": "STU-TEST-101", "password": "MyPassword1"})
        self.assertEqual(status, 200)
        stu_token = stu["token"]

        # Start timed Exam 2 (900s overall)
        status, att = self.api("POST", "/api/exams/2/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 200)
        att_id = att["attempt_id"]
        first_q = att["exam"]["sections"][0]["questions"][0]
        qid_str = str(first_q["id"])
        chosen = first_q["options"][0]["id"]

        # Freeze attempt (simulating >15s or 2nd violation) with 120s spent -> 780s remaining
        status, frz = self.api("POST", f"/api/attempts/{att_id}/freeze", {
            "reason": "Tab switching detected - Unfair means",
            "answers": {qid_str: chosen},
            "total_time_spent_seconds": 120,
            "proctor_warnings": 2,
        }, token=stu_token)
        self.assertEqual(status, 200)
        self.assertTrue(frz["is_frozen"])
        self.assertLessEqual(frz["remaining_seconds"], 780)
        self.assertGreater(frz["remaining_seconds"], 770)

        # Student cannot save answers or submit while frozen before timer runs out
        status, _ = self.api("POST", f"/api/attempts/{att_id}/save", {"answers": {qid_str: "D"}}, token=stu_token)
        self.assertEqual(status, 403)
        status, _ = self.api("POST", f"/api/attempts/{att_id}/submit", {}, token=stu_token)
        self.assertEqual(status, 403)

        # Admin sees frozen attempt in Proctoring Monitor
        status, proc = self.api("GET", "/api/admin/proctoring", token=adm_token)
        self.assertEqual(status, 200)
        self.assertTrue(any(f["attempt_id"] == att_id for f in proc["frozen"]))

        # Admin clicks RESUME -> exact 120s elapsed (780s remaining) & retained answer restored!
        status, res_att = self.api("POST", f"/api/admin/attempts/{att_id}/resume", {}, token=adm_token)
        self.assertEqual(status, 200)
        self.assertFalse(res_att["is_frozen"])
        self.assertEqual(res_att["total_time_spent_seconds"], 120)
        self.assertEqual(res_att["resume_count"], 1)

        # Resuming attempt payload retains the student's saved answer
        status, reloaded = self.api("POST", "/api/exams/2/start", {"force_new": False}, token=stu_token)
        self.assertEqual(status, 200)
        reloaded_q = next(q for q in reloaded["exam"]["sections"][0]["questions"] if q["id"] == first_q["id"])
        self.assertEqual(reloaded_q["user_answer"], chosen)

        # Freeze again and Admin clicks FINISH -> instant submit!
        status, _ = self.api("POST", f"/api/attempts/{att_id}/freeze", {
            "reason": "Window minimized - Unfair means",
            "total_time_spent_seconds": 150,
            "proctor_warnings": 2,
        }, token=stu_token)
        self.assertEqual(status, 200)
        status, fin = self.api("POST", f"/api/admin/attempts/{att_id}/finish", {}, token=adm_token)
        self.assertEqual(status, 200)
        self.assertIn("Finished by Administrator", fin["summary"]["auto_submitted_reason"])

        # Test auto-submit when frozen timer expires with no admin action
        status, _ = self.api("PUT", "/api/admin/exams/2/attempt-limits", {"global_max_attempts": 0}, token=adm_token)
        self.assertEqual(status, 200)
        status, att_exp = self.api("POST", "/api/exams/2/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 200)
        att_exp_id = att_exp["attempt_id"]
        status, _ = self.api("POST", f"/api/attempts/{att_exp_id}/freeze", {
            "reason": "Tab switch timeout check",
            "total_time_spent_seconds": 900,  # 0s remaining!
            "proctor_warnings": 2,
        }, token=stu_token)
        self.assertEqual(status, 200)
        status, live_exp = self.api("GET", f"/api/attempts/{att_exp_id}/status", token=stu_token)
        self.assertEqual(status, 200)
        self.assertEqual(live_exp["status"], "submitted")
        self.assertIn("Timer expired while frozen", live_exp["auto_submitted_reason"])

    def test_08_lifecycle_practice_categories_live_monitor_and_matrix_analytics(self):
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        # Create CS-category student and non-CS student
        status, _ = self.api("POST", "/api/admin/students", {
            "student_id": "CS-STU-01",
            "registration_key": "KEY-CS01",
            "category_tag": "Computer Science",
            "campus_type": "In-Campus",
        }, token=adm_token)
        self.assertEqual(status, 201)
        status, cs_signup = self.api("POST", "/api/auth/student-signup", {
            "student_id": "CS-STU-01",
            "registration_key": "KEY-CS01",
            "full_name": "Ada Lovelace",
            "password": "PassWord1",
        })
        self.assertEqual(status, 200)
        cs_token = cs_signup["token"]

        status, phy_signup = self.api("POST", "/api/auth/gmail-signup", {
            "username": "Albert Physics",
            "email": "albert.phy@gmail.com",
            "password": "PassWord1",
        })
        self.assertEqual(status, 201)
        phy_token = phy_signup["token"]

        # 1. Create an UNPUBLISHED exam targeted to Computer Science
        status, ex_res = self.api("POST", "/api/admin/exams", {
            "title": "Algorithms Live Assessment",
            "subject": "Algorithms",
            "scope": "Unit",
            "level": "Advance",
            "timing_mode": "overall",
            "total_time_seconds": 600,
            "status": "unpublished",
            "target_category": "Computer Science",
            "sections": [{"title": "MCQ Sec", "question_type": "single_choice", "marks_per_question": 4, "negative_marks": 1}],
        }, token=adm_token)
        self.assertEqual(status, 201)
        eid = ex_res["exam"]["id"]
        sid = ex_res["exam"]["sections"][0]["id"]
        self.assertEqual(ex_res["exam"]["status"], "draft")
        self.assertEqual(ex_res["exam"]["lifecycle"], "unpublished")

        status, q1 = self.api("POST", f"/api/admin/sections/{sid}/questions", {
            "prompt": "Binary search time complexity?",
            "options": [{"id": "A", "text": "O(n)"}, {"id": "B", "text": "O(log n)"}, {"id": "C", "text": "O(n^2)"}],
            "correct_answer": "B",
        }, token=adm_token)
        self.assertEqual(status, 201)
        q1_id = q1["exam"]["sections"][0]["questions"][0]["id"]
        status, q2 = self.api("POST", f"/api/admin/sections/{sid}/questions", {
            "prompt": "BFS uses which structure?",
            "options": [{"id": "A", "text": "Stack"}, {"id": "B", "text": "Queue"}],
            "correct_answer": "B",
        }, token=adm_token)
        self.assertEqual(status, 201)

        # Unpublished exam is hidden from CS student & non-CS student
        status, cs_live = self.api("GET", "/api/public/exams?mode=live", token=cs_token)
        self.assertFalse(any(e["id"] == eid for e in cs_live["exams"]))
        status, _ = self.api("POST", f"/api/practice/{eid}/start", {}, token=cs_token)
        self.assertEqual(status, 403)

        # 2. Admin marks exam LIVE
        status, upd = self.api("PUT", f"/api/admin/exams/{eid}", {"status": "live"}, token=adm_token)
        self.assertEqual(status, 200)
        self.assertEqual(upd["exam"]["lifecycle"], "live")

        # CS student sees it in Live tab; non-CS user sees it ONLY in Practice tab (blocked from live start)
        status, cs_live = self.api("GET", "/api/public/exams?mode=live", token=cs_token)
        self.assertTrue(any(e["id"] == eid for e in cs_live["exams"]))
        status, phy_live = self.api("GET", "/api/public/exams?mode=live", token=phy_token)
        self.assertFalse(any(e["id"] == eid for e in phy_live["exams"]))
        status, phy_prac = self.api("GET", "/api/public/exams?mode=practice", token=phy_token)
        self.assertTrue(any(e["id"] == eid for e in phy_prac["exams"]))
        status, _ = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=phy_token)
        self.assertEqual(status, 403)

        # Non-CS user can practice the published category test with no DB storage or rank
        status, p_sess = self.api("POST", f"/api/practice/{eid}/start", {}, token=phy_token)
        self.assertEqual(status, 200)
        self.assertTrue(p_sess["practice_mode"])
        self.assertFalse(p_sess["proctoring_enabled"])
        status, p_eval = self.api("POST", f"/api/practice/{eid}/evaluate", {
            "answers": {str(q1_id): "B"},
            "total_time_spent_seconds": 35,
            "question_order": p_sess["question_order"],
            "option_order": p_sess["option_order"],
        }, token=phy_token)
        self.assertEqual(status, 200)
        self.assertTrue(p_eval["is_practice"])
        self.assertIsNone(p_eval["ranking"])
        self.assertEqual(p_eval["summary"]["total_score"], 4.0)
        # Confirm ZERO DB attempts stored for Albert Physics
        status, phy_hist = self.api("GET", "/api/student/attempts", token=phy_token)
        self.assertEqual(len(phy_hist["attempts"]), 0)

        # 3. CS student starts live exam -> appears in Admin Live Test Monitor with stats!
        status, live_att = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=cs_token)
        self.assertEqual(status, 200)
        att_id = live_att["attempt_id"]
        status, _ = self.api("POST", f"/api/attempts/{att_id}/save", {
            "answers": {str(q1_id): "B"},
            "review_flags": {str(q1_id): True},
            "question_times": {str(q1_id): 14},
            "section_times": {str(sid): 22},
            "total_time_spent_seconds": 22,
            "current_section_index": 0,
        }, token=cs_token)
        self.assertEqual(status, 200)

        status, mon = self.api("GET", "/api/admin/live-candidates", token=adm_token)
        self.assertEqual(status, 200)
        cand = next(c for c in mon["candidates"] if c["attempt_id"] == att_id)
        self.assertEqual(cand["username"], "Ada Lovelace")
        self.assertEqual(cand["overall_remaining_seconds"], 578)
        self.assertEqual(cand["attempted_count"], 1)
        self.assertEqual(cand["marked_for_review_count"], 1)
        self.assertEqual(cand["unattempted_count"], 1)

        # CS student submits -> exam stays LIVE (Req #6: does NOT auto-move to Practice!)
        status, sub = self.api("POST", f"/api/attempts/{att_id}/submit", {
            "answers": {str(q1_id): "B"},
            "question_times": {str(q1_id): 18},
            "total_time_spent_seconds": 25,
        }, token=cs_token)
        self.assertEqual(status, 200)
        self.assertEqual(sub["summary"]["total_score"], 4.0)
        status, _ = self.api("POST", f"/api/practice/{eid}/start", {}, token=cs_token)
        self.assertEqual(status, 403)

        # 4. Admin Question Option Matrix + Concise Candidate Drilldown (Reqs #7 & #8)
        status, ana = self.api("GET", f"/api/admin/analytics/exams/{eid}", token=adm_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(ana["question_analysis"]), 2)
        q1_ana = next(q for q in ana["question_analysis"] if q["question_id"] == q1_id)
        b_opt = next(o for o in q1_ana["option_breakdown"] if o["option_id"] == "B")
        self.assertEqual(b_opt["count"], 1)
        self.assertTrue(b_opt["is_correct"])

        status, concise = self.api("GET", f"/api/admin/attempts/{att_id}/concise", token=adm_token)
        self.assertEqual(status, 200)
        self.assertEqual(concise["username"], "Ada Lovelace")
        self.assertEqual(len(concise["rows"]), 2)
        self.assertIn("O(log n)", concise["rows"][0]["selected_answer"])
        self.assertEqual(concise["rows"][0]["time_spent_seconds"], 18)

        # 5. Admin turns exam over to Attempted/Practice -> CS student can now practice unlimited times
        status, _ = self.api("PUT", f"/api/admin/exams/{eid}", {"status": "attempted"}, token=adm_token)
        self.assertEqual(status, 200)
        status, p2 = self.api("POST", f"/api/practice/{eid}/start", {}, token=cs_token)
        self.assertEqual(status, 200)
        status, _ = self.api("POST", f"/api/practice/{eid}/evaluate", {"answers": {str(q1_id): "A"}}, token=cs_token)
        self.assertEqual(status, 200)
        # CS student's stored DB attempt count remains 1 (practice was not saved)
        status, cs_hist = self.api("GET", "/api/student/attempts", token=cs_token)
        self.assertEqual(sum(1 for a in cs_hist["attempts"] if a["exam_id"] == eid), 1)

        # 6. Admin deletes exam -> completely wiped from DB and student stats!
        status, _ = self.api("DELETE", f"/api/admin/exams/{eid}", token=adm_token)
        self.assertEqual(status, 200)
        status, cs_hist_after = self.api("GET", "/api/student/attempts", token=cs_token)
        self.assertEqual(sum(1 for a in cs_hist_after["attempts"] if a["exam_id"] == eid), 0)

    def test_09_subjects_bilingual_bulk_and_response_bars(self):
        status, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(status, 200)
        adm_token = adm["token"]

        # 1. Subject CRUD
        status, sub_list = self.api("GET", "/api/admin/subjects", token=adm_token)
        self.assertEqual(status, 200)
        status, added = self.api("POST", "/api/admin/subjects", {"name": "Data Science"}, token=adm_token)
        self.assertEqual(status, 200)
        ds_sub = next(s for s in added["subjects"] if s["name"] == "Data Science")

        # Duplicate rejected, "General" rejected
        status, _ = self.api("POST", "/api/admin/subjects", {"name": "data science"}, token=adm_token)
        self.assertEqual(status, 409)
        status, _ = self.api("POST", "/api/admin/subjects", {"name": "General"}, token=adm_token)
        self.assertEqual(status, 400)

        # Multi-subject allowed student
        status, ds_stu = self.api("POST", "/api/admin/students", {
            "student_id": "DS-STU-01",
            "registration_key": "KEY-DS01",
            "category_tag": "Computer Science, Data Science",
        }, token=adm_token)
        self.assertEqual(status, 201)
        status, ds_reg = self.api("POST", "/api/auth/student-signup", {
            "student_id": "DS-STU-01",
            "registration_key": "KEY-DS01",
            "full_name": "Bilingual Student",
            "password": "PassWord1",
        })
        self.assertEqual(status, 200)
        stu_token = ds_reg["token"]

        # 2. Import bilingual exam via TXT (1 bilingual Q + 1 monolingual Q)
        txt_bilingual = """[EXAM]
TITLE: Bilingual Science Check
SUBJECT: Data Science
CATEGORY: Data Science
SCOPE: Unit
LEVEL: Basic
TIMING_MODE: overall
TOTAL_TIME: 600
STATUS: live

[SECTION]
TITLE: Mixed Language MCQ
TYPE: single_choice
MARKS: 4
NEGATIVE: 1

[QUESTION]
PROMPT: What is CPU?
ALT_LANG: Hindi
PROMPT_ALT: सीपीयू क्या है?
A) Central Processing Unit
B) Power Unit
A_ALT) सेंट्रल प्रोसेसिंग यूनिट
B_ALT) पावर यूनिट
ANSWER: A

[QUESTION]
PROMPT: What is RAM?
A) Volatile Memory
B) Disk Drive
ANSWER: A
"""
        status, imp = self.api("POST", "/api/admin/import/commit", {"format": "txt", "content": txt_bilingual}, token=adm_token)
        self.assertEqual(status, 201)
        eid = imp["created_exam_id"]
        sid = imp["exam"]["sections"][0]["id"]

        # Append bilingual CSV question + JSON bilingual question into same section
        csv_bi = (
            "prompt,prompt_alt,secondary_language,option_a,option_b,option_a_alt,option_b_alt,correct_answer\n"
            "\"Full form of OS?\",\"OS का पूरा नाम?\",Hindi,Operating System,Open Source,ऑपरेटिंग सिस्टम,ओपन सोर्स,A"
        )
        status, _ = self.api("POST", "/api/admin/import/commit", {
            "format": "csv",
            "content": csv_bi,
            "target_section_id": sid,
        }, token=adm_token)
        self.assertEqual(status, 201)

        # Student allowed via Data Science starts live exam
        status, live_sess = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=stu_token)
        self.assertEqual(status, 200)
        qs = live_sess["exam"]["sections"][0]["questions"]
        self.assertEqual(len(qs), 3)
        q_bi = next(q for q in qs if "CPU" in q["prompt"])
        q_mono = next(q for q in qs if "RAM" in q["prompt"])
        self.assertTrue(q_bi["has_alt_language"])
        self.assertEqual(q_bi["secondary_language"], "Hindi")
        self.assertEqual(q_bi["prompt_alt"], "सीपीयू क्या है?")
        self.assertTrue(any(o.get("text_alt") == "सेंट्रल प्रोसेसिंग यूनिट" for o in q_bi["options"]))
        self.assertFalse(q_mono["has_alt_language"])

        # Submit answer and check question_analysis response bars + delete subject
        status, _ = self.api("POST", f"/api/attempts/{live_sess['attempt_id']}/submit", {
            "answers": {str(q_bi["id"]): "B", str(q_mono["id"]): "A"},
        }, token=stu_token)
        self.assertEqual(status, 200)

        status, ana = self.api("GET", f"/api/admin/analytics/exams/{eid}", token=adm_token)
        self.assertEqual(status, 200)
        cpu_ana = next(q for q in ana["question_analysis"] if q["question_id"] == q_bi["id"])
        opt_b = next(o for o in cpu_ana["option_breakdown"] if o["option_id"] == "B")
        self.assertEqual(opt_b["pct"], 100.0)
        self.assertFalse(opt_b["is_correct"])

        status, after_del = self.api("DELETE", f"/api/admin/subjects/{ds_sub['id']}", token=adm_token)
        self.assertEqual(status, 200)
        self.assertFalse(any(s["id"] == ds_sub["id"] for s in after_del["subjects"]))

    def test_10_security_hardening_and_bilingual_samples(self):
        # 1. Security headers + no wildcard CORS
        status, _, hdrs = invoke_handler("OPTIONS", "/api/health")
        self.assertEqual(status, 204)
        self.assertNotIn("Access-Control-Allow-Origin: *", hdrs)
        self.assertIn("Content-Security-Policy:", hdrs)
        self.assertIn("Cross-Origin-Opener-Policy:", hdrs)

        # 2. Path traversal & hidden file access blocked
        for bad_path in ("/../.env", "/.env", "/samples/../../.env", "/ADMIN_CREDENTIALS.txt"):
            s_code, _, _ = invoke_handler("GET", bad_path)
            if bad_path in ("/../.env", "/.env", "/samples/../../.env"):
                self.assertEqual(s_code, 404)
        # Ensure ADMIN_CREDENTIALS.txt never leaks raw key
        s_code, raw_body, _ = invoke_handler("GET", "/ADMIN_CREDENTIALS.txt")
        self.assertNotIn("TEST-ADMIN-KEY", str(raw_body))

        # 3. Payload > 2 MB rejected with 413 Payload Too Large
        big_req = (
            "POST /api/auth/admin-login HTTP/1.1\r\n"
            "Host: 127.0.0.1:8080\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {server.MAX_JSON_BODY_BYTES + 10}\r\n\r\n"
        ).encode("utf-8")
        sock = _MockSocket(big_req)
        server.ExamRequestHandler(sock, ("127.0.0.1", 0), None)
        status_line = sock._wfile.getvalue().decode("utf-8", errors="replace").splitlines()[0]
        self.assertIn("413", status_line)

        # 4. Auth rate limiter blocks brute force (isolated test IP 198.51.100.77)
        brute_ip = "198.51.100.77"
        server._AUTH_LIMITER.reset(brute_ip)
        bad_payload = b'{"email":"no@no.com","password":"wrongpwd"}'
        bad_req_bytes = (
            f"POST /api/auth/admin-login HTTP/1.1\r\nHost: 127.0.0.1:8080\r\nContent-Type: application/json\r\nContent-Length: {len(bad_payload)}\r\n\r\n"
        ).encode("utf-8") + bad_payload
        for _ in range(15):
            s2 = _MockSocket(bad_req_bytes)
            server.ExamRequestHandler(s2, (brute_ip, 0), None)
        s_blocked = _MockSocket(bad_req_bytes)
        server.ExamRequestHandler(s_blocked, (brute_ip, 0), None)
        resp_blocked = s_blocked._wfile.getvalue().decode("utf-8", errors="replace")
        self.assertIn("429", resp_blocked.splitlines()[0])
        server._AUTH_LIMITER.reset(brute_ip)

        # 5. Bilingual samples in sample_formats/ & 3 seeded bilingual exams in public API
        status, pub = self.api("GET", "/api/public/exams")
        self.assertEqual(status, 200)
        bilingual_exams = [e for e in pub["exams"] if e.get("has_bilingual")]
        self.assertGreaterEqual(len(bilingual_exams), 3)

        for fname, parser_fn in [
            ("sample_exam.json", parsers.parse_json_payload),
            ("sample_questions.csv", parsers.parse_csv_payload),
            ("sample_exam.txt", parsers.parse_txt_payload),
        ]:
            with open(os.path.join(ROOT_DIR, "sample_formats", fname), "r", encoding="utf-8") as f:
                parsed = parser_fn(f.read())
            has_bi_q = any(q.get("prompt_alt") for s in parsed["sections"] for q in s["questions"])
            self.assertTrue(has_bi_q, f"{fname} should contain bilingual sample questions")

    def test_11_vercel_entrypoint_and_rewrite_routing(self):
        # 1. Top-level Vercel class `handler(BaseHTTPRequestHandler)` export (not alias)
        self.assertTrue(hasattr(server, "handler"))
        self.assertEqual(server.handler.__name__, "handler")
        self.assertTrue(issubclass(server.handler, server.BaseHTTPRequestHandler))
        self.assertIs(server.ExamRequestHandler, server.handler)

        # 2. VERCEL=1 resolves default DB path to /tmp/exam_platform.db when EXAM_DB_PATH is unset
        prev_exam_db = os.environ.pop("EXAM_DB_PATH", None)
        prev_vercel = os.environ.get("VERCEL")
        try:
            os.environ["VERCEL"] = "1"
            self.assertEqual(database.get_db_path(), "/tmp/exam_platform.db")

            # 3. Lazy _ensure_db_ready initializes an unseen DB path safely on cold start
            lazy_db = os.path.join(os.path.dirname(prev_exam_db or database.DEFAULT_DB_PATH), "lazy_vercel_test.db")
            if os.path.exists(lazy_db):
                os.remove(lazy_db)
            os.environ["EXAM_DB_PATH"] = lazy_db
            server._INITIALIZED_DB_PATHS.discard(os.path.abspath(lazy_db))
            server._ensure_db_ready()
            self.assertTrue(os.path.exists(lazy_db))
            self.assertIn(os.path.abspath(lazy_db), server._INITIALIZED_DB_PATHS)
            server._INITIALIZED_DB_PATHS.discard(os.path.abspath(lazy_db))
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(lazy_db + suffix):
                    os.remove(lazy_db + suffix)
        finally:
            if prev_exam_db is not None:
                os.environ["EXAM_DB_PATH"] = prev_exam_db
            else:
                os.environ.pop("EXAM_DB_PATH", None)
            if prev_vercel is not None:
                os.environ["VERCEL"] = prev_vercel
            else:
                os.environ.pop("VERCEL", None)

        # 4. Vercel rewrite forwarding via __v_path preserves routes, query params, static UI, and traversal blocks
        st_health, body_health, _ = invoke_handler("GET", "/server?__v_path=/api/health")
        self.assertEqual(st_health, 200)
        self.assertEqual(body_health.get("status"), "ok")

        st_scoped, body_scoped, _ = invoke_handler("GET", "/server?__v_path=/api/public/exams?scope=Unit")
        self.assertEqual(st_scoped, 200)
        self.assertIsInstance(body_scoped.get("exams"), list)

        st_root, body_root, _ = invoke_handler("GET", "/server?__v_path=/")
        self.assertEqual(st_root, 200)
        self.assertIn("<html", str(body_root).lower())

        st_trav, _, _ = invoke_handler("GET", "/server?__v_path=/../.env")
        self.assertEqual(st_trav, 404)

    def test_12_stateless_admin_tokens_bootstrap_export_and_ui(self):
        import gzip as py_gzip

        # 1. Admin login produces cross-instance signed HMAC token (survives empty sessions table)
        st_adm, adm_res = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm_res["token"]
        self.assertTrue(adm_tok.startswith("obe1."))

        conn = database.get_connection()
        try:
            conn.execute("DELETE FROM sessions WHERE token = ?", (adm_tok,))
            conn.commit()
        finally:
            conn.close()

        st_badges, badges = self.api("GET", "/api/admin/badges", token=adm_tok)
        self.assertEqual(st_badges, 200)
        self.assertIn("frozen_count", badges)
        self.assertIn("live_candidates_count", badges)

        # Logout revokes signed token via revoked_tokens table
        st_out, _ = self.api("POST", "/api/auth/logout", {}, token=adm_tok)
        self.assertEqual(st_out, 200)
        st_denied, _ = self.api("GET", "/api/admin/badges", token=adm_tok)
        self.assertEqual(st_denied, 403)

        # 2. Fresh admin login + single-call /api/bootstrap
        st_adm2, adm_res2 = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm2, 200)
        adm_tok = adm_res2["token"]
        st_boot, boot = self.api("GET", "/api/bootstrap", token=adm_tok)
        self.assertEqual(st_boot, 200)
        self.assertEqual(boot["user"]["role"], "admin")
        self.assertIn("auth_config", boot)
        self.assertGreaterEqual(len(boot["public_data"]["exams"]), 1)

        # 3. Export question paper in re-importable JSON format
        ex_id = boot["public_data"]["exams"][0]["id"]
        st_exp, exp_body, exp_hdrs = invoke_handler("GET", f"/api/admin/exams/{ex_id}/export", token=adm_tok)
        self.assertEqual(st_exp, 200)
        self.assertIn("Content-Disposition: attachment;", exp_hdrs)
        parsed = parsers.parse_json_payload(json.dumps(exp_body))
        self.assertEqual(parsed["exam"]["title"], exp_body["exam"]["title"])
        self.assertGreaterEqual(len(parsed["sections"]), 1)

        # 4. Gzip compression works when Accept-Encoding: gzip is present
        gz_req = (
            "GET /api/bootstrap HTTP/1.1\r\n"
            "Host: 127.0.0.1:8080\r\n"
            "Accept-Encoding: gzip\r\n\r\n"
        ).encode("utf-8")
        sock = _MockSocket(gz_req)
        server.handler(sock, ("127.0.0.1", 0), None)
        raw_resp = sock._wfile.getvalue()
        hdr_bytes, body_bytes = raw_resp.split(b"\r\n\r\n", 1)
        self.assertIn(b"Content-Encoding: gzip", hdr_bytes)
        boot_gz = json.loads(py_gzip.decompress(body_bytes).decode("utf-8"))
        self.assertIn("public_data", boot_gz)

        # 5. UI HTML & JS include mobile hamburger, Help modal contact, and JSON export trigger
        st_html, html_body, _ = invoke_handler("GET", "/")
        self.assertEqual(st_html, 200)
        self.assertIn("nav-hamburger-btn", html_body)
        self.assertIn("btn-open-help", html_body)

        st_js, js_body, _ = invoke_handler("GET", "/js/app.js")
        self.assertEqual(st_js, 200)
        self.assertIn("Vaibhav Yadav", js_body)
        self.assertIn("vaibhavrao4808@gmail.com", js_body)
        self.assertIn("downloadUserGuide", js_body)

        st_adm_js, adm_js_body, _ = invoke_handler("GET", "/js/admin.js")
        self.assertEqual(st_adm_js, 200)
        self.assertIn("downloadExamJson", adm_js_body)

        # 6. Webapp icons & manifest served with proper status & MIME types
        for icon_path, expected_mime in [
            ("/favicon.svg", "image/svg+xml"),
            ("/favicon.png", "image/png"),
            ("/favicon.ico", "image/x-icon"),
            ("/manifest.json", "application/manifest+json"),
        ]:
            st_ic, _, hdr_ic = invoke_handler("GET", icon_path)
            self.assertEqual(st_ic, 200, f"{icon_path} should return 200")
            self.assertIn(expected_mime, hdr_ic, f"{icon_path} Content-Type mismatch")

    def test_13_turso_http_driver_section_boundaries_and_loader(self):
        from unittest import mock
        import sqlite3
        import turso_db

        # 1. TURSO_DATABASE_URL resolution & TursoConnection Hrana v2 driver
        prev_turso_url = os.environ.get("TURSO_DATABASE_URL")
        prev_turso_tok = os.environ.get("TURSO_AUTH_TOKEN")
        try:
            os.environ["TURSO_DATABASE_URL"] = "libsql://demo-exam.turso.io"
            os.environ["TURSO_AUTH_TOKEN"] = "tok-secret"
            self.assertEqual(database.get_db_path(), "turso:https://demo-exam.turso.io")

            captured_payloads = []

            class _FakeResp:
                def __init__(self, body: dict):
                    self._raw = json.dumps(body).encode("utf-8")

                def read(self):
                    return self._raw

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def fake_urlopen(req, timeout=12.0):
                payload = json.loads(req.data.decode("utf-8"))
                captured_payloads.append((req.full_url, payload))
                sql_first = payload["requests"][0].get("stmt", {}).get("sql", "")
                if sql_first.upper().startswith("INSERT INTO FAIL"):
                    return _FakeResp({
                        "baton": "baton-1",
                        "results": [{"type": "error", "error": {"message": "UNIQUE constraint failed: users.email"}}],
                    })
                if sql_first.upper().startswith("INSERT"):
                    return _FakeResp({
                        "baton": "baton-1",
                        "results": [{"type": "ok", "response": {"result": {"cols": [], "rows": [], "affected_row_count": 1, "last_insert_rowid": "42"}}}],
                    })
                return _FakeResp({
                    "baton": "baton-1",
                    "results": [
                        {
                            "type": "ok",
                            "response": {
                                "result": {
                                    "cols": [{"name": "id"}, {"name": "name"}],
                                    "rows": [[{"type": "integer", "value": "42"}, {"type": "text", "value": "Ada"}]],
                                    "affected_row_count": 0,
                                }
                            },
                        }
                    ],
                })

            with mock.patch("turso_db.urllib.request.urlopen", side_effect=fake_urlopen):
                tconn = database.get_connection()
                self.assertIsInstance(tconn, turso_db.TursoConnection)
                tconn.execute("INSERT INTO users(name) VALUES (?)", ("Ada",))
                last_id = tconn.execute("SELECT last_insert_rowid()").fetchone()[0]
                self.assertEqual(last_id, 42)
                row = tconn.execute("SELECT id, name FROM users WHERE id = ?", (42,)).fetchone()
                self.assertEqual(row["id"], 42)
                self.assertEqual(row["name"], "Ada")
                self.assertEqual(dict(row), {"id": 42, "name": "Ada"})
                with self.assertRaises(sqlite3.IntegrityError):
                    tconn.execute("INSERT INTO FAIL VALUES (1)")
                tconn.close()

            self.assertTrue(captured_payloads[0][0].endswith("/v2/pipeline"))
        finally:
            if prev_turso_url is not None:
                os.environ["TURSO_DATABASE_URL"] = prev_turso_url
            else:
                os.environ.pop("TURSO_DATABASE_URL", None)
            if prev_turso_tok is not None:
                os.environ["TURSO_AUTH_TOKEN"] = prev_turso_tok
            else:
                os.environ.pop("TURSO_AUTH_TOKEN", None)

        # 2. Monotonic forward-only current_section_index on server save
        st_adm, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm["token"]

        st_gm, gm = self.api(
            "POST",
            "/api/auth/gmail-signup",
            {"username": "SecBoundUser", "gmail": "secbound_tester@gmail.com", "password": "Password123!"},
        )
        self.assertEqual(st_gm, 201)
        stu_tok = gm["token"]

        st_start, start_res = self.api("POST", "/api/exams/1/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_start, 200)
        att_id = start_res["attempt_id"]

        st_s1, _ = self.api("POST", f"/api/attempts/{att_id}/save", {"current_section_index": 2, "total_time_spent_seconds": 15}, token=stu_tok)
        self.assertEqual(st_s1, 200)
        st_s2, _ = self.api("POST", f"/api/attempts/{att_id}/save", {"current_section_index": 0, "total_time_spent_seconds": 25}, token=stu_tok)
        self.assertEqual(st_s2, 200)

        st_res, resume_res = self.api("POST", "/api/exams/1/start", {"force_new": False}, token=stu_tok)
        self.assertEqual(st_res, 200)
        self.assertEqual(resume_res["current_section_index"], 2)

        # 3. Loading indicator & section lock confirmation present in served assets
        st_idx, idx_html, _ = invoke_handler("GET", "/")
        self.assertEqual(st_idx, 200)
        self.assertIn("top-loading-bar", idx_html)
        self.assertIn("global-loading-overlay", idx_html)
        self.assertIn("loading-orbital", idx_html)

        st_api_js, api_js, _ = invoke_handler("GET", "/js/api.js")
        self.assertEqual(st_api_js, 200)
        self.assertIn("btn-spinner", api_js)
        self.assertIn("_lockTriggerButton", api_js)

        st_stu_js, stu_js, _ = invoke_handler("GET", "/js/student.js")
        self.assertEqual(st_stu_js, 200)
        self.assertIn("Proceed to Next Section?", stu_js)
        self.assertIn("cannot return", stu_js)

    def test_14_batch_writes_clone_pool_rich_questions_and_export(self):
        from unittest import mock
        import turso_db

        # 1. Image URL sanitization blocks XSS/SVG payloads and allows raster PNG data URIs
        safe_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        self.assertEqual(parsers.sanitize_image_url(safe_png), safe_png)
        self.assertEqual(parsers.sanitize_image_url("https://example.com/diagram.png"), "https://example.com/diagram.png")
        for bad in (
            "javascript:alert(1)",
            "data:image/svg+xml;base64,PHN2Zz4=",
            "https://example.com/x.png\"><script>",
        ):
            with self.assertRaises(parsers.FormatValidationError):
                parsers.sanitize_image_url(bad)

        st_adm, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm["token"]

        # 2. Bulk import pooled section (serves 2 from 4) + rich code/math/diagram question
        pooled_payload = {
            "exam": {
                "title": "Pooled Physics & Code Exam",
                "description": "Random pool + rich content test",
                "subject": "Physics",
                "scope": "Unit",
                "level": "Advance",
                "timing_mode": "overall",
                "total_time_seconds": 600,
                "status": "draft",
            },
            "sections": [
                {
                    "title": "Pool Section",
                    "question_type": "single_choice",
                    "marks_per_question": 5,
                    "negative_marks": 1,
                    "questions_to_serve": 2,
                    "questions": [
                        {
                            "prompt": "Compute $\\frac{4}{2} + \\sqrt{9}$ and inspect:\n```python\nprint(2 + 3)\n```",
                            "image_url": safe_png,
                            "options": ["3", "5", "7", "9"],
                            "correct_answer": "B",
                        },
                        {
                            "prompt": "Q2: Kinetic energy is $\\frac{1}{2}mv^2$. Unit?",
                            "options": ["Joule", "Watt", "Newton", "Volt"],
                            "correct_answer": "A",
                        },
                        {
                            "prompt": "Q3: Speed of light symbol?",
                            "options": ["c", "g", "h", "k"],
                            "correct_answer": "A",
                        },
                        {
                            "prompt": "Q4: Planck constant symbol?",
                            "options": ["G", "h", "e", "R"],
                            "correct_answer": "B",
                        },
                    ],
                }
            ],
        }
        st_imp, imp_res = self.api(
            "POST",
            "/api/admin/import/commit",
            {"format": "json", "content": json.dumps(pooled_payload)},
            token=adm_tok,
        )
        self.assertEqual(st_imp, 201)
        src_eid = imp_res["created_exam_id"]
        self.assertEqual(imp_res["exam"]["sections"][0]["questions_to_serve"], 2)
        self.assertEqual(imp_res["exam"]["sections"][0]["pool_total_questions"], 4)
        self.assertEqual(imp_res["exam"]["total_questions"], 2)
        self.assertEqual(imp_res["exam"]["total_marks"], 10.0)
        self.assertEqual(imp_res["exam"]["sections"][0]["questions"][0]["image_url"], safe_png)

        # 3. Clone Exam preserves sections, pool count, and image_url as Unpublished draft
        st_clone, clone_res = self.api("POST", f"/api/admin/exams/{src_eid}/clone", {}, token=adm_tok)
        self.assertEqual(st_clone, 201)
        cloned = clone_res["exam"]
        self.assertEqual(cloned["title"], "Pooled Physics & Code Exam (Copy)")
        self.assertEqual(cloned["status"], "draft")
        self.assertEqual(cloned["sections"][0]["questions_to_serve"], 2)
        self.assertEqual(cloned["sections"][0]["pool_total_questions"], 4)
        self.assertEqual(cloned["sections"][0]["questions"][0]["image_url"], safe_png)

        # Export preserves questions_to_serve & image_url
        st_exp, exp_body, _ = invoke_handler("GET", f"/api/admin/exams/{cloned['id']}/export", token=adm_tok)
        self.assertEqual(st_exp, 200)
        self.assertEqual(exp_body["sections"][0]["questions_to_serve"], 2)
        self.assertEqual(exp_body["sections"][0]["questions"][0]["image_url"], safe_png)

        # 4. Make source exam live and attempt by student: serves 2 drawn questions, batches /save & /submit
        st_live, _ = self.api("PUT", f"/api/admin/exams/{src_eid}", {"status": "live"}, token=adm_tok)
        self.assertEqual(st_live, 200)

        st_gm, gm = self.api(
            "POST",
            "/api/auth/gmail-signup",
            {"username": "PoolStudent", "gmail": "pool_student@gmail.com", "password": "Password123!"},
        )
        self.assertEqual(st_gm, 201)
        stu_tok = gm["token"]

        st_start, start_res = self.api("POST", f"/api/exams/{src_eid}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_start, 200)
        drawn_qs = start_res["exam"]["sections"][0]["questions"]
        self.assertEqual(len(drawn_qs), 2)
        self.assertEqual(start_res["exam"]["total_questions"], 2)
        att_id = start_res["attempt_id"]

        correct_map = {q["prompt"][:15]: "B" if "Compute" in q["prompt"] or "Q4" in q["prompt"] else "A" for q in drawn_qs}
        ans_payload = {str(q["id"]): correct_map[q["prompt"][:15]] for q in drawn_qs}

        st_save, _ = self.api(
            "POST",
            f"/api/attempts/{att_id}/save",
            {
                "answers": ans_payload,
                "review_flags": {str(drawn_qs[0]["id"]): True},
                "question_times": {str(q["id"]): 12 for q in drawn_qs},
                "total_time_spent_seconds": 24,
            },
            token=stu_tok,
        )
        self.assertEqual(st_save, 200)

        st_sub, sub_res = self.api(
            "POST",
            f"/api/attempts/{att_id}/submit",
            {
                "answers": ans_payload,
                "question_times": {str(q["id"]): 15 for q in drawn_qs},
                "total_time_spent_seconds": 30,
            },
            token=stu_tok,
        )
        self.assertEqual(st_sub, 200)
        self.assertEqual(sub_res["summary"]["max_score"], 10.0)
        self.assertEqual(sub_res["summary"]["total_score"], 10.0)
        self.assertEqual(len(sub_res["solutions"]), 2)
        self.assertTrue(any(sol.get("is_marked_for_review") for sol in sub_res["solutions"]))

        # Section pool count can also be updated via PUT /api/admin/sections/<id>
        cloned_sec_id = cloned["sections"][0]["id"]
        st_upd_sec, upd_sec_res = self.api(
            "PUT",
            f"/api/admin/sections/{cloned_sec_id}",
            {"questions_to_serve": 3},
            token=adm_tok,
        )
        self.assertEqual(st_upd_sec, 200)
        self.assertEqual(upd_sec_res["exam"]["sections"][0]["questions_to_serve"], 3)
        self.assertEqual(upd_sec_res["exam"]["total_questions"], 3)

        # Concise admin view shows only drawn 2 questions
        st_con, con_res = self.api("GET", f"/api/admin/attempts/{att_id}/concise", token=adm_tok)
        self.assertEqual(st_con, 200)
        self.assertEqual(len(con_res["rows"]), 2)

        # 5. Turso executemany pipelines multiple SQL statements in chunks
        prev_turso_url = os.environ.get("TURSO_DATABASE_URL")
        prev_turso_tok = os.environ.get("TURSO_AUTH_TOKEN")
        try:
            os.environ["TURSO_DATABASE_URL"] = "libsql://batch-demo.turso.io"
            os.environ["TURSO_AUTH_TOKEN"] = "tok-batch"
            batched_sizes = []

            class _FakeBatchResp:
                def __init__(self, n):
                    self._raw = json.dumps({
                        "baton": "b-1",
                        "results": [{"type": "ok", "response": {"result": {"cols": [], "rows": [], "affected_row_count": 1}}} for _ in range(n)],
                    }).encode("utf-8")
                def read(self):
                    return self._raw
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False

            def fake_batch_urlopen(req, timeout=12.0):
                payload = json.loads(req.data.decode("utf-8"))
                exec_reqs = [
                    r for r in payload["requests"]
                    if r.get("type") == "execute"
                    and not (r.get("stmt") or {}).get("sql", "").upper().startswith("PRAGMA")
                ]
                if exec_reqs:
                    batched_sizes.append(len(exec_reqs))
                return _FakeBatchResp(len(payload["requests"]))

            with mock.patch("turso_db.urllib.request.urlopen", side_effect=fake_batch_urlopen):
                tconn = database.get_connection()
                batched_sizes.clear()
                tconn.executemany("INSERT INTO t(x) VALUES (?)", [(i,) for i in range(125)])
                tconn.close()
            self.assertEqual(batched_sizes, [100, 25])
        finally:
            if prev_turso_url is not None:
                os.environ["TURSO_DATABASE_URL"] = prev_turso_url
            else:
                os.environ.pop("TURSO_DATABASE_URL", None)
            if prev_turso_tok is not None:
                os.environ["TURSO_AUTH_TOKEN"] = prev_turso_tok
            else:
                os.environ.pop("TURSO_AUTH_TOKEN", None)

        # 6. Served frontend exposes offline backup, rich rendering, filter pills, print scorecard & clone UI
        for asset_path, markers in [
            ("/js/api.js", ["renderRichContent", "sanitizeClientImageUrl", "_formatMathTokens", "global-loading-overlay", "app-loading-locked"]),
            ("/js/student.js", ["openbook_draft_", "_flushDraftWithKeepalive", "sol-filter-pills", "setSolutionSectionFilter", "printScorecard", "current_question_index"]),
            ("/js/admin.js", ["cloneExam", "questions_to_serve", "onQuestionDiagramUpload", "Bulk Import Studio (JSON)", "adminFreezeLiveAttempt"]),
            ("/css/styles.css", [".rich-code-block", ".math-frac", "@media print", ".global-loading-overlay.blocking"]),
        ]:
            st_a, body_a, _ = invoke_handler("GET", asset_path)
            self.assertEqual(st_a, 200)
            for mk in markers:
                self.assertIn(mk, body_a, f"{mk} missing in {asset_path}")

    def test_15_server_timer_freeze_resume_position_and_json_import_ui(self):
        import re
        from datetime import datetime, timedelta, timezone

        st_adm, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm["token"]

        st_gm, gm = self.api(
            "POST",
            "/api/auth/gmail-signup",
            {"username": "TimerStu", "gmail": "timer_stu@gmail.com", "password": "Password123!"},
        )
        self.assertEqual(st_gm, 201)
        stu_tok = gm["token"]

        # Exam 2 has 900s overall timer; allow unlimited attempts for this test
        st_lim, _ = self.api("PUT", "/api/admin/exams/2/attempt-limits", {"global_max_attempts": 0}, token=adm_tok)
        self.assertEqual(st_lim, 200)

        # 1. Start attempt and advance to Q index 1, then simulate 200s wall-clock elapsed while disconnected
        st_s1, att1 = self.api("POST", "/api/exams/2/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_s1, 200)
        att1_id = att1["attempt_id"]
        q0_id = str(att1["exam"]["sections"][0]["questions"][0]["id"])
        st_sv, sv_res = self.api(
            "POST",
            f"/api/attempts/{att1_id}/save",
            {
                "answers": {q0_id: "B"},
                "current_section_index": 0,
                "current_question_index": 1,
                "total_time_spent_seconds": 10,
            },
            token=stu_tok,
        )
        self.assertEqual(st_sv, 200)
        self.assertTrue(sv_res["ok"])

        conn = database.get_connection(self.db_path)
        try:
            t_200_ago = (datetime.now(timezone.utc) - timedelta(seconds=200)).isoformat()
            conn.execute("UPDATE attempts SET started_at = ? WHERE id = ?", (t_200_ago, att1_id))
            conn.commit()
        finally:
            conn.close()

        # Re-open attempt -> server clock enforces ~200s elapsed and restores exact question index 1!
        st_r1, res1 = self.api("POST", "/api/exams/2/start", {"force_new": False}, token=stu_tok)
        self.assertEqual(st_r1, 200)
        self.assertGreaterEqual(res1["total_time_spent_seconds"], 199)
        self.assertLessEqual(res1["server_remaining_seconds"], 701)
        self.assertEqual(res1["current_question_index"], 1)

        # 2. Admin freezes attempt -> simulate 180s frozen wait -> Admin resumes -> time starts from exact left-off point (~200s, NOT 380s)
        st_frz, frz_res = self.api("POST", f"/api/admin/attempts/{att1_id}/freeze", {"reason": "Monitor check"}, token=adm_tok)
        self.assertEqual(st_frz, 200)
        self.assertTrue(frz_res["is_frozen"])

        conn = database.get_connection(self.db_path)
        try:
            t_380_ago = (datetime.now(timezone.utc) - timedelta(seconds=380)).isoformat()
            t_180_ago = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
            conn.execute(
                "UPDATE attempts SET started_at = ?, frozen_at = ?, total_time_spent_seconds = 200 WHERE id = ?",
                (t_380_ago, t_180_ago, att1_id),
            )
            conn.commit()
        finally:
            conn.close()

        st_unfrz, unfrz_res = self.api("POST", f"/api/admin/attempts/{att1_id}/resume", {}, token=adm_tok)
        self.assertEqual(st_unfrz, 200)
        self.assertFalse(unfrz_res["is_frozen"])
        self.assertGreaterEqual(unfrz_res["paused_seconds"], 179)
        self.assertLessEqual(unfrz_res["total_time_spent_seconds"], 205)
        self.assertEqual(unfrz_res["current_question_index"], 1)

        # 3. If server clock expires while student is disconnected, /start auto-submits & returns graded result
        conn = database.get_connection(self.db_path)
        try:
            t_1200_ago = (datetime.now(timezone.utc) - timedelta(seconds=1200)).isoformat()
            conn.execute("UPDATE attempts SET started_at = ?, paused_seconds = 0 WHERE id = ?", (t_1200_ago, att1_id))
            conn.commit()
        finally:
            conn.close()

        st_exp, exp_res = self.api("POST", "/api/exams/2/start", {"force_new": False}, token=stu_tok)
        self.assertEqual(st_exp, 200)
        self.assertTrue(exp_res["auto_submitted"])
        self.assertEqual(exp_res["status"], "submitted")
        self.assertEqual(exp_res["result"]["summary"]["total_time_spent_seconds"], 900)

        # 4. Bulk import UI uses JSON only & embedded JSON sample template parses validly
        st_adm_js, adm_js, _ = invoke_handler("GET", "/js/admin.js")
        self.assertEqual(st_adm_js, 200)
        self.assertNotIn('<option value="csv">', adm_js)
        self.assertNotIn('<option value="txt">', adm_js)
        m_tpl = re.search(r"const SAMPLE_TEMPLATES = \{\s*json:\s*`([\s\S]*?)`\s*\};", adm_js)
        self.assertIsNotNone(m_tpl)
        sample_json_str = m_tpl.group(1).replace("\\\\", "\\")
        parsed_tpl = json.loads(sample_json_str)
        self.assertIn("exam", parsed_tpl)
        self.assertIn("sections", parsed_tpl)

    def test_16_delayed_release_notifications_offline_hooks_and_perf(self):
        from datetime import datetime, timedelta, timezone
        from unittest import mock

        st_adm, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm["token"]

        st_gm, gm = self.api(
            "POST",
            "/api/auth/gmail-signup",
            {"username": "ReleaseStu", "gmail": "release_stu@gmail.com", "password": "Password123!"},
        )
        self.assertEqual(st_gm, 201)
        stu_tok = gm["token"]

        # 1. Create a Live exam with 'manual' result release (After Admin Approval)
        st_ex, ex_res = self.api(
            "POST",
            "/api/admin/exams",
            {
                "title": "Controlled Manual Release Live Test",
                "description": "Early finishers wait for approval",
                "subject": "Physics",
                "total_time_seconds": 600,
                "status": "live",
                "result_release_mode": "manual",
                "sections": [
                    {
                        "title": "Mechanics",
                        "question_type": "single_choice",
                        "marks_per_question": 4,
                        "negative_marks": 1,
                    }
                ],
            },
            token=adm_tok,
        )
        self.assertEqual(st_ex, 201)
        manual_exam_id = ex_res["exam"]["id"]
        manual_sec_id = ex_res["exam"]["sections"][0]["id"]
        self.assertEqual(ex_res["exam"]["result_release_mode"], "manual")
        self.assertEqual(ex_res["exam"]["results_released"], 0)

        st_q1, _ = self.api(
            "POST",
            f"/api/admin/sections/{manual_sec_id}/questions",
            {
                "prompt": "SI unit of force?",
                "options": [
                    {"key": "A", "text": "Joule"},
                    {"key": "B", "text": "Newton"},
                    {"key": "C", "text": "Watt"},
                    {"key": "D", "text": "Pascal"},
                ],
                "correct_answer": "B",
                "solution": "Force is measured in Newton (N).",
            },
            token=adm_tok,
        )
        self.assertEqual(st_q1, 201)

        # Student starts & submits early -> response MUST mask score, rank, summary, and solutions
        st_start, att_start = self.api("POST", f"/api/exams/{manual_exam_id}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_start, 200)
        att_id = att_start["attempt_id"]
        qid = str(att_start["exam"]["sections"][0]["questions"][0]["id"])

        st_sub, sub_res = self.api(
            "POST",
            f"/api/attempts/{att_id}/submit",
            {"answers": {qid: "B"}, "total_time_spent_seconds": 25},
            token=stu_tok,
        )
        self.assertEqual(st_sub, 200)
        self.assertFalse(sub_res["results_released"])
        self.assertEqual(sub_res["status"], "submitted")
        self.assertEqual(sub_res["attempted_count"], 1)
        self.assertNotIn("summary", sub_res)
        self.assertNotIn("solutions", sub_res)
        self.assertNotIn("toppers", sub_res)

        # GET /api/attempts/<id>/result stays masked for student, while admin can inspect full analytics
        st_r_stu, r_stu = self.api("GET", f"/api/attempts/{att_id}/result", token=stu_tok)
        self.assertEqual(st_r_stu, 200)
        self.assertFalse(r_stu["results_released"])
        self.assertNotIn("solutions", r_stu)

        st_r_adm, r_adm = self.api("GET", f"/api/attempts/{att_id}/result", token=adm_tok)
        self.assertEqual(st_r_adm, 200)
        self.assertEqual(r_adm["summary"]["total_score"], 4.0)

        # Student attempt history masks score/rank while unreleased
        st_hist, hist = self.api("GET", "/api/student/attempts", token=stu_tok)
        self.assertEqual(st_hist, 200)
        matched_hist = [h for h in hist["attempts"] if h["id"] == att_id][0]
        self.assertFalse(matched_hist["results_released"])
        self.assertIsNone(matched_hist["total_score"])

        # Student has 0 notifications before release
        st_n0, n0 = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n0, 200)
        self.assertEqual(n0["unread_count"], 0)

        # Admin releases results -> student gets unread notification & unlocked full scorecard
        st_rel, rel_res = self.api("POST", f"/api/admin/exams/{manual_exam_id}/release-results", {}, token=adm_tok)
        self.assertEqual(st_rel, 200)
        self.assertEqual(rel_res["notified_count"], 1)

        st_n1, n1 = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n1, 200)
        self.assertEqual(n1["unread_count"], 1)
        self.assertEqual(n1["notifications"][0]["exam_id"], manual_exam_id)

        st_r_unlocked, r_unlocked = self.api("GET", f"/api/attempts/{att_id}/result", token=stu_tok)
        self.assertEqual(st_r_unlocked, 200)
        self.assertTrue(r_unlocked["results_released"])
        self.assertEqual(r_unlocked["summary"]["total_score"], 4.0)
        self.assertEqual(len(r_unlocked["solutions"]), 1)

        # Mark notifications read clears unread badge
        st_rd, rd_res = self.api("POST", "/api/notifications/read", {"mark_all": True}, token=stu_tok)
        self.assertEqual(st_rd, 200)
        self.assertEqual(rd_res["unread_count"], 0)

        # 2. Scheduled auto-release flow
        st_ex2, ex2_res = self.api(
            "POST",
            "/api/admin/exams",
            {
                "title": "Scheduled Auto Release Live Test",
                "description": "Auto unlocks after countdown",
                "subject": "Math",
                "total_time_seconds": 300,
                "status": "live",
                "result_release_mode": "scheduled",
                "result_release_delay_minutes": 60,
                "sections": [
                    {
                        "title": "Algebra",
                        "question_type": "single_choice",
                        "marks_per_question": 1,
                        "negative_marks": 0,
                    }
                ],
            },
            token=adm_tok,
        )
        self.assertEqual(st_ex2, 201)
        sched_exam_id = ex2_res["exam"]["id"]
        sched_sec_id = ex2_res["exam"]["sections"][0]["id"]
        self.assertEqual(ex2_res["exam"]["result_release_mode"], "scheduled")
        self.assertTrue(ex2_res["exam"]["result_release_at"])

        st_q2, _ = self.api(
            "POST",
            f"/api/admin/sections/{sched_sec_id}/questions",
            {
                "prompt": "2 + 3 = ?",
                "options": [
                    {"key": "A", "text": "4"},
                    {"key": "B", "text": "5"},
                    {"key": "C", "text": "6"},
                    {"key": "D", "text": "7"},
                ],
                "correct_answer": "B",
                "solution": "2 + 3 equals 5.",
            },
            token=adm_tok,
        )
        self.assertEqual(st_q2, 201)

        st_s2, s2_res = self.api("POST", f"/api/exams/{sched_exam_id}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_s2, 200)
        att2_id = s2_res["attempt_id"]
        qid2 = str(s2_res["exam"]["sections"][0]["questions"][0]["id"])
        st_sub2, sub2 = self.api("POST", f"/api/attempts/{att2_id}/submit", {"answers": {qid2: "B"}}, token=stu_tok)
        self.assertEqual(st_sub2, 200)
        self.assertFalse(sub2["results_released"])
        self.assertEqual(sub2["result_release_mode"], "scheduled")

        # Backdate scheduled release timestamp -> hitting notifications auto-releases & creates notification
        conn = database.get_connection(self.db_path)
        try:
            past_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute("UPDATE exams SET result_release_at = ? WHERE id = ?", (past_iso, sched_exam_id))
            conn.commit()
        finally:
            conn.close()

        st_n2, n2 = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n2, 200)
        self.assertEqual(n2["unread_count"], 1)
        self.assertEqual(n2["notifications"][0]["exam_id"], sched_exam_id)

        st_r2, r2 = self.api("GET", f"/api/attempts/{att2_id}/result", token=stu_tok)
        self.assertEqual(st_r2, 200)
        self.assertTrue(r2["results_released"])
        self.assertEqual(len(r2["solutions"]), 1)

        # 3. Admin overview & badges performance endpoints + bulk admin exams loader
        st_ov, ov = self.api("GET", "/api/admin/overview", token=adm_tok)
        self.assertEqual(st_ov, 200)
        self.assertIn("total_exams", ov["stats"])
        self.assertGreaterEqual(ov["stats"]["total_exams"], 3)
        st_bd, bd = self.api("GET", "/api/admin/badges", token=adm_tok)
        self.assertEqual(st_bd, 200)
        self.assertIn("live_candidates_count", bd)
        self.assertIn("frozen_count", bd)
        st_exlist, exlist = self.api("GET", "/api/admin/exams", token=adm_tok)
        self.assertEqual(st_exlist, 200)
        self.assertGreaterEqual(len(exlist["exams"]), 3)

        # 4. Turso deferred PRAGMA foreign_keys = ON eliminates extra HTTP call on connection open
        prev_url = os.environ.get("TURSO_DATABASE_URL")
        prev_tok = os.environ.get("TURSO_AUTH_TOKEN")
        try:
            os.environ["TURSO_DATABASE_URL"] = "libsql://perf-demo.turso.io"
            os.environ["TURSO_AUTH_TOKEN"] = "tok-perf"
            calls = []

            class _FakeResp:
                def __init__(self, n):
                    self._raw = json.dumps({
                        "baton": None,
                        "results": [{"type": "ok", "response": {"result": {"cols": [{"name": "ok"}], "rows": [[{"type": "integer", "value": "1"}]], "affected_row_count": 0}}} for _ in range(n)],
                    }).encode("utf-8")
                def read(self):
                    return self._raw
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False

            def fake_urlopen(req, timeout=12.0):
                payload = json.loads(req.data.decode("utf-8"))
                calls.append([r.get("type") + ":" + ((r.get("stmt") or {}).get("sql", "")) for r in payload["requests"]])
                return _FakeResp(len(payload["requests"]))

            with mock.patch("turso_db.urllib.request.urlopen", side_effect=fake_urlopen):
                tconn = database.get_connection()
                self.assertEqual(len(calls), 0)
                tconn.execute("SELECT 1").fetchall()
                tconn.close()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0], ["execute:PRAGMA foreign_keys = ON;", "execute:SELECT 1"])
        finally:
            if prev_url is not None:
                os.environ["TURSO_DATABASE_URL"] = prev_url
            else:
                os.environ.pop("TURSO_DATABASE_URL", None)
            if prev_tok is not None:
                os.environ["TURSO_AUTH_TOKEN"] = prev_tok
            else:
                os.environ.pop("TURSO_AUTH_TOKEN", None)

        # 5. Served frontend exposes offline freeze/submit locks, notification bell & 3-tab result UI
        for asset_path, markers in [
            ("/index.html", ["nav-notif-btn", "nav-notif-badge", "pending-submit-overlay"]),
            ("/js/app.js", ["NotifState", "toggleNotificationsPopover", "flushPendingSubmissionsQueue"]),
            ("/js/student.js", ["syncOfflineFreezeToServer", "showPendingSubmitOverlay", "result-panel-overview", "result-panel-solutions", "result-panel-analysis", "switchResultTab"]),
            ("/js/admin.js", ["releaseExamResultsNow", "result_release_mode", "onResultReleaseModeChange"]),
            ("/css/styles.css", [".nav-notif-btn", ".notif-popover", ".notif-badge"]),
        ]:
            st_a, body_a, _ = invoke_handler("GET", asset_path)
            self.assertEqual(st_a, 200)
            for mk in markers:
                self.assertIn(mk, body_a, f"{mk} missing in {asset_path}")

    def test_17_exam_code_unpublished_prune_certificate_and_delete(self):
        st_adm, adm = self.api("POST", "/api/auth/admin-login", {"email": "testadmin@example.com", "password": "TestAdminPass!1"})
        self.assertEqual(st_adm, 200)
        adm_tok = adm["token"]

        st_gm, gm = self.api(
            "POST",
            "/api/auth/gmail-signup",
            {"username": "CertPruneStu", "gmail": "cert_prune@gmail.com", "password": "Password123!"},
        )
        self.assertEqual(st_gm, 201)
        stu_tok = gm["token"]
        stu_uid = gm["user"]["id"]

        # 1. Create exam with custom unique Test ID & manual release & max_attempts = 2
        st_ex, ex_res = self.api(
            "POST",
            "/api/admin/exams",
            {
                "title": "Unique Code & Prune Test",
                "exam_code": "PHY-2026-X",
                "subject": "Physics",
                "total_time_seconds": 600,
                "status": "live",
                "max_attempts": 2,
                "result_release_mode": "manual",
                "sections": [
                    {
                        "title": "Part A",
                        "question_type": "single_choice",
                        "marks_per_question": 4,
                        "negative_marks": 1,
                    }
                ],
            },
            token=adm_tok,
        )
        self.assertEqual(st_ex, 201)
        eid = ex_res["exam"]["id"]
        sid = ex_res["exam"]["sections"][0]["id"]
        self.assertEqual(ex_res["exam"]["exam_code"], "PHY-2026-X")

        # Duplicate exam_code rejected cleanly
        st_dup, _ = self.api(
            "POST",
            "/api/admin/exams",
            {"title": "Dup Code Exam", "exam_code": "phy-2026-x", "subject": "Math"},
            token=adm_tok,
        )
        self.assertIn(st_dup, (400, 409))

        st_q, q_res = self.api(
            "POST",
            f"/api/admin/sections/{sid}/questions",
            {
                "prompt": "Speed of light?",
                "options": [
                    {"key": "A", "text": "3e8 m/s"},
                    {"key": "B", "text": "3e6 m/s"},
                ],
                "correct_answer": "A",
            },
            token=adm_tok,
        )
        self.assertEqual(st_q, 201)
        qid = str(q_res["exam"]["sections"][0]["questions"][0]["id"])

        # Searchable by Unique Test ID (exam_code) AND numeric ID
        st_srch, srch = self.api("GET", "/api/public/exams?search=PHY-2026-X", token=stu_tok)
        self.assertEqual(st_srch, 200)
        self.assertEqual([e["id"] for e in srch["exams"]], [eid])
        st_srch2, srch2 = self.api("GET", f"/api/public/exams?search={eid}", token=stu_tok)
        self.assertEqual(st_srch2, 200)
        self.assertIn(eid, [e["id"] for e in srch2["exams"]])

        # 2. Multi-attempt pruning: submit attempt 1 (wrong), start attempt 2 (attempt 1 still exists), submit attempt 2 (correct) -> attempt 1 auto-deleted, used_attempts == 2/2!
        st_s1, s1 = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_s1, 200)
        att1_id = s1["attempt_id"]
        st_sub1, _ = self.api("POST", f"/api/attempts/{att1_id}/submit", {"answers": {qid: "B"}}, token=stu_tok)
        self.assertEqual(st_sub1, 200)

        st_s2, s2 = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_s2, 200)
        att2_id = s2["attempt_id"]

        # While attempt 2 is in_progress, attempt 1 still exists
        conn = database.get_connection(self.db_path)
        try:
            cnt_mid = conn.execute("SELECT COUNT(*) FROM attempts WHERE exam_id = ? AND user_id = ?", (eid, stu_uid)).fetchone()[0]
            self.assertEqual(cnt_mid, 2)
        finally:
            conn.close()

        st_sub2, _ = self.api("POST", f"/api/attempts/{att2_id}/submit", {"answers": {qid: "A"}}, token=stu_tok)
        self.assertEqual(st_sub2, 200)

        # Now only attempt 2 remains in DB, attempt 1 & its answers are gone, yet used_attempts == 2 (limit blocked!)
        conn = database.get_connection(self.db_path)
        try:
            att_rows = conn.execute("SELECT id, total_score FROM attempts WHERE exam_id = ? AND user_id = ?", (eid, stu_uid)).fetchall()
            self.assertEqual([(r["id"], r["total_score"]) for r in att_rows], [(att2_id, 4.0)])
            old_ans = conn.execute("SELECT COUNT(*) FROM attempt_answers WHERE attempt_id = ?", (att1_id,)).fetchone()[0]
            self.assertEqual(old_ans, 0)
        finally:
            conn.close()

        st_s3, err3 = self.api("POST", f"/api/exams/{eid}/start", {"force_new": True}, token=stu_tok)
        self.assertEqual(st_s3, 403)
        self.assertIn("Attempt limit reached (2/2)", err3["error"])

        # 3. Unpublish hides attempt & notifications while preserving data and result_release policy; re-publishing restores exact state!
        st_unpub, unpub_res = self.api("PUT", f"/api/admin/exams/{eid}", {"status": "draft"}, token=adm_tok)
        self.assertEqual(st_unpub, 200)
        self.assertEqual(unpub_res["exam"]["status"], "draft")
        self.assertEqual(unpub_res["exam"]["result_release_mode"], "manual")
        self.assertFalse(unpub_res["exam"]["results_released"])

        st_pub_hid, pub_hid = self.api("GET", "/api/public/exams", token=stu_tok)
        self.assertEqual(st_pub_hid, 200)
        self.assertNotIn(eid, [e["id"] for e in pub_hid["exams"]])

        st_hist_hid, hist_hid = self.api("GET", "/api/student/attempts", token=stu_tok)
        self.assertEqual(st_hist_hid, 200)
        self.assertNotIn(eid, [h["exam_id"] for h in hist_hid["attempts"]])

        st_res_hid, _ = self.api("GET", f"/api/attempts/{att2_id}/result", token=stu_tok)
        self.assertEqual(st_res_hid, 403)

        # Re-publish -> attempt data & pending-release status restored cleanly!
        st_repub, repub_res = self.api("PUT", f"/api/admin/exams/{eid}", {"status": "live"}, token=adm_tok)
        self.assertEqual(st_repub, 200)
        self.assertEqual(repub_res["exam"]["result_release_mode"], "manual")
        self.assertFalse(repub_res["exam"]["results_released"])

        st_hist_rest, hist_rest = self.api("GET", "/api/student/attempts", token=stu_tok)
        self.assertEqual(st_hist_rest, 200)
        restored = [h for h in hist_rest["attempts"] if h["id"] == att2_id]
        self.assertEqual(len(restored), 1)
        self.assertFalse(restored[0]["results_released"])

        # Release results -> student gets certificate_id & exam_code on result payload; unpublishing hides notifications, republishing restores them!
        st_rel, _ = self.api("POST", f"/api/admin/exams/{eid}/release-results", {}, token=adm_tok)
        self.assertEqual(st_rel, 200)

        st_n_vis, n_vis = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n_vis, 200)
        self.assertIn(eid, [n["exam_id"] for n in n_vis["notifications"]])

        self.api("PUT", f"/api/admin/exams/{eid}", {"status": "draft"}, token=adm_tok)
        st_n_hid, n_hid = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n_hid, 200)
        self.assertNotIn(eid, [n["exam_id"] for n in n_hid["notifications"]])

        self.api("PUT", f"/api/admin/exams/{eid}", {"status": "live"}, token=adm_tok)
        st_r_cert, r_cert = self.api("GET", f"/api/attempts/{att2_id}/result", token=stu_tok)
        self.assertEqual(st_r_cert, 200)
        self.assertTrue(r_cert["results_released"])
        self.assertEqual(r_cert["exam_code"], "PHY-2026-X")
        self.assertTrue(str(r_cert.get("certificate_id") or "").startswith("OBC-"))
        self.assertEqual(r_cert["user"]["email"], "cert_prune@gmail.com")
        self.assertEqual(r_cert["summary"]["total_score"], 4.0)
        self.assertEqual(len(r_cert["solutions"]), 1)

        # 4. Delete exam -> removed completely from everywhere (admin, student attempts, notifications, counters, sections, questions)
        st_del, _ = self.api("DELETE", f"/api/admin/exams/{eid}", token=adm_tok)
        self.assertEqual(st_del, 200)

        st_adm_ex, adm_ex = self.api("GET", "/api/admin/exams", token=adm_tok)
        self.assertEqual(st_adm_ex, 200)
        self.assertNotIn(eid, [e["id"] for e in adm_ex["exams"]])

        st_hist_del, hist_del = self.api("GET", "/api/student/attempts", token=stu_tok)
        self.assertEqual(st_hist_del, 200)
        self.assertNotIn(eid, [h["exam_id"] for h in hist_del["attempts"]])

        st_n_del, n_del = self.api("GET", "/api/notifications", token=stu_tok)
        self.assertEqual(st_n_del, 200)
        self.assertNotIn(eid, [n["exam_id"] for n in n_del["notifications"]])

        conn = database.get_connection(self.db_path)
        try:
            for tbl, col in [
                ("exams", "id"),
                ("sections", "exam_id"),
                ("questions", "exam_id"),
                ("attempts", "exam_id"),
                ("notifications", "exam_id"),
                ("exam_user_attempt_limits", "exam_id"),
                ("user_exam_attempt_counters", "exam_id"),
            ]:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {col} = ?", (eid,)).fetchone()[0]
                self.assertEqual(cnt, 0, f"Orphan rows remaining in {tbl} for deleted exam {eid}")
        finally:
            conn.close()

        # 5. UI markers for collapsible previous attempts, Generate Certificate + offline QR, tiled watermark, seal & transparent OSign.png signature
        st_sig, _, hdr_sig = invoke_handler("GET", "/OSign.png")
        self.assertEqual(st_sig, 200)
        self.assertIn("image/png", hdr_sig.lower())

        for asset_path, markers in [
            ("/index.html", ["stu-prev-attempted-wrap", "print-certificate-sheet", "Test ID (e.g. OBE-1001)"]),
            ("/js/student.js", ["togglePrevAttemptedLiveTests", "btn-generate-certificate", "Generate Certificate", "_encodeQrSvg", "buildCertificateMarkup", "cert-watermark", "cert-seal-wrap", "/OSign.png", "cert-sign-img", 'patternTransform="rotate(-28)"']),
            ("/css/styles.css", [".print-cert-root", ".cert-frame", ".cert-watermark", ".cert-watermark-svg", ".cert-sign-img", "mix-blend-mode: multiply", "@media print"]),
        ]:
            st_a, body_a, _ = invoke_handler("GET", asset_path)
            self.assertEqual(st_a, 200)
            for mk in markers:
                self.assertIn(mk, body_a, f"{mk} missing in {asset_path}")


if __name__ == "__main__":
    unittest.main()
