import os
import json
import uuid
import calendar as cal_module
from io import BytesIO
from datetime import datetime, date, timedelta
from flask import Flask, render_template, request, redirect, url_for, session, send_file, jsonify
from dotenv import load_dotenv
from google import genai
from google.genai import types
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, PageBreak

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key-change-me")
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024  # 15 MB upload limit

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

HISTORY_FILE = "history.json"


# ---------- History helpers ----------

def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, FileNotFoundError):
        return []


def save_history(history):
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


def build_calendar(year, month, history):
    cal = cal_module.Calendar(firstweekday=6)  # Sunday-first
    by_date = {}
    for rec in history:
        by_date.setdefault(rec["date"], []).append(rec)

    weeks, week = [], []
    for d in cal.itermonthdates(year, month):
        records = by_date.get(d.isoformat(), [])
        avg = round(sum(r["percentage"] for r in records) / len(records)) if records else None
        week.append({"date": d, "in_month": d.month == month, "records": records, "avg": avg})
        if len(week) == 7:
            weeks.append(week)
            week = []
    if week:
        weeks.append(week)
    return weeks


def summarize(records):
    """Group records by topic / difficulty with average percentage."""
    def group_by(key):
        groups = {}
        for r in records:
            groups.setdefault(r[key], []).append(r["percentage"])
        return [
            {key: name, "avg": round(sum(vals) / len(vals)), "count": len(vals)}
            for name, vals in groups.items()
        ]
    return group_by("topic"), group_by("difficulty")


def parse_quiz_json(response_text):
    raw_text = response_text.strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("```")[1]
        if raw_text.startswith("json"):
            raw_text = raw_text[4:]
        raw_text = raw_text.strip("`\n ")
    quiz = json.loads(raw_text)
    if not isinstance(quiz, list) or len(quiz) == 0:
        raise ValueError("AI returned an empty or invalid quiz format.")
    for q in quiz:
        if not all(k in q for k in ("question", "options", "answer")):
            raise ValueError("AI response is missing required fields.")
    return quiz


def calculate_streak(history):
    """Current consecutive-day streak, counting today or yesterday as the anchor."""
    if not history:
        return 0
    dates = set(r["date"] for r in history)
    today = date.today()
    check_date = today if today.isoformat() in dates else today - timedelta(days=1)
    streak = 0
    while check_date.isoformat() in dates:
        streak += 1
        check_date -= timedelta(days=1)
    return streak


def longest_streak(history):
    """Best-ever consecutive-day streak, for badge purposes."""
    if not history:
        return 0
    dates = sorted(set(datetime.strptime(r["date"], "%Y-%m-%d").date() for r in history))
    longest = current = 1
    for i in range(1, len(dates)):
        if (dates[i] - dates[i - 1]).days == 1:
            current += 1
            longest = max(longest, current)
        elif (dates[i] - dates[i - 1]).days > 1:
            current = 1
    return longest


BADGE_DEFINITIONS = [
    {"id": "first_quiz", "icon": "🎉", "name": "First Quiz", "desc": "Completed your first quiz"},
    {"id": "perfect_score", "icon": "💯", "name": "Perfectionist", "desc": "Scored 100% on a quiz"},
    {"id": "ten_quizzes", "icon": "📚", "name": "Quiz Explorer", "desc": "Completed 10 quizzes"},
    {"id": "twenty_five_quizzes", "icon": "🏆", "name": "Quiz Master", "desc": "Completed 25 quizzes"},
    {"id": "streak_3", "icon": "🔥", "name": "3-Day Streak", "desc": "Studied 3 days in a row"},
    {"id": "streak_7", "icon": "⚡", "name": "7-Day Streak", "desc": "Studied 7 days in a row"},
    {"id": "note_taker", "icon": "📸", "name": "Note Taker", "desc": "Generated a quiz from uploaded notes"},
    {"id": "smart_reviewer", "icon": "🎯", "name": "Smart Reviewer", "desc": "Used Smart Review mode"},
]


