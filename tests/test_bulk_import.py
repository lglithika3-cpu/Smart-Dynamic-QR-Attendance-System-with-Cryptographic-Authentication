from io import BytesIO

import pytest

from app import create_app
from app.extensions import db
from app.models.models import (
    Course,
    Department,
    FacultyProfile,
    FacultySubjectAssignment,
    PasswordResetToken,
    StudentProfile,
    Subject,
    User,
)


@pytest.fixture
def import_app():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "bulk-import-test-secret",
        "QR_SIGNING_SECRET": "bulk-import-qr-secret",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "MAIL_HOST": "smtp.example.test",
        "MAIL_FROM": "attendance@example.com",
        "PUBLIC_BASE_URL": "https://attendance.example.test",
    })
    with app.app_context():
        db.create_all()
        department = Department(name="Computer Science", code="CS")
        db.session.add(department)
        db.session.flush()
        db.session.add(Course(name="BSc Computer Science", code="BSC-CS", department_id=department.id))
        admin = User(email="admin@example.com", full_name="Roster Admin", role="admin")
        admin.password = "AdminPassword123!"
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
    yield app, admin_id
    with app.app_context():
        db.session.remove()
        db.drop_all()


def _csv_file(text, filename):
    return BytesIO(text.encode("utf-8")), filename


def _valid_files():
    return {
        "students": _csv_file(
            "full_name,email,student_id,department,year,section\n"
            "Student One,student@example.com,STU001,CS,1,A\n",
            "students.csv",
        ),
        "faculty": _csv_file(
            "full_name,email,faculty_id,department,designation\n"
            "Faculty One,faculty@example.com,FAC001,Computer Science,Professor\n",
            "faculty.csv",
        ),
        "subjects": _csv_file(
            "subject_code,subject_name,department,semester,course_code\n"
            "CS101,Data Structures,CS,1,BSC-CS\n",
            "subjects.csv",
        ),
        "assignments": _csv_file(
            "faculty_id,subject_code,semester\n"
            "FAC001,CS101,1\n",
            "assignments.csv",
        ),
    }


def _login_as_admin(app):
    client = app.test_client()
    response = client.post(
        "/login",
        data={"email": "admin@example.com", "password": "AdminPassword123!"},
    )
    assert response.status_code == 302
    return client


def test_valid_import_requires_preview_and_sends_one_time_setup_links(import_app, monkeypatch):
    app, admin_id = import_app
    sent_to = {}
    monkeypatch.setattr(
        "app.services.bulk_import_service.send_password_reset",
        lambda user, token: sent_to.setdefault(user.email, token) is not None,
    )
    client = _login_as_admin(app)

    preview = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **_valid_files()},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert b"All rows are valid" in preview.data, preview.data.decode()
    with app.app_context():
        assert User.query.count() == 1
        assert Subject.query.count() == 0

    imported = client.post(
        "/admin/bulk-import",
        data={"stage": "import", **_valid_files()},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    assert b"Created 1 student accounts" in imported.data
    assert b"2 password setup emails sent" in imported.data
    assert set(sent_to) == {"student@example.com", "faculty@example.com"}

    with app.app_context():
        student = User.query.filter_by(email="student@example.com").one()
        faculty = User.query.filter_by(email="faculty@example.com").one()
        assert student.student_profile.student_number == "STU001"
        assert student.student_profile.approved is True
        assert faculty.faculty_profile.employee_id == "FAC001"
        assert student.password_hash != "Student One"
        assert student.check_password("not-the-generated-password") is False
        subject = Subject.query.filter_by(code="CS101").one()
        assignment = FacultySubjectAssignment.query.one()
        assert subject.semester == "1"
        assert assignment.semester == "1"
        assert assignment.faculty_id == faculty.faculty_profile.id
        assert assignment.subject_id == subject.id
        assert PasswordResetToken.query.count() == 2
        assert User.query.filter_by(id=admin_id).one().role == "admin"

    for email, password in (
        ("student@example.com", "StudentChosenPassword123!"),
        ("faculty@example.com", "FacultyChosenPassword123!"),
    ):
        password_setup = client.post(
            "/password-reset",
            data={
                "token": sent_to[email],
                "password": password,
                "confirm_password": password,
            },
        )
        assert password_setup.status_code == 302
        account_client = app.test_client()
        login = account_client.post(
            "/login",
            data={"email": email, "password": password},
        )
        assert login.status_code == 302
        with app.app_context():
            assert User.query.filter_by(email=email).one().check_password(password)


def test_missing_required_values_are_reported_by_file_and_row(import_app):
    app, _ = import_app
    client = _login_as_admin(app)
    files = _valid_files()
    files["students"] = _csv_file(
        "full_name,email,student_id,department,year,section\n"
        ",student@example.com,STU001,CS,1,A\n",
        "students.csv",
    )

    response = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **files},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"students.csv, row 2" in response.data
    assert b"Missing required values: full_name" in response.data
    with app.app_context():
        assert User.query.count() == 1


