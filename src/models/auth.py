"""
ALGO V1 — Auth ORM Models (moved from src/auth/models.py)

Tables: organizations, users, user_sessions, user_session_tokens, organization_members, invitations,
        students, groups, student_groups, diagnostic_invites,
        student_diagnostic_results
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Column,
    String,
    Integer,
    Boolean,
    DateTime,
    Text,
    ForeignKey,
    Index,
    CheckConstraint,
    UniqueConstraint,
    Numeric,
    LargeBinary,
    BigInteger,
    SmallInteger,
    Date,
    event,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Session, relationship
from sqlalchemy.sql import func

from src.auth import business_clock as bc
from src.models.base import Base


# TIME-TESTS (the stand clock): the default of ``created_at`` / ``updated_at`` / ``joined_at`` / ``changed_at`` / ``occurred_at`` of every table that the
# business rules read (money, schedule, attendance, journals, memberships) is the BUSINESS clock, ``bc.utc_now`` - one "now" for the rule and for the
# row; the ``server_default`` of the database stays as the fallback of a raw insert.  The real-clock islands (users, sessions, diagnostic invites
# and results here; the platform, support and analytics models) keep the database clock.  ``tests/test_time_defaults_guard.py`` parses the models.
# ============================================================================
# ORGANIZATION
# ============================================================================


class Organization(Base):
    """Организация (учебный центр, школа, репетитор)"""

    __tablename__ = "organizations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name = Column(String(300), nullable=False)
    org_type = Column(String(20), nullable=False, default="private_school")
    city = Column(String(200))
    address = Column(Text)
    phone = Column(String(30))
    email = Column(String(255))
    logo_url = Column(String(500))

    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", use_alter=True))

    status = Column(String(20), nullable=False, default="pending")
    approved_by = Column(UUID(as_uuid=True))
    approved_at = Column(DateTime)
    rejection_reason = Column(Text)


    settings = Column(JSONB, default={})
    max_students = Column(Integer, default=500)
    max_teachers = Column(Integer, default=50)

    # Console block (pack «Консоль-1»): set by the platform team, enforced for every member of the centre on sign-in and on every
    # request (``platform_blocks``); ``status`` stays as it was, so unblocking restores exactly the previous state. Naive UTC.
    blocked_at = Column(DateTime, nullable=True)
    blocked_reason = Column(Text, nullable=True)

    # Префикс для публичных ID учеников (display_id вида "NC-001").
    # Если не задан — инициалы из name, уникальные между орг-ми (NC → NC1 → NC2);
    # см. student_id_service.ensure_org_prefix.
    student_id_prefix = Column(String(16), nullable=True)

    created_at = Column(DateTime, default=bc.utc_now)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now)

    members = relationship(
        "OrganizationMember", back_populates="organization", lazy="dynamic"
    )
    students = relationship("Student", back_populates="organization", lazy="dynamic")
    groups = relationship("Group", back_populates="organization", lazy="dynamic")
    invitations = relationship(
        "Invitation", back_populates="organization", lazy="dynamic"
    )

    __table_args__ = (
        CheckConstraint(
            "org_type IN ('center', 'private_school', 'university', 'tutoring_center', 'tutor', 'other')"
        ),
        CheckConstraint("status IN ('pending', 'active', 'suspended', 'rejected')"),
        # Префикс для публичных ID уникален между организациями (NC → NC1 → NC2 …).
        UniqueConstraint("student_id_prefix", name="uq_org_student_id_prefix"),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "org_type": self.org_type,
            "city": self.city,
            "phone": self.phone,
            "email": self.email,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ============================================================================
# USER
# ============================================================================


class User(Base):
    """
    Сотрудник организации.
    Роли: owner, admin, teacher (ученики — отдельная таблица students)
    """

    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)

    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    patronymic = Column(String(100))

    role = Column(String(20), nullable=False, default="teacher")
    default_org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"))

    subjects = Column(JSONB, default=[])
    refresh_token_hash = Column(String(255))

    # Set on accounts provisioned with a temporary password (bulk import) —
    # the user must set their own password before using the app.
    must_change_password = Column(Boolean, nullable=False, default=False)

    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)

    # Block by the platform team (console): ``is_active`` is switched off with it; these two say it was the console, so that
    # «разблокировать» does not reactivate an account that a centre switched off for its own reasons. Naive UTC.
    platform_blocked_at = Column(DateTime, nullable=True)
    platform_block_reason = Column(Text, nullable=True)
    platform_block_was_active = Column(Boolean, nullable=True)  # ``is_active`` just before the block: an unblock restores exactly that

    last_login_at = Column(DateTime)
    login_count = Column(Integer, default=0)
    language = Column(String(5), default="ru")
    settings = Column(JSONB, default={})

    # Legacy (backward compat)
    class_level = Column(Integer)
    school_name = Column(String(300))

    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    default_org = relationship("Organization", foreign_keys=[default_org_id])
    memberships = relationship(
        "OrganizationMember",
        back_populates="user",
        foreign_keys="OrganizationMember.user_id",
        lazy="dynamic",
    )

    __table_args__ = (
        CheckConstraint("role IN ('owner', 'admin', 'teacher')", name="users_role_check"),
        Index("idx_users_role", "role"),
        Index("idx_users_active", "is_active"),
        Index("idx_users_org", "default_org_id"),
    )

    @property
    def full_name(self) -> str:
        parts = [self.last_name, self.first_name]
        if self.patronymic:
            parts.append(self.patronymic)
        return " ".join(parts)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "email": self.email,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "full_name": self.full_name,
            "role": self.role,
            "default_org_id": str(self.default_org_id) if self.default_org_id else None,
            "language": self.language,
            "is_active": self.is_active,
            "is_verified": self.is_verified,
            "must_change_password": bool(self.must_change_password),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ============================================================================
# USER SESSION - one row per signed-in device (ROADMAP #101)
# ============================================================================


class UserSession(Base):
    """One signed-in device of a user. Its refresh tokens are the rows of ``user_session_tokens``.

    Before this table a user had ONE refresh token (``users.refresh_token_hash``) and every login or refresh
    overwrote it, so a second device signed the first one out at its next refresh. Now every sign-in creates its own
    row and a refresh rotates only the row it belongs to. The logic lives in ``src/auth/user_sessions.py``.

    Every moment is naive UTC (TIME_CONVENTIONS.md, group "UTC"). ``users.refresh_token_hash`` is a legacy column:
    nothing reads or writes it since revision a7b8c9d0e1f; a later migration drops it.

    Privacy: ``ip`` and ``user_agent`` stay on the row until the session's ``expires_at`` plus the sweep window
    (``user_sessions.EXPIRED_RETENTION_DAYS``, 30 days), then the row is deleted with them.
    """

    __tablename__ = "user_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    created_at = Column(DateTime, nullable=False)
    last_used_at = Column(DateTime, nullable=False)  # the last sign-in / refresh
    expires_at = Column(DateTime, nullable=False)  # slides: every refresh issues a refresh JWT with a fresh TTL

    revoked_at = Column(DateTime)
    revoke_reason = Column(String(40))  # logout | refresh_reuse | password_changed | user_blocked | session_cap
    # K2-1 (D): the mode chosen at sign-in. True = «Запомнить меня»: 14 days, sliding at every refresh; False = until the browser closes and
    # at most 12 hours from the sign-in (expires_at is fixed then). It lives HERE, so a rotation of the refresh token cannot lose it.
    remember = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    user_agent = Column(String(200))
    ip = Column(String(64))  # the trusted client address (X-Real-IP set by nginx), never a raw header

    __table_args__ = (
        Index("ix_user_sessions_user_active", "user_id", postgresql_where=text("revoked_at IS NULL")),
        Index("ix_user_sessions_expires_at", "expires_at"),
    )


class UserSessionToken(Base):
    """One refresh token ever issued to a session (its SHA-256), live or superseded.

    A refresh supersedes every live token of the session and issues one new live token. A token presented again
    within 60 s of its supersession (another tab of the same browser) is answered with a NEW live sibling, the
    others stay live; later it is a replay and revokes the session. Superseded tokens are kept for
    ``user_sessions.SUPERSEDED_RETENTION_DAYS`` (7) for that replay detection, then deleted.
    """

    __tablename__ = "user_session_tokens"

    token_hash = Column(String(255), primary_key=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False)
    issued_at = Column(DateTime, nullable=False)
    superseded_at = Column(DateTime)  # NULL = live

    __table_args__ = (
        Index("ix_user_session_tokens_session", "session_id"),
        Index(
            "ix_user_session_tokens_superseded",
            "superseded_at",
            postgresql_where=text("superseded_at IS NOT NULL"),
        ),
    )


# ============================================================================
# ORGANIZATION MEMBER
# ============================================================================


class OrganizationMember(Base):
    __tablename__ = "organization_members"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    org_role = Column(String(20), nullable=False, default="teacher")
    is_active = Column(Boolean, default=True)
    joined_at = Column(DateTime, default=bc.utc_now)
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))

    organization = relationship("Organization", back_populates="members")
    user = relationship("User", back_populates="memberships", foreign_keys=[user_id])

    __table_args__ = (
        CheckConstraint("org_role IN ('owner', 'admin', 'teacher')"),
        UniqueConstraint("org_id", "user_id", name="uq_org_member"),
        Index("ix_org_members_user", "user_id"),  # wave C LD-29: «where is this user a member» (sign-in, every dependency check); uq_org_member leads with org_id
    )


# ============================================================================
# INVITATION
# ============================================================================


class Invitation(Base):
    __tablename__ = "invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    email = Column(String(255))
    org_role = Column(String(20), nullable=False, default="teacher")
    # K2-1: SHA-256 (hex) of the code in the letter's link; the code itself is never stored (a dump of the database holds no live link)
    code_hash = Column(String(64), nullable=False, unique=True)
    status = Column(String(20), nullable=False, default="pending")
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime)
    accepted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime, default=bc.utc_now)
    # K2-2 (G2): the letter goes in the background; ``mail_status`` says where it is (pending -> sent | failed), ``mail_status_at`` when that was set
    mail_status = Column(String(10), nullable=False, default="sent", server_default="sent")
    mail_status_at = Column(DateTime)

    organization = relationship("Organization", back_populates="invitations")

    __table_args__ = (
        CheckConstraint("org_role IN ('admin', 'teacher')"),
        # ``queued`` = a replacement whose letter has not gone yet (the older pending invitation keeps working until it has)
        CheckConstraint("status IN ('pending', 'queued', 'accepted', 'expired', 'cancelled')", name="invitations_status_check"),
        CheckConstraint("mail_status IN ('pending', 'sent', 'failed')", name="ck_invitations_mail_status"),
        # LOGIC-B O10: one pending invitation per e-mail and centre (a new one cancels the previous).
        Index(
            "uq_invitations_pending_email",
            "org_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "email": self.email,
            "org_role": self.org_role,
            "status": self.status,
            "mail_status": self.mail_status or "sent",
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ============================================================================
# STUDENT
# ============================================================================


class Student(Base):
    """Ученик — запись без логина. Создаётся админом/учителем."""

    __tablename__ = "students"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )

    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    class_level = Column(Integer, nullable=False)

    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="SET NULL"))
    student_number = Column(String(30))
    student_phone = Column(String(30))  # optional — bulk import may omit it
    comment = Column(Text)

    # Публичный человекочитаемый ID для «zero-friction» лобби.
    # sequence_number — порядковый номер внутри организации (max+1).
    # display_id      — форматированный ID, напр. "AL15-001".
    # Оба заполняются в момент фактического зачисления (импорт / assign-to-group),
    # а не при создании в буфере, поэтому nullable. См. student_id_service.py.
    sequence_number = Column(Integer, nullable=True)
    display_id = Column(String(32), nullable=True)

    status = Column(String(20), nullable=False, default="new")
    # "Ученик ушёл из центра": when (naive UTC, the instant the memberships were closed) and why the
    # student went to the archive; both are cleared on return.  Students archived before the action existed
    # were stamped by the migration (``archived_at`` = their ``updated_at`` in naive UTC, no reason).
    archived_at = Column(DateTime, nullable=True)
    archive_reason = Column(String(300), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime, default=bc.utc_now)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now)

    organization = relationship("Organization", back_populates="students")
    primary_group = relationship("Group", foreign_keys=[group_id])
    group_memberships = relationship(
        "StudentGroup", back_populates="student", lazy="dynamic"
    )
    diagnostic_results = relationship(
        "StudentDiagnosticResult", back_populates="student", lazy="dynamic"
    )
    diagnostic_invites = relationship(
        "DiagnosticInvite", back_populates="student", lazy="dynamic"
    )

    __table_args__ = (
        CheckConstraint("class_level >= 1 AND class_level <= 11"),
        CheckConstraint("status IN ('new', 'diagnosed', 'active', 'archived')"),
        Index("idx_students_org", "org_id"),
        Index("idx_students_status", "status"),
        Index("idx_students_display_id", "display_id"),
        # Порядковый номер и публичный ID уникальны в пределах организации.
        # NULL-ы в Postgres считаются различными → ученики в буфере (ещё без ID)
        # ограничение не нарушают.
        UniqueConstraint("org_id", "sequence_number", name="uq_student_org_sequence"),
        UniqueConstraint("org_id", "display_id", name="uq_student_org_display_id"),
    )

    @property
    def full_name(self) -> str:
        return f"{self.last_name} {self.first_name}"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "org_id": str(self.org_id),
            "first_name": self.first_name,
            "last_name": self.last_name,
            "full_name": self.full_name,
            "class_level": self.class_level,
            "group_id": str(self.group_id) if self.group_id else None,
            "student_number": self.student_number,
            "display_id": self.display_id,
            "sequence_number": self.sequence_number,
            "student_phone": self.student_phone,
            "comment": self.comment,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ============================================================================
# GROUP
# ============================================================================


class Group(Base):
    __tablename__ = "groups"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(200), nullable=False)
    class_level = Column(Integer)
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    description = Column(Text)
    schedule = Column(JSONB)
    status = Column(String(20), default="active")
    max_students = Column(Integer, default=30)
    # N13 P3: the kind of lessons (the payroll percent is set per teacher and kind).  Existing
    # groups are "group".  Changing it is written to ``group_audit`` like any other field.
    lesson_type = Column(String(16), nullable=False, default="group", server_default="group")
    # LOGIC-B O4: archiving a group is an operation.  The periods in which no lesson of the group is generated:
    # [{"from": "YYYY-MM-DDTHH:MM:SS", "to": "..."|null}], naive UTC; the last one is open (``to`` null) while archived.
    inactive_intervals = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    archive_reason = Column(String(300), nullable=True)
    # LOGIC-B: the group is archived (committed) but exam-service has not confirmed the release of its untouched exams yet: a durable marker,
    # retried (idempotent) by the next archive-related call and by ``scripts/sweep_exam_releases.py``.
    exam_release_pending = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    created_at = Column(DateTime, default=bc.utc_now)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now)

    organization = relationship("Organization", back_populates="groups")
    teacher = relationship("User", foreign_keys=[teacher_id])
    student_memberships = relationship(
        "StudentGroup", back_populates="group", lazy="dynamic"
    )

    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')"),
        CheckConstraint(
            "lesson_type IN ('group', 'mini_group', 'pair', 'individual')",
            name="ck_groups_lesson_type",
        ),
        Index("idx_groups_org", "org_id"),
        Index("idx_groups_teacher", "teacher_id"),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "org_id": str(self.org_id),
            "name": self.name,
            "class_level": self.class_level,
            "teacher_id": str(self.teacher_id) if self.teacher_id else None,
            "description": self.description,
            "schedule": self.schedule or [],
            "status": self.status,
            "max_students": self.max_students,
            "lesson_type": self.lesson_type or "group",
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class StudentAudit(Base):
    """IA fix pack: the journal of the profile of a student (name, class, phone, note): who changed what and when.  ``changes`` =
    ``{field: {"old": ..., "new": ...}}``.  Written in the transaction of ``PUT /org/students/{id}`` (``src/auth/student_edit.py``)."""

    __tablename__ = "student_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    actor_role = Column(String(20), nullable=False)
    action = Column(String(30), nullable=False, default="profile_updated", server_default="profile_updated")
    changes = Column(JSONB, nullable=False)
    # UTC wall time from the database itself (the same expression as the migration sa1b2c3d4e5: no schema drift between create_all and alembic)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=text("timezone('utc', now())"))

    __table_args__ = (
        CheckConstraint("actor_role IN ('owner', 'admin', 'teacher')", name="ck_student_audit_actor_role"),
        Index("idx_student_audit_student", "student_id", "created_at"),
    )


class GroupAudit(Base):
    """Immutable provenance for group creation and lifecycle events.

    ``group_price_set`` / ``membership_price_set`` (ROADMAP #105) are the audit trail of the money: one row per write of
    a group price / of an individual price, written in the transaction of the write (``src/auth/pricing.py``)."""

    __tablename__ = "group_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    group_id = Column(
        UUID(as_uuid=True),
        ForeignKey("groups.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    actor_role = Column(String(20), nullable=False)
    action = Column(String(30), nullable=False)
    assigned_teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    snapshot = Column(JSONB, nullable=False)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "action IN ('created', 'updated', 'teacher_changed', 'student_archived', 'student_restored', "
            "'group_price_set', 'membership_price_set', 'group_price_cancelled', 'membership_price_cancelled', "
            "'payment_writeoff', 'payment_writeoff_void', 'payment_refund', 'payment_refund_void', "
            "'membership_pause_set', 'membership_pause_void', 'opening_balance_set', 'opening_balance_void', "
            "'group_lesson_type_set', 'student_left_group', "
            "'group_archived', 'group_restored', 'lesson_teacher_set', 'lesson_teacher_cleared', 'day_off_voided', 'lesson_restored', 'lesson_cancelled', "
            "'one_off_created', 'one_off_money_decided', 'exam_release_pending', 'exam_release_done', "
            "'payment_void', 'payment_replace', 'payment_file_removed', 'student_transferred', 'lesson_added', 'lessons_start_set', 'lessons_start_confirmed')",
            name="ck_group_audit_action",
        ),
        CheckConstraint(
            "actor_role IN ('owner', 'admin', 'teacher')",
            name="ck_group_audit_actor_role",
        ),
        Index("idx_group_audit_group", "group_id", "created_at"),
        Index("idx_group_audit_org", "org_id", "created_at"),
    )


# ============================================================================
# STUDENT ↔ GROUP (M2M)
# ============================================================================


class StudentGroup(Base):
    __tablename__ = "student_groups"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    student_id = Column(
        UUID(as_uuid=True),
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
    )
    group_id = Column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
    )
    is_active = Column(Boolean, default=True)
    joined_at = Column(DateTime, default=bc.utc_now)
    left_at = Column(DateTime)

    # This acknowledgement belongs to the concrete membership, rather than
    # to the student globally: a transfer must not silently hide the initial
    # diagnostic from the teacher of the new group.
    initial_diagnostic_reviewed_invite_id = Column(UUID(as_uuid=True))
    initial_diagnostic_reviewed_at = Column(DateTime)
    initial_diagnostic_reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))

    # LEGACY (ROADMAP #105): "Цена в месяц" of the membership before the group price.  Kept for the rollback
    # only; the code neither reads nor writes it - the price is ``group_prices`` + ``membership_price_overrides``
    # (``src/auth/pricing.py``); the downgrade of b8c9d0e1f2a refills it.  Drop in a later migration.
    monthly_fee = Column(BigInteger, nullable=True)
    monthly_fee_updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    monthly_fee_updated_at = Column(DateTime, nullable=True)

    # Set when a transfer makes an *already active* membership the primary one:
    # its joined_at must stay (rosters of past lessons depend on it), so the
    # journal reads this instant to recognise the transfer.
    transferred_at = Column(DateTime, nullable=True)

    student = relationship("Student", back_populates="group_memberships")
    group = relationship("Group", back_populates="student_memberships")
    # Every stay of the student in the group, oldest first (the row above keeps the CURRENT / last one in
    # joined_at / left_at).  Written only through src/auth/membership_periods.py.  At the same start a closed stay
    # (a zero-length one) comes before the open one: ``left_at`` ascending with NULLs LAST in every dialect.
    periods = relationship(
        "StudentGroupPeriod",
        back_populates="membership",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: (
            StudentGroupPeriod.joined_at,
            StudentGroupPeriod.left_at.asc().nulls_last(),
            StudentGroupPeriod.id,
        ),
    )

    __table_args__ = (
        UniqueConstraint("student_id", "group_id", name="uq_student_group"),
        CheckConstraint("monthly_fee >= 0", name="ck_student_groups_monthly_fee"),
        Index("ix_student_groups_group", "group_id"),  # wave C MN-48: «who is in this group» (ledger select, price impact, payroll); uq_student_group leads with student_id
    )


class GroupPrice(Base):
    """Цена группы (ROADMAP #105): сумма и день, с которого она действует.

    Цена на день *d* - строка с наибольшим ``valid_from <= d``; строки нет - «цена не задана».  Смысл суммы
    задаёт режим оплаты центра: календарный период - «Цена в месяц», пакет уроков - «Цена пакета».
    ``valid_from`` - деловой день Ташкента (группа «Ташкент» в TIME_CONVENTIONS.md), ``created_at`` - UTC.
    Строки не удаляются: правка того же дня заменяет сумму, новая дата добавляет шаг истории.  ``created_by``
    пуст у строк, которые создала миграция (``valid_from = 2000-01-01``: «всегда так было»).
    Читает и пишет только ``src/auth/pricing.py``; деньги отдают только ручки оплат.
    """

    __tablename__ = "group_prices"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    group_id = Column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
    )
    amount = Column(BigInteger, nullable=False)
    valid_from = Column(Date, nullable=False)
    note = Column(String(200), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)

    __table_args__ = (
        UniqueConstraint("group_id", "valid_from", name="uq_group_prices_group_from"),
        CheckConstraint("amount >= 0", name="ck_group_prices_amount"),
    )


class MembershipPriceOverride(Base):
    """Индивидуальная цена ученика в группе - явное исключение (ROADMAP #105).

    Действующее исключение на день *d* - строка с наибольшим ``valid_from <= d``.  ``amount`` задан - это цена
    ученика; ``amount IS NULL`` - «с этой даты снова цена группы».  Для заданной суммы причина обязательна
    (сервис и CHECK).  Виснет на членстве (``student_groups``), поэтому при переводе в другую группу не
    переносится: в новой группе ученик берёт цену группы.
    """

    __tablename__ = "membership_price_overrides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    membership_id = Column(
        UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="CASCADE"), nullable=False
    )
    amount = Column(BigInteger, nullable=True)
    valid_from = Column(Date, nullable=False)
    reason = Column(String(200), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)

    __table_args__ = (
        UniqueConstraint("membership_id", "valid_from", name="uq_membership_price_overrides_from"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_membership_price_overrides_amount"),
        CheckConstraint(
            "amount IS NULL OR (reason IS NOT NULL AND length(btrim(reason)) > 0)",
            name="ck_membership_price_overrides_reason",
        ),
    )


class StudentGroupPeriod(Base):
    """One stay of a student in a group (ROADMAP #59): ``student_groups`` is ONE row per student and group - the
    payments hang on it - so a student who leaves and returns has several periods on that one row.

    Naive UTC, like ``student_groups.joined_at`` / ``left_at``.  At most one open period (``left_at IS NULL``)
    per membership (partial unique index); an open period exists iff the membership is active; the last period
    mirrors the membership's own ``joined_at`` / ``left_at``.  See ``src/auth/membership_periods.py``.
    """

    __tablename__ = "student_group_periods"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    membership_id = Column(
        UUID(as_uuid=True),
        ForeignKey("student_groups.id", ondelete="CASCADE"),
        nullable=False,
    )
    joined_at = Column(DateTime, nullable=False)
    left_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    # Money-1 B1 «Оплата с»: the first day this stay is CHARGED from (business date); NULL = the day he joined.  The roster of a lesson starts at the EARLIER of ``joined_at`` and 00:00 of this day (ALGO-100: ``membership_periods.present_from``); the line «в группе с» and the order of lists follow ``joined_at``.
    billing_from = Column(Date, nullable=True)

    membership = relationship("StudentGroup", back_populates="periods")

    __table_args__ = (
        Index("ix_student_group_periods_membership", "membership_id", "joined_at"),
        Index(
            "uq_student_group_periods_open",
            "membership_id",
            unique=True,
            postgresql_where=text("left_at IS NULL"),
            sqlite_where=text("left_at IS NULL"),
        ),
        CheckConstraint("left_at IS NULL OR left_at >= joined_at", name="ck_student_group_periods_order"),
    )


def _as_naive_utc(moment):
    if not isinstance(moment, datetime):
        return None
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


@event.listens_for(Session, "before_flush")
def give_new_memberships_a_period(session, flush_context, instances):
    """Safety net: a membership added to the session WITHOUT a period (a fixture, a script, a bulk import)
    gets the one it should have - open while it is active, closed with its ``left_at`` otherwise.  The write
    points of the application open and close periods explicitly (``open_period`` / ``close_period``); a
    membership that already has one is not touched here."""
    for obj in list(session.new):
        if not isinstance(obj, StudentGroup) or obj.periods:
            continue
        started = _as_naive_utc(obj.joined_at)
        if started is None:
            started = bc.utc_now()
            obj.joined_at = started
        active = obj.is_active is not False  # NULL = the column default, true
        left = None
        if not active:
            left = _as_naive_utc(obj.left_at) or started
            left = max(left, started)
            obj.left_at = left  # the row mirrors its last period (a closed membership always has an end)
        obj.periods.append(StudentGroupPeriod(joined_at=started, left_at=left))


# ============================================================================
# DIAGNOSTIC INVITE
# ============================================================================


class DiagnosticInvite(Base):
    """QR-код / ссылка на диагностику Модуль 1"""

    __tablename__ = "diagnostic_invites"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    student_id = Column(
        UUID(as_uuid=True),
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    code = Column(String(10), nullable=False, unique=True)
    class_level = Column(Integer, nullable=False)
    diagnostic_type = Column(String(20), default="initial")

    status = Column(String(20), nullable=False, default="pending")
    cat_session_id = Column(UUID(as_uuid=True))

    confirmed_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=func.now())
    # «cancelled»: switched off by the centre (today: the student was archived).  Naive UTC; the reason is
    # a machine code (``student_archived``).  Both stay NULL for every invite that was not cancelled.
    cancelled_at = Column(DateTime, nullable=True)
    cancel_reason = Column(String(50), nullable=True)
    # Set when a cancelled invite is taken back because its session started BEFORE the cancellation (the start
    # callback came late); cancelled_at / cancel_reason are cleared then, this is the trail.
    revived_at = Column(DateTime, nullable=True)

    student = relationship("Student", back_populates="diagnostic_invites")
    organization = relationship("Organization")

    __table_args__ = (
        CheckConstraint("diagnostic_type IN ('initial', 'recheck', 'pre_exam')"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'in_progress', 'completed', 'expired', 'cancelled')",
            name="ck_diagnostic_invites_status",
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "student_id": str(self.student_id),
            "code": self.code,
            "class_level": self.class_level,
            "diagnostic_type": self.diagnostic_type,
            "status": self.status,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ============================================================================
# STUDENT DIAGNOSTIC RESULT
# ============================================================================


class StudentDiagnosticResult(Base):
    """Результат диагностики — θ, ошибки, пробелы, рекомендации"""

    __tablename__ = "student_diagnostic_results"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    student_id = Column(
        UUID(as_uuid=True),
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
    )
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    invite_id = Column(UUID(as_uuid=True), ForeignKey("diagnostic_invites.id"))
    session_id = Column(UUID(as_uuid=True))

    diagnostic_type = Column(String(20), nullable=False, default="initial")

    final_theta = Column(Numeric(6, 4))
    se = Column(Numeric(6, 4))
    ci_low = Column(Numeric(6, 4))
    ci_high = Column(Numeric(6, 4))

    total_tasks = Column(Integer)
    correct_answers = Column(Integer)
    accuracy = Column(Numeric(5, 4))
    total_duration_ms = Column(Integer)

    identified_gaps = Column(JSONB, default=[])
    root_gaps = Column(JSONB, default=[])
    recommended_path = Column(JSONB, default=[])
    error_summary = Column(JSONB, default={})
    integrity_report = Column(JSONB, default={})

    # Legacy VARCHAR(5), never filled and too short for the level codes; kept as is.
    recommended_level = Column(String(5))
    # Level decided once by diagnostic-service (level_policy) and stored as-is.
    # NULL on rows saved before the contract: readers fall back to theta
    # (src/auth/diagnostic_level.py).
    overall_level = Column(String(16))
    level_status = Column(String(16))
    class_equivalent = Column(String(64))
    level_provisional = Column(Boolean)
    recommended_group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id"))

    diagnosed_at = Column(DateTime, default=func.now())

    student = relationship("Student", back_populates="diagnostic_results")

    __table_args__ = (
        CheckConstraint(
            "diagnostic_type IN ('initial', 'recheck', 'pre_exam', 'exam')"
        ),
        Index("idx_diagres_student", "student_id"),
        Index("idx_diagres_org", "org_id"),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "student_id": str(self.student_id),
            "diagnostic_type": self.diagnostic_type,
            "final_theta": float(self.final_theta) if self.final_theta else None,
            "se": float(self.se) if self.se else None,
            "total_tasks": self.total_tasks,
            "correct_answers": self.correct_answers,
            "accuracy": float(self.accuracy) if self.accuracy else None,
            "identified_gaps": self.identified_gaps,
            "root_gaps": self.root_gaps,
            "error_summary": self.error_summary,
            "recommended_level": self.recommended_level,
            "overall_level": self.overall_level,
            "level_status": self.level_status,
            "class_equivalent": self.class_equivalent,
            "level_provisional": self.level_provisional,
            "diagnosed_at": self.diagnosed_at.isoformat()
            if self.diagnosed_at
            else None,
        }


# ============================================================================
# GROUP ATTENDANCE
# ============================================================================


class GroupAttendance(Base):
    """Посещаемость уроков группы по датам"""

    __tablename__ = "group_attendance"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    group_id = Column(
        UUID(as_uuid=True),
        ForeignKey("groups.id", ondelete="CASCADE"),
        nullable=False,
    )
    lesson_date = Column(String(10), nullable=False)  # "YYYY-MM-DD"
    lesson_id = Column(String(100))
    topic = Column(String(300))
    status = Column(String(20), default="in_progress", nullable=False)  # "in_progress" | "completed" | "cancelled"
    records = Column(JSONB, default={})  # { student_id: "present" | "absent" | "late" | "excused" }
    # Immutable composition of the class at the moment the lesson begins.
    # Membership can change later, but it must never rewrite past attendance.
    roster_snapshot = Column(JSONB, nullable=True, default=list)
    marked_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    # The group's teacher at the moment the lesson row was created.  Groups
    # carry no teacher history, so this snapshot is the only durable record of
    # who taught a lesson; changing ``Group.teacher_id`` never rewrites it.
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    # Server timestamp of the explicit teacher action "Start lesson".  It is
    # deliberately distinct from ``created_at`` so future analytics never
    # mistake a draft/scheduled occurrence for delivered teaching time.
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    cancellation_reason = Column(String(500), nullable=True)
    # PAY-F: why the CENTRE cancelled the lesson - ``centre`` (its own fault: a sick teacher; may be deducted from the next payment) | ``holiday``
    # (a holiday / a day off: never deducted) | ``unconfirmed`` (LESSON-RULES: a PAST lesson cancelled by a role without the money right waits for the owner: neutral for the money until it is
    # confirmed as ``centre`` / ``holiday``).  NULL = an old cancellation or a move: neutral for the money, never recalculated.
    cancellation_kind = Column(String(20), nullable=True)
    # PAY-F: the day off of the centre that cancelled the lesson (so that «Отменить выходной» gives back exactly its own lessons).  DAYOFF-1: set only while that day off is LIVE - voiding it lets the rest go (NULL).
    day_off_id = Column(UUID(as_uuid=True), ForeignKey("org_days_off.id", ondelete="SET NULL"), nullable=True)
    # W1 R3 / DAYOFF-1: a WAITING cancellation (``unconfirmed``) that a day off turned into a holiday keeps the kind it HAD here; «Отменить выходной» gives it back (it waits again).
    # NULL = the row was never converted.
    converted_from_kind = Column(String(20), nullable=True)
    # #154: on the row of a CANCELLED lesson that has a live make-up (``purpose = 'makeup'``): the ``lesson_id`` of the make-up one-off lesson.  Empty = no make-up (the
    # lock of the row is the lock of «one live make-up per cancelled lesson»); the deduction of the recalculation is lifted by the FACTS of that lesson, per student.
    made_up_by = Column(String(100), nullable=True)
    # LOGIC-B O7: optimistic lock of the marks.  Grows by 1 on every successful write of the row (start / reconcile = 1,
    # save, cancel, admin correction, change of the lesson teacher); the resolutions of excuses do not touch it.
    version = Column(Integer, nullable=False, default=1, server_default="1")
    # Wave B P4 (SV-15 / LD-23): this CANCELLED lesson's exams are still to be released in exam-service (asked after the commit; a failure leaves the marker, the next write to the
    # group retries it; a restored lesson loses its row and with it the marker).
    exam_release_pending = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    # TIME_CONVENTIONS: ``started_at`` / ``completed_at`` are TASHKENT wall time, ``created_at`` / ``updated_at`` are
    # UTC.  Compare them only through ``src/auth/business_clock.py``.
    created_at = Column(DateTime, default=bc.utc_now)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now)

    group = relationship("Group")

    __table_args__ = (
        UniqueConstraint("group_id", "lesson_date", "lesson_id", name="uq_group_lesson_date_id"),
        CheckConstraint(
            "status IN ('in_progress', 'completed', 'cancelled')",
            name="ck_group_attendance_status",
        ),
        CheckConstraint(
            "cancellation_kind IS NULL OR cancellation_kind IN ('centre', 'holiday', 'unconfirmed')",
            name="ck_group_attendance_cancellation_kind",
        ),
        Index("idx_attendance_group", "group_id"),
        Index("ix_attendance_exam_release_pending", "org_id", "group_id", postgresql_where=text("exam_release_pending")),
        Index("idx_attendance_org", "org_id"),
        Index("idx_attendance_teacher", "org_id", "teacher_id", "lesson_date"),
        Index("ix_attendance_org_completed_date", "org_id", "lesson_date", postgresql_where=text("status = 'completed'")),  # wave C MN-48: the held lessons of a centre in a month (payroll, the ledger)
        Index("idx_group_attendance_day_off", "day_off_id", postgresql_where=text("day_off_id IS NOT NULL")),
        # #154: one make-up lesson is the make-up of one cancelled lesson (a second guard under the lock of the row)
        Index("uq_group_attendance_made_up_by", "group_id", "made_up_by", unique=True, postgresql_where=text("made_up_by IS NOT NULL")),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "org_id": str(self.org_id),
            "group_id": str(self.group_id),
            "lesson_date": self.lesson_date,
            "lesson_id": self.lesson_id,
            "topic": self.topic,
            "status": self.status or "completed",
            "records": self.records or {},
            "roster_snapshot": self.roster_snapshot or [],
            "marked_by": str(self.marked_by) if self.marked_by else None,
            "teacher_id": str(self.teacher_id) if self.teacher_id else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "cancellation_reason": self.cancellation_reason,
            "cancellation_kind": self.cancellation_kind,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class OrgDayOff(Base):
    """PAY-F: «Выходной день центра» - a date or a range (<= 14 days) with a reason; the lessons of the range are cancelled by the usual cancellation (kind ``holiday``)."""

    __tablename__ = "org_days_off"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    date_from = Column(Date, nullable=False)
    date_to = Column(Date, nullable=False)
    reason = Column(String(200), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # What voiding the day off gave back (the cancellation rows are deleted): [{groupId, groupName, lessonId, date, cancelledBy, cancelledAt, reason}]
    restored = Column(JSONB, nullable=True)
    # W1 S10: the exam-service stopped the apply, some lessons wait for «Продолжить» (``apply``); kept here so that a reloaded panel still shows it.
    incomplete = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    __table_args__ = (
        CheckConstraint("date_to >= date_from AND date_to - date_from <= 13", name="ck_org_days_off_range"),
        CheckConstraint("char_length(btrim(reason)) >= 3", name="ck_org_days_off_reason"),
        Index("idx_org_days_off_org_dates", "org_id", "date_from", "date_to"),
        # W1 S10 (Д26): one live day off per centre and range (two windows / a retry cannot give it twice)
        Index("uq_org_days_off_live_range", "org_id", "date_from", "date_to", unique=True, postgresql_where=text("voided_at IS NULL")),
    )


class GroupAttendanceAudit(Base):
    """Неизменяемый журнал создания и корректировок посещаемости."""

    __tablename__ = "group_attendance_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    # Money-1 G-12: the record outlives the row of a lesson that goes back to the schedule («Вернуть на отметку», «Отменить выходной»):
    # the row's id is let go (SET NULL), the lesson stays readable by its key (group, day, slot) - filled on insert, see below.
    attendance_id = Column(
        UUID(as_uuid=True),
        ForeignKey("group_attendance.id", ondelete="SET NULL"),
        nullable=True,
    )
    lesson_date = Column(String(10), nullable=True)   # "YYYY-MM-DD" of the lesson (copied from its row)
    lesson_id = Column(String(100), nullable=True)    # the slot (copied from its row)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    group_id = Column(
        UUID(as_uuid=True),
        ForeignKey("groups.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    action = Column(String(30), nullable=False)  # started | reconciliation_started | updated | corrected | cancelled | excuse_* | completed_reverted
    before_status = Column(String(20))
    after_status = Column(String(20), nullable=False)
    before_records = Column(JSONB)
    after_records = Column(JSONB, nullable=False)
    correction_reason = Column(String(500))
    cancellation_reason = Column(String(500))
    # Structured facts of the event (excuse decisions, files); ids only, no names.
    details = Column(JSONB, nullable=True)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "action IN ('started', 'reconciliation_started', 'created', 'updated', 'corrected', 'cancelled', 'reconciliation_cancelled', "
            "'excuse_reviewed', 'excuse_reset', 'excuse_removed', 'excuse_file_added', 'excuse_file_removed', "
            "'excuse_closed_pause', 'excuse_reason_changed', 'teacher_changed', 'completed_reverted')",
            name="ck_group_attendance_audit_action",
        ),
        Index("idx_group_attendance_audit_attendance", "attendance_id"),
        Index("idx_group_attendance_audit_group", "group_id"),
        Index("ix_gaa_org_done_corrected", "org_id", "created_at", postgresql_where=text("action IN ('updated', 'corrected')")),
    )


@event.listens_for(GroupAttendanceAudit, "before_insert")
def _copy_lesson_key(mapper, connection, audit) -> None:
    """Money-1 G-12: the one place where a record of the journal learns the key of its lesson (every writer of the journal gets it, none repeats it)."""
    if audit.attendance_id is None or (audit.lesson_date is not None and audit.lesson_id is not None):
        return
    key = connection.execute(
        select(GroupAttendance.lesson_date, GroupAttendance.lesson_id).where(GroupAttendance.id == audit.attendance_id)
    ).first()
    if key is not None:
        audit.lesson_date = audit.lesson_date or key[0]
        audit.lesson_id = audit.lesson_id or key[1]


class AttendanceExcuse(Base):
    """Причина уважительного пропуска и решение администратора по ней.

    Запись создаётся при отметке ``excused`` и живёт, пока ученик остаётся
    ``excused`` на этом уроке: смена отметки удаляет запись вместе с файлами.
    """

    __tablename__ = "attendance_excuses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    attendance_id = Column(
        UUID(as_uuid=True),
        ForeignKey("group_attendance.id", ondelete="CASCADE"),
        nullable=False,
    )
    student_id = Column(UUID(as_uuid=True), nullable=False)
    reason = Column(String(300), nullable=False)
    reason_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    reason_at = Column(DateTime, nullable=False)
    status = Column(String(12), nullable=False, default="pending", server_default="pending")
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(String(500), nullable=True)
    # The decision mark (ROADMAP #39): a decision AFTER the confirmation deadline is allowed, but marked. Worked out at the
    # moment of the decision, the same way the pending list shows the deadline; NULL = unknown (a pending excuse, a decision
    # made before this column existed, a deadline that could not be worked out).  A calendar deadline is stored as its
    # business day (Tashkent); a lessons-package deadline has no day: only the flag is stored.
    decided_after_deadline = Column(Boolean, nullable=True)
    deadline_at_decision = Column(Date, nullable=True)

    files = relationship(
        "AttendanceExcuseFile",
        back_populates="excuse",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("attendance_id", "student_id", name="uq_attendance_excuse_student"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected', 'not_required')",   # LOGIC-A: closed by a pause
            name="ck_attendance_excuse_status",
        ),
        Index("idx_attendance_excuses_org_status", "org_id", "status"),
    )


class AttendanceExcuseFile(Base):
    """Справка к уважительному пропуску (JPEG/PNG/PDF, до 2 МБ, хранится в БД)."""

    __tablename__ = "attendance_excuse_files"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), nullable=False)
    excuse_id = Column(
        UUID(as_uuid=True),
        ForeignKey("attendance_excuses.id", ondelete="CASCADE"),
        nullable=False,
    )
    filename = Column(String(200))
    content_type = Column(String(50), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    data = Column(LargeBinary, nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    uploaded_at = Column(DateTime, nullable=False)

    excuse = relationship("AttendanceExcuse", back_populates="files")

    __table_args__ = (
        CheckConstraint(
            "size_bytes > 0 AND size_bytes <= 2097152",
            name="ck_attendance_excuse_file_size",
        ),
        Index("idx_attendance_excuse_files_excuse", "excuse_id"),
    )


class LessonTeacherAssignment(Base):
    """LOGIC-B O5: the teacher of ONE lesson occurrence when it is not the teacher of the group (a substitution).

    At most one active (``cancelled_at IS NULL``) row per (group, lesson, date).  Cancelling keeps the row (history).
    ``lesson_date`` is a business date ``YYYY-MM-DD``; ``created_at`` / ``cancelled_at`` are UTC.
    """

    __tablename__ = "lesson_teacher_assignments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_id = Column(String(100), nullable=False)
    lesson_date = Column(String(10), nullable=False)
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    reason = Column(String(300), nullable=False)
    set_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)
    cancelled_at = Column(DateTime, nullable=True)
    cancelled_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    __table_args__ = (
        Index(
            "uq_lesson_teacher_assignment_active",
            "group_id",
            "lesson_id",
            "lesson_date",
            unique=True,
            postgresql_where=text("cancelled_at IS NULL"),
        ),
        Index("idx_lesson_teacher_assignment_teacher", "org_id", "teacher_id", "lesson_date"),
    )


class LessonSubstitutionRequest(Base):
    """LOGIC-B2: a teacher's request "I cannot teach this lesson" and the administrator's decision on it.

    One request = one lesson (group, lesson id, business date).  The request changes NOTHING until it is decided; the decision (substitute / reschedule / cancel /
    reject) is made once (``status`` leaves ``pending`` exactly once).  Moments are UTC naive; ``lesson_date`` is a business date ``YYYY-MM-DD``.
    """

    __tablename__ = "lesson_substitution_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_id = Column(String(100), nullable=False)
    lesson_date = Column(String(10), nullable=False)
    start_time = Column(String(5), nullable=False)
    end_time = Column(String(5), nullable=False)
    starts_at = Column(DateTime, nullable=False)
    requester_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    origin = Column(String(8), nullable=False, default="teacher", server_default="teacher")
    batch_id = Column(UUID(as_uuid=True), nullable=False)
    reason_code = Column(String(8), nullable=False)
    comment = Column(String(500), nullable=True)
    suggested_teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    status = Column(String(12), nullable=False, default="pending", server_default="pending")
    decided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decided_via = Column(String(20), nullable=True)
    decision_note = Column(String(500), nullable=True)
    substitute_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    assignment_id = Column(UUID(as_uuid=True), ForeignKey("lesson_teacher_assignments.id", ondelete="SET NULL"), nullable=True)
    moved_to_lesson_id = Column(String(100), nullable=True)
    moved_to_date = Column(String(10), nullable=True)
    moved_to_start = Column(String(5), nullable=True)
    moved_to_end = Column(String(5), nullable=True)
    closed_reason = Column(String(30), nullable=True)
    previous_request_id = Column(UUID(as_uuid=True), ForeignKey("lesson_substitution_requests.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)
    updated_at = Column(DateTime, nullable=False, default=bc.utc_now, onupdate=bc.utc_now)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'substituted', 'rescheduled', 'cancelled', 'rejected', 'withdrawn', 'closed')", name="ck_lsr_status"
        ),
        CheckConstraint("reason_code IN ('sick', 'personal', 'other')", name="ck_lsr_reason_code"),
        CheckConstraint("origin IN ('teacher', 'system')", name="ck_lsr_origin"),
        CheckConstraint("(status = 'pending') = (decided_at IS NULL)", name="ck_lsr_decided_at"),
        Index(
            "uq_lsr_pending_lesson", "group_id", "lesson_id", "lesson_date", unique=True, postgresql_where=text("status = 'pending'")
        ),
        Index("idx_lsr_org_status_starts", "org_id", "status", "starts_at"),
        Index("idx_lsr_org_requester", "org_id", "requester_id", "created_at"),
        Index("idx_lsr_batch", "batch_id"),
        Index("idx_lsr_lesson", "group_id", "lesson_id", "lesson_date"),
        Index("idx_lsr_substitute", "substitute_id"),
    )


class LessonSubstitutionEvent(Base):
    """LOGIC-B2: append-only journal of the requests (``actor_id`` NULL = the system); the source of the future notifications."""

    __tablename__ = "lesson_substitution_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    request_id = Column(UUID(as_uuid=True), ForeignKey("lesson_substitution_requests.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    action = Column(String(24), nullable=False)
    snapshot = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)

    __table_args__ = (
        CheckConstraint(
            "action IN ('requested', 'withdrawn', 'substituted', 'rescheduled', 'cancelled', 'rejected', 'closed', 'reopened', "
            "'assignment_cleared', 'suggestion_unavailable', 'lesson_restored', 'day_off_voided', 'confirmed')",
            name="ck_lse_action",
        ),
        Index("idx_lse_request", "request_id", "created_at"),
    )


class MemberAudit(Base):
    """LOGIC-B O2: immutable journal of the lifecycle of a staff member (removed / restored / reactivated by an
    invitation / role changed).  ``snapshot`` holds ids and facts only."""

    __tablename__ = "member_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    member_id = Column(UUID(as_uuid=True), ForeignKey("organization_members.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    action = Column(String(30), nullable=False)
    snapshot = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "action IN ('removed', 'restored', 'reactivated_by_invite', 'role_changed', 'password_link_sent', "
            "'email_change_started', 'email_changed')",
            name="ck_member_audit_action",
        ),
        Index("idx_member_audit_org", "org_id", "created_at"),
        Index("idx_member_audit_member", "member_id", "created_at"),
    )


class GroupScheduleOverride(Base):
    """Версия, перенос или управляемое прекращение регулярного расписания.

    Исходный ``Group.schedule`` остаётся базовым шаблоном. Эта таблица хранит
    только изменения, поэтому завершённые занятия и их посещаемость никогда не
    переписываются при переносе или изменении регулярного времени.
    """

    __tablename__ = "group_schedule_overrides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_id = Column(String(100), nullable=False)
    # ``recurring_end`` is a dated tombstone.  It never removes the base slot:
    # past attendance and audit history remain resolvable while future
    # occurrences of this recurring lesson stop being generated.
    scope = Column(String(20), nullable=False)  # occurrence | recurring | recurring_end
    effective_date = Column(String(10), nullable=False)  # YYYY-MM-DD
    payload = Column(JSONB, nullable=False)
    reason = Column(String(500), nullable=False)
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "group_id", "lesson_id", "scope", "effective_date",
            name="uq_group_schedule_override_scope_date",
        ),
        CheckConstraint(
            "scope IN ('occurrence', 'recurring', 'recurring_end')",
            name="ck_group_schedule_override_scope",
        ),
        Index("idx_group_schedule_override_lookup", "group_id", "lesson_id", "effective_date"),
        Index("idx_group_schedule_override_org", "org_id"),
    )


class GroupScheduleOneOffLesson(Base):
    """Отдельное занятие, существующее только в указанную дату.

    Разовый урок не добавляется в ``Group.schedule``: этот JSON-массив хранит
    исключительно постоянные правила. Благодаря отдельной сущности создание
    занятия на текущую неделю никогда не создаёт повторяющийся урок на
    следующих неделях.
    """

    __tablename__ = "group_schedule_one_off_lessons"

    # String ID keeps the identifier compatible with schedule occurrences,
    # attendance and exam bindings, which already use lesson_id strings.
    id = Column(String(100), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_date = Column(String(10), nullable=False)  # YYYY-MM-DD
    payload = Column(JSONB, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)
    updated_at = Column(DateTime, default=bc.utc_now, onupdate=bc.utc_now, nullable=False)
    # #154: what the lesson is for.  ``makeup`` = a make-up of a cancelled lesson (money as an ordinary lesson), ``extra`` = an additional lesson (free for the students whatever
    # their mode of payment; the teacher: ``money``), ``moved`` = the copy a move of a lesson made (nothing changes).  The kind is THIS column, never the prefix of the id.
    purpose = Column(String(10), nullable=False)
    # ``extra``: what the teacher gets - ``none`` (nothing), ``wait`` (the teacher asks; the owner / admin decides after the lesson), ``paid``.  A ``makeup`` is ALWAYS NULL (#159: an
    # official lesson, money as an ordinary lesson, an empty one too); ``moved`` is always NULL.
    money = Column(String(10), nullable=True)
    # ``makeup``: the cancelled lesson it makes up for (the row of that lesson carries ``made_up_by`` = this id).
    made_up_lesson_id = Column(String(100), nullable=True)
    made_up_date = Column(String(10), nullable=True)

    __table_args__ = (
        Index("idx_group_schedule_one_off_group_date", "group_id", "lesson_date"),
        Index("idx_group_schedule_one_off_org_date", "org_id", "lesson_date"),
        CheckConstraint("purpose IN ('makeup', 'extra', 'moved')", name="ck_one_off_purpose"),
        CheckConstraint(
            "(purpose = 'extra' AND money IS NOT NULL AND money IN ('none', 'wait', 'paid')) OR (purpose IN ('makeup', 'moved') AND money IS NULL)",
            name="ck_one_off_money",
        ),
        CheckConstraint(
            "((purpose = 'makeup') = (made_up_lesson_id IS NOT NULL)) AND ((made_up_lesson_id IS NULL) = (made_up_date IS NULL))",
            name="ck_one_off_made_up",
        ),
    )


class GroupScheduleAudit(Base):
    """Неизменяемый аудит переносов, изменений и прекращения расписания."""

    __tablename__ = "group_schedule_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    override_id = Column(UUID(as_uuid=True), ForeignKey("group_schedule_overrides.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_id = Column(String(100), nullable=False)
    scope = Column(String(20), nullable=False)
    effective_date = Column(String(10), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    before_payload = Column(JSONB, nullable=True)
    after_payload = Column(JSONB, nullable=False)
    reason = Column(String(500), nullable=False)
    created_at = Column(DateTime, default=bc.utc_now, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "scope IN ('occurrence', 'recurring', 'recurring_end')",
            name="ck_group_schedule_audit_scope",
        ),
        Index("idx_group_schedule_audit_group", "group_id", "effective_date"),
        Index("idx_group_schedule_audit_override", "override_id"),
    )


class LessonSeriesDecision(Base):
    """LEDGER-FREEZE В1: the decisions of the centre about a WEEKLY slot (a series) of a group in the monthly modes of payment - one row per slot, written in the very transaction that adds it.

    ``students``: the new lessons of the series (those of a period whose composition does not hold the slot, ``schedule_composition``) are ``free`` or ``paid`` for the students; ``wait`` = nobody has decided yet (the owner and an
    administrator with the right of money choose when adding; a teacher and an administrator without it leave ``wait``).  ``payroll``: ``include`` (the lessons are paid to the teacher as ordinary held lessons) / ``none`` / ``wait``.
    ``students_at`` is the MOMENT of the first decision ``paid`` of the students: the lessons that began before it stay free (nothing is charged backdated)."""

    __tablename__ = "lesson_series_decisions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    lesson_id = Column(String(100), nullable=False)
    students = Column(String(8), nullable=False, default="wait", server_default="wait")
    payroll = Column(String(8), nullable=False, default="wait", server_default="wait")
    added_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    added_at = Column(DateTime, default=bc.utc_now, nullable=False)
    students_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    students_at = Column(DateTime, nullable=True)
    payroll_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    payroll_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("group_id", "lesson_id", name="uq_lesson_series_decisions_slot"),
        CheckConstraint("students IN ('wait', 'free', 'paid')", name="ck_lesson_series_decisions_students"),
        CheckConstraint("payroll IN ('wait', 'include', 'none')", name="ck_lesson_series_decisions_payroll"),
        Index("idx_lesson_series_decisions_org", "org_id"),
    )


# ============================================================================
# STUDENT PAYMENTS (N13 P2)
# ============================================================================


class StudentPayment(Base):
    """Оплата - деньги, внесённые за ученика в группе (PAY-2: сумма без периода).

    Записи не удаляются: ``voided_*`` отменяет оплату, ``replaces_payment_id``
    связывает исправление со старой записью.  Начисления, распределение денег, «оплачено до», долг и аванс
    выводятся из денег функцией ``billing_ledger.run_ledger``.  ``valid_from`` / ``valid_to`` / ``lessons_count`` /
    ``partial_period`` / ``carried_*`` - LEGACY (до PAY-2): только читаются как «период до перехода», ядро их не
    использует; у новых оплат ``valid_from`` пуст.  ``kind = legacy_carry`` - старая копия-перенос (amount 0), ядро её
    игнорирует.
    """

    __tablename__ = "student_payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    membership_id = Column(
        UUID(as_uuid=True),
        ForeignKey("student_groups.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Copies of the membership's ids for fast queries (kept equal by the service).
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False
    )
    group_id = Column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="RESTRICT"), nullable=False
    )
    amount = Column(BigInteger, nullable=False)
    currency = Column(String(3), nullable=False, default="UZS", server_default="UZS")
    paid_on = Column(Date, nullable=False)
    valid_from = Column(Date, nullable=True)  # LEGACY (NULL on a payment entered after PAY-2)
    valid_to = Column(Date, nullable=True)  # LEGACY
    lessons_count = Column(SmallInteger, nullable=True)  # LEGACY
    note = Column(String(500), nullable=True)
    # PAY-2: how the money came (cash / card / ...); old rows are ``unknown``.  ``kind``: payment | legacy_carry.
    method = Column(String(16), nullable=False, default="unknown", server_default="unknown")
    kind = Column(String(16), nullable=False, default="payment", server_default="payment")
    # PAY-2: the Idempotency-Key header of the POST that created it (a double click creates nothing).
    idempotency_key = Column(UUID(as_uuid=True), nullable=True)
    replaces_payment_id = Column(UUID(as_uuid=True), ForeignKey("student_payments.id"), nullable=True)
    # N13 P2.1: a carry-over made by a transfer points at the payment it was made from
    # (amount 0, the original keeps the money).  NULL = an ordinary payment.
    carried_from_payment_id = Column(UUID(as_uuid=True), ForeignKey("student_payments.id"), nullable=True)
    # The instant this payment moved to another group with the student (naive UTC, the same
    # moment as the old membership's left_at): from then on it covers, in its own membership,
    # only what happened while the student was still in the group.  NULL = it did not move.
    carried_out_at = Column(DateTime, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)
    # N13 P2.2: the receipt number, 1, 2, 3... inside the organisation (never reused, also not after a
    # void).  NULL for a carry-over (it is not money).  A replacement gets a new number.
    receipt_no = Column(Integer, nullable=True)
    # Money-1 V5: how many times the receipt was PRINTED (the first print is the original, the next ones are marked «копия»); a reading is not a print.
    print_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_printed_at = Column(DateTime, nullable=True)
    # N13 P2.2: with one payment day for the centre, the payment did not cover whole periods of the
    # centre (a student who came mid-month).  Honest history: settings changes do not touch it.
    partial_period = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    membership = relationship("StudentGroup")

    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_student_payments_amount"),
        CheckConstraint("lessons_count > 0", name="ck_student_payments_lessons_positive"),
        CheckConstraint("valid_to IS NULL OR lessons_count IS NULL", name="ck_student_payments_period_kind"),
        CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name="ck_student_payments_period_order"
        ),
        CheckConstraint(
            "method IN ('cash', 'card', 'bank_transfer', 'click', 'payme', 'other', 'unknown')",
            name="ck_student_payments_method",
        ),
        CheckConstraint("kind IN ('payment', 'legacy_carry')", name="ck_student_payments_kind"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_student_payments_void_all_or_none",
        ),
        Index(
            "idx_student_payments_membership",
            "org_id",
            "membership_id",
            text("valid_to DESC"),
        ),
        # PAY-2: the receipts report (by payment date) and the batch load of the live payments of memberships.
        Index("ix_sp_org_paid_on", "org_id", "paid_on", postgresql_where=text("voided_at IS NULL")),
        Index("ix_sp_membership_live", "org_id", "membership_id", postgresql_where=text("voided_at IS NULL")),
        # PAY-2: one POST per Idempotency-Key.
        Index(
            "uq_student_payments_idempotency",
            "org_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        # Cascades (void / replace of the original) find the carry-overs through this column.
        Index(
            "idx_student_payments_carried_from",
            "carried_from_payment_id",
            postgresql_where=text("carried_from_payment_id IS NOT NULL"),
        ),
        # Receipt numbers are unique inside the organisation; the service takes max+1 and retries.
        Index(
            "uq_student_payments_receipt_no",
            "org_id",
            "receipt_no",
            unique=True,
            postgresql_where=text("receipt_no IS NOT NULL"),
        ),
    )


class StudentPaymentFile(Base):
    """Фото или скан чека к оплате (JPEG/PNG/PDF, до 2 МБ, до 3 на оплату, хранится в БД)."""

    __tablename__ = "student_payment_files"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), nullable=False)
    payment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("student_payments.id", ondelete="CASCADE"),
        nullable=False,
    )
    filename = Column(String(200))
    content_type = Column(String(50), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    data = Column(LargeBinary, nullable=False)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    uploaded_at = Column(DateTime, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "size_bytes > 0 AND size_bytes <= 2097152",
            name="ck_student_payment_file_size",
        ),
        Index("idx_student_payment_files_payment", "payment_id"),
    )


class StudentWriteoff(Base):
    """PAY-2: a write-off of a student's debt in a group (a concession, an illness, an agreement).

    Reduces the debt like money does but is never refundable.  Cancelled by ``voided_*``, never deleted.
    """

    __tablename__ = "student_writeoffs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="RESTRICT"), nullable=False)
    amount = Column(BigInteger, nullable=False)
    reason = Column(String(500), nullable=False)
    effective_on = Column(Date, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)
    idempotency_key = Column(UUID(as_uuid=True), nullable=True)      # Money-1 V1: a repeated request of one window (a double click) writes one record

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_student_writeoffs_amount"),
        CheckConstraint("char_length(btrim(reason)) >= 3", name="ck_student_writeoffs_reason"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_student_writeoffs_void_all_or_none",
        ),
        Index("ix_sw_membership_live", "org_id", "membership_id", postgresql_where=text("voided_at IS NULL")),
        Index("ix_sw_org_effective_on", "org_id", "effective_on", postgresql_where=text("voided_at IS NULL")),
        Index("uq_student_writeoffs_idempotency", "org_id", "idempotency_key", unique=True, postgresql_where=text("idempotency_key IS NOT NULL")),
    )


class StudentRefund(Base):
    """PAY-2: the advance returned to the student (a record of the refund; the payment itself is not touched)."""

    __tablename__ = "student_refunds"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="RESTRICT"), nullable=False)
    amount = Column(BigInteger, nullable=False)
    method = Column(String(16), nullable=False)
    reason = Column(String(500), nullable=True)
    note = Column(String(500), nullable=True)
    effective_on = Column(Date, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)
    idempotency_key = Column(UUID(as_uuid=True), nullable=True)      # Money-1 V1: a repeated request of one window (a double click) writes one record
    receipt_no = Column(Integer, nullable=True)                      # Money-1 V6: the number «В-n» of the receipt of a refund (per centre; older refunds have none)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_student_refunds_amount"),
        CheckConstraint(
            "method IN ('cash', 'card', 'bank_transfer', 'click', 'payme', 'other')", name="ck_student_refunds_method"
        ),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_student_refunds_void_all_or_none",
        ),
        Index("ix_sr_membership_live", "org_id", "membership_id", postgresql_where=text("voided_at IS NULL")),
        Index("ix_sr_org_effective_on", "org_id", "effective_on", postgresql_where=text("voided_at IS NULL")),
        Index("uq_student_refunds_receipt_no", "org_id", "receipt_no", unique=True, postgresql_where=text("receipt_no IS NOT NULL")),
        Index("uq_student_refunds_idempotency", "org_id", "idempotency_key", unique=True, postgresql_where=text("idempotency_key IS NOT NULL")),
    )


class MembershipTransfer(Base):
    """PAY-2: a transfer of a student from one group to another - a LINK, not a sum.

    The money that travels is derived (``billing_ledger.refundable_at`` of the old membership at ``at``), so correcting
    or voiding a payment in the old group changes what arrived in the new one.  ``created_by`` is NULL on a row made by
    the PAY-2 migration from the old carry-over copies.
    """

    __tablename__ = "membership_transfers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    from_membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    to_membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    at = Column(DateTime, nullable=False)  # naive UTC, the instant of left_at / joined_at
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)

    __table_args__ = (
        UniqueConstraint("from_membership_id", "to_membership_id", "at", name="uq_membership_transfers_link"),
        CheckConstraint("from_membership_id <> to_membership_id", name="ck_membership_transfers_distinct"),
        Index("ix_mt_from", "from_membership_id", postgresql_where=text("voided_at IS NULL")),
        Index("ix_mt_to", "to_membership_id", postgresql_where=text("voided_at IS NULL")),
        Index("ix_mt_org_student", "org_id", "student_id"),
    )


class PaymentReceiptSnapshot(Base):
    """PAY-2: where the money went AT THE MOMENT of a payment (the printed receipt shows it; the statement shows the fact)."""

    __tablename__ = "payment_receipt_snapshots"

    payment_id = Column(UUID(as_uuid=True), ForeignKey("student_payments.id", ondelete="CASCADE"), primary_key=True)
    org_id = Column(UUID(as_uuid=True), nullable=False)
    snapshot = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())


# ============================================================================
# PAYROLL (N13 P3)
# ============================================================================


class PayrollSheet(Base):
    """Ведомость зарплаты: один преподаватель за один календарный месяц.

    ``period_month`` - первое число месяца.  ``lines`` - строки (членство x преподаватель) вместе с
    отметками по датам: ведомость самодостаточна и не меняется, когда позже правят посещаемость или
    оплаты (для этого ``source_fingerprint`` - хэш входных данных расчёта).  Каждая правка создаёт
    новую редакцию (``revision``); прежние остаются в ``payroll_sheet_revisions``.
    """

    __tablename__ = "payroll_sheets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    period_month = Column(Date, nullable=False)
    # {"group": "50", "individual": "60"} - decimal strings, percent per kind of lessons
    percent_inputs = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    divisor_default = Column(SmallInteger, nullable=False, default=12, server_default="12")
    lines = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    total_amount = Column(BigInteger, nullable=False, default=0, server_default="0")
    source_fingerprint = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    updated_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    # Money-1 (I-4): the unresolved lessons of the month that the owner CONFIRMED when he saved the sheet after the month ended (``confirm_open_lessons: true``): a list of keys
    # ``"<lessonDate>|<groupId>|<lessonId>"``.  Replaced by every save of the sheet (a save without the question clears it); a reopening and a recalculation (PATCH) leave it as it is.
    # The nightly reconciliation does not call a lesson of this list a failure of the system: it is a decision of the centre.
    confirmed_open_lessons = Column(JSONB, nullable=True)
    # PAYROLL-MONTH B1: what the month was paid for when the sheet was saved: ``paid`` («за оплаченные уроки») | ``held`` («за все проведённые уроки»).  A sheet of before the basis is ``paid``.
    basis = Column(String(8), nullable=False, default="paid", server_default="paid")
    # ALGO-64: what price the percent of the teacher was taken from when the sheet was saved: ``student`` (the price the student pays) | ``group`` (the price of the group).  A sheet of before it is ``student``.
    price_base = Column(String(8), nullable=False, default="student", server_default="student")

    revisions = relationship(
        "PayrollSheetRevision",
        back_populates="sheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("org_id", "teacher_id", "period_month", name="uq_payroll_sheet_teacher_month"),
        CheckConstraint("EXTRACT(DAY FROM period_month) = 1", name="ck_payroll_sheets_first_day"),
        CheckConstraint("total_amount >= 0", name="ck_payroll_sheets_total"),
        CheckConstraint("revision >= 1", name="ck_payroll_sheets_revision"),
        CheckConstraint("divisor_default BETWEEN 1 AND 31", name="ck_payroll_sheets_divisor"),
        CheckConstraint("basis IN ('paid', 'held')", name="ck_payroll_sheets_basis"),
        CheckConstraint("price_base IN ('student', 'group')", name="ck_payroll_sheets_price_base"),
        Index("idx_payroll_sheets_org_month", "org_id", "period_month"),
    )


class PayrollSheetRevision(Base):
    """Редакция ведомости.  Только добавление: запись никогда не меняется."""

    __tablename__ = "payroll_sheet_revisions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    sheet_id = Column(
        UUID(as_uuid=True),
        ForeignKey("payroll_sheets.id", ondelete="CASCADE"),
        nullable=False,
    )
    revision = Column(Integer, nullable=False)
    percent_inputs = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    lines = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    total_amount = Column(BigInteger, nullable=False, default=0, server_default="0")
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    changed_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    change_note = Column(String(300), nullable=True)

    sheet = relationship("PayrollSheet", back_populates="revisions")

    __table_args__ = (
        UniqueConstraint("sheet_id", "revision", name="uq_payroll_sheet_revision"),
        CheckConstraint("revision >= 1", name="ck_payroll_sheet_revisions_revision"),
    )


class PayrollRate(Base):
    """Ставка преподавателя (UX-2): процент по типу занятий и месяц, с которого он действует.

    Ставка на месяц *M* - строка с наибольшим ``valid_from <= 1-е число M`` (при равных ``valid_from`` - более
    поздняя ``created_at``); строки нет - «ставка не задана».  ``valid_from`` - всегда 1-е число месяца.
    Только добавление: строки не правятся и не удаляются, история ставок - это сами строки.  ``created_by`` пуст
    у строк, которые создала миграция (перенос процентов из сохранённых ведомостей, ``note`` говорит об этом).
    Ведомость месяца читает ставку отсюда; сохранённая ведомость - снимок и не меняется сама.
    """

    __tablename__ = "payroll_rates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    lesson_type = Column(String(16), nullable=False)
    percent = Column(Numeric(5, 2), nullable=False)
    valid_from = Column(Date, nullable=False)
    note = Column(String(300), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)

    __table_args__ = (
        CheckConstraint(
            "lesson_type IN ('group', 'mini_group', 'pair', 'individual')", name="ck_payroll_rates_lesson_type"
        ),
        CheckConstraint("percent >= 0 AND percent <= 100", name="ck_payroll_rates_percent"),
        CheckConstraint("EXTRACT(DAY FROM valid_from) = 1", name="ck_payroll_rates_first_day"),
        Index("idx_payroll_rates_lookup", "org_id", "teacher_id", "lesson_type", "valid_from"),
    )


# ============================================================================
# LOGIC-A (pack «деньги»): opening balance, pause, lesson type history, payroll divisor history, payroll payouts
# ============================================================================


class MembershipPause(Base):
    """LOGIC-A (decision 2): a pause of the student in a group, business days ``first_day..last_day`` inclusive.

    A FACT like a payment: the days of a live pause are not charged (``billing_ledger.Pause``) and the lessons of those days are not
    counted (the student is not in the roster of the lesson).  Cancelled by ``voided_*``, never deleted.  Live pauses of one membership
    do not overlap (the service under the family lock; ``btree_gist`` EXCLUDE as a second guard where the extension is available).
    """

    __tablename__ = "membership_pauses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="RESTRICT"), nullable=False)
    first_day = Column(Date, nullable=False)
    last_day = Column(Date, nullable=False)
    reason = Column(String(300), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint("last_day >= first_day AND last_day - first_day <= 365", name="ck_membership_pauses_range"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_membership_pauses_void_all_or_none",
        ),
        Index("ix_mp_membership_live", "org_id", "membership_id", postgresql_where=text("voided_at IS NULL")),
        Index("ix_mp_org_first_live", "org_id", "first_day", postgresql_where=text("voided_at IS NULL")),
    )


class OrgMoneyAudit(Base):
    """Money-1 B9: one row per change of the way a centre counts the payments (the mode, the day of the shared month, the package size, the recalculation of the
    lessons the centre cancelled): who, when, from what to what, and what it did to the students (the sums).  Append-only; read by the owner on the page of the settings."""

    __tablename__ = "org_money_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    action = Column(String(40), nullable=False)
    occurred_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    details = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))

    __table_args__ = (Index("ix_org_money_audit_org_time", "org_id", "occurred_at"),)


class MembershipOpeningBalance(Base):
    """LOGIC-A (decision 1): the "opening balance" of a membership - «оплачено до D» and / or «долг X на дату T».

    One LIVE row per membership (``uq_mob_membership_live``).  ``paid_until`` only raises the first billable day (no advance, no debt for
    the days before the accounting); the debt is a charge of kind ``opening`` that the money pays first.  Cancelled by ``voided_*``.
    """

    __tablename__ = "membership_opening_balances"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="RESTRICT"), nullable=False)
    student_id = Column(UUID(as_uuid=True), ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="RESTRICT"), nullable=False)
    paid_until = Column(Date, nullable=True)
    debt_amount = Column(BigInteger, nullable=True)
    debt_on = Column(Date, nullable=True)
    note = Column(String(300), nullable=True)
    source = Column(String(10), nullable=False, default="manual", server_default="manual")
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint("debt_amount IS NULL OR debt_amount > 0", name="ck_mob_debt_amount"),
        CheckConstraint("paid_until IS NOT NULL OR debt_amount IS NOT NULL", name="ck_mob_not_empty"),
        CheckConstraint("(debt_amount IS NULL) = (debt_on IS NULL)", name="ck_mob_debt_pair"),
        CheckConstraint("source IN ('import', 'manual', 'add')", name="ck_mob_source"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_mob_void_all_or_none",
        ),
        Index("uq_mob_membership_live", "membership_id", unique=True, postgresql_where=text("voided_at IS NULL")),
        Index("ix_mob_org_live", "org_id", postgresql_where=text("voided_at IS NULL")),
    )


class GroupLessonTypeHistory(Base):
    """LOGIC-A (F14, S-9): the type of lessons of a group by day (as the prices are).  The type of a lesson is the row with the
    greatest ``valid_from <= the day of the lesson``; ``groups.lesson_type`` mirrors the current one."""

    __tablename__ = "group_lesson_type_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    valid_from = Column(Date, nullable=False)
    lesson_type = Column(String(16), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("group_id", "valid_from", name="uq_group_lesson_type_from"),
        CheckConstraint(
            "lesson_type IN ('group', 'mini_group', 'pair', 'individual')", name="ck_group_lesson_type_history_type"
        ),
    )


class PayrollDivisor(Base):
    """LOGIC-A (F7, S-9): the payroll divisor by month (as the rates are).  The divisor of month *M* is the row with the greatest
    ``valid_from <= the 1st of M`` (a later ``created_at`` wins on the same ``valid_from``); no row - 12."""

    __tablename__ = "payroll_divisors"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    valid_from = Column(Date, nullable=False)
    divisor = Column(SmallInteger, nullable=False)
    note = Column(String(300), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now)

    __table_args__ = (
        CheckConstraint("EXTRACT(DAY FROM valid_from) = 1", name="ck_payroll_divisors_first_day"),
        CheckConstraint("divisor BETWEEN 1 AND 31", name="ck_payroll_divisors_range"),
        Index("idx_payroll_divisors_lookup", "org_id", "valid_from"),
    )


class PayrollPayout(Base):
    """LOGIC-A (decision 6, S-8): a payout of salary to a teacher for a month, against a SAVED sheet.  Append-only, cancelled by
    ``voided_*``.  Belongs to (teacher, month) - ``period_month`` - not to a revision of the sheet; ``sheet_revision`` / ``sheet_total``
    are what the owner saw.  Never changes the sheet (total, lines, fingerprint)."""

    __tablename__ = "payroll_payouts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    sheet_id = Column(UUID(as_uuid=True), ForeignKey("payroll_sheets.id", ondelete="RESTRICT"), nullable=False)
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    period_month = Column(Date, nullable=False)
    amount = Column(BigInteger, nullable=False)
    paid_on = Column(Date, nullable=False)
    method = Column(String(16), nullable=False)
    note = Column(String(500), nullable=True)
    sheet_revision = Column(Integer, nullable=False)
    sheet_total = Column(BigInteger, nullable=False)
    idempotency_key = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payroll_payouts_amount"),
        CheckConstraint("method IN ('cash', 'card', 'bank_transfer', 'other')", name="ck_payroll_payouts_method"),
        CheckConstraint("EXTRACT(DAY FROM period_month) = 1", name="ck_payroll_payouts_first_day"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
            name="ck_payroll_payouts_void_all_or_none",
        ),
        Index(
            "uq_payroll_payouts_idem", "org_id", "idempotency_key", unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_pp_org_month_live", "org_id", "period_month", postgresql_where=text("voided_at IS NULL")),
        Index("ix_pp_sheet_live", "sheet_id", postgresql_where=text("voided_at IS NULL")),
    )


_REMARK_OPEN = text("status = 'open'")                                   # the class body below has a column called ``text``: the SQL pieces are made before it
_REMARK_OPEN_NO_LESSON = text("status = 'open' AND group_id IS NULL")
_REMARK_HAS_KEY = text("idempotency_key IS NOT NULL")
_REMARK_NOW = text("timezone('utc', now())")                              # the default of the migration (the same text)


class LessonRemark(Base):
    """TEACHER-PAYROLL step 2: «Сообщить о неточности» - a teacher tells the centre that a lesson of his month is wrong (or missing).  The row itself is the trace: the author, the time, who closed it and when
    (one irreversible change ``open`` -> ``resolved``), the reply of the owner.  Nothing here is money: a remark neither pays nor changes a lesson.  The lesson is a SNAPSHOT (the name of the group, the start and the
    end are copied at the creation) so the owner's list and the teacher's trace do not depend on whether the lesson or the group is alive; ``group_id`` has no cascade.  All of ``group_id`` / ``lesson_date`` /
    ``lesson_id`` are set («по занятию») or none («урока нет в списке»)."""

    __tablename__ = "lesson_remarks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    author_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    month = Column(String(7), nullable=False)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id"), nullable=True)
    lesson_date = Column(String(10), nullable=True)
    lesson_id = Column(String(100), nullable=True)
    group_name = Column(String(255), nullable=True)
    start_time = Column(String(5), nullable=True)
    end_time = Column(String(5), nullable=True)
    text = Column(String(500), nullable=False)
    status = Column(String(8), nullable=False, default="open", server_default="open")
    reply = Column(String(500), nullable=True)
    resolved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=_REMARK_NOW)
    idempotency_key = Column(UUID(as_uuid=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved')", name="ck_lesson_remarks_status"),
        CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_lesson_remarks_month"),
        CheckConstraint("char_length(btrim(text)) >= 3", name="ck_lesson_remarks_text"),
        CheckConstraint("(group_id IS NULL) = (lesson_date IS NULL) AND (group_id IS NULL) = (lesson_id IS NULL)", name="ck_lesson_remarks_lesson_all_or_none"),
        CheckConstraint("lesson_date IS NULL OR substr(lesson_date, 1, 7) = month", name="ck_lesson_remarks_date_in_month"),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL) AND (status = 'open') = (resolved_by IS NULL)", name="ck_lesson_remarks_resolved_all_or_none"),
        Index("uq_lesson_remarks_open_lesson", "author_id", "group_id", "lesson_id", "lesson_date", unique=True, postgresql_where=_REMARK_OPEN),
        Index("uq_lesson_remarks_open_no_lesson", "org_id", "author_id", "month", unique=True, postgresql_where=_REMARK_OPEN_NO_LESSON),
        Index("uq_lesson_remarks_idem", "org_id", "idempotency_key", unique=True, postgresql_where=_REMARK_HAS_KEY),
        Index("ix_lesson_remarks_org_month_status", "org_id", "month", "status"),
        Index("ix_lesson_remarks_author_created", "author_id", "created_at"),
    )


class PayrollPeriodReopening(Base):
    """Money-1 (A1): the owner / an administrator with the payments right REOPENED a closed month of a teacher, with a reason (the journal of the closed period).

    A month of a teacher is closed when his last sheet of it was saved after the month ended (``closed_period.py``).  A reopening is in force until the sheet is saved again
    (``created_at`` later than the sheet's ``updated_at``): the next save after the correction closes the month again by the same rule, so nothing else is stored."""

    __tablename__ = "payroll_period_reopenings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    teacher_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    period_month = Column(Date, nullable=False)
    sheet_id = Column(UUID(as_uuid=True), ForeignKey("payroll_sheets.id", ondelete="CASCADE"), nullable=False)
    sheet_revision = Column(Integer, nullable=False)
    reopened_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    reason = Column(String(500), nullable=False)
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())

    __table_args__ = (
        CheckConstraint("EXTRACT(DAY FROM period_month) = 1", name="ck_payroll_reopenings_first_day"),
        CheckConstraint("char_length(btrim(reason)) >= 3", name="ck_payroll_reopenings_reason"),
        Index("ix_payroll_reopenings_teacher_month", "org_id", "teacher_id", "period_month", "created_at"),
    )


class MoneyReconcileRun(Base):
    """Money-1 (A7): one night run of the reconciliation of the invariants I-1..I-4 over all centres (``money_reconcile.py``)."""

    __tablename__ = "money_reconcile_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    started_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)
    status = Column(String(12), nullable=False, default="running", server_default="running")  # running | clean | findings | failed | partial | rebaselined
    centres_checked = Column(Integer, nullable=False, default=0, server_default="0")
    findings_count = Column(Integer, nullable=False, default=0, server_default="0")
    new_findings_count = Column(Integer, nullable=False, default=0, server_default="0")
    mail_status = Column(String(12), nullable=True)  # sent | skipped | failed (null: no mail needed)
    error = Column(String(300), nullable=True)
    not_checked = Column(JSONB, nullable=True)  # Money-2: what the night did NOT check, by reason (a centre not active, a payroll not recalculated, a membership with no snapshot ...)
    note = Column(String(500), nullable=True)  # Money-2: a re-baseline of the rows - how many and why

    __table_args__ = (
        CheckConstraint("status IN ('running', 'clean', 'findings', 'failed', 'partial', 'rebaselined')", name="ck_money_reconcile_runs_status"),
        Index("ix_money_reconcile_runs_started", "started_at"),
    )


class MoneyReconcileFinding(Base):
    """Money-1 (A7): one divergence found by a run.  ``subject_key`` identifies the thing (a membership, a teacher month, a lesson) so that the next run knows whether it is new."""

    __tablename__ = "money_reconcile_findings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id = Column(UUID(as_uuid=True), ForeignKey("money_reconcile_runs.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    invariant = Column(String(4), nullable=False)  # I-1 .. I-7
    subject_key = Column(String(200), nullable=False)
    subject_id = Column(String(64), nullable=True)
    month = Column(String(7), nullable=True)
    expected = Column(BigInteger, nullable=True)
    actual = Column(BigInteger, nullable=True)
    details = Column(JSONB, nullable=True)
    is_new = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())

    __table_args__ = (
        CheckConstraint("invariant IN ('I-1', 'I-2', 'I-3', 'I-4', 'I-5', 'I-6', 'I-7')", name="ck_money_reconcile_findings_invariant"),
        Index("ix_money_reconcile_findings_run", "run_id"),
        Index("ix_money_reconcile_findings_org_key", "org_id", "invariant", "subject_key"),
    )


class MoneyReconcileSnapshot(Base):
    """Money-1 (A7, I-2): the last seen "paid until" and covered lessons of a membership - the next night compares with it and asks the journal why it moved."""

    __tablename__ = "money_reconcile_snapshots"

    membership_id = Column(UUID(as_uuid=True), ForeignKey("student_groups.id", ondelete="CASCADE"), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    covered_through = Column(Date, nullable=True)
    lessons_covered = Column(Integer, nullable=True)
    paid = Column(BigInteger, nullable=True)          # the gross sum of the payments the ledger counts: it moves only with a record (a payment made / cancelled)
    # LEDGER-FREEZE А5 (I-7): charged / debt / advance of a membership that has NO open stay (a closed calculation), as of the night; ``NULL`` = the membership is still in its group, or a row older than the check
    closed_charged = Column(BigInteger, nullable=True)
    closed_debt = Column(BigInteger, nullable=True)
    closed_advance = Column(BigInteger, nullable=True)
    taken_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())

    __table_args__ = (Index("ix_money_reconcile_snapshots_org", "org_id"),)


class MoneyReconcileCentre(Base):
    """Money-1 (A7, R3 m6): which centres a run checked (``ok``) or could not check (``failed``) - the findings of a night are compared with the LAST SUCCESSFUL check of the same centre."""

    __tablename__ = "money_reconcile_centres"

    run_id = Column(UUID(as_uuid=True), ForeignKey("money_reconcile_runs.id", ondelete="CASCADE"), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    status = Column(String(8), nullable=False)  # ok | failed
    findings_count = Column(Integer, nullable=False, default=0, server_default="0")
    rows_checked = Column(Boolean, nullable=False, default=False, server_default=text("false"))  # Money-2: this night compared the money rows of the centre with the baseline

    __table_args__ = (
        CheckConstraint("status IN ('ok', 'failed')", name="ck_money_reconcile_centres_status"),
        Index("ix_money_reconcile_centres_org", "org_id", "status"),
    )


class MoneyRowBaseline(Base):
    """Money-2 (I-5): the baseline of ONE immutable money row (a payment, a refund, a write-off, an opening balance, a transfer, a payout, a rate): the fingerprint of the fields the product
    never edits, the sum, whether the row was cancelled and the fingerprint of the cancellation.  Written by the run only; a row with a finding keeps its OLD baseline until the team accepts it."""

    __tablename__ = "money_row_baseline"

    kind = Column(String(16), primary_key=True)
    row_id = Column(UUID(as_uuid=True), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    fingerprint = Column(String(32), nullable=False)
    amount = Column(BigInteger, nullable=True)
    voided = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    void_fingerprint = Column(String(32), nullable=True)
    accepted = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))  # state-based finding codes the team accepted for this row
    first_run_id = Column(UUID(as_uuid=True), ForeignKey("money_reconcile_runs.id", ondelete="SET NULL"), nullable=True)
    first_seen_at = Column(DateTime, nullable=False, default=bc.utc_now, server_default=func.now())

    __table_args__ = (Index("ix_money_row_baseline_org", "org_id"),)
