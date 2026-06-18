# ⚡ QuizForge

QuizForge is a gamified, AI-powered quiz generator that turns notes, textbooks, images, or study topics into personalized interactive quizzes in seconds.

## 🚀 Features
* **AI Quiz Generation**: Generates MCQs from text, notes, PDFs, or images using Gemini 2.5.
* **Multilingual & Voice Input**: Voice dictation and quiz translation in 6 languages.
* **Adaptive Challenge**: Auto-scales difficulty to Hard if past scores on a topic are < 80%.
* **Gamified Rewards**: Leveling system, XP tracking, daily streaks, and achievement badges.
* **Interactive Presentation**: Fullscreen step-by-step slideshow explaining the workflow.
* **Progress Analytics**: Tracks study duration and score trends using Chart.js.

## 🛠 Tech Stack
* **Backend**: Flask (Python)
* **Frontend**: HTML5, Vanilla CSS, JS (Chart.js)
* **AI Engine**: Google Gemini 2.5 Flash API

## ⚙️ Quick Start

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Add credentials** to `.env`:
   ```env
   FLASK_SECRET_KEY=your_flask_secret
   GEMINI_API_KEY=your_gemini_key
   ```

3. **Run the app**:
   ```bash
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.
