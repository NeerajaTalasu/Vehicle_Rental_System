from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask import Markup
from datetime import datetime
import sqlite3
from functools import wraps
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'data.db')

app = Flask(__name__)
app.secret_key = 'replace-with-a-secure-random-key'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            is_admin INTEGER DEFAULT 0
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS vehicles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            model TEXT,
            rent_per_day REAL,
            status TEXT DEFAULT 'available',
            description TEXT
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            vehicle_id INTEGER,
            days INTEGER,
            total_amount REAL,
            receipt TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(vehicle_id) REFERENCES vehicles(id)
        )
    ''')
    # Add returned and return_date columns if missing (SQLite allows ADD COLUMN)
    try:
        c.execute("ALTER TABLE bookings ADD COLUMN returned INTEGER DEFAULT 0")
    except Exception:
        # column probably exists already
        pass
    try:
        c.execute("ALTER TABLE bookings ADD COLUMN return_date TEXT")
    except Exception:
        pass

    # default admin
    c.execute("INSERT OR IGNORE INTO users (id, username, password, is_admin) VALUES (1, 'admin', 'adminpass', 1)")
    # sample vehicles
    c.execute("INSERT OR IGNORE INTO vehicles (id, name, model, rent_per_day, status, description) VALUES (1, 'Honda City', '2020', 30.0, 'available', 'Sedan - comfortable for city travel')")
    c.execute("INSERT OR IGNORE INTO vehicles (id, name, model, rent_per_day, status, description) VALUES (2, 'Royal Enfield', '2019', 15.0, 'available', 'Bike - great for solo rides')")
    conn.commit()
    conn.close()


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session or not session.get('is_admin'):
            flash('Admin access required', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
def home():
    conn = get_db()
    vehicles = conn.execute("SELECT * FROM vehicles").fetchall()
    conn.close()
    return render_template('index.html', vehicles=vehicles)

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        conn = get_db()
        try:
            conn.execute("INSERT INTO users (username, password) VALUES (?, ?)", (username, password))
            conn.commit()
            flash('Registered successfully. Please login.', 'success')
            return redirect(url_for('login'))
        except Exception as e:
            flash('Username already exists or error occurred', 'danger')
        finally:
            conn.close()
    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE username=? AND password=?", (username, password)).fetchone()
        conn.close()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['is_admin'] = bool(user['is_admin'])
            flash('Login successful', 'success')
            return redirect(url_for('home'))
        else:
            flash('Invalid credentials', 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out', 'info')
    return redirect(url_for('home'))

@app.route('/vehicle/<int:vid>')
def vehicle_detail(vid):
    conn = get_db()
    veh = conn.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    conn.close()
    if not veh:
        flash('Vehicle not found', 'warning')
        return redirect(url_for('home'))
    return render_template('vehicle_detail.html', veh=veh)

# mock payment route (for demonstration)
@app.route('/book/<int:vid>', methods=['GET','POST'])
@login_required
def book(vid):
    conn = get_db()
    veh = conn.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not veh:
        conn.close()
        flash('Vehicle not available', 'warning')
        return redirect(url_for('home'))
    if request.method == 'POST':
        days = int(request.form['days'])
        # simple mock payment verification
        card = request.form['card']
        if len(card) < 8:
            flash('Payment failed: invalid card (mock)', 'danger')
            conn.close()
            return redirect(url_for('vehicle_detail', vid=vid))
        total = days * veh['rent_per_day']
        receipt = f"RCPT-{vid}-{session['user_id']}-{int(total)}"
        # update vehicle status and insert booking
        conn.execute("UPDATE vehicles SET status='rented' WHERE id=?", (vid,))
        conn.execute("INSERT INTO bookings (user_id, vehicle_id, days, total_amount, receipt) VALUES (?, ?, ?, ?, ?)",
                     (session['user_id'], vid, days, total, receipt))
        conn.commit()
        booking_id = conn.execute("SELECT last_insert_rowid() as id").fetchone()['id']
        conn.close()
        flash('Payment successful. Booking confirmed!', 'success')
        return redirect(url_for('receipt', bid=booking_id))
    conn.close()
    return render_template('booking.html', veh=veh)

@app.route('/return/<int:bid>', methods=['POST'])
@login_required
def return_booking(bid):
    conn = get_db()
    booking_row = conn.execute("SELECT * FROM bookings WHERE id = ?", (bid,)).fetchone()
    if not booking_row:
        conn.close()
        flash('Booking not found', 'danger')
        return redirect(url_for('home'))

    booking = dict(booking_row)

    # Only owner or admin can return
    if (booking.get('user_id') != session.get('user_id')) and not session.get('is_admin'):
        conn.close()
        flash('Access denied: cannot return this booking', 'danger')
        return redirect(url_for('home'))

    # check if already returned
    if booking.get('returned'):
        conn.close()
        flash('This booking is already returned', 'info')
        return redirect(url_for('my_bookings') if not session.get('is_admin') else url_for('admin_dashboard'))

    # mark vehicle available
    conn.execute("UPDATE vehicles SET status='available' WHERE id = ?", (booking['vehicle_id'],))
    # mark booking returned + return_date
    now = datetime.utcnow().isoformat(sep=' ', timespec='seconds')
    conn.execute("UPDATE bookings SET returned = 1, return_date = ? WHERE id = ?", (now, bid))
    conn.commit()
    conn.close()

    flash('Vehicle returned successfully', 'success')
    # redirect user to their bookings, admin to admin dashboard
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    else:
        return redirect(url_for('my_bookings'))
    
    
@app.route('/my_bookings')
@login_required
def my_bookings():
    conn = get_db()
    rows = conn.execute("""
        SELECT b.id, b.days, b.total_amount, b.receipt, b.created_at, v.name, v.model
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.user_id = ?
        ORDER BY b.created_at DESC
    """, (session['user_id'],)).fetchall()
    conn.close()
    # convert rows to list of dicts for template
    bookings = [dict(r) for r in rows]
    return render_template('my_bookings.html', bookings=bookings)
@app.route('/user_reports')
@login_required
def user_reports():
    conn = get_db()
    totals = conn.execute("""
        SELECT COUNT(*) AS total_bookings, COALESCE(SUM(total_amount), 0) AS total_spent
        FROM bookings
        WHERE user_id = ?
    """, (session['user_id'],)).fetchone()

    per_vehicle_rows = conn.execute("""
        SELECT v.name, COUNT(*) as times, COALESCE(SUM(b.total_amount),0) as spent
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.user_id = ?
        GROUP BY v.id
        ORDER BY times DESC
    """, (session['user_id'],)).fetchall()

    conn.close()

    per_vehicle = [dict(r) for r in per_vehicle_rows]
    totals = dict(totals)
    return render_template('user_reports.html', totals=totals, per_vehicle=per_vehicle)


@app.route('/receipt/<int:bid>')
@login_required
def receipt(bid):
    conn = get_db()
    booking_row = conn.execute("""
        SELECT b.*, u.username, v.name AS vehicle_name, v.model AS vehicle_model
        FROM bookings b
        JOIN users u ON b.user_id = u.id
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.id = ?
    """, (bid,)).fetchone()
    conn.close()

    if not booking_row:
        flash('Receipt not found', 'danger')
        return redirect(url_for('home'))

    # convert to dict
    booking = dict(booking_row)

    # Allow admin to view any receipt; normal users only their own
    if (booking.get('user_id') != session.get('user_id')) and not session.get('is_admin'):
        flash('Access denied: you can only view your own receipts', 'danger')
        return redirect(url_for('home'))

    # normalize keys for template
    booking['name'] = booking.get('vehicle_name', '')
    booking['model'] = booking.get('vehicle_model', '')

    return render_template('receipt.html', b=booking)



# Admin routes
@app.route('/admin')
@admin_required
def admin_dashboard():
    conn = get_db()
    # fetch rows
    vehicle_rows = conn.execute("SELECT * FROM vehicles").fetchall()
    booking_rows = conn.execute("""
        SELECT b.*, u.username, v.name, v.model
        FROM bookings b
        JOIN users u ON b.user_id = u.id
        JOIN vehicles v ON b.vehicle_id = v.id
        ORDER BY b.created_at DESC
    """).fetchall()
    conn.close()

    # convert sqlite3.Row -> dict so templates can safely call .get()
    vehicles = [dict(v) for v in vehicle_rows]
    bookings = []
    for b in booking_rows:
        bd = dict(b)
        # ensure keys expected by templates exist and have safe defaults
        bd['name'] = bd.get('name', '')
        bd['model'] = bd.get('model', '')
        bd['returned'] = int(bd.get('returned', 0))  # make it 0 or 1 explicitly
        bd['return_date'] = bd.get('return_date', None)
        bookings.append(bd)

    return render_template('admin_dashboard.html', vehicles=vehicles, bookings=bookings)


@app.route('/admin/edit_vehicle/<int:vid>', methods=['GET','POST'])
@admin_required
def edit_vehicle(vid):
    conn = get_db()
    veh = conn.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if request.method == 'POST':
        name = request.form['name']
        model = request.form['model']
        rent = float(request.form['rent'])
        desc = request.form['description']
        status = request.form['status']
        conn.execute("UPDATE vehicles SET name=?, model=?, rent_per_day=?, description=?, status=? WHERE id=?", (name, model, rent, desc, status, vid))
        conn.commit()
        conn.close()
        flash('Vehicle updated', 'success')
        return redirect(url_for('admin_dashboard'))
    conn.close()
    return render_template('edit_vehicle.html', veh=veh)

# put this in app.py with the other routes (requires admin_required defined earlier)
@app.route('/admin/add_vehicle', methods=['GET', 'POST'])
@admin_required
def add_vehicle():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        model = request.form.get('model', '').strip()
        try:
            rent = float(request.form.get('rent', 0))
        except ValueError:
            rent = 0.0
        desc = request.form.get('description', '').strip()

        conn = get_db()
        conn.execute(
            "INSERT INTO vehicles (name, model, rent_per_day, description) VALUES (?, ?, ?, ?)",
            (name, model, rent, desc)
        )
        conn.commit()
        conn.close()
        flash('Vehicle added', 'success')
        return redirect(url_for('admin_dashboard'))

    # GET -> show add vehicle form
    return render_template('add_vehicle.html')

@app.route('/admin/delete_vehicle/<int:vid>')
@admin_required
def delete_vehicle(vid):
    conn = get_db()
    conn.execute("DELETE FROM vehicles WHERE id=?", (vid,))
    conn.commit()
    conn.close()
    flash('Vehicle removed', 'info')
    return redirect(url_for('admin_dashboard'))

@app.route('/reports')
@admin_required
def reports():
    conn = get_db()
    most_rented_rows = conn.execute("""
        SELECT v.name, COUNT(*) as times FROM bookings b
        JOIN vehicles v ON b.vehicle_id=v.id
        GROUP BY v.id ORDER BY times DESC LIMIT 10
    """).fetchall()
    earnings_row = conn.execute("SELECT SUM(total_amount) as total FROM bookings").fetchone()
    # bookings per day (last 14 days)
    bookings_per_day = conn.execute("""
        SELECT date(created_at) as day, COUNT(*) as cnt
        FROM bookings
        GROUP BY date(created_at)
        ORDER BY day DESC
        LIMIT 14
    """).fetchall()
    conn.close()

    most_rented = [dict(r) for r in most_rented_rows]
    days = [r['day'] for r in bookings_per_day][::-1]  # reverse to have chronological order
    counts = [r['cnt'] for r in bookings_per_day][::-1]
    earnings = earnings_row['total'] if earnings_row and earnings_row['total'] else 0

    return render_template('reports.html',
        most_rented=most_rented,
        earnings=earnings,
        chart_labels=days,
        chart_counts=counts
    )

if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=True)