def get_earned_badges(history):
    earned = set()
    if len(history) >= 1:
        earned.add("first_quiz")
    if any(r["percentage"] == 100 for r in history):
        earned.add("perfect_score")
    if len(history) >= 10:
        earned.add("ten_quizzes")
    if len(history) >= 25:
        earned.add("twenty_five_quizzes")
    if longest_streak(history) >= 3:
        earned.add("streak_3")
    if longest_streak(history) >= 7:
        earned.add("streak_7")
    if any(r["topic"].startswith("Notes:") for r in history):
        earned.add("note_taker")
    if any(r["topic"].startswith("Smart Review:") for r in history):
        earned.add("smart_reviewer")
    return earned


@app.context_processor
def inject_streak():
    return {"global_streak": calculate_streak(load_history())}


# ---------- Quiz routes ----------

@app.route("/")
def welcome():
    return render_template("welcome.html")


@app.route("/how-it-works")
def how_it_works():
    return render_template("how_it_works.html")


@app.route("/examples")
def examples():
    return render_template("examples.html")


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/create")
def index():
    history_data = load_history()
    total_quizzes = len(history_data)
    xp = total_quizzes * 100 + sum(r.get("score", 0) * 20 for r in history_data)
    level = xp // 500 + 1
    level_progress = int(((xp % 500) / 500.0) * 100)
    current_streak = calculate_streak(history_data)
    earned_badges_set = get_earned_badges(history_data)
    earned_badges = list(earned_badges_set)
    recent_badges = [b for b in BADGE_DEFINITIONS if b["id"] in earned_badges_set][:3]

    return render_template(
        "index.html",
        total_quizzes=total_quizzes,
        xp=xp,
        level=level,
        level_progress=level_progress,
        current_streak=current_streak,
        earned_badges=earned_badges,
        recent_badges=recent_badges,
        badge_definitions=BADGE_DEFINITIONS
    )


@app.route("/generate", methods=["POST"])
def generate():
    topic = request.form.get("topic", "").strip()
    num_questions = request.form.get("num_questions", "5")
    if num_questions == "custom":
        num_questions = request.form.get("custom_questions", "5")
    difficulty = request.form.get("difficulty", "Medium")
    language = request.form.get("language", "English")
    include_extra = request.form.get("include_extra") == "on"
    notes_file = request.files.get("notes_file")
    has_file = notes_file and notes_file.filename != ""

    if not topic and not has_file:
        return render_template("index.html", error="Please enter a topic, paste some text, or upload your notes.")

    # Adaptive difficulty check
    history_data = load_history()
    topic_lower = topic.lower()
    had_struggle = False
    for r in history_data:
        if r.get("topic", "").lower() == topic_lower and r.get("percentage", 100) < 80:
            had_struggle = True
            break

    if had_struggle:
        difficulty = "Hard"
        session["adaptive_mode"] = True
    else:
        session["adaptive_mode"] = False

    extra_instruction = (
        "In addition to questions based directly on the provided content, also include some "
        "questions on closely related concepts that go beyond what's covered, scaled to the chosen difficulty."
        if include_extra else
        "Base all questions strictly on the provided content."
    )

    adaptive_instruction = ""
    if session.get("adaptive_mode"):
        adaptive_instruction = "\nIMPORTANT: The student previously struggled with this topic (score < 80%). Focus specifically on trickier, deeper, and more conceptually challenging questions to help test and improve their understanding."

    language_instruction = f"\nGenerate all quiz content (questions, options, explanations, hints) strictly in this language: {language}."

    base_instructions = f"""You are a quiz-making assistant. Generate exactly {num_questions} multiple-choice
questions with exactly 4 options (A, B, C, D), one correct answer, a short one-sentence explanation
of why that answer is correct, and a short one-sentence hint that nudges the student toward the
answer WITHOUT revealing it directly. Difficulty: {difficulty}. {extra_instruction}{adaptive_instruction}{language_instruction}
Return ONLY a valid JSON array with this structure:
[{{"question": "...", "options": {{"A":"...","B":"...","C":"...","D":"..."}}, "answer": "A", "explanation": "...", "hint": "..."}}]
"""

    contents = []
    display_topic = topic

    if has_file:
        allowed_types = {
            "image/png": "image/png",
            "image/jpeg": "image/jpeg",
            "image/webp": "image/webp",
            "application/pdf": "application/pdf",
        }
        mime_type = allowed_types.get(notes_file.mimetype)
        if not mime_type:
            return render_template("index.html", error="Please upload a PNG, JPEG, WEBP image, or a PDF file.")

        file_bytes = notes_file.read()
        file_prompt = base_instructions + "\nAnalyze the attached notes/document and base the quiz on its content."
        if topic:
            file_prompt += f"\nAdditional context from the student: {topic}"

        contents = [
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            file_prompt,
        ]
        display_topic = topic if topic else f"Notes: {notes_file.filename}"
    else:
        contents = [base_instructions + f"\nTopic/Text: {topic}"]

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        quiz = parse_quiz_json(response.text)
    except (json.JSONDecodeError, ValueError) as e:
        return render_template("index.html", error=f"The AI returned an unexpected format. Please try again. ({e})")
    except Exception as e:
        return render_template("index.html", error=f"Couldn't generate a quiz right now: {e}")

    session["quiz"] = quiz
    session["topic"] = display_topic[:60] + ("..." if len(display_topic) > 60 else "")
    session["difficulty"] = difficulty
    session["language"] = language
    return redirect(url_for("quiz"))


