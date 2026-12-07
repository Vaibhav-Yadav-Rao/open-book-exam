# Standardized Question, Answer & Metadata Formats

Open Book Exam supports bulk authoring and importing of complete multi-section exams or section-level question banks in three standardized formats: **JSON**, **CSV**, and **Structured Text (`.txt`)**.

## Core Rules
1. **One Question Type Per Section**: Every section enforces exactly one `question_type`:
   - `single_choice`: Single option correct (`"A"`, `"B"`, `"C"`, etc.)
   - `multi_choice`: Multiple options correct (`["A", "C"]` in JSON, or `"A|C"` in CSV/TXT)
   - `numerical`: Floating-point or integer number with optional `tolerance` (e.g., `{"value": 2.5, "tolerance": 0.05}`)
   - `one_word`: Case-insensitive word or synonym list (`["recursion"]` in JSON, or `"qubit|qbit"` in CSV/TXT)
   - `true_false`: `"True"` or `"False"`
2. **Per-Section Timing & Negative Marking**:
   - `timing_mode`: `"per_section"` (each section uses `time_limit_seconds`), `"overall"` (shared `total_time_seconds`), or `"unrestricted"` (untimed).
   - `negative_marks`: Positive magnitude deducted on wrong answers (e.g., `0.25`, `1.0`, or `0` for no negative marking). Unattempted questions receive `0`.
3. **Exam Categories & Lifecycle**:
   - `subject`: Any subject string (e.g., `"Physics"`, `"Computer Science"`)
   - `target_category`: `"General"` (all students) or a subject category name (only allowed students in Live mode)
   - `scope`: `"Chapter"` | `"Unit"` | `"Complete Test"`
   - `level`: `"Basic"` | `"Advance"`
   - `status`: `"unpublished"` (`"draft"`) | `"live"` | `"attempted"` (`"over"`)
4. **Optional Bilingual Support (English + Secondary Language, e.g., Hindi)**:
   - Include `secondary_language` (e.g., `"Hindi"`), `prompt_alt`, and `options_alt` (`option_a_alt`..`option_e_alt` in CSV, `A_ALT)`..`E_ALT)` in TXT) when a question supports switching languages. Leave empty if monolingual.

---

## 1. JSON Format (`.json`)
Supports either a **full exam object** (`exam` + `sections`) or a **questions-only array/object** (`{"questions": [...]}`) when importing into an existing section.

- Options may be provided as `[{"id": "A", "text": "..."}, ...]` or shorthand strings `["...", "..."]` (automatically assigned `A`, `B`, `C`, `D`...).
- Optional per-question `marks` and `negative_marks` override the section defaults when set.

See [sample_exam.json](sample_formats/sample_exam.json).

---

## 2. CSV Format (`.csv`)
Tabular format with the following header columns:

| Column | Required | Description |
| :--- | :---: | :--- |
| `section_title` | Yes (for full exam) | Groups rows into sections; all rows in one section must share the same `question_type`. |
| `question_type` | Yes | `single_choice`, `multi_choice`, `numerical`, `one_word`, or `true_false` |
| `section_time_sec` | No | Section time limit in seconds (`0` = unrestricted) |
| `marks` | No | Positive marks per correct answer (default `1.0`) |
| `negative_marks` | No | Deducted marks on wrong answer (default `0.0`) |
| `prompt` | Yes | Question text (Primary / English) |
| `secondary_language` | No | Optional language label (e.g., `Hindi`) |
| `prompt_alt` | No | Optional translated question text |
| `option_a` .. `option_e` | Choice types | Option texts (`option_a`..`option_e`) |
| `option_a_alt` .. `option_e_alt` | No | Optional translated options matching A..E |
| `correct_answer` | Yes | `B` (single), `A\|C` (multi), `42.5` (numerical), `word1\|word2` (one-word), `True`/`False` |
| `tolerance` | No | Allowed `+/-` numeric tolerance (default `0`) |
| `difficulty` | No | `Easy`, `Medium`, or `Hard` |
| `topic` | No | Topic/chapter tag |
| `solution` | No | Detailed explanation shown post-submission |

See [sample_questions.csv](sample_formats/sample_questions.csv).

---

## 3. Structured Text Format (`.txt`)
Human-friendly block markup using `[EXAM]`, `[SECTION]`, and `[QUESTION]` blocks:

```text
[EXAM]
TITLE: Exam Title
SUBJECT: Computer Science
SCOPE: Unit
LEVEL: Advance
TIMING_MODE: per_section
STATUS: draft
DESCRIPTION: Optional multi-line description.

[SECTION]
TITLE: Section A - Single Choice
TYPE: single_choice
TIME_LIMIT: 300
MARKS: 4
NEGATIVE: 1

[QUESTION]
PROMPT: Question prompt (can span multiple lines)
ALT_LANG: Hindi
PROMPT_ALT: वैकल्पिक भाषा में प्रश्न (Optional)
A) First option
B) Second option
A_ALT) पहला विकल्प
B_ALT) दूसरा विकल्प
ANSWER: B
DIFFICULTY: Medium
TOPIC: Algorithms
SOLUTION: Step-by-step explanation (can span multiple lines)
```

See [sample_exam.txt](sample_formats/sample_exam.txt).
