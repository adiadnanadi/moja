"""
📚 STUDY HUB - Kompletna aplikacija za učenje
Radi lokalno i na Render.com
"""

from flask import Flask, render_template, request, jsonify, redirect, url_for
import sqlite3
import os
import json
import re
import requests
import pdfplumber
from docx import Document
from werkzeug.utils import secure_filename
from datetime import datetime
import uuid

# ============================================
# KONFIGURACIJA
# ============================================
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "gsk_TVOJ_BACKUP_KLJUC_OVDJE")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "study-hub-secret-2024")

# Detect hosting environment
IS_PRODUCTION = os.environ.get('RENDER') or os.environ.get('RAILWAY_ENVIRONMENT')

if IS_PRODUCTION:
    UPLOAD_FOLDER = '/tmp/uploads'
    DATABASE_PATH = '/tmp/study_hub.db'
else:
    UPLOAD_FOLDER = 'static/uploads'
    DATABASE_PATH = 'data/study_hub.db'
    os.makedirs('data', exist_ok=True)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ============================================
# DATABASE
# ============================================

def get_db():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,
            original_name TEXT,
            content TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS quizzes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER,
            title TEXT,
            questions TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS flashcards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER,
            title TEXT,
            cards TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER,
            title TEXT,
            content TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER,
            correct INTEGER,
            total INTEGER,
            score REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    ''')
    conn.commit()
    conn.close()

# ============================================
# AI GENERATOR
# ============================================

def call_ai(prompt, max_tokens=4000):
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }
    data = {
        "model": "llama-3.3-70b-versatile",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.7
    }
    
    response = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers=headers,
        json=data,
        timeout=120
    )
    
    if response.status_code == 200:
        return response.json()['choices'][0]['message']['content']
    raise Exception(f"API Error: {response.text}")

def parse_json(text):
    cleaned = text.replace("```json", "").replace("```", "").strip()
    match = re.search(r'[\[\{][\s\S]*[\]\}]', cleaned)
    if match:
        return json.loads(match.group())
    return None

def extract_text(filepath):
    ext = os.path.splitext(filepath)[1].lower()
    text = ""
    
    if ext == '.pdf':
        with pdfplumber.open(filepath) as pdf:
            for page in pdf.pages:
                t = page.extract_text()
                if t:
                    text += t + "\n"
    elif ext in ['.docx', '.doc']:
        doc = Document(filepath)
        for para in doc.paragraphs:
            text += para.text + "\n"
    
    return text

# ============================================
# ROUTES
# ============================================

@app.route('/')
def index():
    conn = get_db()
    docs = conn.execute('SELECT * FROM documents ORDER BY created_at DESC').fetchall()
    stats = {
        'documents': conn.execute('SELECT COUNT(*) FROM documents').fetchone()[0],
        'quizzes': conn.execute('SELECT COUNT(*) FROM quizzes').fetchone()[0],
        'flashcards': conn.execute('SELECT COUNT(*) FROM flashcards').fetchone()[0],
    }
    
    results = conn.execute('SELECT SUM(correct) as c, SUM(total) as t FROM results').fetchone()
    if results['t'] and results['t'] > 0:
        stats['score'] = round((results['c'] / results['t']) * 100, 1)
    else:
        stats['score'] = 0
    
    conn.close()
    return render_template('index.html', documents=docs, stats=stats)

@app.route('/upload', methods=['POST'])
def upload():
    if 'file' not in request.files:
        return jsonify({'error': 'Nema fajla'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Nije izabran fajl'}), 400
    
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ['.pdf', '.docx', '.doc']:
        return jsonify({'error': 'Samo PDF i Word fajlovi'}), 400
    
    filename = f"{uuid.uuid4()}{ext}"
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(filepath)
    
    try:
        content = extract_text(filepath)
    except Exception as e:
        return jsonify({'error': f'Greška pri čitanju: {str(e)}'}), 400
    
    conn = get_db()
    cursor = conn.execute(
        'INSERT INTO documents (filename, original_name, content) VALUES (?, ?, ?)',
        (filename, file.filename, content)
    )
    doc_id = cursor.lastrowid
    conn.commit()
    conn.close()
    
    return jsonify({'success': True, 'id': doc_id, 'name': file.filename})

@app.route('/document/<int:doc_id>')
def document(doc_id):
    conn = get_db()
    doc = conn.execute('SELECT * FROM documents WHERE id = ?', (doc_id,)).fetchone()
    quizzes = conn.execute('SELECT * FROM quizzes WHERE document_id = ?', (doc_id,)).fetchall()
    flashcards = conn.execute('SELECT * FROM flashcards WHERE document_id = ?', (doc_id,)).fetchall()
    summaries = conn.execute('SELECT * FROM summaries WHERE document_id = ?', (doc_id,)).fetchall()
    conn.close()
    
    if not doc:
        return redirect('/')
    
    return render_template('document.html', doc=doc, quizzes=quizzes, 
                         flashcards=flashcards, summaries=summaries)

@app.route('/generate/quiz/<int:doc_id>', methods=['POST'])
def generate_quiz(doc_id):
    num = int(request.form.get('num', 10))
    
    conn = get_db()
    doc = conn.execute('SELECT * FROM documents WHERE id = ?', (doc_id,)).fetchone()
    
    if not doc:
        conn.close()
        return jsonify({'error': 'Dokument nije pronađen'}), 404
    
    text = doc['content'][:15000]
    
    prompt = f"""Kreiraj TAČNO {num} pitanja sa višestrukim izborom.

PRAVILA:
- 4 odgovora (A, B, C, D)
- Jedan tačan odgovor
- U "tacan" stavi CIJELI TEKST tačnog odgovora, NE slovo!

FORMAT:
[
    {{
        "pitanje": "Pitanje?",
        "a": "Odgovor A",
        "b": "Odgovor B", 
        "c": "Odgovor C",
        "d": "Odgovor D",
        "tacan": "Cijeli tekst tačnog odgovora"
    }}
]

TEKST:
{text}

SAMO JSON:"""
    
    try:
        response = call_ai(prompt)
        questions = parse_json(response)
        
        if questions:
            for q in questions:
                tacan = q.get('tacan', '').strip().lower()
                if tacan in ['a', 'b', 'c', 'd']:
                    q['tacan'] = q.get(tacan, '')
            
            cursor = conn.execute(
                'INSERT INTO quizzes (document_id, title, questions) VALUES (?, ?, ?)',
                (doc_id, f"Quiz - {doc['original_name']}", json.dumps(questions))
            )
            quiz_id = cursor.lastrowid
            conn.commit()
            conn.close()
            
            return jsonify({'success': True, 'quiz_id': quiz_id})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 500
    
    conn.close()
    return jsonify({'error': 'Greška pri generiranju'}), 500

@app.route('/generate/flashcards/<int:doc_id>', methods=['POST'])
def generate_flashcards(doc_id):
    num = int(request.form.get('num', 15))
    
    conn = get_db()
    doc = conn.execute('SELECT * FROM documents WHERE id = ?', (doc_id,)).fetchone()
    
    if not doc:
        conn.close()
        return jsonify({'error': 'Dokument nije pronađen'}), 404
    
    text = doc['content'][:15000]
    
    prompt = f"""Kreiraj {num} flashcard kartica za učenje.

FORMAT:
[
    {{
        "front": "Pitanje ili pojam",
        "back": "Odgovor ili definicija"
    }}
]

TEKST:
{text}

SAMO JSON:"""
    
    try:
        response = call_ai(prompt)
        cards = parse_json(response)
        
        if cards:
            cursor = conn.execute(
                'INSERT INTO flashcards (document_id, title, cards) VALUES (?, ?, ?)',
                (doc_id, f"Flashcards - {doc['original_name']}", json.dumps(cards))
            )
            fc_id = cursor.lastrowid
            conn.commit()
            conn.close()
            
            return jsonify({'success': True, 'flashcard_id': fc_id})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 500
    
    conn.close()
    return jsonify({'error': 'Greška pri generiranju'}), 500

@app.route('/generate/summary/<int:doc_id>', methods=['POST'])
def generate_summary(doc_id):
    conn = get_db()
    doc = conn.execute('SELECT * FROM documents WHERE id = ?', (doc_id,)).fetchone()
    
    if not doc:
        conn.close()
        return jsonify({'error': 'Dokument nije pronađen'}), 404
    
    text = doc['content'][:20000]
    
    prompt = f"""Napravi detaljan sažetak ovog teksta.

Struktura:
## 📌 GLAVNI POJMOVI
- pojam 1
- pojam 2

## 📖 KLJUČNE INFORMACIJE
- informacija 1
- informacija 2

## 📝 SAŽETAK
Paragraf sažetka...

TEKST:
{text}

SAŽETAK:"""
    
    try:
        summary = call_ai(prompt, max_tokens=2000)
        
        cursor = conn.execute(
            'INSERT INTO summaries (document_id, title, content) VALUES (?, ?, ?)',
            (doc_id, f"Sažetak - {doc['original_name']}", summary)
        )
        sum_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        return jsonify({'success': True, 'summary_id': sum_id})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 500

@app.route('/quiz/<int:quiz_id>')
def quiz(quiz_id):
    conn = get_db()
    quiz = conn.execute('SELECT * FROM quizzes WHERE id = ?', (quiz_id,)).fetchone()
    conn.close()
    
    if not quiz:
        return redirect('/')
    
    questions = json.loads(quiz['questions'])
    return render_template('quiz.html', quiz=quiz, questions=questions)

@app.route('/quiz/<int:quiz_id>/submit', methods=['POST'])
def submit_quiz(quiz_id):
    data = request.json
    answers = data.get('answers', {})
    
    conn = get_db()
    quiz = conn.execute('SELECT * FROM quizzes WHERE id = ?', (quiz_id,)).fetchone()
    
    if not quiz:
        conn.close()
        return jsonify({'error': 'Quiz nije pronađen'}), 404
    
    questions = json.loads(quiz['questions'])
    correct = 0
    results = []
    
    for i, q in enumerate(questions):
        user_answer = answers.get(str(i), '')
        is_correct = user_answer == q['tacan']
        if is_correct:
            correct += 1
        results.append({
            'question': q['pitanje'],
            'your_answer': user_answer,
            'correct_answer': q['tacan'],
            'is_correct': is_correct
        })
    
    total = len(questions)
    score = (correct / total * 100) if total > 0 else 0
    
    conn.execute(
        'INSERT INTO results (quiz_id, correct, total, score) VALUES (?, ?, ?, ?)',
        (quiz_id, correct, total, score)
    )
    conn.commit()
    conn.close()
    
    return jsonify({
        'correct': correct,
        'total': total,
        'score': round(score, 1),
        'results': results
    })

@app.route('/flashcards/<int:fc_id>')
def flashcards(fc_id):
    conn = get_db()
    fc = conn.execute('SELECT * FROM flashcards WHERE id = ?', (fc_id,)).fetchone()
    conn.close()
    
    if not fc:
        return redirect('/')
    
    cards = json.loads(fc['cards'])
    return render_template('flashcards.html', flashcard=fc, cards=cards)

@app.route('/summary/<int:sum_id>')
def summary(sum_id):
    conn = get_db()
    summary = conn.execute('SELECT * FROM summaries WHERE id = ?', (sum_id,)).fetchone()
    conn.close()
    
    if not summary:
        return redirect('/')
    
    return render_template('summary.html', summary=summary)

@app.route('/delete/document/<int:doc_id>', methods=['POST'])
def delete_document(doc_id):
    conn = get_db()
    doc = conn.execute('SELECT * FROM documents WHERE id = ?', (doc_id,)).fetchone()
    
    if doc:
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], doc['filename'])
        if os.path.exists(filepath):
            os.remove(filepath)
        
        conn.execute('DELETE FROM quizzes WHERE document_id = ?', (doc_id,))
        conn.execute('DELETE FROM flashcards WHERE document_id = ?', (doc_id,))
        conn.execute('DELETE FROM summaries WHERE document_id = ?', (doc_id,))
        conn.execute('DELETE FROM documents WHERE id = ?', (doc_id,))
        conn.commit()
    
    conn.close()
    return jsonify({'success': True})

# Health check za Render
@app.route('/health')
def health():
    return jsonify({'status': 'ok'})

# ============================================
# MAIN
# ============================================

# Inicijaliziraj bazu pri startu
init_db()

if __name__ == '__main__':
    print("""
╔═══════════════════════════════════════════════════════════╗
║                  📚 STUDY HUB                             ║
║   Otvori: http://localhost:5000                          ║
╚═══════════════════════════════════════════════════════════╝
    """)
    app.run(debug=True, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