@app.route("/smart-review")
def smart_review():
    history_data = load_history()

    if len(history_data) < 3:
        return render_template("smart_review_locked.html", count=len(history_data))

    topic_summary, _ = summarize(history_data)
    topic_summary.sort(key=lambda x: x["avg"])
    weak_topics = topic_summary[:3]
    topics_text = ", ".join(t["topic"] for t in weak_topics)

    prompt = f"""You are a quiz-making assistant creating a "Smart Review" quiz to help a student
improve on topics they have struggled with. Generate exactly 7 multiple-choice questions covering
the following topics, focusing on the concepts a student would find tricky: {topics_text}.
Each question must have exactly 4 options (A, B, C, D), one correct answer, a short
one-sentence explanation of why that answer is correct, and a short one-sentence hint that
nudges the student toward the answer WITHOUT revealing it directly. Difficulty: Medium.
Return ONLY a valid JSON array with this structure:
[{{"question": "...", "options": {{"A":"...","B":"...","C":"...","D":"..."}}, "answer": "A", "explanation": "...", "hint": "..."}}]
"""

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        quiz = parse_quiz_json(response.text)
    except Exception as e:
        return render_template("smart_review_locked.html", count=len(history_data), error=str(e))

    display_topic = f"Smart Review: {topics_text}"
    session["quiz"] = quiz
    session["topic"] = display_topic[:60] + ("..." if len(display_topic) > 60 else "")
    session["difficulty"] = "Medium"
    return redirect(url_for("quiz"))

def load_profile():
    profile_path = "profile_data.json"
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "name": "Quiz Explorer",
        "bio": "Study smarter, practice daily, and unlock your potential with AI.",
        "avatar": "avatar_wizard"
    }

