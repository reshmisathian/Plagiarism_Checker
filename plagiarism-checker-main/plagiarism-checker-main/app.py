from flask import Flask, render_template, request, redirect, url_for, send_file
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import InputRequired, Length, ValidationError
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
from sqlite3 import Error
import requests
from bs4 import BeautifulSoup
from googleapiclient.discovery import build
import wikipedia
import os
import logging
import nltk
from nltk.tokenize import sent_tokenize
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
from sentence_transformers import SentenceTransformer
import re
from transformers import AutoTokenizer, AutoModelForSeq2SeqLM
import io
import csv
from datetime import datetime

# Download necessary NLTK resources
nltk.download('punkt', quiet=True)

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Google Search API Setup (Replace with your credentials)
GOOGLE_API_KEY = "AIzaSyCwb17iIqk35jqYZAxQYzC3LKUjtmkFbkQ"  # Replace with your actual API key
GOOGLE_CSE_ID = "e3b1a8ae609d54d5b"  # Replace with your actual CSE ID

app = Flask(__name__)
app.config['SECRET_KEY'] = '0151c0ad7455bc6801bbedee0751524dd15e816f25f8b23283ba11007d0cbb35'  # Change this in production!

# Load the sentence transformer model for semantic similarity
model_name = 'all-MiniLM-L6-v2'  # Lightweight model good for semantic similarity
try:
    sentence_model = SentenceTransformer(model_name)
    logger.info(f"Successfully loaded SentenceTransformer model: {model_name}")
except Exception as e:
    logger.error(f"Error loading SentenceTransformer model: {e}")
    sentence_model = None

# Configure Flask-Login
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# User Database (SQLite)
DATABASE = 'users.db'

# Helper function to create database connection
def create_db_connection():
    conn = None
    try:
        conn = sqlite3.connect(DATABASE)
        logger.info("Connection to SQLite DB successful")
    except Error as e:
        logger.error(f"The error '{e}' occurred")
    return conn

# Helper function to create tables if they don't exist
def create_table(conn, create_table_sql):
    """creates a table from the create_table_sql statement
    :param conn: Connection object
    :param create_table_sql: a CREATE TABLE statement
    :return:
    """
    try:
        c = conn.cursor()
        c.execute(create_table_sql)
    except Error as e:
        logger.error(f"Error creating table: {e}")

# Create connection
conn = create_db_connection()

