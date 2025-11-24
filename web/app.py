import os
import sys
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from flask import Flask, session, redirect, request, url_for, render_template, abort, flash, send_file, jsonify
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv
from io import BytesIO
from datetime import datetime
import textwrap


# load env
load_dotenv()

# import your models
from bot.models import Ticket, Transcript, Category, Config, Base

# flask app
app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.getenv('FLASK_SECRET_KEY') or os.getenv('SECRET_KEY') or 'dev-secret'

# Database setup
DATABASE_URL = os.getenv('DATABASE_URL') or 'sqlite:///database.db'
DB = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith('sqlite') else {})
SessionLocal = sessionmaker(bind=DB)

# Ensure transcripts folder exists
TRANSCRIPTS_DIR = os.path.join(os.path.dirname(__file__), 'transcripts')
os.makedirs(TRANSCRIPTS_DIR, exist_ok=True)

# Panel credentials & API key
ADMIN_USER = os.getenv('ADMIN_USER', 'admin')
ADMIN_PASS = os.getenv('ADMIN_PASS', 'password')
PANEL_API_KEY = os.getenv('PANEL_API_KEY') or os.getenv('API_KEY') or 'changemeapikey'


# ------------------------------
# Helpers
# ------------------------------

def require_auth():
    return 'user' in session