def save_profile(data):
    profile_path = "profile_data.json"
    try:
        with open(profile_path, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


@app.route("/profile")
def profile():
    history_data = load_history()
    total_quizzes = len(history_data)
    avg_score = round(sum(r["percentage"] for r in history_data) / total_quizzes) if total_quizzes else 0
    best_score = max((r["percentage"] for r in history_data), default=0)
    member_since_iso = history_data[0]["date"] if history_data else date.today().isoformat()
    try:
        member_since = datetime.strptime(member_since_iso, "%Y-%m-%d").strftime("%B %Y")
    except ValueError:
        member_since = "June 2026"
    current_streak = calculate_streak(history_data)
    best_streak = longest_streak(history_data)
    
    profile_data = load_profile()
    earned_badges = list(get_earned_badges(history_data))

    return render_template(
        "profile.html",
        total_quizzes=total_quizzes, avg_score=avg_score, best_score=best_score,
        member_since=member_since, current_streak=current_streak, best_streak=best_streak,
        profile=profile_data, badges=BADGE_DEFINITIONS, earned_badges=earned_badges
    )


@app.route("/profile/edit", methods=["POST"])
def edit_profile():
    name = request.form.get("name", "").strip()
    bio = request.form.get("bio", "").strip()
    avatar = request.form.get("avatar", "").strip()
    
    profile_data = load_profile()
    if name:
        profile_data["name"] = name
    profile_data["bio"] = bio
    
    custom_pic = request.files.get("custom_pic")
    if custom_pic and custom_pic.filename != "":
        os.makedirs(os.path.join("static", "uploads"), exist_ok=True)
        ext = os.path.splitext(custom_pic.filename)[1]
        filename = f"profile_pic_{uuid.uuid4().hex}{ext}"
        filepath = os.path.join("static", "uploads", filename)
        custom_pic.save(filepath)
        profile_data["avatar"] = f"uploads/{filename}"
    elif avatar:
        profile_data["avatar"] = avatar
        
    save_profile(profile_data)
    return redirect(url_for("profile"))


@app.route("/settings")
def settings():
    return render_template("settings.html", history_count=len(load_history()))


@app.route("/settings/clear-history", methods=["POST"])
def clear_history():
    save_history([])
    return redirect(url_for("settings"))


@app.route("/upgrade")
def upgrade():
    return render_template("upgrade.html")


@app.route("/quiz")
def quiz():
    quiz = session.get("quiz")

    print("\n========== QUIZ DATA ==========")
    print(quiz)
    print("===============================\n")

    if not quiz:
        return redirect(url_for("index"))

    return render_template(
        "quiz.html",
        quiz=quiz,
        topic=session.get("topic", "Your Quiz")
    )
@app.route("/submit", methods=["POST"])
def submit():
    quiz = session.get("quiz")
    if not quiz:
        return redirect(url_for("index"))

    score = 0
    results = []
    for i, q in enumerate(quiz):
        user_answer = request.form.get(f"q{i}")
        correct = q["answer"]
        is_correct = user_answer == correct
        if is_correct:
            score += 1
        results.append({
            "question": q["question"],
            "options": q["options"],
            "correct": correct,
            "user_answer": user_answer,
            "is_correct": is_correct,
            "explanation": q.get("explanation", ""),
        })

    total = len(quiz)
    now = datetime.now()
    
    # Read time_spent from the form submission (seconds)
    time_spent = int(request.form.get("time_spent", total * 24))
    
    # Read per-question time durations
    question_times_raw = request.form.get("question_times", "[]")
    try:
        question_times = json.loads(question_times_raw)
    except Exception:
        question_times = [round(time_spent / total)] * total if total > 0 else []

    # Calculate learning efficiency index (accuracy scaled by speed)
    pct = round(score / total * 100) if total > 0 else 0
    target_time = total * 30  # 30 seconds per question is 100% target
    speed_factor = min(1.2, target_time / time_spent) if time_spent > 0 else 1.0
    attempt_efficiency = min(100, max(0, round(pct * speed_factor)))

    record = {
        "id": str(uuid.uuid4()),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "topic": session.get("topic", "Untitled"),
        "difficulty": session.get("difficulty", "Medium"),
        "language": session.get("language", "English"),
        "score": score,
        "total": total,
        "percentage": pct,
        "bookmarked": False,
        "quiz": quiz,
        "results": results,
        "time_spent": time_spent,
        "question_times": question_times,
        "efficiency": attempt_efficiency
    }
    history = load_history()
    history.append(record)
    save_history(history)
    
    weak_questions = [r["question"] for r in results if not r["is_correct"]]
    summary_text = None
    if weak_questions:
        try:
            summary_prompt = f"""A student just took a quiz on "{session.get('topic', 'a topic')}" and scored
{score}/{total}. They got these questions wrong: {'; '.join(weak_questions)}.
In 2-3 short sentences, give them an encouraging, specific takeaway on what to review next.
Speak directly to the student. Do not repeat the score back to them."""
            summary_response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[summary_prompt],
            )
            summary_text = summary_response.text.strip()
        except Exception:
            summary_text = None
            
    record["summary"] = summary_text        
    return render_template(
        "results.html", 
        results=results, 
        score=score, 
        total=total, 
        summary=summary_text,
        time_spent=time_spent,
        question_times=question_times
    )

@app.route("/check-answer", methods=["POST"])
def check_answer():
    quiz = session.get("quiz")
    data = request.get_json()
    index = data.get("index")
    selected = data.get("selected")

    if quiz is None or index is None or not (0 <= index < len(quiz)):
        return {"error": "Invalid request"}, 400

    q = quiz[index]
    is_correct = selected == q["answer"]
    return {
        "is_correct": is_correct,
        "correct_answer": q["answer"],
        "explanation": q.get("explanation", ""),
    }

