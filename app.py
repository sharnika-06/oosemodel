from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, date, timedelta
from functools import wraps
import json, os, random, smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

app = Flask(__name__)
app.config['SECRET_KEY'] = 'college-attendance-secret-2024'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///attendance.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# ─────────────────────────── MODELS ───────────────────────────

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # admin / faculty / student

class Department(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    roll_no = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))
    semester = db.Column(db.Integer, nullable=False)
    parent_email = db.Column(db.String(120))
    parent_phone = db.Column(db.String(20))
    department = db.relationship('Department', backref='students')

class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))
    semester = db.Column(db.Integer)
    faculty_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    department = db.relationship('Department', backref='subjects')
    faculty = db.relationship('User', backref='subjects')

class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey('subject.id'), nullable=False)
    date = db.Column(db.Date, nullable=False, default=date.today)
    status = db.Column(db.String(10), nullable=False)  # present / absent / late
    marked_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    student = db.relationship('Student', backref='attendances')
    subject = db.relationship('Subject', backref='attendances')

class Alert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('student.id'))
    message = db.Column(db.Text)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow)
    alert_type = db.Column(db.String(30))  # absence / low_attendance / dropout_risk
    student = db.relationship('Student', backref='alerts')

# ─────────────────────────── HELPERS ──────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def get_attendance_percentage(student_id, subject_id=None):
    query = Attendance.query.filter_by(student_id=student_id)
    if subject_id:
        query = query.filter_by(subject_id=subject_id)
    total = query.count()
    if total == 0:
        return 0
    present = query.filter(Attendance.status.in_(['present', 'late'])).count()
    return round((present / total) * 100, 1)

def predict_dropout_risk(student_id):
    """Simple rule-based dropout risk prediction."""
    overall_pct = get_attendance_percentage(student_id)
    subjects = Subject.query.all()
    low_subjects = 0
    critical_subjects = 0
    for subj in subjects:
        pct = get_attendance_percentage(student_id, subj.id)
        if pct < 75:
            low_subjects += 1
        if pct < 60:
            critical_subjects += 1

    # Risk scoring
    risk_score = 0
    if overall_pct < 50:
        risk_score += 40
    elif overall_pct < 65:
        risk_score += 25
    elif overall_pct < 75:
        risk_score += 10

    risk_score += low_subjects * 8
    risk_score += critical_subjects * 15

    # Consecutive absences
    recent = Attendance.query.filter_by(student_id=student_id)\
        .order_by(Attendance.date.desc()).limit(10).all()
    consecutive = 0
    for a in recent:
        if a.status == 'absent':
            consecutive += 1
        else:
            break
    risk_score += consecutive * 5

    risk_score = min(risk_score, 100)
    if risk_score >= 60:
        level = 'HIGH'
    elif risk_score >= 30:
        level = 'MEDIUM'
    else:
        level = 'LOW'

    return {'score': risk_score, 'level': level,
            'overall_pct': overall_pct, 'low_subjects': low_subjects,
            'consecutive_absences': consecutive}

def send_alert_email(student, message, alert_type):
    """Simulate email sending (logs to console; wire up SMTP for real use)."""
    alert = Alert(student_id=student.id, message=message, alert_type=alert_type)
    db.session.add(alert)
    db.session.commit()
    print(f"[EMAIL ALERT] To: {student.parent_email} | {message}")
    return True