# SQL query to create users table
create_users_table = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL
);
"""

# SQL query to create plagiarism_checks table to store historical checks
create_checks_table = """
CREATE TABLE IF NOT EXISTS plagiarism_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    content_type TEXT NOT NULL,
    similarity_score REAL NOT NULL,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    content_snippet TEXT,
    FOREIGN KEY (user_id) REFERENCES users (id)
);
"""

# Creates tables
if conn is not None:
    create_table(conn, create_users_table)
    create_table(conn, create_checks_table)
    conn.close()
else:
    logger.error("Error! cannot create the database connection.")

# User Class (For Flask-Login)
class User(UserMixin):
    def __init__(self, id, username, password):
        self.id = id
        self.username = username
        self.password = password

@login_manager.user_loader
def load_user(user_id):
    conn = create_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    user_data = cur.fetchone()
    conn.close()

    if user_data:
        return User(id=user_data[0], username=user_data[1], password=user_data[2])
    return None  # User not found

# Registration Form
class RegisterForm(FlaskForm):
    username = StringField(validators=[InputRequired(), Length(min=4, max=20)], render_kw={"placeholder": "Username"})
    password = PasswordField(validators=[InputRequired(), Length(min=8, max=20)], render_kw={"placeholder": "Password"})
    submit = SubmitField("Register")

    def validate_username(self, username):
        conn = create_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE username = ?", (username.data,))
        existing_user = cur.fetchone()
        conn.close()

        if existing_user:
            raise ValidationError("That username already exists. Please choose a different one.")

# Login Form
class LoginForm(FlaskForm):
    username = StringField(validators=[InputRequired(), Length(min=4, max=20)],
                         render_kw={"placeholder": "Username"})
    password = PasswordField(validators=[InputRequired(), Length(min=8, max=20)],
                            render_kw={"placeholder": "Password"})
    submit = SubmitField("Login")

# Routes
@app.route('/')
def index():
    return render_template('index.html')  # Home page

@app.route('/register', methods=['GET', 'POST'])
def register():
    form = RegisterForm()

    if form.validate_on_submit():
        hashed_password = generate_password_hash(form.password.data)

        conn = create_db_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO users (username, password) VALUES (?, ?)",
                    (form.username.data, hashed_password))
        conn.commit()
        conn.close()

        return redirect(url_for('login'))  # Redirect to login after registration

    return render_template('register.html', form=form)

@app.route('/login', methods=['GET', 'POST'])
def login():
    form = LoginForm()

    if form.validate_on_submit():
        conn = create_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE username = ?", (form.username.data,))
        user_data = cur.fetchone()
        conn.close()

        logger.debug(f"User data from database: {user_data}")  # Debugging

        if user_data:
            user = User(id=user_data[0], username=user_data[1], password=user_data[2])
            logger.debug(f"Hashed password from database: {user.password}")  # Debugging
            logger.debug(f"Password from form: {form.password.data}")  # Debugging

            if check_password_hash(user.password, form.password.data):
                login_user(user)
                return redirect(url_for('dashboard'))
            else:
                logger.debug("Password check failed")  # Debugging

        else:
            logger.debug("User not found")  # Debugging
        return '<h1>Invalid username or password</h1>'
    return render_template('login.html', form=form)

@app.route('/logout', methods=['GET', 'POST'])
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))  # back to login page

@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html', name=current_user.username)

# Fetch and preprocess web content
def fetch_and_extract_text(url):
    """Fetch content from URL and extract text"""
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'}
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Remove script, style elements and comments
        for element in soup(['script', 'style', 'header', 'footer', 'nav']):
            element.decompose()
            
        # Get text
        text = soup.get_text(separator=' ')
        
        # Clean text
        text = re.sub(r'\s+', ' ', text)  # Replace multiple spaces with single space
        text = re.sub(r'[^\x00-\x7F]+', ' ', text)  # Remove non-ASCII characters
        
        return text.strip()
    except Exception as e:
        logger.error(f"Error fetching content from {url}: {e}")
        return ""

# Google Search function
def search_google(query, api_key, cse_id, num_results=5):
    """
    Searches Google using the Custom Search API and returns a list of URLs.
    
    Args:
        query (str): The search query.
        api_key (str): Your Google Custom Search API key.
        cse_id (str): Your Custom Search Engine ID.
        num_results (int): The number of search results to return.
        
    Returns:
        list: A list of URLs from the search results.
    """
    try:
        # Limit the query to a reasonable length
        query = query[:300].replace('\n', ' ').strip()
        
        # Create the service object
        service = build("customsearch", "v1", developerKey=api_key)
        
        # Execute the search
        results = service.cse().list(q=query, cx=cse_id, num=num_results).execute()

        # Extract URLs from the results
        urls = []
        for item in results.get("items", []):
            urls.append(item["link"])
        
        return urls
    except Exception as e:
        logger.error(f"Error searching Google: {e}")
        return []

# Securely fetch the token from the environment
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

def search_github(code_snippet, num_results=3):
    """Search GitHub for similar code"""
    if not GITHUB_TOKEN:
        logger.warning("GitHub Token not found. Skipping GitHub search.")
        return []
        
    url = "https://api.github.com/search/code"
    query = code_snippet[:100].replace('\n', ' ').strip()
    
    params = {'q': query, 'per_page': num_results}
    
    headers = {
        'Accept': 'application/vnd.github.v3+json',
        'User-Agent': 'PlagiarismChecker',
        'Authorization': f'token {GITHUB_TOKEN}'
    }
    
    try:
        response = requests.get(url, params=params, headers=headers)
        response.raise_for_status()
        
        results = response.json()
        return [item.get('html_url') for item in results.get('items', []) if 'html_url' in item]
    except Exception as e:
        logger.error(f"Error searching GitHub: {e}")
        return []

def check_wikipedia(text):
    """
    Searches Wikipedia for the given text and returns the URL of the article if found.
    Returns None if not found or an error occurs.
    """
    try:
        results = wikipedia.search(text[:100])  # Use first 100 chars as query
        if results:
            first_result = results[0]
            try:
                page = wikipedia.page(first_result)
                content = page.content
                return {"url": page.url, "content": content}  # Return URL and content
            except wikipedia.exceptions.DisambiguationError as e:
                logger.warning(f"Wikipedia DisambiguationError: {e}")
                return None
            except wikipedia.exceptions.PageError as e:
                logger.warning(f"Wikipedia PageError: {e}")
                return None
        return None
    except Exception as e:
        logger.error(f"Error searching Wikipedia: {e}")
        return None

# Semantic similarity functions
def get_sentence_embeddings(text):
    """Get embeddings for a text using SentenceTransformer"""
    if not sentence_model:
        return None, None
    try:
        # Split text into sentences
        sentences = sent_tokenize(text)
        # Get embeddings
        embeddings = sentence_model.encode(sentences)
        return embeddings, sentences
    except Exception as e:
        logger.error(f"Error generating embeddings: {e}")
        return None, None

def calculate_semantic_similarity(text1, text2):
    """Calculate semantic similarity between two texts"""
    if not sentence_model:
        return 0, []
    
    try:
        # Clean and normalize texts
        text1 = re.sub(r'\s+', ' ', text1).strip().lower()
        text2 = re.sub(r'\s+', ' ', text2).strip().lower()
        
        # Get embeddings for both texts
        embeddings1, sentences1 = get_sentence_embeddings(text1)
        embeddings2, sentences2 = get_sentence_embeddings(text2)
        
        if embeddings1 is None or embeddings2 is None or len(embeddings1) == 0 or len(embeddings2) == 0:
            return 0, []
        
        # Calculate cosine similarity between all sentence pairs
        similarities = []
        similar_pairs = []
        
        for i, emb1 in enumerate(embeddings1):
            for j, emb2 in enumerate(embeddings2):
                # Calculate cosine similarity
                sim = cosine_similarity([emb1], [emb2])[0][0]
                if sim > 0.8:  # High similarity threshold
                    similarities.append(sim)
                    similar_pairs.append((sentences1[i], sentences2[j], sim))
        
        # Calculate overall similarity
        if not similarities:
            return 0, []
        
        # Sort similar pairs by similarity score (descending)
        similar_pairs.sort(key=lambda x: x[2], reverse=True)
        
        # Take top 5 similar pairs or all if less than 5
        top_similar_pairs = similar_pairs[:min(5, len(similar_pairs))]
        
        # Calculate similarity as percentage of sentences with high similarity
        # Weighing the number of matched sentences and their similarity scores
        similarity_score = (len(similarities) / max(len(sentences1), len(sentences2))) * np.mean(similarities)
        
        # Return average similarity and top similar pairs
        return similarity_score, top_similar_pairs
        
    except Exception as e:
        logger.error(f"Error calculating semantic similarity: {e}")
        return 0, []

def calculate_lexical_similarity(text1, text2):
    """Calculate lexical similarity using TF-IDF and cosine similarity"""
    try:
        # Clean and normalize texts
        text1 = re.sub(r'\s+', ' ', text1).strip().lower()
        text2 = re.sub(r'\s+', ' ', text2).strip().lower()
        
        if not text1 or not text2:
            return 0
            
        # Create TF-IDF vectorizer
        vectorizer = TfidfVectorizer(lowercase=True, stop_words='english')
        
        # Fit and transform the texts
        tfidf_matrix = vectorizer.fit_transform([text1, text2])
        
        # Calculate cosine similarity
        similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
        
        return similarity
    except Exception as e:
        logger.error(f"Error calculating lexical similarity: {e}")
        return 0

def detect_paraphrasing(source_texts, user_text):
    """
    Detect if user_text is a paraphrase of any source_text
    Returns similarity score and similar sentence pairs
    """
    highest_sim_score = 0
    best_source = ""
    best_similar_pairs = []
    
    for source_text in source_texts:
        if not source_text or not user_text:
            continue
            
        # Calculate semantic similarity (for paraphrase detection)
        sem_sim, similar_pairs = calculate_semantic_similarity(source_text, user_text)
        
        # Calculate lexical similarity (for direct copying)
        lex_sim = calculate_lexical_similarity(source_text, user_text)
        
        # Combine scores, giving more weight to semantic similarity for paraphrase detection
        if sem_sim is not None:
            combined_sim = 0.7 * sem_sim + 0.3 * lex_sim
        else:
            combined_sim = lex_sim
        
        # Keep track of highest similarity
        if combined_sim > highest_sim_score:
            highest_sim_score = combined_sim
            best_similar_pairs = similar_pairs
            
    return highest_sim_score, best_similar_pairs

def perform_plagiarism_check(text, check_type="text"):
    """
    Performs a plagiarism check using various search engines and APIs.
    
    Args:
        text (str): The text to check for plagiarism.
        check_type (str): The type of content to check ("text", "code", or "document").
        
    Returns:
        dict: A dictionary containing similarity score, sources, and similar content.
    """
    sources = []  # Initialize list of sources
    source_contents = []  # List to store content from sources
    paraphrase_score = 0.0  # Score for paraphrased content
    similar_pairs = []  # List to store similar sentence pairs
    verbatim_score = 0.0  # Score for verbatim (direct) matches
    
    # Limit check to reasonable length
    text = text[:3000]  # Limit input text to 3000 chars
    
    # If the text is too short, return a low similarity score
    if len(text.strip()) < 10:
        return {
            "similarity_score": "0.00%",
            "paraphrase_score": "0.00%",
            "verbatim_score": "0.00%",
            "sources": [],
            "source_details": [],
            "similar_pairs": []
        }
    
    # Check based on content type
    if check_type == "text" or check_type == "document":
        # Wikipedia API
        try:
            wikipedia_result = check_wikipedia(text)
            if wikipedia_result:
                sources.append({"url": wikipedia_result["url"], "source": "Wikipedia"})
                source_contents.append(wikipedia_result["content"])
                
                # Calculate actual similarity with Wikipedia content
                wiki_sim = calculate_lexical_similarity(text, wikipedia_result["content"])
                verbatim_score = max(verbatim_score, wiki_sim)
        except Exception as e:
            logger.error(f"Error using Wikipedia API: {e}")

        # Google Search
        try:
            google_results = search_google(text, GOOGLE_API_KEY, GOOGLE_CSE_ID, num_results=3)
            google_similarities = []
            
            for url in google_results:
                sources.append({"url": url, "source": "Google Search"})
                # Fetch and extract text from URL
                source_text = fetch_and_extract_text(url)
                if source_text:
                    source_contents.append(source_text)
                    
                    # Calculate similarity with this source
                    google_sim = calculate_lexical_similarity(text, source_text)
                    google_similarities.append(google_sim)
            
            # Update verbatim score with highest Google result similarity
            if google_similarities:
                verbatim_score = max(verbatim_score, max(google_similarities))
                
        except Exception as e:
            logger.error(f"Error using Google API: {e}")
    
    # For code, check GitHub
    if check_type == "code":
        try:
            github_results = search_github(text, num_results=3)
            github_similarity = 0
            
            # Each GitHub result found increases similarity
            if github_results:
                # Calculate a similarity score based on number of results
                # More results = higher similarity
                github_similarity = min(0.7, len(github_results) * 0.25)
                
            for url in github_results:
                sources.append({"url": url, "source": "GitHub"})
            
            verbatim_score = max(verbatim_score, github_similarity)
                
        except Exception as e:
            logger.error(f"Error searching GitHub: {e}")
        
        # Also try Google for code
        try:
            google_results = search_google(text, GOOGLE_API_KEY, GOOGLE_CSE_ID, num_results=2)
            google_code_similarity = 0
            
            if google_results:
                # Calculate similarity based on number of results
                google_code_similarity = min(0.5, len(google_results) * 0.25)
            
            for url in google_results:
                sources.append({"url": url, "source": "Google Search"})
            
            verbatim_score = max(verbatim_score, google_code_similarity)
                
        except Exception as e:
            logger.error(f"Error using Google API for code: {e}")
    
    # Check for paraphrasing (for text/document only)
    if check_type in ["text", "document"] and source_contents:
        paraphrase_score, similar_pairs = detect_paraphrasing(source_contents, text)
    
    # Calculate combined similarity score
    combined_score = max(verbatim_score, paraphrase_score)
    
    # Normalize and convert to percentage
    normalized_score = min(combined_score, 1.0)
    similarity_score = normalized_score * 100  # Convert to percentage
    
    # Store check in database
    if current_user and hasattr(current_user, 'id'):
        try:
            conn = create_db_connection()
            cur = conn.cursor()
            
            # Get snippet (first 200 chars)
            snippet = text[:200] if len(text) > 200 else text
            
            cur.execute(
                "INSERT INTO plagiarism_checks (user_id, content_type, similarity_score, content_snippet) VALUES (?, ?, ?, ?)",
                (current_user.id, check_type, normalized_score, snippet)
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error saving check to database: {e}")

    # Format scores for display
    return {
        "similarity_score": f"{similarity_score:.2f}%",
        "paraphrase_score": f"{(paraphrase_score * 100):.2f}%",
        "verbatim_score": f"{(verbatim_score * 100):.2f}%",
        "sources": [source["url"] for source in sources],
        "source_details": sources,
        "similar_pairs": similar_pairs
    }

@app.route('/check_plagiarism', methods=['POST'])
@login_required
def check_plagiarism():
    if request.method == 'POST':
        content_text = request.form.get('content-text', '')
        code_text = request.form.get('code-text', '')
        text = content_text  # Default to content text
        check_type = "text"  # Default type
        
        # Handle file upload
        if 'file' in request.files:
            file = request.files['file']
            if file and file.filename:
                try:
                    file_content = file.read().decode('utf-8')
                    text = file_content
                    check_type = "document"
                except Exception as e:
                    logger.error(f"Error reading file: {e}")
                    return render_template('dashboard.html', error=f"Error reading file: {e}", name=current_user.username)
        
        # Handle URL
        url = request.form.get('url', '')
        if url:
            try:
                response = requests.get(url)
                response.raise_for_status()
                soup = BeautifulSoup(response.content, 'html.parser')
                url_text = soup.get_text()
                text = url_text
                check_type = "document"
            except requests.exceptions.RequestException as e:
                logger.error(f"Error fetching URL: {e}")
                return render_template('dashboard.html', error=f"Error fetching URL: {e}", name=current_user.username)
        
        # Handle code text
        if code_text:
            text = code_text
            check_type = "code"
        
        # If no text is provided at all
        if not text:
            return render_template('dashboard.html', error="Please enter some text, upload a file, or enter code.", name=current_user.username)

        # Perform plagiarism check
        result = perform_plagiarism_check(text, check_type)
        
        # Get snippet for the template
        content_snippet = text[:200] if len(text) > 200 else text
        
        return render_template('results.html', 
                              result=result["similarity_score"],
                              paraphrase_score=result.get("paraphrase_score", "0.00%"),
                              verbatim_score=result.get("verbatim_score", "0.00%"),
                              sources=result["sources"],
                              source_details=result["source_details"],
                              similar_pairs=result.get("similar_pairs", []),
                              check_type=check_type,
                              content_snippet=content_snippet,
                              current_user=current_user)

# Add the route for results page
@app.route('/results')
@login_required
def results():
    # This is just a fallback if someone tries to access /results directly
    # Normally, this page is rendered by the check_plagiarism function
    return redirect(url_for('dashboard'))

# Add route for check history
@app.route('/history')
@login_required
def history():
    conn = create_db_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, content_type, similarity_score, timestamp, content_snippet FROM plagiarism_checks WHERE user_id = ? ORDER BY timestamp DESC LIMIT 20",
        (current_user.id,)
    )
    checks = cur.fetchall()
    conn.close()
    
    # Format checks for display
    formatted_checks = []
    for check in checks:
        formatted_checks.append({
            'id': check[0],
            'content_type': check[1],
            'similarity_score': f"{check[2] * 100:.2f}%",
            'timestamp': check[3],
            'content_snippet': check[4]
        })
    
    return render_template('history.html', checks=formatted_checks, current_user=current_user)

@app.route('/feedback', methods=['GET', 'POST'])
@login_required
def feedback():
    if request.method == 'POST':
        rating = request.form.get('rating')
        comment = request.form.get('comment')

        # Store the feedback (database, file, etc.)
        # Add Logic to store in database
        return render_template('feedback_success.html')
    return render_template('feedback.html')

# New route to download a report for a specific check
@app.route('/download_report/<int:check_id>')
@login_required
def download_report(check_id):
    # Verify the check belongs to the current user
    conn = create_db_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT c.id, c.content_type, c.similarity_score, c.timestamp, c.content_snippet, u.username "
        "FROM plagiarism_checks c JOIN users u ON c.user_id = u.id "
        "WHERE c.id = ? AND c.user_id = ?",
        (check_id, current_user.id)
    )
    check = cur.fetchone()
    conn.close()
    
    if not check:
        return "Report not found or unauthorized", 404
    
    # Create CSV in memory
    output = io.StringIO()
    writer = csv.writer(output)
    
    # Write header
    writer.writerow(['Plagiarism Check Report'])
    writer.writerow(['Generated on', datetime.now().strftime('%Y-%m-%d %H:%M:%S')])
    writer.writerow([])
    writer.writerow(['Check ID', check[0]])
    writer.writerow(['User', check[5]])
    writer.writerow(['Content Type', check[1]])
    writer.writerow(['Similarity Score', f"{check[2] * 100:.2f}%"])
    writer.writerow(['Check Date', check[3]])
    writer.writerow([])
    writer.writerow(['Content Snippet'])
    writer.writerow([check[4]])
    
    # Reset the pointer to the beginning of the StringIO object
    output.seek(0)
    
    # Create a BytesIO object from the StringIO object
    mem = io.BytesIO()
    mem.write(output.getvalue().encode('utf-8'))
    mem.seek(0)
    
    # Send the file
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    return send_file(
        mem,
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'plagiarism_report_{check_id}_{timestamp}.csv'
    )

# New route to save and download the current report
@app.route('/save_and_download_current_report', methods=['POST'])
@login_required
def save_and_download_current_report():
    similarity_score = float(request.form.get('similarity_score', '0').replace('%', '')) / 100  # Convert percentage to decimal
    check_type = request.form.get('check_type', 'text')
    content_snippet = request.form.get('content_snippet', '')
    
    # Save to database
    conn = create_db_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO plagiarism_checks (user_id, content_type, similarity_score, content_snippet) VALUES (?, ?, ?, ?)",
        (current_user.id, check_type, similarity_score, content_snippet)
    )
    conn.commit()
    
    # Get the ID of the newly inserted record
    cur.execute("SELECT last_insert_rowid()")
    check_id = cur.fetchone()[0]
    conn.close()
    
    # Redirect to download route
    return redirect(url_for('download_report', check_id=check_id))

if __name__ == '__main__':
    app.run(debug=True)