@app.route("/download-quiz")
def download_quiz():
    quiz = session.get("quiz")
    if not quiz:
        return redirect(url_for("index"))

    topic = session.get("topic", "QuizForge Quiz")
    difficulty = session.get("difficulty", "Medium")

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=letter,
        topMargin=0.75 * inch, bottomMargin=0.75 * inch,
        leftMargin=0.75 * inch, rightMargin=0.75 * inch,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle("TitleStyle", parent=styles["Title"], fontSize=20, spaceAfter=4)
    meta_style = ParagraphStyle("MetaStyle", parent=styles["Normal"], textColor=colors.grey, spaceAfter=14)
    question_style = ParagraphStyle("QuestionStyle", parent=styles["Normal"], fontSize=12, fontName="Helvetica-Bold", spaceBefore=14, spaceAfter=6)
    option_style = ParagraphStyle("OptionStyle", parent=styles["Normal"], fontSize=11, leftIndent=20, spaceAfter=2)
    explanation_style = ParagraphStyle("ExplanationStyle", parent=styles["Normal"], fontSize=10, textColor=colors.HexColor("#4b5563"), leftIndent=20, spaceAfter=6)

    elements = [
        Paragraph("QuizForge", title_style),
        Paragraph(f"Topic: {topic} &nbsp;&nbsp;|&nbsp;&nbsp; Difficulty: {difficulty} &nbsp;&nbsp;|&nbsp;&nbsp; {len(quiz)} Questions", meta_style),
        Paragraph("Name: _____________________&nbsp;&nbsp;&nbsp;&nbsp; Date: ____________", meta_style),
    ]

    for i, q in enumerate(quiz, start=1):
        elements.append(Paragraph(f"{i}. {q['question']}", question_style))
        for key, value in q["options"].items():
            elements.append(Paragraph(f"&#9675; {key}. {value}", option_style))

    elements.append(PageBreak())
    elements.append(Paragraph("Answer Key", title_style))

    for i, q in enumerate(quiz, start=1):
        elements.append(Paragraph(f"{i}. {q['question']}", question_style))
        elements.append(Paragraph(f"Correct Answer: {q['answer']}", option_style))
        if q.get("explanation"):
            elements.append(Paragraph(f"Explanation: {q['explanation']}", explanation_style))

    doc.build(elements)
    buffer.seek(0)

    filename = f"quizforge-{datetime.now().strftime('%Y%m%d-%H%M')}.pdf"
    return send_file(buffer, mimetype="application/pdf", as_attachment=True, download_name=filename)


@app.route("/my-quizzes")
def my_quizzes():
    history_data = load_history()
    history_data.sort(key=lambda r: (r["date"], r["time"]), reverse=True)
    return render_template("my_quizzes.html", records=history_data)


@app.route("/bookmarks")
def bookmarks():
    history_data = load_history()
    bookmarked = [r for r in history_data if r.get("bookmarked")]
    bookmarked.sort(key=lambda r: (r["date"], r["time"]), reverse=True)
    return render_template("bookmarks.html", records=bookmarked)


@app.route("/toggle-bookmark/<record_id>", methods=["POST"])
def toggle_bookmark(record_id):
    history_data = load_history()
    for r in history_data:
        if r["id"] == record_id:
            r["bookmarked"] = not r.get("bookmarked", False)
            break
    save_history(history_data)
    return redirect(request.referrer or url_for("my_quizzes"))


@app.route("/retake/<record_id>")
def retake(record_id):
    history_data = load_history()
    record = next((r for r in history_data if r["id"] == record_id), None)
    if not record or "quiz" not in record:
        return redirect(url_for("my_quizzes"))
    session["quiz"] = record["quiz"]
    session["topic"] = record["topic"]
    session["difficulty"] = record["difficulty"]
    session["language"] = record.get("language", "English")
    return redirect(url_for("quiz"))


# ---------- History & reflection routes ----------


