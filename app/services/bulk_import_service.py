import csv
import hashlib
import secrets
import smtplib
from dataclasses import dataclass, field
from datetime import datetime
from io import StringIO

from email_validator import EmailNotValidError, validate_email
from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.models import (
    AuditLog,
    Course,
    Department,
    FacultyProfile,
    FacultySubjectAssignment,
    PasswordResetToken,
    StudentProfile,
    Subject,
    User,
)
from app.services.password_reset_service import issue_password_reset, send_password_reset


CSV_COLUMNS = {
    "students": (
        "full_name",
        "email",
        "student_id",
        "department",
        "year",
        "section",
    ),
    "faculty": (
        "full_name",
        "email",
        "faculty_id",
        "department",
        "designation",
    ),
    "subjects": (
        "subject_code",
        "subject_name",
        "department",
        "semester",
        "course_code",
    ),
    "assignments": ("faculty_id", "subject_code", "semester"),
}

_REQUIRED_COLUMNS = {
    "students": ("full_name", "email", "student_id", "department"),
    "faculty": ("full_name", "email", "faculty_id", "department"),
    "subjects": ("subject_code", "subject_name", "department", "semester", "course_code"),
    "assignments": ("faculty_id", "subject_code", "semester"),
}


@dataclass
class ImportPreview:
    rows: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)

    @property
    def counts(self):
        return {key: len(rows) for key, rows in self.rows.items()}

    @property
    def total_rows(self):
        return sum(self.counts.values())

    @property
    def is_valid(self):
        return self.total_rows > 0 and not self.errors


@dataclass
class ImportResult:
    created: dict
    invitations_sent: int
    invitation_errors: list


def _add_error(errors, filename, row_number, message):
    errors.append({"file": filename, "row": row_number, "message": message})


def _read_csv(upload, kind, errors):
    filename = f"{kind}.csv"
    if upload is None or not upload.filename:
        _add_error(errors, filename, 1, "Upload this CSV file.")
        return []
    if not upload.filename.lower().endswith(".csv"):
        _add_error(errors, filename, 1, "File must have a .csv extension.")
        return []

    try:
        text = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        _add_error(errors, filename, 1, "File must use UTF-8 encoding.")
        return []

    try:
        reader = csv.DictReader(StringIO(text, newline=""), strict=True)
        fieldnames = reader.fieldnames
    except csv.Error:
        _add_error(errors, filename, 1, "CSV contains malformed quoting.")
        return []
    if not fieldnames:
        _add_error(errors, filename, 1, "CSV must include a header row.")
        return []

    headers = [header.strip().lower() if header else "" for header in fieldnames]
    if len(headers) != len(set(headers)):
        _add_error(errors, filename, 1, "CSV contains duplicate column names.")
        return []

    missing = sorted(set(_REQUIRED_COLUMNS[kind]) - set(headers))
    unknown = sorted(set(headers) - set(CSV_COLUMNS[kind]))
    if missing:
        _add_error(errors, filename, 1, f"Missing required columns: {', '.join(missing)}.")
    if unknown:
        _add_error(errors, filename, 1, f"Unknown columns: {', '.join(unknown)}.")
    if missing or unknown:
        return []

    reader.fieldnames = headers
    rows = []
    try:
        for row_number, raw_row in enumerate(reader, start=2):
            if raw_row.get(None):
                _add_error(errors, filename, row_number, "Row has more values than the header.")
                continue
            row = {key: (value or "").strip() for key, value in raw_row.items() if key is not None}
            if not any(row.values()):
                continue
            row["_row"] = row_number
            row["_file"] = filename
            rows.append(row)
    except csv.Error:
        _add_error(
            errors,
            filename,
            reader.line_num or 1,
            "CSV contains malformed quoting or an oversized field.",
        )
        return []
    return rows


def _validate_lengths(rows, fields, errors):
    for row in rows:
        for field_name, limit in fields.items():
            value = row.get(field_name, "")
            if len(value) > limit:
                _add_error(
                    errors,
                    row["_file"],
                    row["_row"],
                    f"{field_name} exceeds {limit} characters.",
                )