def test_malformed_csv_is_reported_without_writing(import_app):
    app, _ = import_app
    client = _login_as_admin(app)
    files = _valid_files()
    files["faculty"] = _csv_file(
        "full_name,email,faculty_id,department,designation\n"
        '"Faculty One,faculty@example.com,FAC001,Computer Science,Professor\n',
        "faculty.csv",
    )

    response = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **files},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"CSV contains malformed quoting" in response.data
    with app.app_context():
        assert User.query.count() == 1
        assert Subject.query.count() == 0


def test_duplicate_emails_and_ids_in_csv_and_database_are_rejected(import_app):
    app, _ = import_app
    with app.app_context():
        existing = User(email="used@example.com", full_name="Existing User", role="student")
        existing.password = "ExistingPassword123!"
        db.session.add(existing)
        db.session.flush()
        db.session.add(StudentProfile(user_id=existing.id, student_number="USED001"))
        db.session.commit()

    client = _login_as_admin(app)
    files = _valid_files()
    files["students"] = _csv_file(
        "full_name,email,student_id,department,year,section\n"
        "Roster One,used@example.com,USED001,CS,1,A\n"
        "Roster Two,used@example.com,USED001,CS,1,A\n",
        "students.csv",
    )
    response = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **files},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"Email already belongs to an account" in response.data
    assert b"student_id is duplicated" in response.data
    assert b"Email is duplicated in this import" in response.data
    with app.app_context():
        assert User.query.filter_by(email="used@example.com").count() == 1


def test_invalid_department_course_and_assignment_references_are_reported(import_app):
    app, _ = import_app
    client = _login_as_admin(app)
    files = _valid_files()
    files["subjects"] = _csv_file(
        "subject_code,subject_name,department,semester,course_code\n"
        "CS101,Data Structures,Unknown Department,1,NO-COURSE\n",
        "subjects.csv",
    )
    files["assignments"] = _csv_file(
        "faculty_id,subject_code,semester\n"
        "NO-FACULTY,NO-SUBJECT,1\n",
        "assignments.csv",
    )

    response = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **files},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"Department must match one existing department name or code" in response.data
    assert b"Faculty ID does not match" in response.data
    assert b"Subject code does not match" in response.data
    with app.app_context():
        assert Subject.query.count() == 0
        assert FacultyProfile.query.count() == 0


def test_duplicate_assignments_using_new_roster_references_are_rejected(import_app):
    app, _ = import_app
    client = _login_as_admin(app)
    files = _valid_files()
    files["assignments"] = _csv_file(
        "faculty_id,subject_code,semester\n"
        "FAC001,CS101,1\n"
        "fac001,cs101,1\n",
        "assignments.csv",
    )

    response = client.post(
        "/admin/bulk-import",
        data={"stage": "preview", **files},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"Faculty-subject assignment already exists or is duplicated" in response.data
    with app.app_context():
        assert User.query.count() == 1
        assert FacultySubjectAssignment.query.count() == 0


def test_bulk_import_is_admin_only(import_app):
    app, _ = import_app
    with app.app_context():
        faculty = User(email="faculty@example.com", full_name="Faculty User", role="faculty")
        faculty.password = "FacultyPassword123!"
        db.session.add(faculty)
        db.session.commit()
    client = app.test_client()
    login_response = client.post(
        "/login",
        data={"email": "faculty@example.com", "password": "FacultyPassword123!"},
    )
    assert login_response.status_code == 302

    response = client.get("/admin/bulk-import")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_missing_mail_configuration_prevents_import(import_app):
    app, _ = import_app
    app.config["MAIL_HOST"] = ""
    client = _login_as_admin(app)

    response = client.post(
        "/admin/bulk-import",
        data={"stage": "import", **_valid_files()},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert b"Configure MAIL_HOST, MAIL_FROM, and PUBLIC_BASE_URL" in response.data
    assert b"Upload roster files" in response.data
    with app.app_context():
        assert User.query.count() == 1
        assert Subject.query.count() == 0


def test_templates_are_admin_only_and_have_expected_headers(import_app):
    app, _ = import_app
    client = _login_as_admin(app)

    response = client.get("/admin/bulk-import/template/subjects.csv")

    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/csv")
    assert response.get_data(as_text=True).splitlines()[0] == (
        "subject_code,subject_name,department,semester,course_code"
    )