# ─────────────────────────── AUTH ROUTES ──────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username, password=password).first()
        if user:
            session['user_id'] = user.id
            session['username'] = user.username
            session['role'] = user.role
            flash(f'Welcome back, {user.username}!', 'success')
            return redirect(url_for('dashboard'))
        flash('Invalid credentials.', 'error')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# ─────────────────────────── DASHBOARD ────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    role = session['role']
    stats = {}
    if role == 'admin':
        stats['total_students'] = Student.query.count()
        stats['total_subjects'] = Subject.query.count()
        stats['today_records'] = Attendance.query.filter_by(date=date.today()).count()
        stats['total_alerts'] = Alert.query.count()
        # attendance trend last 7 days
        trend = []
        for i in range(6, -1, -1):
            d = date.today() - timedelta(days=i)
            total = Attendance.query.filter_by(date=d).count()
            present = Attendance.query.filter_by(date=d, status='present').count()
            trend.append({'date': d.strftime('%d %b'), 'pct': round((present/total*100) if total else 0, 1)})
        stats['trend'] = json.dumps(trend)
        # risk distribution
        students = Student.query.all()
        risk_dist = {'LOW': 0, 'MEDIUM': 0, 'HIGH': 0}
        for s in students:
            r = predict_dropout_risk(s.id)
            risk_dist[r['level']] += 1
        stats['risk_dist'] = json.dumps(risk_dist)
    elif role == 'faculty':
        user_id = session['user_id']
        stats['my_subjects'] = Subject.query.filter_by(faculty_id=user_id).count()
        stats['today_records'] = Attendance.query.filter_by(date=date.today(), marked_by=user_id).count()
    elif role == 'student':
        student = Student.query.filter_by(roll_no=session['username']).first()
        if student:
            stats['overall_pct'] = get_attendance_percentage(student.id)
            stats['risk'] = predict_dropout_risk(student.id)
    return render_template('dashboard.html', stats=stats, role=role)

# ─────────────────────────── ATTENDANCE ───────────────────────

@app.route('/attendance/mark', methods=['GET', 'POST'])
@login_required
def mark_attendance():
    if session['role'] not in ['admin', 'faculty']:
        flash('Access denied.', 'error')
        return redirect(url_for('dashboard'))
    subjects = Subject.query.all()
    if session['role'] == 'faculty':
        subjects = Subject.query.filter_by(faculty_id=session['user_id']).all()

    if request.method == 'POST':
        subject_id = int(request.form['subject_id'])
        att_date = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
        student_ids = request.form.getlist('student_ids[]')
        statuses = request.form.getlist('statuses[]')

        for sid, status in zip(student_ids, statuses):
            existing = Attendance.query.filter_by(
                student_id=int(sid), subject_id=subject_id, date=att_date).first()
            if existing:
                existing.status = status
            else:
                att = Attendance(student_id=int(sid), subject_id=subject_id,
                                 date=att_date, status=status,
                                 marked_by=session['user_id'])
                db.session.add(att)
        db.session.commit()

        # Auto-alert for consecutive absences
        subj = Subject.query.get(subject_id)
        students = Student.query.filter_by(
            department_id=subj.department_id, semester=subj.semester).all()
        for s in students:
            recent = Attendance.query.filter_by(student_id=s.id, subject_id=subject_id)\
                .order_by(Attendance.date.desc()).limit(3).all()
            if len(recent) >= 3 and all(a.status == 'absent' for a in recent):
                msg = (f"Dear Parent, your ward {s.name} has been absent for "
                       f"3 consecutive classes in {subj.name}. Please contact the college.")
                send_alert_email(s, msg, 'absence')

        flash('Attendance marked successfully!', 'success')
        return redirect(url_for('mark_attendance'))

    return render_template('mark_attendance.html', subjects=subjects,
                           today=date.today().strftime('%Y-%m-%d'))

@app.route('/api/students_for_subject')
@login_required
def students_for_subject():
    subject_id = request.args.get('subject_id', type=int)
    att_date = request.args.get('date', date.today().strftime('%Y-%m-%d'))
    subj = Subject.query.get(subject_id)
    if not subj:
        return jsonify([])
    students = Student.query.filter_by(
        department_id=subj.department_id, semester=subj.semester).all()
    att_date_obj = datetime.strptime(att_date, '%Y-%m-%d').date()
    result = []
    for s in students:
        existing = Attendance.query.filter_by(
            student_id=s.id, subject_id=subject_id, date=att_date_obj).first()
        result.append({
            'id': s.id,
            'roll_no': s.roll_no,
            'name': s.name,
            'status': existing.status if existing else 'present'
        })
    return jsonify(result)

@app.route('/attendance/view')
@login_required
def view_attendance():
    subjects = Subject.query.all()
    selected_subject = request.args.get('subject_id', type=int)
    selected_date = request.args.get('date', date.today().strftime('%Y-%m-%d'))
    records = []
    if selected_subject:
        att_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
        records = db.session.query(Attendance, Student, Subject)\
            .join(Student, Attendance.student_id == Student.id)\
            .join(Subject, Attendance.subject_id == Subject.id)\
            .filter(Attendance.subject_id == selected_subject, Attendance.date == att_date).all()
    return render_template('view_attendance.html', subjects=subjects,
                           records=records, selected_subject=selected_subject,
                           selected_date=selected_date)