def calculate_advanced_metrics(filtered, history_data, today):
    # Perfection Rate
    perfect_count = len([r for r in filtered if r["percentage"] == 100])
    perfection_rate = round((perfect_count / len(filtered)) * 100) if filtered else 0

    # Learning Efficiency & Average Time
    for r in filtered:
        if "time_spent" not in r:
            r["time_spent"] = r.get("total", 5) * 24  # default to 24s per question
        if "efficiency" not in r:
            target = r.get("total", 5) * 30
            actual = r["time_spent"]
            factor = min(1.2, target / actual) if actual > 0 else 1.0
            r["efficiency"] = min(100, max(0, round(r["percentage"] * factor)))
            
    overall_efficiency = round(sum(r["efficiency"] for r in filtered) / len(filtered)) if filtered else 0
    avg_time = sum(r["time_spent"] for r in filtered) / len(filtered) if filtered else 0
    avg_time_str = f"{int(avg_time // 60):02d}:{int(avg_time % 60):02d}"

    # Daily Growth
    all_dates = sorted(list(set(r["date"] for r in history_data)), reverse=True)
    today_str = today.isoformat()
    today_quizzes = [r for r in history_data if r["date"] == today_str]
    today_avg = sum(r["percentage"] for r in today_quizzes) / len(today_quizzes) if today_quizzes else None
    
    prev_date = None
    for d in all_dates:
        if d != today_str:
            prev_date = d
            break
            
    if prev_date:
        prev_quizzes = [r for r in history_data if r["date"] == prev_date]
        prev_avg = sum(r["percentage"] for r in prev_quizzes) / len(prev_quizzes) if prev_quizzes else None
    else:
        prev_avg = None
        
    improvement = round(today_avg - prev_avg) if (today_avg is not None and prev_avg is not None) else None

    return {
        "perfection_rate": perfection_rate,
        "perfect_count": perfect_count,
        "overall_efficiency": overall_efficiency,
        "avg_time_str": avg_time_str,
        "improvement": improvement
    }