def login_required(fn):
    from functools import wraps
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not require_auth():
            flash('Please log in to access that page', 'error')
            return redirect(url_for('login', next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def api_key_required(f):
    from functools import wraps
    @wraps(f)
    def wrapper(*args, **kwargs):
        key = request.headers.get('x-api-key') or request.args.get('api_key')
        if not key or key != PANEL_API_KEY:
            return {"ok": False, "error": "Invalid API key"}, 401
        return f(*args, **kwargs)
    return wrapper


# ------------------------------
# Auth routes
# ------------------------------

@app.route('/')
def index():
    if require_auth():
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    next_page = request.args.get('next') or url_for('dashboard')
    if request.method == 'POST':
        u = request.form.get('username', '')
        p = request.form.get('password', '')
        if u == ADMIN_USER and p == ADMIN_PASS:
            session['user'] = u
            flash('Logged in successfully', 'success')
            return redirect(next_page)
        flash('Invalid credentials', 'error')
        return redirect(url_for('login'))
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.pop('user', None)
    flash('Logged out', 'success')
    return redirect(url_for('login'))


# ------------------------------
# Dashboard
# ------------------------------

@app.route('/dashboard')
@login_required
def dashboard():
    s = SessionLocal()
    try:
        open_count = s.query(Ticket).filter(Ticket.status == 'open').count()
        closed_count = s.query(Ticket).filter(Ticket.status != 'open').count()
        return render_template('dashboard.html',
                               open_count=open_count,
                               closed_count=closed_count,
                               user=session.get('user'))
    finally:
        s.close()


# ------------------------------
# Open tickets
# ------------------------------

@app.route('/tickets/open')
@login_required
def open_tickets():
    s = SessionLocal()
    try:
        tickets = s.query(Ticket).filter(Ticket.status == 'open').order_by(Ticket.created_at.desc()).all()
        return render_template('open_tickets.html', tickets=tickets, user=session.get('user'))
    finally:
        s.close()


@app.route('/tickets/open/<int:ticket_number>')
@login_required
def view_open_ticket(ticket_number):
    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(Ticket.ticket_number == ticket_number).first()

        if not ticket:
            flash('Ticket not found', 'error')
            return redirect(url_for('open_tickets'))

        transcript = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        return render_template(
            'ticket_view.html',
            ticket=ticket,
            transcript=transcript,
            user=session.get('user')
        )
    finally:
        s.close()


# ------------------------------
# Close ticket (web)
# ------------------------------

@app.route('/tickets/close/<int:ticket_number>', methods=['POST'])
@login_required
def close_ticket_web(ticket_number):
    reason = request.form.get('reason', 'Closed via panel')
    closed_by = session.get('user', 'web')

    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(
            Ticket.ticket_number == ticket_number,
            Ticket.status == 'open'
        ).first()

        if not ticket:
            flash('Ticket not found or already closed', 'error')
            return redirect(url_for('open_tickets'))

        tr = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        transcript_text = tr.transcript_text if tr and tr.transcript_text else (
            f"Ticket #{ticket.ticket_number}\nUser: {ticket.opener_id}\nChannel: {ticket.channel_id or 'N/A'}\nClosed by: {closed_by}\nClosed at: {datetime.utcnow()}\nReason: {reason}\n\n"
            "No message history."
        )

        filename = f"ticket-{ticket.ticket_number}.txt"
        file_path = os.path.join(TRANSCRIPTS_DIR, filename)

        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(transcript_text)

        final_tr = Transcript(
            ticket_id=ticket.id,
            transcript_text=transcript_text,
            file_path=file_path
        )
        s.add(final_tr)

        ticket.status = 'closed'
        ticket.closed_at = datetime.utcnow()
        s.commit()

        flash('Ticket closed and transcript saved.', 'success')
        return redirect(url_for('closed_tickets'))

    except Exception as e:
        s.rollback()
        flash(f"Error closing ticket: {e}", 'error')
        return redirect(url_for('open_tickets'))
    finally:
        s.close()


# ------------------------------
# Closed Tickets
# ------------------------------

@app.route('/tickets/closed')
@login_required
def closed_tickets():
    s = SessionLocal()
    try:
        tickets = s.query(Ticket).filter(Ticket.status != 'open').order_by(Ticket.closed_at.desc()).all()
        return render_template('closed_tickets.html', tickets=tickets, user=session.get('user'))
    finally:
        s.close()


@app.route('/tickets/closed/<int:ticket_number>/transcript')
@login_required
def view_transcript(ticket_number):
    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(Ticket.ticket_number == ticket_number).first()
        if not ticket:
            flash('Ticket not found', 'error')
            return redirect(url_for('closed_tickets'))

        tr = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        if not tr:
            flash('Transcript not found', 'error')
            return redirect(url_for('closed_tickets'))

        return render_template(
            'view_transcript.html',
            ticket=ticket,
            transcript_text=tr.transcript_text,
            user=session.get('user')
        )
    finally:
        s.close()


@app.route('/tickets/closed/<int:ticket_number>/download')
@login_required
def download_transcript(ticket_number):
    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(Ticket.ticket_number == ticket_number).first()

        if not ticket:
            flash('Ticket not found', 'error')
            return redirect(url_for('closed_tickets'))

        tr = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        if not tr or not tr.file_path or not os.path.exists(tr.file_path):
            flash('Transcript file not found', 'error')
            return redirect(url_for('closed_tickets'))

        return send_file(tr.file_path, as_attachment=True, download_name=os.path.basename(tr.file_path))

    finally:
        s.close()


# ------------------------------
# API: Create ticket
# ------------------------------

@app.route('/api/new_ticket', methods=['POST'])
@api_key_required
def api_new_ticket():
    data = request.get_json() or {}

    ticket_number = data.get('ticket_number')
    opener_id = data.get('opener_id')
    channel_id = data.get('channel_id')
    category_id = data.get('category_id')

    if not ticket_number or not opener_id:
        return {"ok": False, "error": "ticket_number and opener_id required"}, 400

    s = SessionLocal()
    try:
        t = Ticket(
            ticket_number=int(ticket_number),
            opener_id=int(opener_id),
            channel_id=int(channel_id) if channel_id else None,
            category_id=int(category_id) if category_id else None,
            status='open'
        )
        s.add(t)
        s.commit()

        return {"ok": True}
    except Exception as e:
        s.rollback()
        return {"ok": False, "error": str(e)}, 500
    finally:
        s.close()


# ------------------------------
# API: ADD MESSAGE (Open ticket transcript)
# ------------------------------

@app.route('/api/add_message', methods=['POST'])
@api_key_required
def api_add_message():
    data = request.get_json() or {}

    ticket_number = data.get('ticket_number')
    author = data.get('author')
    content = data.get('content')
    timestamp = data.get('timestamp')

    if not ticket_number or not author or not content:
        return {"ok": False, "error": "Missing fields"}, 400

    # Normalize timestamp
    try:
        dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        ts = dt.strftime('%Y-%m-%d %H:%M:%S')
    except:
        ts = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')

    text_line = f"{author} — {ts}\n{content}\n\n"

    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(Ticket.ticket_number == int(ticket_number)).first()

        if not ticket:
            return {"ok": False, "error": "Ticket not found"}, 404

        tr = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        if tr:
            tr.transcript_text = (tr.transcript_text or "") + text_line
        else:
            s.add(Transcript(
                ticket_id=ticket.id,
                transcript_text=text_line,
                file_path=None
            ))

        s.commit()
        return {"ok": True}

    except Exception as e:
        s.rollback()
        return {"ok": False, "error": str(e)}, 500
    finally:
        s.close()


# ------------------------------
# API: Close ticket
# ------------------------------

@app.route('/api/close_ticket', methods=['POST'])
@api_key_required
def api_close_ticket():
    data = request.get_json() or {}
    ticket_number = data.get('ticket_number')
    closed_by = data.get('closed_by')
    reason = data.get('reason') or 'Closed via API'

    if not ticket_number:
        return {"ok": False, "error": "ticket_number required"}, 400

    s = SessionLocal()
    try:
        ticket = s.query(Ticket).filter(
            Ticket.ticket_number == int(ticket_number),
            Ticket.status == 'open'
        ).first()

        if not ticket:
            return {"ok": False, "error": "Open ticket not found"}, 404

        tr = (
            s.query(Transcript)
            .filter(Transcript.ticket_id == ticket.id)
            .order_by(Transcript.created_at.desc())
            .first()
        )

        transcript_text = tr.transcript_text if tr and tr.transcript_text else (
            f"Ticket #{ticket.ticket_number}\nUser: {ticket.opener_id}\nChannel: {ticket.channel_id}\nClosed by: {closed_by}\nReason: {reason}\n\nNo history."
        )

        filename = f"ticket-{ticket.ticket_number}.txt"
        file_path = os.path.join(TRANSCRIPTS_DIR, filename)

        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(transcript_text)

        final_tr = Transcript(
            ticket_id=ticket.id,
            transcript_text=transcript_text,
            file_path=file_path
        )
        s.add(final_tr)

        ticket.status = 'closed'
        ticket.closed_at = datetime.utcnow()
        s.commit()

        return {"ok": True}

    except Exception as e:
        s.rollback()
        return {"ok": False, "error": str(e)}, 500
    finally:
        s.close()


@app.route('/health')
def health():
    return {"ok": True}


# ------------------------------
# Run app
# ------------------------------

if __name__ == '__main__':
    try:
        Base.metadata.create_all(DB)
    except Exception:
        pass

    port = int(os.getenv('PORT', 5000))
    app.run(host='0.0.0.0', port=port,
            debug=os.getenv('FLASK_DEBUG', 'false').lower() in ['1', 'true'])
