"""SQLite database schema, connection helpers, and realistic initial seed data."""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from auth import hash_password, utc_now_iso
from turso_db import TursoConnection, normalize_turso_http_url

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_platform.db")


def is_turso_configured(db_path: str | None = None) -> bool:
    if db_path and not str(db_path).startswith("turso:"):
        return False
    return bool(os.environ.get("TURSO_DATABASE_URL", "").strip())


def get_db_path(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    turso_url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    if turso_url:
        return f"turso:{normalize_turso_http_url(turso_url)}"
    env_path = os.environ.get("EXAM_DB_PATH", "").strip()
    if env_path:
        return env_path
    if os.environ.get("VERCEL"):
        return "/tmp/exam_platform.db"
    return DEFAULT_DB_PATH


def get_connection(db_path: str | None = None):
    path = get_db_path(db_path)
    if path.startswith("turso:"):
        conn = TursoConnection(
            path[len("turso:") :],
            auth_token=os.environ.get("TURSO_AUTH_TOKEN", ""),
        )
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | None = None) -> None:
    conn = get_connection(db_path)
    try:
        if isinstance(conn, TursoConnection):
            # Fast-path cold starts on already-initialized & migrated Turso databases
            try:
                has_revoked = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='revoked_tokens'"
                ).fetchone()
                has_notif = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notifications'"
                ).fetchone()
                has_cnt = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_exam_attempt_counters'"
                ).fetchone()
                if has_revoked and has_notif and has_cnt:
                    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(questions)").fetchall()}
                    sec_cols = {r[1] for r in conn.execute("PRAGMA table_info(sections)").fetchall()}
                    att_cols = {r[1] for r in conn.execute("PRAGMA table_info(attempts)").fetchall()}
                    ex_cols = {r[1] for r in conn.execute("PRAGMA table_info(exams)").fetchall()}
                    if (
                        "image_url" in q_cols
                        and "questions_to_serve" in sec_cols
                        and "paused_seconds" in att_cols
                        and "section_started_at" in att_cols
                        and "current_question_index" in att_cols
                        and "result_release_mode" in ex_cols
                        and "results_released" in ex_cols
                        and "exam_code" in ex_cols
                    ):
                        ex_cnt = conn.execute("SELECT COUNT(*) FROM exams").fetchone()[0]
                        adm_cnt = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
                        if ex_cnt > 0 and adm_cnt > 0:
                            return
            except Exception:
                pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL CHECK(role IN ('gmail_user', 'student', 'admin')),
                username TEXT NOT NULL,
                email TEXT UNIQUE,
                student_id TEXT UNIQUE,
                password_hash TEXT,
                is_activated INTEGER NOT NULL DEFAULT 1,
                is_blocked INTEGER NOT NULL DEFAULT 0,
                block_reason TEXT DEFAULT '',
                registration_key TEXT DEFAULT '',
                class_name TEXT DEFAULT '',
                section_name TEXT DEFAULT '',
                campus_type TEXT DEFAULT 'Outside' CHECK(campus_type IN ('In-Campus', 'Outside')),
                category_tag TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS revoked_tokens (
                jti TEXT PRIMARY KEY,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS exams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exam_code TEXT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                subject TEXT NOT NULL,
                scope TEXT NOT NULL CHECK(scope IN ('Chapter', 'Unit', 'Complete Test')),
                level TEXT NOT NULL CHECK(level IN ('Basic', 'Advance')),
                timing_mode TEXT NOT NULL CHECK(timing_mode IN ('overall', 'per_section', 'unrestricted')),
                total_time_seconds INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'live', 'over')),
                target_category TEXT NOT NULL DEFAULT 'General',
                randomize_questions INTEGER NOT NULL DEFAULT 1,
                randomize_options INTEGER NOT NULL DEFAULT 1,
                max_attempts INTEGER NOT NULL DEFAULT 1,
                result_release_mode TEXT NOT NULL DEFAULT 'instant' CHECK(result_release_mode IN ('instant', 'manual', 'scheduled')),
                result_release_at TEXT NOT NULL DEFAULT '',
                results_released INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                question_type TEXT NOT NULL CHECK(question_type IN ('single_choice', 'multi_choice', 'numerical', 'one_word', 'true_false')),
                order_index INTEGER NOT NULL DEFAULT 0,
                time_limit_seconds INTEGER NOT NULL DEFAULT 0,
                marks_per_question REAL NOT NULL DEFAULT 1.0,
                negative_marks REAL NOT NULL DEFAULT 0.0,
                questions_to_serve INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                section_id INTEGER NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
                exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
                question_type TEXT NOT NULL CHECK(question_type IN ('single_choice', 'multi_choice', 'numerical', 'one_word', 'true_false')),
                prompt TEXT NOT NULL,
                options_json TEXT NOT NULL DEFAULT '[]',
                correct_answer_json TEXT NOT NULL,
                marks REAL,
                negative_marks REAL,
                difficulty TEXT DEFAULT 'Medium',
                topic TEXT DEFAULT '',
                solution TEXT DEFAULT '',
                secondary_language TEXT DEFAULT '',
                prompt_alt TEXT DEFAULT '',
                options_alt_json TEXT DEFAULT '[]',
                solution_alt TEXT DEFAULT '',
                image_url TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'in_progress' CHECK(status IN ('in_progress', 'submitted')),
                question_order_json TEXT NOT NULL,
                option_order_json TEXT NOT NULL,
                started_at TEXT NOT NULL,
                submitted_at TEXT,
                total_time_spent_seconds INTEGER NOT NULL DEFAULT 0,
                section_time_spent_json TEXT NOT NULL DEFAULT '{}',
                total_score REAL NOT NULL DEFAULT 0,
                max_score REAL NOT NULL DEFAULT 0,
                percentage REAL NOT NULL DEFAULT 0,
                correct_count INTEGER NOT NULL DEFAULT 0,
                incorrect_count INTEGER NOT NULL DEFAULT 0,
                unattempted_count INTEGER NOT NULL DEFAULT 0,
                proctor_warnings INTEGER NOT NULL DEFAULT 0,
                auto_submitted_reason TEXT DEFAULT '',
                is_frozen INTEGER NOT NULL DEFAULT 0,
                freeze_reason TEXT DEFAULT '',
                frozen_at TEXT,
                resume_count INTEGER NOT NULL DEFAULT 0,
                current_section_index INTEGER NOT NULL DEFAULT 0,
                current_question_index INTEGER NOT NULL DEFAULT 0,
                paused_seconds INTEGER NOT NULL DEFAULT 0,
                section_started_at TEXT,
                section_paused_seconds INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS exam_user_attempt_limits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                max_attempts INTEGER NOT NULL DEFAULT 1,
                UNIQUE(exam_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS user_exam_attempt_counters (
                exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                deleted_attempts_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (exam_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS attempt_answers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
                question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
                section_id INTEGER NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
                user_answer_json TEXT,
                is_marked_for_review INTEGER NOT NULL DEFAULT 0,
                time_spent_seconds INTEGER NOT NULL DEFAULT 0,
                is_correct INTEGER,
                marks_awarded REAL NOT NULL DEFAULT 0,
                UNIQUE(attempt_id, question_id)
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                exam_id INTEGER REFERENCES exams(id) ON DELETE CASCADE,
                attempt_id INTEGER REFERENCES attempts(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_exams_status ON exams(status);
            CREATE INDEX IF NOT EXISTS idx_sections_exam_id ON sections(exam_id);
            CREATE INDEX IF NOT EXISTS idx_questions_exam_id ON questions(exam_id);
            CREATE INDEX IF NOT EXISTS idx_questions_section_id ON questions(section_id);
            CREATE INDEX IF NOT EXISTS idx_attempts_exam_user_status ON attempts(exam_id, user_id, status);
            CREATE INDEX IF NOT EXISTS idx_attempt_answers_attempt_id ON attempt_answers(attempt_id);
            CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
            CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read, id);
            """
        )
        conn.commit()
        _apply_migrations(conn)
        seed_if_empty(conn)
    finally:
        conn.close()


def _apply_migrations(conn: sqlite3.Connection) -> None:
    user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "is_blocked" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_blocked INTEGER NOT NULL DEFAULT 0")
    if "block_reason" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN block_reason TEXT DEFAULT ''")
    if "registration_key" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN registration_key TEXT DEFAULT ''")

    exam_cols = {r[1] for r in conn.execute("PRAGMA table_info(exams)").fetchall()}
    if "max_attempts" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 1")
    if "target_category" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN target_category TEXT NOT NULL DEFAULT 'General'")
    if "result_release_mode" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN result_release_mode TEXT NOT NULL DEFAULT 'instant'")
    if "result_release_at" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN result_release_at TEXT NOT NULL DEFAULT ''")
    if "results_released" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN results_released INTEGER NOT NULL DEFAULT 1")
    if "exam_code" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN exam_code TEXT")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_exam_attempt_counters (
            exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            deleted_attempts_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (exam_id, user_id)
        )
        """
    )

    missing_codes = conn.execute(
        "SELECT id FROM exams WHERE exam_code IS NULL OR TRIM(exam_code) = ''"
    ).fetchall()
    for mc in missing_codes:
        eid_val = int(mc["id"])
        conn.execute("UPDATE exams SET exam_code = ? WHERE id = ?", (f"OBE-{1000 + eid_val}", eid_val))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_exams_exam_code ON exams(exam_code)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exam_id INTEGER REFERENCES exams(id) ON DELETE CASCADE,
            attempt_id INTEGER REFERENCES attempts(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read, id)")

    att_cols = {r[1] for r in conn.execute("PRAGMA table_info(attempts)").fetchall()}
    if "proctor_warnings" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN proctor_warnings INTEGER NOT NULL DEFAULT 0")
    if "auto_submitted_reason" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN auto_submitted_reason TEXT DEFAULT ''")
    if "is_frozen" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN is_frozen INTEGER NOT NULL DEFAULT 0")
    if "freeze_reason" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN freeze_reason TEXT DEFAULT ''")
    if "frozen_at" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN frozen_at TEXT")
    if "resume_count" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN resume_count INTEGER NOT NULL DEFAULT 0")
    if "current_section_index" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN current_section_index INTEGER NOT NULL DEFAULT 0")
    if "current_question_index" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN current_question_index INTEGER NOT NULL DEFAULT 0")
    if "paused_seconds" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN paused_seconds INTEGER NOT NULL DEFAULT 0")
    if "section_started_at" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN section_started_at TEXT")
    if "section_paused_seconds" not in att_cols:
        conn.execute("ALTER TABLE attempts ADD COLUMN section_paused_seconds INTEGER NOT NULL DEFAULT 0")

    sec_cols = {r[1] for r in conn.execute("PRAGMA table_info(sections)").fetchall()}
    if "questions_to_serve" not in sec_cols:
        conn.execute("ALTER TABLE sections ADD COLUMN questions_to_serve INTEGER NOT NULL DEFAULT 0")

    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(questions)").fetchall()}
    if "secondary_language" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN secondary_language TEXT DEFAULT ''")
    if "prompt_alt" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN prompt_alt TEXT DEFAULT ''")
    if "options_alt_json" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN options_alt_json TEXT DEFAULT '[]'")
    if "solution_alt" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN solution_alt TEXT DEFAULT ''")
    if "image_url" not in q_cols:
        conn.execute("ALTER TABLE questions ADD COLUMN image_url TEXT DEFAULT ''")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )

    now = utc_now_iso()
    sub_cnt = conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
    seed_names: list[str] = []
    for r in conn.execute("SELECT DISTINCT subject FROM exams WHERE subject != ''").fetchall():
        seed_names.append(r[0].strip())
    for r in conn.execute("SELECT DISTINCT target_category FROM exams WHERE target_category != '' AND LOWER(target_category) != 'general'").fetchall():
        seed_names.append(r[0].strip())
    for r in conn.execute("SELECT category_tag FROM users WHERE category_tag != '' AND role != 'admin'").fetchall():
        for part in r[0].split(","):
            if part.strip() and part.strip().lower() not in ("general", "administrator"):
                seed_names.append(part.strip())
    if sub_cnt == 0:
        seed_names.extend(["Computer Science", "Physics", "Mathematics", "Chemistry"])

    for name in seed_names:
        if not name or name.lower() == "general":
            continue
        exists = conn.execute("SELECT id FROM subjects WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO subjects (name, description, created_at) VALUES (?, '', ?)",
                (name, now),
            )
    conn.commit()


def seed_if_empty(conn: sqlite3.Connection) -> None:
    now = utc_now_iso()
    admin_id = None

    # Bootstrap primary admin from environment if configured and no admin exists yet
    admin_email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    admin_name = os.environ.get("ADMIN_NAME", "Administrator").strip() or "Administrator"

    existing_admin = conn.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1").fetchone()
    if existing_admin:
        admin_id = existing_admin["id"]
    elif admin_email and admin_password:
        conn.execute(
            """
            INSERT INTO users (role, username, email, student_id, password_hash, is_activated, class_name, section_name, campus_type, category_tag, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("admin", admin_name, admin_email, None, hash_password(admin_password), 1, "Faculty", "Core", "In-Campus", "Administrator", now),
        )
        admin_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()

    # Seed sample question papers only if no exams exist yet (Admin can edit/delete them anytime)
    exam_count = conn.execute("SELECT COUNT(*) FROM exams").fetchone()[0]
    if exam_count > 0:
        return

    # 1. Seed Exam 1: Multi-Section, Per-Section Timed, All 5 Question Types, Different Negative Markings
    exam1_id = _insert_exam(
        conn,
        title="Quantum Computing & Algorithms Full Mock",
        description="Comprehensive 5-section assessment covering core CS algorithms, multi-select system design, numerical complexity, terminology, and conceptual verification. Each section enforces its own dedicated timer and negative marking scheme.",
        subject="Computer Science",
        scope="Complete Test",
        level="Advance",
        timing_mode="per_section",
        total_time_seconds=1800,
        status="live",
        created_by=admin_id,
    )

    s1 = _insert_section(conn, exam1_id, "Section A: Core Algorithms (Single Choice)", "Single best option. +4 marks, -1 negative mark.", "single_choice", 0, 420, 4.0, 1.0)
    s2 = _insert_section(conn, exam1_id, "Section B: Distributed Systems (Multi Choice)", "Select ALL correct options. +5 marks, -1.5 negative mark.", "multi_choice", 1, 420, 5.0, 1.5)
    s3 = _insert_section(conn, exam1_id, "Section C: Quantitative Complexity (Numerical)", "Enter exact numerical value. +4 marks, -0.5 negative mark.", "numerical", 2, 360, 4.0, 0.5)
    s4 = _insert_section(conn, exam1_id, "Section D: Technical Terminology (One Word)", "Single-word technical term. +3 marks, no negative marking.", "one_word", 3, 300, 3.0, 0.0)
    s5 = _insert_section(conn, exam1_id, "Section E: Rapid Verification (True / False)", "True or False statements. +2 marks, -0.5 negative mark.", "true_false", 4, 300, 2.0, 0.5)

    # Questions for Exam 1
    e1_q = []
    e1_q.append(_insert_q(conn, exam1_id, s1, "single_choice",
        "Which algorithm finds shortest paths in a directed graph with negative edge weights (assuming no negative cycles)?",
        [{"id": "A", "text": "Dijkstra's Algorithm"}, {"id": "B", "text": "Bellman-Ford Algorithm"}, {"id": "C", "text": "Prim's Algorithm"}, {"id": "D", "text": "Kruskal's Algorithm"}],
        "B", "Medium", "Graph Algorithms",
        "Bellman-Ford relaxes all edges |V|-1 times and correctly handles negative edge weights, whereas Dijkstra requires non-negative weights."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s1, "single_choice",
        "What is the worst-case time complexity of inserting an element into a balanced Red-Black Tree with n nodes?",
        [{"id": "A", "text": "O(1)"}, {"id": "B", "text": "O(log n)"}, {"id": "C", "text": "O(n)"}, {"id": "D", "text": "O(n log n)"}],
        "B", "Easy", "Data Structures",
        "Red-Black Trees maintain height O(log n), so search, insert, and delete operations run in O(log n) worst-case time."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s1, "single_choice",
        "In quantum computing, which gate creates an equal superposition from the computational basis state |0>?",
        [{"id": "A", "text": "Pauli-X Gate"}, {"id": "B", "text": "CNOT Gate"}, {"id": "C", "text": "Hadamard (H) Gate"}, {"id": "D", "text": "Toffoli Gate"}],
        "C", "Medium", "Quantum Gates",
        "Applying the Hadamard gate H to |0> yields (|0> + |1>) / sqrt(2), placing the qubit in equal superposition."
    ))

    e1_q.append(_insert_q(conn, exam1_id, s2, "multi_choice",
        "Which of the following properties are guaranteed by the CAP theorem trade-off or ACID transactions (select all valid statements about Raft consensus)?",
        [{"id": "A", "text": "Leader election uses randomized election timeouts to prevent split votes"}, {"id": "B", "text": "Raft guarantees linearizable reads without leader contact by default"}, {"id": "C", "text": "Log entries flow only from Leader to Followers"}, {"id": "D", "text": "A majority quorum of nodes is required to commit an entry"}],
        ["A", "C", "D"], "Hard", "Distributed Consensus",
        "Raft relies on randomized election timeouts (A), unidirectional log replication from leader to followers (C), and majority quorums for commits (D). Linearizable reads require leader lease or heartbeat verification (not B by default)."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s2, "multi_choice",
        "Which data structures provide O(1) amortized lookup or push/pop complexity?",
        [{"id": "A", "text": "Hash Table (with good hash function) lookup"}, {"id": "B", "text": "Dynamic Array append (push_back)"}, {"id": "C", "text": "Binary Search Tree lookup"}, {"id": "D", "text": "Linked List Stack push and pop"}],
        ["A", "B", "D"], "Medium", "Complexity Analysis",
        "Hash tables have O(1) expected lookup, dynamic arrays have O(1) amortized append, and linked-list stacks support O(1) push/pop. Balanced BST lookup is O(log n)."
    ))

    e1_q.append(_insert_q(conn, exam1_id, s3, "numerical",
        "How many total comparisons are performed in the worst case when performing binary search on a sorted array of 1024 elements using standard 3-way or mid-check (ceil(log2(1024)) + 1)? Enter the integer value for log2(1024).",
        [], {"value": 10, "tolerance": 0.0}, "Easy", "Searching",
        "log2(1024) = 10 because 2^10 = 1024."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s3, "numerical",
        "In a complete binary tree with 63 nodes, how many leaf nodes are present?",
        [], {"value": 32, "tolerance": 0.0}, "Medium", "Trees",
        "A complete binary tree with 2^h - 1 = 63 nodes has height h=6 and 2^(h-1) = 32 leaf nodes."
    ))

    e1_q.append(_insert_q(conn, exam1_id, s4, "one_word",
        "What is the one-word term for a function that calls itself directly or indirectly to solve smaller subproblems?",
        [], ["recursion"], "Easy", "Programming Paradigms",
        "Recursion is the technique where a function invokes itself until reaching a base case."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s4, "one_word",
        "Name the phenomenon where two or more quantum particles become correlated such that the state of one instantaneously determines the state of another.",
        [], ["entanglement"], "Medium", "Quantum Mechanics",
        "Quantum entanglement links particle states regardless of spatial separation."
    ))

    e1_q.append(_insert_q(conn, exam1_id, s5, "true_false",
        "Every problem in P is also in NP.",
        [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}],
        "True", "Easy", "Complexity Theory",
        "True. Any decision problem solvable in deterministic polynomial time (P) can also be verified in polynomial time (NP)."
    ))
    e1_q.append(_insert_q(conn, exam1_id, s5, "true_false",
        "UDP guarantees in-order packet delivery at the transport layer without application logic.",
        [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}],
        "False", "Easy", "Computer Networks",
        "False. UDP is connectionless and unreliable; TCP provides ordered, reliable delivery."
    ))

    # 3. Seed Exam 2: Physics Unit Test (Overall Timed, Multi-Section)
    exam2_id = _insert_exam(
        conn,
        title="Electromagnetism & Maxwell Equations Unit Test",
        description="Unit-level physics evaluation with overall shared timer across conceptual MCQ and quantitative numerical sections.",
        subject="Physics",
        scope="Unit",
        level="Advance",
        timing_mode="overall",
        total_time_seconds=900,
        status="live",
        created_by=admin_id,
    )
    p_s1 = _insert_section(conn, exam2_id, "Part I: Field Theory (Single Choice)", "Single correct answer. +4 marks, -1 negative mark.", "single_choice", 0, 0, 4.0, 1.0)
    p_s2 = _insert_section(conn, exam2_id, "Part II: Circuit & Flux Calculations (Numerical)", "Numerical response. +5 marks, no negative mark.", "numerical", 1, 0, 5.0, 0.0)

    _insert_q(conn, exam2_id, p_s1, "single_choice",
        "Which Maxwell equation states that magnetic monopoles do not exist?",
        [{"id": "A", "text": "Gauss's law for electricity"}, {"id": "B", "text": "Gauss's law for magnetism (div B = 0)"}, {"id": "C", "text": "Faraday's law of induction"}, {"id": "D", "text": "Ampere-Maxwell law"}],
        "B", "Easy", "Maxwell Equations",
        "The divergence of the magnetic field B is always zero (div B = 0), meaning magnetic field lines form closed loops and isolated magnetic monopoles do not exist."
    )
    _insert_q(conn, exam2_id, p_s1, "single_choice",
        "The SI unit of magnetic flux is:",
        [{"id": "A", "text": "Tesla"}, {"id": "B", "text": "Henry"}, {"id": "C", "text": "Weber"}, {"id": "D", "text": "Gauss"}],
        "C", "Easy", "Units & Dimensions",
        "Magnetic flux is measured in Webers (Wb), where 1 Wb = 1 T * m^2."
    )
    _insert_q(conn, exam2_id, p_s2, "numerical",
        "A circular coil of area 0.5 m^2 is placed perpendicular to a uniform magnetic field of 4 Tesla. Calculate the magnetic flux (in Webers) through the coil.",
        [], {"value": 2.0, "tolerance": 0.05}, "Medium", "Magnetic Flux",
        "Flux Phi = B * A * cos(0) = 4 * 0.5 * 1 = 2.0 Wb."
    )
    _insert_q(conn, exam2_id, p_s2, "numerical",
        "Two resistors of 6 ohms and 3 ohms are connected in parallel. What is their equivalent resistance in ohms?",
        [], {"value": 2.0, "tolerance": 0.01}, "Easy", "DC Circuits",
        "1/Req = 1/6 + 1/3 = 3/6 = 1/2, so Req = 2 ohms."
    )

    # 4. Seed Exam 3: Single-Section Unrestricted Practice (Mathematics Chapter Basic)
    exam3_id = _insert_exam(
        conn,
        title="Differential Calculus Starter Drill",
        description="Single-section untimed foundational drill on derivatives and limits. Ideal for warm-up without timer pressure.",
        subject="Mathematics",
        scope="Chapter",
        level="Basic",
        timing_mode="unrestricted",
        total_time_seconds=0,
        status="live",
        created_by=admin_id,
    )
    m_s1 = _insert_section(conn, exam3_id, "Derivatives & Limits (Single Choice)", "No time restriction, no negative marking. +2 marks each.", "single_choice", 0, 0, 2.0, 0.0)
    _insert_q(conn, exam3_id, m_s1, "single_choice",
        "What is the derivative of f(x) = 3x^2 + 5x - 7 with respect to x?",
        [{"id": "A", "text": "6x + 5"}, {"id": "B", "text": "3x + 5"}, {"id": "C", "text": "6x - 7"}, {"id": "D", "text": "x^3 + 5"}],
        "A", "Easy", "Derivatives",
        "Using the power rule, d/dx(3x^2) = 6x, d/dx(5x) = 5, and d/dx(-7) = 0."
    )
    _insert_q(conn, exam3_id, m_s1, "single_choice",
        "Evaluate the limit: lim (x -> 0) of sin(x) / x.",
        [{"id": "A", "text": "0"}, {"id": "B", "text": "1"}, {"id": "C", "text": "Infinity"}, {"id": "D", "text": "Undefined"}],
        "B", "Easy", "Limits",
        "This is a standard trigonometric limit equal to 1."
    )
    _insert_q(conn, exam3_id, m_s1, "single_choice",
        "The derivative of e^(2x) with respect to x is:",
        [{"id": "A", "text": "e^(2x)"}, {"id": "B", "text": "2e^x"}, {"id": "C", "text": "2e^(2x)"}, {"id": "D", "text": "e^(2x)/2"}],
        "C", "Easy", "Chain Rule",
        "By the chain rule, d/dx[e^(2x)] = e^(2x) * d/dx(2x) = 2e^(2x)."
    )

    # 5. Seed Exam 4: Completed ('over') Exam with historical results
    exam4_id = _insert_exam(
        conn,
        title="Orbital Mechanics & General Science Sprint",
        description="Archived chapter sprint with completed cohort benchmarks and solutions.",
        subject="General Science",
        scope="Chapter",
        level="Basic",
        timing_mode="overall",
        total_time_seconds=600,
        status="over",
        created_by=admin_id,
    )
    g_s1 = _insert_section(conn, exam4_id, "Rapid True/False", "+2 marks, -0.5 negative.", "true_false", 0, 0, 2.0, 0.5)
    g_q1 = _insert_q(conn, exam4_id, g_s1, "true_false", "Sound waves can travel through a perfect vacuum.", [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}], "False", "Easy", "Acoustics", "Sound is a mechanical wave requiring a medium.")
    g_q2 = _insert_q(conn, exam4_id, g_s1, "true_false", "The escape velocity from Earth's surface is approximately 11.2 km/s.", [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}], "True", "Medium", "Astrophysics", "v_e = sqrt(2GM/R) ≈ 11.186 km/s.")
    seed_bilingual_exams(conn, admin_id)
    conn.commit()


def seed_bilingual_exams(conn: sqlite3.Connection, admin_id: int | None = None) -> None:
    """Insert 3 sample bilingual (English + Hindi) exams across different subjects if missing."""
    now = utc_now_iso()
    for sub in ("Physics", "Computer Science", "Chemistry"):
        if not conn.execute("SELECT id FROM subjects WHERE LOWER(name) = LOWER(?)", (sub,)).fetchone():
            conn.execute("INSERT INTO subjects (name, description, created_at) VALUES (?, '', ?)", (sub, now))

    # Bilingual Exam A: Physics (General, Live)
    t1 = "Mechanics & Optics Bilingual Assessment"
    if not conn.execute("SELECT id FROM exams WHERE title = ?", (t1,)).fetchone():
        e5 = _insert_exam(
            conn,
            title=t1,
            description="Bilingual (English + Hindi) physics live assessment covering Newtonian mechanics, mirrors, lenses, and kinetic energy.",
            subject="Physics",
            scope="Unit",
            level="Basic",
            timing_mode="overall",
            total_time_seconds=900,
            status="live",
            created_by=admin_id,
            target_category="General",
        )
        s5a = _insert_section(conn, e5, "Section A: Conceptual Physics (MCQ)", "Single correct option (+4, -1).", "single_choice", 0, 0, 4.0, 1.0)
        s5b = _insert_section(conn, e5, "Section B: Quantitative Mechanics (Numerical)", "Enter exact numerical value (+4, no negative).", "numerical", 1, 0, 4.0, 0.0)
        _insert_q(
            conn, e5, s5a, "single_choice",
            "What is the SI unit of the power of a lens?",
            [{"id": "A", "text": "Watt"}, {"id": "B", "text": "Dioptre"}, {"id": "C", "text": "Joule"}, {"id": "D", "text": "Newton"}],
            "B", "Easy", "Ray Optics",
            "Power of a lens P = 1 / f (in metres), measured in Dioptre (D).",
            secondary_language="Hindi",
            prompt_alt="लेंस की क्षमता (Power of a lens) का SI मात्रक क्या है?",
            options_alt=[{"id": "A", "text": "वाट (Watt)"}, {"id": "B", "text": "डायोप्टर (Dioptre)"}, {"id": "C", "text": "जूल (Joule)"}, {"id": "D", "text": "न्यूटन (Newton)"}],
            solution_alt="लेंस की क्षमता P = 1 / f (मीटर में) होती है, और इसका SI मात्रक डायोप्टर (D) है।",
        )
        _insert_q(
            conn, e5, s5a, "single_choice",
            "Which Newton's law defines force quantitatively as F = ma (rate of change of momentum)?",
            [{"id": "A", "text": "First Law"}, {"id": "B", "text": "Second Law"}, {"id": "C", "text": "Third Law"}, {"id": "D", "text": "Law of Gravitation"}],
            "B", "Easy", "Laws of Motion",
            "Newton's Second Law states that net force equals the rate of change of linear momentum (F = ma for constant mass).",
            secondary_language="Hindi",
            prompt_alt="न्यूटन का कौन-सा नियम बल को मात्रात्मक रूप से F = ma (संवेग परिवर्तन की दर) के रूप में परिभाषित करता है?",
            options_alt=[{"id": "A", "text": "प्रथम नियम"}, {"id": "B", "text": "द्वितीय नियम"}, {"id": "C", "text": "तृतीय नियम"}, {"id": "D", "text": "गुरुत्वाकर्षण नियम"}],
            solution_alt="न्यूटन का द्वितीय नियम बताता है कि कुल बल रेखीय संवेग परिवर्तन की दर के बराबर होता है (F = ma)।",
        )
        _insert_q(
            conn, e5, s5a, "single_choice",
            "The focal length of a concave mirror is 20 cm. What is its radius of curvature?",
            [{"id": "A", "text": "10 cm"}, {"id": "B", "text": "20 cm"}, {"id": "C", "text": "40 cm"}, {"id": "D", "text": "80 cm"}],
            "C", "Easy", "Mirrors",
            "Radius of curvature R = 2f = 2 * 20 cm = 40 cm.",
            secondary_language="Hindi",
            prompt_alt="एक अवतल दर्पण की फोकस दूरी 20 सेमी है। इसकी वक्रता त्रिज्या (Radius of curvature) क्या होगी?",
            options_alt=[{"id": "A", "text": "10 सेमी"}, {"id": "B", "text": "20 सेमी"}, {"id": "C", "text": "40 सेमी"}, {"id": "D", "text": "80 सेमी"}],
            solution_alt="वक्रता त्रिज्या R = 2f = 2 * 20 सेमी = 40 सेमी।",
        )
        _insert_q(
            conn, e5, s5b, "numerical",
            "Calculate the kinetic energy (in Joules) of a 2 kg object moving at a speed of 5 m/s.",
            [], {"value": 25.0, "tolerance": 0.1}, "Easy", "Work & Energy",
            "KE = 0.5 * m * v^2 = 0.5 * 2 * 25 = 25 Joules.",
            secondary_language="Hindi",
            prompt_alt="5 मीटर/सेकंड की चाल से गतिमान 2 किग्रा द्रव्यमान की वस्तु की गतिज ऊर्जा (जूल में) ज्ञात कीजिए।",
            solution_alt="गतिज ऊर्जा KE = 0.5 * m * v^2 = 0.5 * 2 * 25 = 25 जूल।",
        )

    # Bilingual Exam B: Computer Science (General, Live)
    t2 = "Operating Systems & Networking Bilingual Quiz"
    if not conn.execute("SELECT id FROM exams WHERE title = ?", (t2,)).fetchone():
        e6 = _insert_exam(
            conn,
            title=t2,
            description="Bilingual (English + Hindi) Computer Science quiz covering OS scheduling, deadlocks, memory management, and OSI layers.",
            subject="Computer Science",
            scope="Unit",
            level="Advance",
            timing_mode="per_section",
            total_time_seconds=900,
            status="live",
            created_by=admin_id,
            target_category="General",
        )
        s6a = _insert_section(conn, e6, "Section A: Core Systems (Single Choice)", "Per-section timer (+4, -1).", "single_choice", 0, 480, 4.0, 1.0)
        s6b = _insert_section(conn, e6, "Section B: CPU & Protocol Properties (Multi Choice)", "Partial credit enabled (+4, -1).", "multi_choice", 1, 420, 4.0, 1.0)
        _insert_q(
            conn, e6, s6a, "single_choice",
            "Which OSI layer is responsible for logical IP addressing and packet routing?",
            [{"id": "A", "text": "Data Link Layer"}, {"id": "B", "text": "Network Layer"}, {"id": "C", "text": "Transport Layer"}, {"id": "D", "text": "Session Layer"}],
            "B", "Easy", "Computer Networks",
            "Layer 3 (Network Layer) handles IP addressing and path selection (routing).",
            secondary_language="Hindi",
            prompt_alt="OSI मॉडल की कौन-सी परत (layer) तार्किक IP एड्रेसिंग और पैकेट रूटिंग के लिए उत्तरदायी है?",
            options_alt=[{"id": "A", "text": "डेटा लिंक लेयर"}, {"id": "B", "text": "नेटवर्क लेयर"}, {"id": "C", "text": "ट्रांसपोर्ट लेयर"}, {"id": "D", "text": "सेशन लेयर"}],
            solution_alt="लेयर 3 (नेटवर्क लेयर) IP एड्रेसिंग और रूटिंग का कार्य करती है।",
        )
        _insert_q(
            conn, e6, s6a, "single_choice",
            "Which page replacement algorithm suffers from Belady's Anomaly when frame allocation increases?",
            [{"id": "A", "text": "Optimal Replacement"}, {"id": "B", "text": "Least Recently Used (LRU)"}, {"id": "C", "text": "First-In First-Out (FIFO)"}, {"id": "D", "text": "Second Chance Clock"}],
            "C", "Medium", "Virtual Memory",
            "FIFO is not a stack algorithm and can cause more page faults with more frames (Belady's anomaly).",
            secondary_language="Hindi",
            prompt_alt="फ्रेम आवंटन बढ़ने पर कौन-सा पेज रिप्लेसमेंट एल्गोरिदम बेलेडी की विसंगति (Belady's Anomaly) से प्रभावित होता है?",
            options_alt=[{"id": "A", "text": "ऑप्टिमल रिप्लेसमेंट"}, {"id": "B", "text": "LRU (लीस्ट रीसेंटली यूज़्ड)"}, {"id": "C", "text": "FIFO (फर्स्ट-इन फर्स्ट-आउट)"}, {"id": "D", "text": "सेकंड चांस क्लॉक"}],
            solution_alt="FIFO एक स्टैक एल्गोरिदम नहीं है, इसलिए अधिक फ्रेम देने पर भी पेज फॉल्ट बढ़ सकते हैं।",
        )
        _insert_q(
            conn, e6, s6b, "multi_choice",
            "Which of the following are necessary Coffman conditions for a deadlock to occur?",
            [{"id": "A", "text": "Mutual Exclusion"}, {"id": "B", "text": "Preemption"}, {"id": "C", "text": "Hold and Wait"}, {"id": "D", "text": "Circular Wait"}],
            ["A", "C", "D"], "Medium", "Deadlocks",
            "The four necessary conditions are Mutual Exclusion, Hold and Wait, No Preemption (not Preemption), and Circular Wait.",
            secondary_language="Hindi",
            prompt_alt="डेडलॉक (Deadlock) उत्पन्न होने के लिए निम्नलिखित में से कौन-सी आवश्यक कॉफमैन शर्तें हैं?",
            options_alt=[{"id": "A", "text": "म्यूचुअल एक्सक्लूज़न (Mutual Exclusion)"}, {"id": "B", "text": "प्रीएम्पशन (Preemption)"}, {"id": "C", "text": "होल्ड एंड वेट (Hold and Wait)"}, {"id": "D", "text": "सर्कुलर वेट (Circular Wait)"}],
            solution_alt="डेडलॉक के लिए Mutual Exclusion, Hold and Wait, No Preemption और Circular Wait आवश्यक शर्तें हैं।",
        )

    # Bilingual Exam C: Chemistry (General, Live)
    t3 = "Atomic Structure & Chemical Bonding Bilingual Drill"
    if not conn.execute("SELECT id FROM exams WHERE title = ?", (t3,)).fetchone():
        e7 = _insert_exam(
            conn,
            title=t3,
            description="Bilingual (English + Hindi) Chemistry quiz covering atomic orbitals, pH scale, chemical bonds, and catalysts.",
            subject="Chemistry",
            scope="Chapter",
            level="Basic",
            timing_mode="overall",
            total_time_seconds=720,
            status="live",
            created_by=admin_id,
            target_category="General",
        )
        s7a = _insert_section(conn, e7, "Section A: Fundamental Chemistry (MCQ)", "+4 marks, -1 negative.", "single_choice", 0, 0, 4.0, 1.0)
        s7b = _insert_section(conn, e7, "Section B: Concept Check (True / False)", "+2 marks, -0.5 negative.", "true_false", 1, 0, 2.0, 0.5)
        _insert_q(
            conn, e7, s7a, "single_choice",
            "What is the pH value of pure neutral water at 25 degrees Celsius?",
            [{"id": "A", "text": "0"}, {"id": "B", "text": "5"}, {"id": "C", "text": "7"}, {"id": "D", "text": "14"}],
            "C", "Easy", "Acids & Bases",
            "At 25°C, [H+] = 10^-7 M, giving pH = -log10(10^-7) = 7.",
            secondary_language="Hindi",
            prompt_alt="25 डिग्री सेल्सियस पर शुद्ध उदासीन जल (Pure neutral water) का pH मान कितना होता है?",
            options_alt=[{"id": "A", "text": "0"}, {"id": "B", "text": "5"}, {"id": "C", "text": "7"}, {"id": "D", "text": "14"}],
            solution_alt="25°C पर शुद्ध जल में [H+] = 10^-7 M होता है, इसलिए pH = 7 होता है।",
        )
        _insert_q(
            conn, e7, s7a, "single_choice",
            "Which type of chemical bond is formed by the mutual sharing of electrons between atoms?",
            [{"id": "A", "text": "Ionic Bond"}, {"id": "B", "text": "Covalent Bond"}, {"id": "C", "text": "Hydrogen Bond"}, {"id": "D", "text": "Metallic Bond"}],
            "B", "Easy", "Chemical Bonding",
            "A covalent bond results when atoms share one or more pairs of valence electrons.",
            secondary_language="Hindi",
            prompt_alt="परमाणुओं के बीच इलेक्ट्रॉनों की आपसी साझेदारी से किस प्रकार का रासायनिक बंध बनता है?",
            options_alt=[{"id": "A", "text": "आयनिक बंध"}, {"id": "B", "text": "सहसंयोजक बंध (Covalent Bond)"}, {"id": "C", "text": "हाइड्रोजन बंध"}, {"id": "D", "text": "धात्विक बंध"}],
            solution_alt="इलेक्ट्रॉन युग्मों की साझेदारी से सहसंयोजक बंध (Covalent Bond) बनता है।",
        )
        _insert_q(
            conn, e7, s7b, "true_false",
            "A positive catalyst increases the rate of a chemical reaction by lowering its activation energy.",
            [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}],
            "True", "Easy", "Chemical Kinetics",
            "True. Catalysts provide an alternative reaction pathway with lower activation energy.",
            secondary_language="Hindi",
            prompt_alt="एक धनात्मक उत्प्रेरक (positive catalyst) सक्रियण ऊर्जा को कम करके रासायनिक अभिक्रिया की दर को बढ़ाता है।",
            solution_alt="सही। उत्प्रेरक कम सक्रियण ऊर्जा वाला वैकल्पिक मार्ग प्रदान करता है।",
        )


def _insert_exam(conn, *, title, description, subject, scope, level, timing_mode, total_time_seconds, status, created_by, target_category="General") -> int:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO exams (title, description, subject, scope, level, timing_mode, total_time_seconds, status, target_category, randomize_questions, randomize_options, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?)
        """,
        (title, description, subject, scope, level, timing_mode, total_time_seconds, status, target_category, created_by, now, now),
    )
    eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute("UPDATE exams SET exam_code = ? WHERE id = ? AND (exam_code IS NULL OR TRIM(exam_code) = '')", (f"OBE-{1000 + int(eid)}", eid))
    return eid


def _insert_section(conn, exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks) -> int:
    conn.execute(
        """
        INSERT INTO sections (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def _insert_q(
    conn,
    exam_id,
    section_id,
    question_type,
    prompt,
    options,
    correct_answer,
    difficulty,
    topic,
    solution,
    marks=None,
    negative_marks=None,
    secondary_language="",
    prompt_alt="",
    options_alt=None,
    solution_alt="",
) -> int:
    conn.execute(
        """
        INSERT INTO questions (section_id, exam_id, question_type, prompt, options_json, correct_answer_json, marks, negative_marks, difficulty, topic, solution, secondary_language, prompt_alt, options_alt_json, solution_alt, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            section_id,
            exam_id,
            question_type,
            prompt,
            json.dumps(options),
            json.dumps(correct_answer),
            marks,
            negative_marks,
            difficulty,
            topic,
            solution,
            secondary_language,
            prompt_alt,
            json.dumps(options_alt or []),
            solution_alt,
            utc_now_iso(),
        ),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def _seed_sample_attempt(conn, exam_id, user_id, answers_map, section_times, total_time, max_score, minutes_ago):
    q_rows = conn.execute(
        "SELECT id, section_id, options_json FROM questions WHERE exam_id = ? ORDER BY id",
        (exam_id,),
    ).fetchall()
    q_order = {}
    opt_order = {}
    for qr in q_rows:
        sid = str(qr["section_id"])
        q_order.setdefault(sid, []).append(qr["id"])
        opts = json.loads(qr["options_json"] or "[]")
        opt_order[str(qr["id"])] = [o["id"] for o in opts if isinstance(o, dict) and "id" in o]

    started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    submitted = started + timedelta(seconds=total_time)

    total_score = sum(v[2] for v in answers_map.values())
    correct = sum(1 for v in answers_map.values() if v[1] == 1)
    incorrect = sum(1 for v in answers_map.values() if v[1] == 0)
    unattempted = sum(1 for v in answers_map.values() if v[1] is None)
    pct = round((total_score / max_score) * 100, 2) if max_score > 0 else 0.0

    conn.execute(
        """
        INSERT INTO attempts (exam_id, user_id, status, question_order_json, option_order_json, started_at, submitted_at, total_time_spent_seconds, section_time_spent_json, total_score, max_score, percentage, correct_count, incorrect_count, unattempted_count)
        VALUES (?, ?, 'submitted', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            exam_id, user_id, json.dumps(q_order), json.dumps(opt_order),
            started.isoformat(), submitted.isoformat(), total_time, json.dumps(section_times),
            round(total_score, 2), max_score, pct, correct, incorrect, unattempted,
        ),
    )
    attempt_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    for qr in q_rows:
        qid = qr["id"]
        sid = qr["section_id"]
        ans, is_corr, marks, t_sec = answers_map.get(qid, (None, None, 0.0, 0))
        conn.execute(
            """
            INSERT INTO attempt_answers (attempt_id, question_id, section_id, user_answer_json, is_marked_for_review, time_spent_seconds, is_correct, marks_awarded)
            VALUES (?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (attempt_id, qid, sid, json.dumps(ans) if ans is not None else None, t_sec, is_corr, marks),
        )
