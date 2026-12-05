import os
from datetime import datetime, timedelta

from flask import has_app_context

from app import create_app
from app.extensions import db
from app.models.models import (
    AttendanceRecord,
    AttendanceSession,
    Course,
    Department,
    FacultyProfile,
    FacultySubjectAssignment,
    StudentEnrollment,
    StudentProfile,
    Subject,
    User,
)


DEMO_STUDENT_NAMES = (
    "Aarav Mehta",
    "Ananya Iyer",
    "Vivaan Kapoor",
    "Diya Nair",
    "Aditya Rao",
    "Ishita Menon",
    "Arjun Desai",
    "Kavya Shah",
    "Reyansh Kulkarni",
    "Saanvi Joshi",
    "Krishna Pillai",
    "Myra Reddy",
    "Vihaan Bhat",
    "Aadhya Shetty",
    "Ishaan Malhotra",
    "Anika Ghosh",
    "Kabir Chawla",
    "Meera Subramanian",
    "Rohan Khanna",
    "Tara Srinivasan",
    "Dev Patel",
    "Nisha Verma",
    "Neil Fernandes",
    "Riya Mukherjee",
    "Samar Banerjee",
    "Leela Krishnan",
    "Yash Thakur",
    "Mira Sethi",
    "Kian D'Souza",
    "Avani Deshmukh",
    "Dhruv Sinha",
    "Pia Anand",
    "Ayaan Chatterjee",
    "Navya Bansal",
    "Ritvik Menon",
    "Ira Malhotra",
    "Omkar Naidu",
    "Sia Kapoor",
    "Manav Bhatia",
    "Kiara Dutta",
    "Atharv Joshi",
    "Jhanvi Rao",
    "Rehan Qureshi",
    "Tanvi Kulkarni",
    "Parth Shah",
    "Aisha Thomas",
    "Vedant Nambiar",
    "Rhea Mukherjee",
    "Nakul Arora",
    "Esha Rangan",
    "Kartik Bose",
    "Mahi Choudhary",
    "Siddharth Iyer",
    "Zara Contractor",
    "Pranav Das",
    "Aarohi Suresh",
    "Rudra Naik",
    "Shreya Pillai",
    "Akash Bedi",
    "Veda Narayanan",
    "Harsh Venkatesh",
    "Samaira Gill",
    "Kunal Roy",
)