def _normalize_emails(rows, errors):
    for row in rows:
        email = row.get("email", "")
        try:
            normalized = validate_email(
                email,
                check_deliverability=False,
                allow_smtputf8=False,
            ).normalized.lower()
        except EmailNotValidError:
            _add_error(errors, row["_file"], row["_row"], "Enter a valid email address.")
            continue
        row["email"] = normalized


def _department_for(value, departments):
    key = value.strip().casefold()
    matches = {
        department.id: department
        for department in departments
        if department.name.casefold() == key or department.code.casefold() == key
    }
    return next(iter(matches.values())) if len(matches) == 1 else None


def _database_values(column, values):
    if not values:
        return set()
    return {
        value.casefold()
        for value in db.session.execute(
            select(func.lower(column)).where(func.lower(column).in_(values))
        ).scalars()
    }


def validate_import(files):
    errors = []
    rows = {
        kind: _read_csv(files.get(kind), kind, errors)
        for kind in CSV_COLUMNS
    }
    preview = ImportPreview(rows=rows, errors=errors)
    if errors:
        return preview

    if preview.total_rows == 0:
        _add_error(errors, "import", 1, "At least one CSV row is required.")
        return preview

    _validate_lengths(rows["students"], {
        "full_name": 255,
        "email": 255,
        "student_id": 60,
        "department": 120,
        "year": 20,
        "section": 20,
    }, errors)
    _validate_lengths(rows["faculty"], {
        "full_name": 255,
        "email": 255,
        "faculty_id": 40,
        "department": 120,
        "designation": 100,
    }, errors)
    _validate_lengths(rows["subjects"], {
        "subject_code": 50,
        "subject_name": 150,
        "department": 120,
        "semester": 20,
        "course_code": 40,
    }, errors)
    _validate_lengths(rows["assignments"], {
        "faculty_id": 40,
        "subject_code": 50,
        "semester": 20,
    }, errors)

    for kind, fields in (
        ("students", ("full_name", "email", "student_id", "department")),
        ("faculty", ("full_name", "email", "faculty_id", "department")),
        ("subjects", ("subject_code", "subject_name", "department", "semester", "course_code")),
        ("assignments", ("faculty_id", "subject_code", "semester")),
    ):
        for row in rows[kind]:
            missing = [name for name in fields if not row.get(name)]
            if missing:
                _add_error(
                    errors,
                    row["_file"],
                    row["_row"],
                    f"Missing required values: {', '.join(missing)}.",
                )

    _normalize_emails(rows["students"], errors)
    _normalize_emails(rows["faculty"], errors)

    departments = Department.query.all()
    courses = Course.query.all()
    existing_subjects = Subject.query.all()
    existing_students = StudentProfile.query.all()
    existing_faculty = FacultyProfile.query.all()
    existing_users = _database_values(User.email, {
        row.get("email", "").casefold()
        for kind in ("students", "faculty")
        for row in rows[kind]
        if row.get("email")
    })

    for kind, field_name, existing_values in (
        ("students", "student_id", {p.student_number.casefold() for p in existing_students if p.student_number}),
        ("faculty", "faculty_id", {p.employee_id.casefold() for p in existing_faculty if p.employee_id}),
    ):
        seen = set()
        for row in rows[kind]:
            value = row.get(field_name, "")
            normalized = value.casefold()
            if normalized and (normalized in seen or normalized in existing_values):
                _add_error(errors, row["_file"], row["_row"], f"{field_name} is duplicated.")
            if normalized:
                seen.add(normalized)

    seen_email_rows = set()
    for kind in ("students", "faculty"):
        for row in rows[kind]:
            email = row.get("email")
            if email in seen_email_rows:
                _add_error(errors, row["_file"], row["_row"], "Email is duplicated in this import.")
            elif email and email in existing_users:
                _add_error(errors, row["_file"], row["_row"], "Email already belongs to an account.")
            if email:
                seen_email_rows.add(email)

    department_cache = {}
    for kind in ("students", "faculty", "subjects"):
        for row in rows[kind]:
            if row.get("department"):
                department = _department_for(row["department"], departments)
                if department is None:
                    _add_error(
                        errors,
                        row["_file"],
                        row["_row"],
                        "Department must match one existing department name or code.",
                    )
                else:
                    department_cache[(kind, row["_row"])] = department

    seen_subject_codes = set()
    existing_subject_codes = {subject.code.casefold() for subject in existing_subjects}
    for row in rows["subjects"]:
        code = row.get("subject_code", "").casefold()
        if code and (code in seen_subject_codes or code in existing_subject_codes):
            _add_error(errors, row["_file"], row["_row"], "Subject code is duplicated.")
        if code:
            seen_subject_codes.add(code)

        department = department_cache.get(("subjects", row["_row"]))
        if department is None:
            continue
        course = next(
            (
                course for course in courses
                if course.code.casefold() == row.get("course_code", "").casefold()
            ),
            None,
        )
        if course is None or course.department_id != department.id:
            _add_error(
                errors,
                row["_file"],
                row["_row"],
                "Course code must identify an existing course in the selected department.",
            )
        else:
            row["_course_id"] = course.id
        row["_department_id"] = department.id

    faculty_by_id = {
        profile.employee_id.casefold(): profile
        for profile in existing_faculty
        if profile.employee_id
    }
    imported_faculty_ids = {
        entry.get("faculty_id", "").casefold() for entry in rows["faculty"]
    }
    imported_subject_codes = {
        entry.get("subject_code", "").casefold() for entry in rows["subjects"]
    }
    for row in rows["faculty"]:
        faculty_by_id.setdefault(row.get("faculty_id", "").casefold(), None)
    subject_by_code = {subject.code.casefold(): subject for subject in existing_subjects}
    for row in rows["subjects"]:
        subject_by_code.setdefault(row.get("subject_code", "").casefold(), None)

    existing_assignment_pairs = {
        (assignment.faculty_id, assignment.subject_id)
        for assignment in FacultySubjectAssignment.query.all()
    }
    seen_assignment_pairs = set()
    for row in rows["assignments"]:
        faculty_key = row.get("faculty_id", "").casefold()
        subject_key = row.get("subject_code", "").casefold()
        faculty = faculty_by_id.get(faculty_key)
        subject = subject_by_code.get(subject_key)
        if faculty is None and faculty_key not in imported_faculty_ids:
            _add_error(errors, row["_file"], row["_row"], "Faculty ID does not match an existing or imported faculty member.")
        if subject is None and subject_key not in imported_subject_codes:
            _add_error(errors, row["_file"], row["_row"], "Subject code does not match an existing or imported subject.")
        normalized_pair = (faculty_key, subject_key)
        if normalized_pair in seen_assignment_pairs:
            _add_error(errors, row["_file"], row["_row"], "Faculty-subject assignment already exists or is duplicated.")
        seen_assignment_pairs.add(normalized_pair)
        if faculty is not None and subject is not None:
            pair = (faculty.id, subject.id)
            if pair in existing_assignment_pairs:
                _add_error(errors, row["_file"], row["_row"], "Faculty-subject assignment already exists or is duplicated.")
        subject_semester = (
            subject.semester if subject is not None
            else next(
                (
                    entry.get("semester")
                    for entry in rows["subjects"]
                    if entry.get("subject_code", "").casefold() == subject_key
                ),
                None,
            )
        )
        if subject_semester and subject_semester.casefold() != row.get("semester", "").casefold():
            _add_error(errors, row["_file"], row["_row"], "Assignment semester must match the subject semester.")

    for kind in ("students", "faculty", "subjects"):
        for row in rows[kind]:
            department = department_cache.get((kind, row["_row"]))
            if department is not None:
                row["_department_id"] = department.id

    return preview