@app.route("/analysis/<period>")
def analysis(period):
    history_data = load_history()
    today = date.today()

    cutoffs = {
        "day": today,
        "week": today - timedelta(days=7),
        "month": today - timedelta(days=30),
        "year": today - timedelta(days=365),
    }
    titles = {"day": "Today", "week": "Weekly", "month": "Monthly", "year": "Yearly"}
    cutoff = cutoffs.get(period, date.min)
    title = titles.get(period, "All-Time")

    # Check if period is a specific date string (YYYY-MM-DD)
    is_specific_date = False
    try:
        target_date = datetime.strptime(period, "%Y-%m-%d").date()
        is_specific_date = True
    except ValueError:
        pass

    if is_specific_date:
        filtered = [r for r in history_data if r["date"] == period]
        title = target_date.strftime("%B %d, %Y")
    elif period == "day":
        filtered = [r for r in history_data if r["date"] == today.isoformat()]
        title = "Today"
    else:
        filtered = [r for r in history_data if datetime.strptime(r["date"], "%Y-%m-%d").date() >= cutoff]

    weeks = build_calendar(today.year, today.month, history_data)

    if not filtered:
        return render_template(
            "analysis.html", title=title, period=period, has_data=False,
            weeks=weeks, today=today,
        )

    overall_avg = round(sum(r["percentage"] for r in filtered) / len(filtered))
    if overall_avg >= 85:
        performance_rating = "Excellent"
    elif overall_avg >= 70:
        performance_rating = "Good"
    elif overall_avg >= 50:
        performance_rating = "Average"
    else:
        performance_rating = "Needs Improvement"

    best_score = max(r["percentage"] for r in filtered)
    lowest_score = min(r["percentage"] for r in filtered)

    easy_count = len([r for r in filtered if r["difficulty"] == "Easy"])
    medium_count = len([r for r in filtered if r["difficulty"] == "Medium"])
    hard_count = len([r for r in filtered if r["difficulty"] == "Hard"])

    topic_summary, difficulty_summary = summarize(filtered)
    topic_summary.sort(key=lambda x: x["avg"])  # hardest topics first
    weak_areas = topic_summary[:5]
    trend = build_trend(filtered)

    # Calculate advanced metrics
    adv_metrics = calculate_advanced_metrics(filtered, history_data, today)

    roadmap = None
    try:
        all_topics = [t["topic"] for t in topic_summary]
        topics_str = ", ".join(all_topics)
        
        roadmap_prompt = f"""You are QuizForge AI, a gamified personal tutor. 
Analyze the student's quiz performance details:
- Period: {title}
- Total Quizzes Taken: {len(filtered)}
- Average Accuracy: {overall_avg}%
- Performance by Topic: {", ".join(f"{t['topic']} ({t['avg']}% accuracy)" for t in topic_summary[:5])}
- Performance by Difficulty: {", ".join(f"{d['difficulty']} ({d['avg']}% accuracy)" for d in difficulty_summary)}

Based on this, return a JSON object representing their Personal Study Path with the following keys:
1. "level_title": A creative gamified level rank/title (e.g. "Algorithm Apprentice", "Data Science Squire", "Debugging Knight", "AI Wizard").
2. "level_progress": An integer between 10 and 99 indicating progress to the next rank.
3. "progress_text": A short sentence explaining what is needed to reach the next rank.
4. "review_html": A brief 2-3 sentence overview of their current standing and motivation (using only <p> and <strong>).
5. "milestones": A list of exactly 3 milestones. Each milestone must be a JSON object with:
   - "title": A short title of the action (e.g., "Revise Python list slice basics").
   - "description": A 1-sentence action item detailing what to study.
   - "topic": The exact topic name this milestone targets. This MUST be one of: {topics_str}.

Return ONLY valid JSON. Do not include markdown code block formatting."""

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[roadmap_prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        roadmap = json.loads(response.text.strip())
        
        required_keys = ["level_title", "level_progress", "progress_text", "review_html", "milestones"]
        if not all(k in roadmap for k in required_keys) or len(roadmap["milestones"]) < 3:
            raise ValueError("Invalid roadmap structure")
            
        for m in roadmap["milestones"]:
            if m.get("topic") not in all_topics:
                m["topic"] = all_topics[0]
    except Exception as e:
        fallback_topic = topic_summary[0]["topic"] if topic_summary else "General Review"
        roadmap = {
            "level_title": "Quiz Explorer" if overall_avg < 70 else "Quiz Champion",
            "level_progress": 50,
            "progress_text": "Complete more quizzes to earn your next level!",
            "review_html": f"<p>Keep practicing to sharpen your skills! You are currently showing steady progress in <strong>{fallback_topic}</strong>.</p>",
            "milestones": [
                {
                    "title": f"Review {fallback_topic} fundamentals",
                    "description": "Go through your past quiz results and focus on explaining the core definitions.",
                    "topic": fallback_topic
                },
                {
                    "title": "Practice speed drills",
                    "description": "Try to solve questions in under 30 seconds to build fluid recall.",
                    "topic": fallback_topic
                },
                {
                    "title": "Target high difficulty",
                    "description": "Generate a hard-level quiz to test the limits of your understanding.",
                    "topic": fallback_topic
                }
            ]
        }

    return render_template(
        "analysis.html", 
        title=title, 
        period=period,
        has_data=True,
        overall_avg=overall_avg,
        total_quizzes=len(filtered),
        performance_rating=performance_rating,
        topic_summary=topic_summary, difficulty_summary=difficulty_summary,
        weak_areas=weak_areas, trend=trend, roadmap=roadmap,
        weeks=weeks, today=today,
        **adv_metrics
    )


@app.route("/analysis/custom")
def analysis_custom():
    start = request.args.get("start")
    end = request.args.get("end")
    history_data = load_history()
    today = date.today()
    weeks = build_calendar(today.year, today.month, history_data)

    if not start or not end:
        return render_template("analysis.html", title="Custom Range", period="custom", has_data=False, weeks=weeks, today=today)

    filtered = [r for r in history_data if start <= r["date"] <= end]

    if not filtered:
        return render_template("analysis.html", title="Custom Range", period="custom", has_data=False, weeks=weeks, today=today)

    overall_avg = round(sum(r["percentage"] for r in filtered) / len(filtered))
    if overall_avg >= 85:
        performance_rating = "Excellent"
    elif overall_avg >= 70:
        performance_rating = "Good"
    elif overall_avg >= 50:
        performance_rating = "Average"
    else:
        performance_rating = "Needs Improvement"

    best_score = max(r["percentage"] for r in filtered)
    lowest_score = min(r["percentage"] for r in filtered)

    easy_count = len([r for r in filtered if r["difficulty"] == "Easy"])
    medium_count = len([r for r in filtered if r["difficulty"] == "Medium"])
    hard_count = len([r for r in filtered if r["difficulty"] == "Hard"])

    topic_summary, difficulty_summary = summarize(filtered)
    topic_summary.sort(key=lambda x: x["avg"])
    weak_areas = topic_summary[:5]
    trend = build_trend(filtered)

    # Calculate advanced metrics
    adv_metrics = calculate_advanced_metrics(filtered, history_data, today)

    ai_review = None
    try:
        review_prompt = f"""You are QuizForge AI, an analytical personal tutor. 
Analyze the student's quiz performance details from {start} to {end}:
- Total Quizzes Taken: {len(filtered)}
- Average Accuracy: {overall_avg}%
- Performance by Topic: {", ".join(f"{t['topic']} ({t['avg']}% accuracy)" for t in topic_summary[:5])}
- Performance by Difficulty: {", ".join(f"{d['difficulty']} ({d['avg']}% accuracy)" for d in difficulty_summary)}

Write a structured performance review in HTML format (using only <p>, <strong>, <ul>, <li> tags). Do not include any ```html block wrappers or extra text.
Structure the review into three short sections:
1. <strong>Current Progress:</strong> A brief, encouraging 1-2 sentence analysis of their current standing.
2. <strong>Strengths & Growth Areas:</strong> Highlight where they excel and where they need focus (mention specific topics).
3. <strong>Tutor's Recommendation:</strong> Provide 2 clear, actionable next steps for their study sessions.

Keep the tone academic, motivating, and highly personalized. Speak directly to the student."""
        review_response = client.models.generate_content(model="gemini-2.5-flash", contents=[review_prompt])
        ai_review = review_response.text.strip()
        if ai_review.startswith("```html"):
            ai_review = ai_review[7:]
        if ai_review.endswith("```"):
            ai_review = ai_review[:-3]
        ai_review = ai_review.strip()
    except Exception:
        ai_review = None

    return render_template(
        "analysis.html",
        best_score=best_score,
        lowest_score=lowest_score,
        easy_count=easy_count,
        medium_count=medium_count,
        hard_count=hard_count,
        title=f"{start} to {end}",
        performance_rating=performance_rating,
        period="custom",
        has_data=True,
        overall_avg=overall_avg,
        total_quizzes=len(filtered),
        topic_summary=topic_summary,
        difficulty_summary=difficulty_summary,
        weak_areas=weak_areas,
        trend=trend,
        ai_review=ai_review,
        weeks=weeks,
        today=today,
        **adv_metrics
    )   

def build_trend(records):
    """Chronological list of {date, percentage, time_spent} for the line chart."""
    sorted_records = sorted(records, key=lambda r: (r["date"], r["time"]))
    return [
        {
            "date": r["date"],
            "percentage": r["percentage"],
            "time_spent": r.get("time_spent", r.get("total", 5) * 24)
        }
        for r in sorted_records
    ]


@app.route("/get-analogy", methods=["POST"])
def get_analogy():
    data = request.get_json()
    question = data.get("question")
    correct_answer = data.get("correct_answer")
    
    prompt = f"""You are QuizForge AI, a supportive and highly creative personal tutor.
A student is struggling to understand the concept behind this multiple-choice question:
Question: "{question}"
Correct Answer: "{correct_answer}"

Provide a creative, easy-to-understand real-world analogy to explain the concept. 
Additionally, include a memorable mnemonic device (e.g. acronym, short phrase) to help them lock it in their memory.
Write the explanation in HTML format, using only <p>, <strong>, <em>, and <ul>/<li> tags. Make it motivating and concise (3-4 sentences max). Speak directly to the student."""
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[prompt]
        )
        analogy_text = response.text.strip()
        if analogy_text.startswith("```html"):
            analogy_text = analogy_text[7:]
        if analogy_text.endswith("```"):
            analogy_text = analogy_text[:-3]
        analogy_text = analogy_text.strip()
        return jsonify({"analogy": analogy_text})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(debug=True)