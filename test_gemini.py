import os
import json
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

prompt = """You are a quiz-making assistant. When given a topic or text, generate exactly
3 multiple-choice questions. Each question must have exactly 4 options (A, B, C, D) and one
correct answer. Difficulty: Medium. Topic: Photosynthesis.
Return ONLY a valid JSON array with this structure:
[{"question": "...", "options": {"A":"...","B":"...","C":"...","D":"..."}, "answer": "A"}]
"""

response = client.models.generate_content(
    model="gemini-2.5-flash",
    contents=prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json"
    )
)

print("RAW RESPONSE TEXT:")
print(response.text)

quiz = json.loads(response.text)
print("\nPARSED QUIZ:")
for q in quiz:
    print(q["question"], "->", q["options"], "Answer:", q["answer"])