def _seed_demo_attendance(student_profiles, faculty_profiles):
    if not student_profiles or not faculty_profiles:
        return

    demo_class_titles = {f"Class {number:02d}" for number in range(1, 11)}
    demo_sessions = AttendanceSession.query.filter(
        AttendanceSession.faculty_id.in_([profile.id for profile in faculty_profiles])
    ).all()
    finalized_sessions = sorted(
        (
            session for session in demo_sessions
            if session.status == "finalized" and session.title in demo_class_titles
        ),
        key=lambda session: (session.title, session.faculty_id),
    )
    live_sessions = [
        session for session in demo_sessions
        if session.status == "active" and session.title == "Demo live QR session"
    ]
    if not finalized_sessions and not live_sessions:
        return

    student_ids = [profile.id for profile in student_profiles]
    session_ids = [session.id for session in finalized_sessions + live_sessions]
    existing_records = AttendanceRecord.query.filter(
        AttendanceRecord.student_id.in_(student_ids),
        AttendanceRecord.session_id.in_(session_ids),
    ).all()
    existing_keys = {
        (record.session_id, record.student_id)
        for record in existing_records
    }

    additions = []
    session_count = len(finalized_sessions)
    shortage_count = len(student_profiles) // 3
    for student_index, profile in enumerate(student_profiles):
        if session_count:
            if student_index < shortage_count:
                absence_percent = 22 + 2 * (student_index % 5)
                absent_count = min(
                    session_count - 1,
                    max(1, session_count * absence_percent // 100),
                )
            else:
                absence_percent = 1 + (student_index % 8)
                absent_count = max(
                    1,
                    (session_count * absence_percent + 99) // 100,
                )
                absent_count = min(session_count - 1, absent_count)

            for session_index, session in enumerate(finalized_sessions):
                attendance_key = (session.id, profile.id)
                attendance_rank = (
                    session_index * 17 + student_index * 31
                ) % session_count
                if attendance_key in existing_keys or attendance_rank < absent_count:
                    continue
                checked_in_at = (session.start_time or datetime.utcnow()) + timedelta(minutes=5)
                additions.append(
                    AttendanceRecord(
                        session_id=session.id,
                        student_id=profile.id,
                        status="present",
                        checked_in_at=checked_in_at,
                        created_at=checked_in_at,
                    )
                )

        for session in live_sessions:
            attendance_key = (session.id, profile.id)
            if attendance_key in existing_keys:
                continue
            checked_in_at = (session.start_time or datetime.utcnow()) + timedelta(minutes=5)
            additions.append(
                AttendanceRecord(
                    session_id=session.id,
                    student_id=profile.id,
                    status="present",
                    checked_in_at=checked_in_at,
                    created_at=checked_in_at,
                )
            )

    db.session.add_all(additions)


def seed_demo_data(app=None, *, faculty_count=8, student_count=63):
    app = app or create_app()
    context = None
    if not has_app_context():
        context = app.app_context()
        context.push()

    try:
        if student_count > len(DEMO_STUDENT_NAMES):
            raise ValueError(
                f"student_count cannot exceed {len(DEMO_STUDENT_NAMES)} demo names."
            )

        faculty_names = [
            "Arin Vale",
            "Bryn Solace",
            "Cira Rowan",
            "Dorian Quill",
            "Elara Wynn",
            "Finn Alder",
            "Gale Mercer",
            "Haven Reed",
        ]

        department = Department.query.filter_by(code="CS").first() or Department(name="Computer Science", code="CS")
        if department.id is None:
            db.session.add(department)
            db.session.flush()

        course = Course.query.filter_by(code="BSC-CS").first() or Course(name="BSc Computer Science", code="BSC-CS", department_id=department.id)
        if course.id is None:
            db.session.add(course)
            db.session.flush()

        subject_names = [
            ("CS101", "Cyber Security"),
            ("CS102", "Java Programming"),
            ("CS103", "Computer Networks"),
            ("CS104", "Data Structures and Algorithms"),
            ("CS105", "Database Management Systems"),
            ("CS106", "Operating Systems"),
            ("CS107", "Software Engineering"),
            ("CS108", "Web Development"),
            ("CS109", "Cryptography"),
            ("CS110", "Cloud Computing"),
        ]
        subjects = []
        for code, name in subject_names:
            subject = Subject.query.filter_by(code=code).first() or Subject(code=code, name=name, course_id=course.id)
            if subject.id is None:
                db.session.add(subject)
                db.session.flush()
            subjects.append(subject)

        admin_email = os.getenv("ADMIN_EMAIL", "admin@example.com").strip().lower()
        admin_user = User.query.filter_by(email=admin_email).first()
        if admin_user is None:
            admin_user = User(email=admin_email, full_name="System Administrator", role="admin")
            admin_password = os.getenv("ADMIN_PASSWORD", "ChangeMe123!")
            admin_user.password = admin_password
            admin_user.is_active = True
            db.session.add(admin_user)
            db.session.flush()

        # Ensure the required faculty count exists without overwriting existing accounts.
        demo_faculty_profiles = []
        for index in range(1, faculty_count + 1):
            email = f"faculty{index:02d}@example.com"
            user = User.query.filter_by(email=email).first()
            if user is None:
                user = User(
                    email=email,
                    full_name=faculty_names[index - 1],
                    role="faculty",
                )
                user.password = "Faculty123!"
                user.is_active = True
                db.session.add(user)
                db.session.flush()
            elif user.full_name.startswith("Demo Faculty"):
                user.full_name = faculty_names[index - 1]

            profile = user.faculty_profile or FacultyProfile(user_id=user.id, department_id=department.id)
            profile.department_id = department.id
            profile.is_active = True
            profile.designation = "Lecturer"
            if not profile.employee_id:
                profile.employee_id = f"FAC-{index:03d}"
            if user.id and profile.id is None:
                db.session.add(profile)
            db.session.flush()
            demo_faculty_profiles.append(profile)

            assigned_subjects = [
                subjects[(index - 1 + offset) % len(subjects)]
                for offset in range(5)
            ]
            for subject in assigned_subjects:
                if not FacultySubjectAssignment.query.filter_by(
                    faculty_id=profile.id,
                    subject_id=subject.id,
                ).first():
                    db.session.add(
                        FacultySubjectAssignment(
                            faculty_id=profile.id,
                            subject_id=subject.id,
                        )
                    )

            for class_number in range(1, 11):
                title = f"Class {class_number:02d}"
                if not AttendanceSession.query.filter_by(
                    faculty_id=profile.id,
                    title=title,
                ).first():
                    session = AttendanceSession(
                        title=title,
                        subject_id=assigned_subjects[(class_number - 1) % len(assigned_subjects)].id,
                        faculty_id=profile.id,
                        status="finalized",
                        start_time=datetime.utcnow() - timedelta(days=class_number),
                        end_time=datetime.utcnow() - timedelta(days=class_number) + timedelta(minutes=50),
                    )
                    db.session.add(session)

            if not AttendanceSession.query.filter_by(
                faculty_id=profile.id,
                title="Demo live QR session",
                status="active",
            ).first():
                db.session.add(
                    AttendanceSession(
                        title="Demo live QR session",
                        subject_id=assigned_subjects[0].id,
                        faculty_id=profile.id,
                        status="active",
                        start_time=datetime.utcnow(),
                    )
                )

        used_student_numbers = {
            profile.student_number
            for profile in StudentProfile.query.filter(StudentProfile.student_number.isnot(None)).all()
        }
        demo_student_profiles = []
        for index in range(1, student_count + 1):
            email = f"demo.student{index:03d}@example.com"
            user = User.query.filter_by(email=email).first()
            if user is None:
                user = User(
                    email=email,
                    full_name=DEMO_STUDENT_NAMES[index - 1],
                    role="student",
                )
                user.password = "Student123!"
                user.is_active = True
                db.session.add(user)
                db.session.flush()
            else:
                user.full_name = DEMO_STUDENT_NAMES[index - 1]

            profile = user.student_profile or StudentProfile(
                user_id=user.id,
                department_id=department.id,
            )
            profile.department_id = department.id
            profile.approved = True
            profile.status = "approved"

            student_number = f"REG-{index:05d}"
            if not profile.student_number:
                profile.student_number = student_number
            elif profile.student_number in used_student_numbers and profile.student_number != student_number:
                profile.student_number = student_number
            used_student_numbers.add(profile.student_number)

            if profile.id is None:
                db.session.add(profile)
                db.session.flush()
            demo_student_profiles.append(profile)

            for subject in subjects:
                if not StudentEnrollment.query.filter_by(
                    student_id=profile.id,
                    subject_id=subject.id,
                ).first():
                    db.session.add(
                        StudentEnrollment(
                            student_id=profile.id,
                            subject_id=subject.id,
                        )
                    )

        db.session.flush()
        _seed_demo_attendance(demo_student_profiles, demo_faculty_profiles)
        db.session.commit()
        print(
            f"Demo data loaded successfully: {student_count} students, {faculty_count} faculty, "
            "five subjects per faculty, varied class attendance, and one live QR session per faculty."
        )
    finally:
        if context is not None:
            context.pop()


if __name__ == "__main__":
    seed_demo_data()
