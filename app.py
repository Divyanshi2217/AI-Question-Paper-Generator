from flask import Flask, render_template, request, jsonify
import requests
import json
import re
import os

app = Flask(__name__)

# ─── CONFIG ─────────────────────────────────────────────────────────────────
# FREE Groq key: https://console.groq.com → API Keys → Create Key (no credit card)
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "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")
GROQ_URL     = "https://api.groq.com/openai/v1/chat/completions"

# Fallback models tried in order if one fails
GROQ_MODELS = [
    "llama-3.1-8b-instant",
    "llama3-8b-8192",
    "gemma2-9b-it",
    "mixtral-8x7b-32768",
]

SUBJECTS = [
    "Data Structures & Algorithms",
    "Database Management Systems (DBMS)",
    "Operating Systems",
    "Computer Networks",
    "Object Oriented Programming",
    "Software Engineering",
    "Artificial Intelligence & Machine Learning",
]

MARKS_MAP = {"easy": 2, "medium": 4, "hard": 6}
# ────────────────────────────────────────────────────────────────────────────


def query_groq(subject, difficulty, num_questions, marks):
    """Try each Groq model in order until one works."""

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    system_msg = (
        "You are an exam paper generator. "
        "Always respond with ONLY a valid JSON array. No markdown. No explanation."
    )

    user_msg = (
        f"Create {num_questions} university exam questions about '{subject}' "
        f"at {difficulty} difficulty. Each question is worth {marks} marks.\n\n"
        f"Respond with ONLY this JSON format:\n"
        f'[{{"question":"...", "marks":{marks}}}, {{"question":"...", "marks":{marks}}}]\n\n'
        f"Include exactly {num_questions} items in the array."
    )

    errors = []
    for model in GROQ_MODELS:
        try:
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user",   "content": user_msg}
                ],
                "temperature": 0.7,
                "max_tokens": 2048,   # safe limit for all models
            }
            resp = requests.post(GROQ_URL, headers=headers, json=payload, timeout=60)

            if resp.status_code == 400:
                detail = resp.json().get("error", {}).get("message", resp.text)
                errors.append(f"{model}: 400 Bad Request — {detail}")
                continue
            if resp.status_code == 401:
                raise RuntimeError("Invalid Groq API key. Get a free key at https://console.groq.com")
            if resp.status_code == 429:
                errors.append(f"{model}: rate limited")
                continue
            if not resp.ok:
                errors.append(f"{model}: HTTP {resp.status_code} — {resp.text[:100]}")
                continue

            content = resp.json()["choices"][0]["message"]["content"]
            if content.strip():
                return content

            errors.append(f"{model}: empty response")

        except RuntimeError:
            raise
        except Exception as e:
            errors.append(f"{model}: {str(e)}")
            continue

    raise RuntimeError("All Groq models failed:\n" + "\n".join(errors))


def _salvage_objects(text, marks_per_q):
    questions = []
    for obj in re.findall(r'\{[^{}]+\}', text, re.DOTALL):
        cleaned = re.sub(r',\s*}', '}', obj)
        try:
            parsed = json.loads(cleaned)
            if "question" in parsed:
                parsed.setdefault("marks", marks_per_q)
                questions.append(parsed)
        except json.JSONDecodeError:
            continue
    return questions


def extract_questions(raw, marks_per_q):
    raw = re.sub(r"```(?:json)?|```", "", raw).strip()

    try:
        data = json.loads(raw)
        if isinstance(data, list) and data:
            return data
    except json.JSONDecodeError:
        pass

    start = raw.find('[')
    end   = raw.rfind(']')
    if start != -1 and end != -1 and end > start:
        chunk = raw[start:end + 1]
        try:
            data = json.loads(chunk)
            if isinstance(data, list) and data:
                return data
        except json.JSONDecodeError:
            fixed = re.sub(r',\s*\]', ']', re.sub(r',\s*}', '}', chunk))
            try:
                data = json.loads(fixed)
                if isinstance(data, list) and data:
                    return data
            except json.JSONDecodeError:
                pass
        salvaged = _salvage_objects(chunk, marks_per_q)
        if salvaged:
            return salvaged

    salvaged = _salvage_objects(raw, marks_per_q)
    if salvaged:
        return salvaged

    questions = []
    for line in raw.splitlines():
        line = line.strip()
        m = re.match(r'^(?:Q?\d+[\.\):\-]?\s+)(.*)', line, re.IGNORECASE)
        if m:
            text = m.group(1).strip()
            if len(text) > 15:
                questions.append({"question": text, "marks": marks_per_q})
    if questions:
        return questions

    raise ValueError(f"Could not parse questions.\nRaw output:\n{raw[:600]}")


@app.route("/")
def index():
    return render_template("index.html", subjects=SUBJECTS)


@app.route("/debug")
def debug():
    """Visit /debug to verify your API key and see available models."""
    if GROQ_API_KEY == "your_groq_api_key_here":
        return jsonify({
            "status": "ERROR",
            "message": "GROQ_API_KEY not set.",
            "fix": "Run:  export GROQ_API_KEY=gsk_xxxx",
            "get_free_key": "https://console.groq.com"
        })

    results = {}
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}

    for model in GROQ_MODELS:
        try:
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": "Say: ok"}],
                "max_tokens": 5
            }
            r = requests.post(GROQ_URL, headers=headers, json=payload, timeout=15)
            if r.ok:
                reply = r.json()["choices"][0]["message"]["content"]
                results[model] = f"OK — replied: {reply.strip()}"
            else:
                detail = r.json().get("error", {}).get("message", r.text[:80])
                results[model] = f"HTTP {r.status_code} — {detail}"
        except Exception as e:
            results[model] = f"Exception: {str(e)}"

    return jsonify({"api_key_set": True, "models": results})


@app.route("/generate", methods=["POST"])
def generate():
    subject       = request.form.get("subject")
    difficulty    = request.form.get("difficulty")
    num_questions = int(request.form.get("num_questions", 5))

    marks_per_q = MARKS_MAP.get(difficulty, 4)
    total_marks = marks_per_q * num_questions

    try:
        raw = query_groq(subject, difficulty, num_questions, marks_per_q)
        questions = extract_questions(raw, marks_per_q)
    except Exception as e:
        return render_template(
            "result.html",
            subject=subject,
            difficulty=difficulty,
            questions=[{"question": f"Error: {str(e)}", "marks": marks_per_q}],
            total_marks=marks_per_q,
            num_questions=1,
            marks_per_q=marks_per_q,
            error=True
        ), 500

    for q in questions:
        q.setdefault("marks", marks_per_q)

    while len(questions) < num_questions:
        questions.append({
            "question": f"[Q{len(questions)+1} missing — try regenerating]",
            "marks": marks_per_q
        })

    return render_template(
        "result.html",
        subject=subject,
        difficulty=difficulty,
        questions=questions[:num_questions],
        total_marks=total_marks,
        num_questions=num_questions,
        marks_per_q=marks_per_q
    )


if __name__ == "__main__":
    app.run(debug=True)