# ─────────────────────────── ALERTS ───────────────────────────

@app.route('/alerts')
@login_required
def alerts():
    if session['role'] not in ['admin', 'faculty']:
        flash('Access denied.', 'error')
        return redirect(url_for('dashboard'))
    all_alerts = db.session.query(Alert, Student)\
        .join(Student, Alert.student_id == Student.id)\
        .order_by(Alert.sent_at.desc()).all()
    return render_template('alerts.html', alerts=all_alerts)

@app.route('/alerts/send_bulk', methods=['POST'])
@login_required
def send_bulk_alerts():
    threshold = int(request.form.get('threshold', 75))
    students = Student.query.all()
    count = 0
    for s in students:
        pct = get_attendance_percentage(s.id)
        if pct < threshold and s.parent_email:
            msg = (f"Dear Parent, your ward {s.name} (Roll: {s.roll_no}) has an overall "
                   f"attendance of {pct}%, which is below the required {threshold}%. "
                   f"Please take immediate action.")
            send_alert_email(s, msg, 'low_attendance')
            count += 1
    flash(f'{count} alert(s) sent to parents.', 'success')
    return redirect(url_for('alerts'))

# ─────────────────────────── REPORTS ──────────────────────────

@app.route('/reports')
@login_required
def reports():
    students = Student.query.all()
    subjects = Subject.query.all()
    departments = Department.query.all()
    selected_dept = request.args.get('dept_id', type=int)
    selected_sem = request.args.get('semester', type=int)

    filtered_students = students
    if selected_dept:
        filtered_students = [s for s in students if s.department_id == selected_dept]
    if selected_sem:
        filtered_students = [s for s in filtered_students if s.semester == selected_sem]

    report_data = []
    for s in filtered_students:
        subject_wise = []
        for subj in subjects:
            pct = get_attendance_percentage(s.id, subj.id)
            if pct > 0:
                subject_wise.append({'subject': subj.name, 'code': subj.code, 'pct': pct})
        overall = get_attendance_percentage(s.id)
        risk = predict_dropout_risk(s.id)
        report_data.append({
            'student': s,
            'overall': overall,
            'subject_wise': subject_wise,
            'risk': risk
        })

    return render_template('reports.html', report_data=report_data,
                           departments=departments, subjects=subjects,
                           selected_dept=selected_dept, selected_sem=selected_sem)

# ─────────────────────────── DROPOUT RISK ─────────────────────

@app.route('/dropout_risk')
@login_required
def dropout_risk():
    if session['role'] not in ['admin', 'faculty']:
        flash('Access denied.', 'error')
        return redirect(url_for('dashboard'))
    students = Student.query.all()
    risk_data = []
    for s in students:
        r = predict_dropout_risk(s.id)
        risk_data.append({'student': s, 'risk': r})
    risk_data.sort(key=lambda x: x['risk']['score'], reverse=True)
    high_risk = [r for r in risk_data if r['risk']['level'] == 'HIGH']
    medium_risk = [r for r in risk_data if r['risk']['level'] == 'MEDIUM']
    low_risk = [r for r in risk_data if r['risk']['level'] == 'LOW']

    # Send alerts for high risk students
    if request.args.get('send_alerts'):
        for r in high_risk:
            s = r['student']
            if s.parent_email:
                msg = (f"URGENT: Your ward {s.name} is at HIGH DROPOUT RISK. "
                       f"Attendance: {r['risk']['overall_pct']}%. "
                       f"Please meet the faculty advisor immediately.")
                send_alert_email(s, msg, 'dropout_risk')
        flash(f'Alerts sent for {len(high_risk)} high-risk students.', 'warning')
        return redirect(url_for('dropout_risk'))

    return render_template('dropout_risk.html',
                           high_risk=high_risk, medium_risk=medium_risk,
                           low_risk=low_risk, total=len(risk_data))

# ─────────────────────────── STUDENT MGMT ─────────────────────