def email_delivery_configured(config):
    return bool(
        config.get("MAIL_HOST")
        and config.get("MAIL_FROM")
        and config.get("PUBLIC_BASE_URL")
        and (bool(config.get("MAIL_USERNAME")) == bool(config.get("MAIL_PASSWORD")))
    )


def import_validated_rows(preview, admin_user_id):
    if not preview.is_valid:
        raise ValueError("Only a valid CSV preview can be imported.")
    if not email_delivery_configured(current_app.config):
        raise ValueError(
            "Configure MAIL_HOST, MAIL_FROM, and PUBLIC_BASE_URL in Render before importing accounts."
        )

    created_users = []
    created = {"students": 0, "faculty": 0, "subjects": 0, "assignments": 0}
    new_faculty_profiles = {}
    new_subjects = {}

    try:
        for row in preview.rows["students"]:
            user = User(email=row["email"], full_name=row["full_name"], role="student")
            user.password = secrets.token_urlsafe(48)
            user.is_active = True
            db.session.add(user)
            db.session.flush()
            profile = StudentProfile(
                user_id=user.id,
                department_id=row["_department_id"],
                student_number=row["student_id"],
                year=row.get("year") or None,
                section=row.get("section") or None,
                approved=True,
                status="approved",
            )
            db.session.add(profile)
            db.session.add(AuditLog(
                user_id=admin_user_id,
                event_type="bulk_account_created",
                details=f"Student account imported for user {user.id}.",
                role="admin",
                success=True,
            ))
            created_users.append(user)
            created["students"] += 1

        for row in preview.rows["faculty"]:
            user = User(email=row["email"], full_name=row["full_name"], role="faculty")
            user.password = secrets.token_urlsafe(48)
            user.is_active = True
            db.session.add(user)
            db.session.flush()
            profile = FacultyProfile(
                user_id=user.id,
                department_id=row["_department_id"],
                employee_id=row["faculty_id"],
                designation=row.get("designation") or None,
                is_active=True,
            )
            db.session.add(profile)
            db.session.flush()
            new_faculty_profiles[row["faculty_id"].casefold()] = profile
            db.session.add(AuditLog(
                user_id=admin_user_id,
                event_type="bulk_account_created",
                details=f"Faculty account imported for user {user.id}.",
                role="admin",
                success=True,
            ))
            created_users.append(user)
            created["faculty"] += 1

        for row in preview.rows["subjects"]:
            subject = Subject(
                code=row["subject_code"],
                name=row["subject_name"],
                course_id=row["_course_id"],
                semester=row["semester"],
            )
            db.session.add(subject)
            db.session.flush()
            new_subjects[row["subject_code"].casefold()] = subject
            db.session.add(AuditLog(
                user_id=admin_user_id,
                event_type="bulk_subject_created",
                details=f"Subject {subject.code} imported.",
                role="admin",
                success=True,
            ))
            created["subjects"] += 1

        for row in preview.rows["assignments"]:
            faculty_key = row["faculty_id"].casefold()
            subject_key = row["subject_code"].casefold()
            faculty = new_faculty_profiles.get(faculty_key)
            if faculty is None:
                faculty = FacultyProfile.query.join(User).filter(
                    func.lower(FacultyProfile.employee_id) == faculty_key
                ).one()
            subject = new_subjects.get(subject_key)
            if subject is None:
                subject = Subject.query.filter(func.lower(Subject.code) == subject_key).one()
            db.session.add(FacultySubjectAssignment(
                faculty_id=faculty.id,
                subject_id=subject.id,
                semester=row["semester"],
            ))
            db.session.add(AuditLog(
                user_id=admin_user_id,
                event_type="bulk_faculty_subject_assigned",
                details=f"Faculty-subject assignment imported for subject {subject.code}.",
                role="admin",
                success=True,
            ))
            created["assignments"] += 1

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    invitations_sent = 0
    invitation_errors = []
    for user in created_users:
        try:
            raw_token = issue_password_reset(user)
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception(
                "Could not create password setup token for imported user %s.", user.id
            )
            invitation_errors.append({
                "file": "email",
                "row": "",
                "message": f"Password setup token could not be created for {user.email}.",
            })
            continue
        try:
            invitation_sent = send_password_reset(user, raw_token)
        except (OSError, smtplib.SMTPException, TypeError, ValueError):
            current_app.logger.exception(
                "Could not deliver password setup email for imported user %s.", user.id
            )
            invitation_sent = False
        if invitation_sent:
            invitations_sent += 1
            continue
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        try:
            reset = PasswordResetToken.query.filter_by(token_hash=token_hash).first()
            if reset is not None:
                reset.used_at = datetime.utcnow()
                db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception(
                "Could not invalidate undelivered password setup token for imported user %s.",
                user.id,
            )
        invitation_errors.append({
            "file": "email",
            "row": "",
            "message": f"Invitation email could not be delivered to {user.email}.",
        })

    return ImportResult(
        created=created,
        invitations_sent=invitations_sent,
        invitation_errors=invitation_errors,
    )