@app.route('/students')
@login_required
def students():
    dept_filter = request.args.get('dept_id', type=int)
    sem_filter = request.args.get('semester', type=int)
    query = Student.query
    if dept_filter:
        query = query.filter_by(department_id=dept_filter)
    if sem_filter:
        query = query.filter_by(semester=sem_filter)
    all_students = query.all()
    departments = Department.query.all()
    return render_template('students.html', students=all_students,
                           departments=departments,
                           selected_dept=dept_filter, selected_sem=sem_filter)

@app.route('/students/add', methods=['GET', 'POST'])
@login_required
def add_student():
    if session['role'] != 'admin':
        flash('Access denied.', 'error')
        return redirect(url_for('dashboard'))
    departments = Department.query.all()
    if request.method == 'POST':
        s = Student(
            roll_no=request.form['roll_no'],
            name=request.form['name'],
            department_id=int(request.form['department_id']),
            semester=int(request.form['semester']),
            parent_email=request.form.get('parent_email', ''),
            parent_phone=request.form.get('parent_phone', '')
        )
        db.session.add(s)
        db.session.commit()
        flash('Student added successfully!', 'success')
        return redirect(url_for('students'))
    return render_template('add_student.html', departments=departments)

# ─────────────────────────── SEED DATA ────────────────────────

@app.route('/seed')
def seed_data():
    """Seed demo data — run once."""
    db.create_all()

    # Departments
    if Department.query.count() == 0:
        depts = [Department(name='Computer Science'),
                 Department(name='Electronics'),
                 Department(name='Mechanical')]
        db.session.add_all(depts)
        db.session.commit()

    # Users
    if User.query.count() == 0:
        users = [
            User(username='admin', password='admin123', role='admin'),
            User(username='faculty1', password='faculty123', role='faculty'),
            User(username='faculty2', password='faculty123', role='faculty'),
        ]
        db.session.add_all(users)
        db.session.commit()

    # Subjects
    if Subject.query.count() == 0:
        cs = Department.query.filter_by(name='Computer Science').first()
        f1 = User.query.filter_by(username='faculty1').first()
        f2 = User.query.filter_by(username='faculty2').first()
        subjects = [
            Subject(name='Data Structures', code='CS301', department_id=cs.id, semester=3, faculty_id=f1.id),
            Subject(name='Database Management', code='CS302', department_id=cs.id, semester=3, faculty_id=f1.id),
            Subject(name='Operating Systems', code='CS303', department_id=cs.id, semester=3, faculty_id=f2.id),
            Subject(name='Computer Networks', code='CS304', department_id=cs.id, semester=3, faculty_id=f2.id),
        ]
        db.session.add_all(subjects)
        db.session.commit()

    # Students
    if Student.query.count() == 0:
        cs = Department.query.filter_by(name='Computer Science').first()
        names = ['Aarav Kumar', 'Priya Sharma', 'Rahul Verma', 'Ananya Singh',
                 'Karthik Raj', 'Meera Nair', 'Vikram Das', 'Sunita Patel',
                 'Arjun Menon', 'Divya Krishnan']
        students = []
        for i, name in enumerate(names):
            s = Student(
                roll_no=f'CS2021{i+1:03d}',
                name=name,
                department_id=cs.id,
                semester=3,
                parent_email=f'parent{i+1}@example.com',
                parent_phone=f'9{random.randint(100000000, 999999999)}'
            )
            students.append(s)
        db.session.add_all(students)
        db.session.commit()

    # Generate random attendance for last 30 days
    if Attendance.query.count() == 0:
        students = Student.query.all()
        subjects = Subject.query.all()
        admin = User.query.filter_by(role='admin').first()
        records = []
        for s in students:
            # Some students have low attendance
            base_chance = random.choice([0.95, 0.85, 0.75, 0.65, 0.50, 0.40])
            for subj in subjects:
                for day_offset in range(30, 0, -1):
                    d = date.today() - timedelta(days=day_offset)
                    if d.weekday() < 5:  # weekdays only
                        r = random.random()
                        if r < base_chance:
                            status = 'present'
                        elif r < base_chance + 0.05:
                            status = 'late'
                        else:
                            status = 'absent'
                        records.append(Attendance(
                            student_id=s.id, subject_id=subj.id,
                            date=d, status=status, marked_by=admin.id
                        ))
        db.session.add_all(records)
        db.session.commit()

    return '<h2>✅ Demo data seeded! <a href="/login">Go to Login</a></h2>'

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True, port=5000)
