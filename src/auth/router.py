"""
ALGO V1 - Auth Router
REST API: org application, login, invitations, students, diagnostics, groups
"""

from contextlib import contextmanager
import hashlib
import json

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request, status, Query, UploadFile, File
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from typing import Literal, Optional
import logging
from datetime import date, datetime, timezone
from uuid import UUID

from .service import (
    AuthService,
    DiagnosticNotFound,
    MembershipConflict,
    hash_token,
    verify_access_token,
)
from .attendance_access import is_org_manager
from .models import DiagnosticInvite, Group
from .student_archive import (
    ArchiveError,
    ArchiveStudentRequest,
    ArchiveStudentResponse,
    RestoreStudentRequest,
    RestoreStudentResponse,
    StudentArchiveService,
    StudentNotFound,
    actor_role_for_audit,
)
from .membership_periods import naive_utc
from . import business_clock as bc, import_limits, import_ops, import_service, money_effects, xlsx_style
from .ops_router import router as ops_router
from .days_off_router import router as days_off_router
from .lessons_start_router import router as lessons_start_router
from .pay_from_router import router as pay_from_router
from .centre_policy_router import router as centre_policy_router
from .closed_period_router import router as closed_period_router
from .lesson_return_router import router as lesson_return_router
from .ops_rules import ERROR_CATALOGUE, GroupArchivedForEnrolment, OpsError, forbidden
from .ops_schemas import (
    AcceptInviteRequestB,
    CreateLessonRequestB,
    CreateOneOffLessonRequestB,
    GroupAttendanceResponseB,
    GroupResponseB,
    ImportCommitResponseB,
    ImportDecisions,
    ImportLimitsResponse,
    ImportPreviewResponseB,
    InvitationOut,
    InvitationSentOut,
    InviteInfoOut,
    InviteMemberRequestB,
    MemberOut,
    OpenAttendanceActionResponseB,
    OrgStatsOut,
    ReconcileCancelOut,
    ReconcileOut,
    RemoveMemberOut,
    SaveAttendanceOut,
    ReconcileRequestB,
    SaveAttendanceRequestB,
    ReviseRecurringLessonRequestB,
    EndRecurringLessonResponseB,
    ScheduleLessonRevisedB,
    SeriesRevisionsOut,
    ScheduleLessonResponseB,
    ScheduleOccurrenceCreatedB,
    ScheduleOccurrenceResponseB,
    StartAttendanceOut,
    StudentResponseB,
    TeacherDashboardSummaryResponseB,
)
from src.api.rate_limit import client_bucket, client_ip, enforce_rate_limit, hit_window, peek_window, rate_limit
from src.core.config import get_settings
from src.core.exceptions import InvalidCredentialsError
from . import login_throttle
from .user_sessions import SessionClient
from .platform_http import no_store
from .cookies import (
    AUTH_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    clear_legacy_cookies,
    set_auth_cookies,
)
from .dependencies import security
from .platform_errors import PlatformError
from .schemas import (
    OrgApplicationRequest,
    LoginRequest,
    SessionResponse,
    ChangePasswordRequest,
    UpdateProfileRequest,
    StudentCreateRequest,
    StudentUpdateRequest,
    DiagnosticCreateRequest,
    DiagnosticQuickRequest,
    DiagnosticInviteResponse,
    GroupCreateRequest,
    GroupUpdateRequest,
    AddStudentToGroupRequest,
    BulkAddStudentsRequest,
    OrgUpdateRequest,
    AuthResponse,
    TokenPair,
    UserResponse,
    OrgResponse,
    MessageResponse,
    OrgApplicationPendingResponse,
    UpdateLessonRequest,
    EndRecurringLessonRequest,
    RecurringLessonEndImpactResponse,
    StartAttendanceRequest,
    ReconcileMissedLessonRequest,
)
from .dependencies import (
    get_current_active_user_payload,
    require_org_owner,
    require_org_admin,
    require_org_teacher,
    require_org_member,
    ensure_payments_access,
    has_payments_access,
    money_rights_flag,
)

from sqlalchemy.exc import IntegrityError, OperationalError

from .attendance_excuses import ExcusePauseRefused, ExcuseReasonRequired
from .payments_service import CONCURRENT_EDIT_MESSAGE, ConcurrentEdit, PaymentError, is_deadlock
from src.core.database import get_db
from src.api.internal_router import has_valid_internal_token, require_internal_service_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# /auth/refresh limits: per client address (generous) and per refresh token (tight).
REFRESH_IP_LIMIT = "120/minute"
REFRESH_TOKEN_LIMIT = "10/minute"

# Endpoints that check an invite code / activation token (a secret) but have no password to throttle:
# a modest limit per client address, so the code space cannot be probed at wire speed. Each endpoint counts
# in a bucket of its own: a school behind one NAT where ~15 teachers open the invite page and accept the
# invitation within one minute must not run into the limit that the other endpoints also spend.
SECRET_LOOKUP_IP_LIMIT = "60/minute"
INVITE_INFO_RATE_ENDPOINT = "auth-invite-info"
INVITE_ACCEPT_RATE_ENDPOINT = "auth-invite-accept"

# A diagnostic invite code (8 characters, 31-letter alphabet) is looked up by the student's browser without a login, and the
# answer carries the student's name: the code space must not be probed. What a guess costs is a FAILED lookup, so those are
# budgeted per client address; a valid lookup is not counted (a class behind one school NAT opens ~30 codes in a minute).
# Calls without X-Real-IP are not a browser: diagnostic-service asks server to server, from our own address, and throttles its
# own public entries per student address.
DIAGNOSTIC_CODE_FAIL_LIMITS = ((100, 60), (600, 3600))  # (failed lookups, window in seconds) per client address
DIAGNOSTIC_CODE_RATE_ENDPOINT = "auth-diagnostic-code-fail"

# ----------- cookie helpers: the policy itself is in cookies.py ----------- #


def _auth_response_with_cookies(auth: AuthResponse) -> JSONResponse:
    """The tokens go into the httpOnly cookies ONLY (K2-1, A2); the body is ``{user, org}`` - no token of any kind. The cookies live as long
    as the mode of the session says (``tokens.remember``: 14 days, or until the browser closes)."""
    body = SessionResponse(user=auth.user, org=auth.org).model_dump(mode="json")
    resp = JSONResponse(content=body)
    set_auth_cookies(resp, auth.tokens.access_token, auth.tokens.refresh_token, auth.tokens.remember)
    clear_legacy_cookies(resp)  # a sign-in also removes the cookies of before K2-1 (old names, old path)
    return resp


def _token_response_with_cookies(tokens: TokenPair) -> JSONResponse:
    """A refresh: new cookies (same mode as the session), a body without tokens."""
    resp = JSONResponse(content=MessageResponse(message="Сессия обновлена").model_dump())
    set_auth_cookies(resp, tokens.access_token, tokens.refresh_token, tokens.remember)
    return resp


def _session_client(request: Optional[Request]) -> Optional[SessionClient]:
    """Where a sign-in / refresh came from, for the session row: the TRUSTED client address (the same helper the
    login throttle counts with: X-Real-IP set by nginx, never a header the client chose) and the user agent."""
    if request is None:
        return None
    ip = client_ip(request)
    return SessionClient(ip=None if ip == "unknown" else ip, user_agent=request.headers.get("user-agent"))


def _svc(db: Session, request: Optional[Request] = None) -> AuthService:
    """The service; pass the HTTP request on every route that creates or rotates a session. The refresh cookie of the request is what the
    browser held BEFORE a sign-in: the sign-in ends that session (A3)."""
    return AuthService(db, _session_client(request), previous_refresh=request.cookies.get(REFRESH_COOKIE_NAME) if request else None)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  PUBLIC ENDPOINTS (без JWT)                                              ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


APPLY_PER_IP = 5      # LD-01: registrations of a centre per hour from one address (IPv6: per /64) ...
APPLY_PER_EMAIL = 3   # ... and per e-mail address (a typo-ridden retry is fine, a flood is not)
APPLY_WINDOW = 3600


def _throttle_apply(http_request: Request, email: str) -> None:
    """429 with Retry-After once the address or the e-mail has spent its hourly budget of ``POST /auth/apply`` (counted before any work is done)."""
    digest = hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()[:32]  # no e-mail in a Redis key
    for key, limit in ((f"rl:auth_apply_ip:{client_bucket(http_request)}", APPLY_PER_IP), (f"rl:auth_apply_email:{digest}", APPLY_PER_EMAIL)):
        count, left = hit_window(key, APPLY_WINDOW)
        if count > limit:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Слишком много заявок на регистрацию. Повторите попытку позже или напишите в поддержку.",
                headers={"Retry-After": str(left)},
            )


def _registration_closed() -> None:
    """Self-registration is closed (a dependency: the answer does not depend on the body)."""
    if get_settings().self_registration_closed:
        raise PlatformError(410, "Регистрация по приглашению — оставьте заявку на демо", "registration_closed")


@router.post(
    "/apply", response_model=OrgApplicationPendingResponse, status_code=201, dependencies=[Depends(_registration_closed)]
)
def apply_organization(
    request: OrgApplicationRequest,
    http_request: Request,
    db: Session = Depends(get_db),
):
    """
    Регистрация организации + владелец.
    По умолчанию (auto_approve_organizations=True) организация активируется
    сразу — владелец может войти со своим email/паролем через /login. Токены
    здесь не выдаются (это не логин), только подтверждение регистрации.
    Ручной режим одобрения (approve_organization / approve_org.sh) остаётся
    рабочим — если флаг выключить, поведение вернётся к статусу pending.

    С консолью (пакет «Консоль-1») самостоятельная регистрация закрыта: 410, доступ — по заявке на демо.
    ``SELF_REGISTRATION_CLOSED=false`` возвращает прежнее поведение.
    """
    _throttle_apply(http_request, request.email)
    try:
        result = _svc(db).apply_organization(request)
        return JSONResponse(content=result.model_dump(mode="json"), status_code=201)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    except IntegrityError:
        # SV-26: two registrations of one e-mail at once both pass the pre-check; the unique index refuses the second one
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь с таким email уже существует")


@router.post("/login", response_model=SessionResponse)
def login(
    request: LoginRequest,
    bucket: str = Depends(login_throttle.enforce_login_ip_limits),
    db: Session = Depends(get_db),
    raw_request: Request = None,
):
    """Вход в систему — токены уходят в httpOnly-куки (в теле только user + org). ``remember_me`` - «Запомнить меня»: куки на 14 дней и сессия
    скользит 14 дней; без него куки без срока (до закрытия браузера) и сессия не дольше 12 часов от входа.

    Неизвестный email, отключённый аккаунт и неверный пароль дают один и тот же ответ (401, «Неверная почта
    или пароль») за одно и то же время.

    Защита от подбора пароля (login_throttle.py): лимит попыток на адрес клиента (30/мин, 300/час); пауза на
    пару «аккаунт + адрес» после 5 неудач подряд (1, 2, 4, 8, до 15 мин); пауза на весь аккаунт после 20
    неудач за 15 мин с любых адресов (адреса, с которых владелец уже входил за последние 30 дней, под эту
    паузу не попадают). Ответ 429 + Retry-After выдаётся до поиска пользователя и проверки пароля."""
    attempt = login_throttle.begin(login_throttle.SCOPE_LOGIN, request.email, bucket)
    try:
        result = _svc(db, raw_request).login(request)
    except (InvalidCredentialsError, ValueError) as e:
        attempt.failed()  # unknown, inactive and wrong-password accounts are all counted the same way
        if isinstance(e, ValueError):  # never echo a library message: the one standard refusal
            raise InvalidCredentialsError() from None
        raise
    except Exception:  # database down, a bug: says nothing about the password, so not counted
        attempt.aborted()
        raise
    attempt.succeeded()
    return _auth_response_with_cookies(result)


@router.post("/refresh", response_model=MessageResponse)
def refresh_tokens(
    raw_request: Request = None,
    db: Session = Depends(get_db),
    _rl=Depends(rate_limit(REFRESH_IP_LIMIT)),
):
    """Обновление пары токенов.
    Берёт refresh_token ТОЛЬКО из httpOnly cookie (K2-1, A2: ни в теле запроса, ни в теле ответа токенов нет).

    Two limits: a generous one per client address (a school behind one NAT returns at 08:00 and
    every browser refreshes at once) and a tight one per refresh token (a client that hammers
    the same token is broken or hostile)."""
    rt = raw_request.cookies.get(REFRESH_COOKIE_NAME) if raw_request else None
    if not rt:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "refresh_token required")
    enforce_rate_limit(hash_token(rt), REFRESH_TOKEN_LIMIT, endpoint="auth-refresh-token")
    try:
        tokens = _svc(db, raw_request).refresh_tokens(rt)
        return _token_response_with_cookies(tokens)
    except ValueError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e))


@router.get(
    "/invite/{code}",
    response_model=InviteInfoOut,
    dependencies=[Depends(rate_limit(SECRET_LOOKUP_IP_LIMIT, endpoint=INVITE_INFO_RATE_ENDPOINT)), Depends(no_store)],
)
def get_invite_info(code: str, db: Session = Depends(get_db)):
    """Публичная информация о приглашении (центр + роль + МАСКА почты ``a***@x.uz``) — для экрана принятия. Заменённое/отозванное — 410 ``link_revoked``."""
    try:
        return _svc(db).get_invitation_info(code)
    except ValueError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))


@router.post(
    "/invite/accept",
    response_model=SessionResponse,
    status_code=201,
    dependencies=[Depends(rate_limit(SECRET_LOOKUP_IP_LIMIT, endpoint=INVITE_ACCEPT_RATE_ENDPOINT))],
)
def accept_invite(request: AcceptInviteRequestB, db: Session = Depends(get_db), raw_request: Request = None):
    """Принять приглашение в организацию — создаёт аккаунт; ссылка пришла письмом, поэтому почта считается подтверждённой. Вход — без «Запомнить меня»."""
    try:
        result = _svc(db, raw_request).accept_invitation(request)
        resp = _auth_response_with_cookies(result)
        resp.status_code = 201
        return resp
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  ADMIN APPROVAL                                                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  DIAGNOSTIC — PUBLIC (ученик без JWT переходит по QR/ссылке)             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


def _diagnostic_code_budget_key(window: int, bucket: str) -> str:
    return f"rl:{DIAGNOSTIC_CODE_RATE_ENDPOINT}:{window}:{bucket}"


def _guard_diagnostic_code_lookup(request: Request) -> Optional[str]:
    """429 + Retry-After when this browser address has spent its failed-lookup budget; else its bucket (None = not a browser).

    Every window is read and the refusal carries the LONGEST wait among the spent ones.
    """
    if not request.headers.get("x-real-ip"):
        return None
    bucket = client_bucket(request)
    spent = []
    for limit, window in DIAGNOSTIC_CODE_FAIL_LIMITS:
        failures, left = peek_window(_diagnostic_code_budget_key(window, bucket))
        if failures >= limit:
            spent.append(left)
    if spent:
        left = max(spent)
        wait = f"{-(-left // 60)} мин" if left > 90 else "минуту"
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Слишком много попыток. Подождите {wait} и попробуйте снова.",
            headers={"Retry-After": str(left)},
        )
    return bucket


def _count_diagnostic_code_miss(bucket: Optional[str]) -> None:
    if bucket is None:
        return
    for _, window in DIAGNOSTIC_CODE_FAIL_LIMITS:
        hit_window(_diagnostic_code_budget_key(window, bucket), window)


def _diagnostic_invite_exists(db: Session, code: str) -> bool:
    """Whether an invite with this code exists in ANY state (pending, started, completed, expired, cancelled)."""
    return db.query(DiagnosticInvite.id).filter(DiagnosticInvite.code == code).first() is not None


_DIAGNOSTIC_INTERNAL_FIELDS = frozenset({"id", "org_id"})   # not in the open answer of the code lookup (a valid X-Internal-Service-Token gets the whole answer)


@router.get("/diagnostic/{code}")
def get_diagnostic_info(code: str, request: Request, db: Session = Depends(get_db)):
    """
    Получить информацию о диагностике по коду (публичный).
    Ученик открывает QR → видит своё имя → подтверждает.
    Неудачные поиски считаются на адрес клиента (перебор кода): 100 в минуту и 600 в час, затем 429.
    """
    bucket = _guard_diagnostic_code_lookup(request)
    # Why an invite was cancelled (the student was archived) is for diagnostic-service only: a valid internal token.
    internal = has_valid_internal_token(request.headers.get("x-internal-service-token"))
    info = _svc(db).get_diagnostic_by_code(code, include_cancel_details=internal)
    if not info:
        _count_diagnostic_code_miss(bucket)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Диагностика не найдена")
    if not internal:
        # READY-1 (A1): the internal ids of the invite and of the centre are for diagnostic-service only; the screen needs ``student_id`` (createSession), the name, the class and the status
        info = {k: v for k, v in info.items() if k not in _DIAGNOSTIC_INTERNAL_FIELDS}
    return info


@router.post("/diagnostic/{code}/confirm")
def confirm_diagnostic(code: str, request: Request, db: Session = Depends(get_db)):
    """Подтверждение по коду — переход pending → confirmed. Код сам по себе
    уникально определяет ученика, ввод имени не требуется."""
    bucket = _guard_diagnostic_code_lookup(request)
    try:
        done = _svc(db).confirm_diagnostic(code)
        if not has_valid_internal_token(request.headers.get("x-internal-service-token")):
            done = {k: v for k, v in done.items() if k not in _DIAGNOSTIC_INTERNAL_FIELDS}    # READY-1 (A-3): the open answer has no internal ids, as the lookup above
        return done
    except ValueError as e:
        # Only a code that exists nowhere is a guess. The service answers «не найдена или уже начата» for a code that is
        # started / completed / expired too (a cancelled one has a text of its own) - those are states a legitimate student can meet, and are not counted.
        if bucket is not None and isinstance(e, DiagnosticNotFound) and not _diagnostic_invite_exists(db, code):          # UZ-P0 С5: a guess is a code that exists nowhere (any ValueError of the confirmation of an existing code is a state a student can meet); the words of the refusal decide nothing
            _count_diagnostic_code_miss(bucket)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.get("/public/groups/{group_id}/verify-student")
def verify_group_student(
    group_id: str,
    q: Optional[str] = Query(default=None),
    student_id: Optional[str] = Query(default=None),
    student_name: Optional[str] = Query(default=None),
    as_of: Optional[str] = Query(default=None, description="Naive UTC ISO instant: enrolled at that moment (O17)"),
    _: None = Depends(require_internal_service_token),
    db: Session = Depends(get_db),
):
    """Внутренняя проверка принадлежности ученика к группе для exam-service.

    Маршрут сохранён для совместимости с уже развёрнутым exam-service, но
    больше не является публичным: UUID группы и ФИО нельзя использовать как
    способ перечисления учеников.
    """
    instant = None
    if as_of:
        try:
            instant = datetime.fromisoformat(as_of)
        except ValueError as exc:
            raise HTTPException(422, "as_of должен быть моментом в формате ISO") from exc
        if instant.tzinfo is not None:  # an aware instant is converted to naive UTC
            instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
    return _svc(db).verify_group_student(
        group_id=group_id,
        query=q,
        student_id=student_id,
        student_name=student_name,
        as_of=instant,
    )



# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  PROFILE — для аутентифицированных пользователей                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


def _with_payments_access(profile: UserResponse, payload: dict, db: Session) -> UserResponse:
    """The profile says whether the user may see money, so the client does not have to probe /org/payments/summary
    (a 403 per page load for an administrator without the right).  The same rule as every payments endpoint, from the
    fresh membership of the token's organisation; no organisation (a student, a platform account) means no."""
    who = {"org_id": payload.get("org_id"), "org_role": payload.get("org_role")}
    profile.payments_access = has_payments_access(who, db)
    return profile


@router.get("/me", response_model=UserResponse)
def get_profile(
    payload: dict = Depends(get_current_active_user_payload), db: Session = Depends(get_db)
):
    """Профиль текущего пользователя"""
    svc = _svc(db)
    user = svc.get_user_by_id(payload["sub"])
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    return _with_payments_access(svc._build_user_response(user), payload, db)


@router.put("/me", response_model=UserResponse)
def update_profile(
    request: UpdateProfileRequest,
    payload: dict = Depends(get_current_active_user_payload),
    db: Session = Depends(get_db),
):
    """Обновить профиль"""
    try:
        svc = _svc(db)
        user = svc.update_profile(
            payload["sub"], **request.model_dump(exclude_none=True)
        )
        return _with_payments_access(svc._build_user_response(user), payload, db)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/change-password", response_model=MessageResponse)
def change_password(
    request: ChangePasswordRequest,
    raw_request: Request,
    background: BackgroundTasks,
    payload: dict = Depends(get_current_active_user_payload),
    db: Session = Depends(get_db),
):
    """Сменить пароль. Текущий пароль проверяется, поэтому подбор ограничен как при входе:
    те же паузы, что и при входе: на пару «пользователь + адрес» после 5 неверных попыток подряд и на
    пользователя после 20 с любых адресов (429 + Retry-After)."""
    attempt = login_throttle.begin(
        login_throttle.SCOPE_CHANGE_PASSWORD, str(payload["sub"]), client_bucket(raw_request)
    )
    try:
        sid = UUID(str(payload.get("sid"))) if payload.get("sid") else None
    except ValueError:
        sid = None
    try:
        _svc(db).change_password(
            payload["sub"], request.old_password, request.new_password, keep_session_id=sid
        )
    except ValueError as e:
        attempt.failed()
        raise HTTPException(400, str(e))
    except Exception:
        attempt.aborted()
        raise
    attempt.succeeded()
    resp = JSONResponse(content=MessageResponse(message="Пароль успешно изменён").model_dump())
    try:
        changed = _svc(db).get_user_by_id(payload["sub"])
        if changed is not None:  # «Пароль изменён» goes to his mailbox in the background (K2-2, L9)
            background.add_task(
                _send_password_changed_letter, changed.email, " ".join(x for x in (changed.first_name, changed.patronymic) if x) or changed.first_name, changed.language
            )
            resp.background = background
    except Exception as exc:  # noqa: BLE001 - the password IS changed; the notice must never break the answer
        logger.error("password changed: the letter was not queued %s", type(exc).__name__)
    # K2-1 M1: the other devices were signed out, THIS one stays: its cookies are renewed with the same mode (remember or not)
    refresh = raw_request.cookies.get(REFRESH_COOKIE_NAME)
    if refresh and sid is not None:
        try:
            tokens = _svc(db, raw_request).refresh_tokens(refresh)
            set_auth_cookies(resp, tokens.access_token, tokens.refresh_token, tokens.remember)
        except (ValueError, HTTPException):  # the session itself is fine (checked above); the old cookies keep working
            pass
    return resp


def _send_password_changed_letter(to: str, greeting: str, lang: str) -> None:
    from src.mail import letters

    try:
        letters.send_password_changed(to, greeting=greeting, changed_at=datetime.now(timezone.utc), lang=lang)
    except Exception as exc:  # noqa: BLE001 - the password is changed; a letter that did not go is only logged
        logger.error("password changed: the letter failed %s", type(exc).__name__)


def _access_subject(
    request: Request, credentials: Optional[HTTPAuthorizationCredentials]
) -> tuple:
    """(user id, session id ``sid``) a VALID access token (cookie or Bearer header) belongs to, else (None, None)."""
    for token in (request.cookies.get(AUTH_COOKIE_NAME), credentials.credentials if credentials else None):
        payload = verify_access_token(token) if token else None
        if payload and payload.get("sub"):
            return str(payload["sub"]), (str(payload["sid"]) if payload.get("sid") else None)
    return None, None


LOGOUT_BODY_MAX_BYTES = 4096  # a refresh token is ~250 bytes; the body of an unauthenticated route stays tiny


async def _refresh_token_in_body(request: Request) -> Optional[str]:
    """The ``refresh_token`` of a JSON body, as /auth/refresh accepts it, or None.

    The route is open to anybody, so the body is read only when it is
    declared JSON and is at most ``LOGOUT_BODY_MAX_BYTES`` long (the Content-Length header AND the bytes actually
    received, so a chunked or lying request is cut at the limit). Anything else - another content type, a big body,
    not JSON, a list, deep nesting that exhausts the parser's recursion - just means "no token" and NEVER raises:
    logout has never answered 422 or 500 for its body.
    """
    try:
        media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type != "application/json" and not media_type.endswith("+json"):
            return None
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.strip().isdigit() or int(declared) > LOGOUT_BODY_MAX_BYTES):
            return None
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > LOGOUT_BODY_MAX_BYTES:
                return None
        data = json.loads(raw) if raw else None
        token = data.get("refresh_token") if isinstance(data, dict) else None
        return token if isinstance(token, str) and token.strip() else None
    except Exception:  # noqa: BLE001 - not JSON / not UTF-8 / RecursionError / a dropped connection: no token
        return None


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    body_refresh: Optional[str] = Depends(_refresh_token_in_body),
    db: Session = Depends(get_db),
):
    """Revoke the server refresh token and clear both browser cookies.

    - Started by another site (Sec-Fetch-Site: cross-site or a foreign Origin): 403 from ``OriginGuardMiddleware`` (AD-2), no cookie
      is touched - no site may sign a visitor out.
    - No credential at all (no auth cookie, no Bearer header): nothing to clear, so 200 WITHOUT any
      Set-Cookie.
    - Otherwise both cookies are ALWAYS cleared, also when the access token inside the (30-day)
      cookie has expired. The session of THIS device (the user may be signed in on others) is revoked
      server-side when the refresh token is a live token of that session or was superseded at most 60 s
      ago (the browser just raced a refresh); an older superseded token, or any other cookie, is just
      removed from the browser. The refresh token is the cookie or, as in /auth/refresh, ``refresh_token``
      in a small (<= 4 KB) JSON body (the cookie wins when both are present). A request with an access token only
      revokes the session that token names (``sid``, K2-1 A5): the token stops working at once.
    """
    refresh = request.cookies.get(REFRESH_COOKIE_NAME) or body_refresh
    has_credential = bool(
        request.cookies.get(AUTH_COOKIE_NAME) or refresh or (credentials and credentials.credentials)
    )
    resp = JSONResponse(content=MessageResponse(message="Вы вышли из системы").model_dump())
    if not has_credential:
        return resp

    svc = _svc(db)
    if refresh:
        # The refresh token (the cookie, else the JSON body) names this device's session: exactly that one is
        # revoked, by a live token or one superseded at most 60 s ago; an older or unknown token revokes nothing.
        # The user's other devices stay signed in (#101).
        svc.logout_by_refresh_token(refresh)
    else:
        user_id, session_id = _access_subject(request, credentials)
        if user_id:
            svc.logout(user_id, session_id)  # the session the access token names (if it names one) is revoked
    return clear_auth_cookies(resp)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  ORGANIZATION — управление орг. (owner/admin)                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.get("/org", response_model=OrgResponse)
def get_organization(
    user: dict = Depends(require_org_member), db: Session = Depends(get_db)
):
    """Получить данные организации"""
    try:
        return _svc(db).get_organization(user["org_id"])
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/org/stats", response_model=OrgStatsOut)
def get_org_stats(
    user: dict = Depends(require_org_admin), db: Session = Depends(get_db)
):
    """Сводная статистика всей организации для owner/admin dashboard."""
    return _svc(db).get_org_stats(user["org_id"])


@router.get("/org/groups-overview")
def get_org_groups_overview(
    user: dict = Depends(require_org_admin), db: Session = Depends(get_db)
):
    """Группы с средним θ (последний результат каждого активного ученика) для дашборда owner/admin."""
    return _svc(db).get_org_groups_overview(user["org_id"])


@router.put("/org", response_model=OrgResponse)
def update_organization(
    request: OrgUpdateRequest,
    user: dict = Depends(require_org_owner),
    db: Session = Depends(get_db),
):
    """Обновить данные организации (только owner)"""
    try:
        data = request.model_dump(exclude_none=True)
        return _svc(db).update_organization(user["org_id"], **data)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  INVITATIONS — приглашения сотрудников                                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.post("/org/invitations", response_model=InvitationSentOut)
def create_invitation(
    request: InviteMemberRequestB,
    background: BackgroundTasks,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Создать приглашение (owner/admin → admin/teacher): ссылка уходит ПИСЬМОМ на почту приглашённого, в фоне (ответ не ждёт SMTP). Ответ — без кода и без ссылки:
    ``{id, email, expires_at, mail_status}`` (the whole address: the centre typed it and must see a typo); исход письма — ``mail_status`` в списке приглашений.
    The limits of letters live in ``Invites._throttle``."""
    try:
        return _svc(db).create_invitation(user["org_id"], user["user_id"], request, creator_role=user.get("org_role"), background=background)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/org/invitations/{invite_id}/resend", response_model=InvitationSentOut)
def resend_invitation(
    invite_id: str,
    background: BackgroundTasks,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """«Отправить ещё раз»: новая ссылка письмом, прежняя перестаёт работать (410 ``link_revoked``)."""
    try:
        invite_uuid = UUID(str(invite_id))
    except ValueError:
        raise HTTPException(404, "Приглашение не найдено")
    try:
        return _svc(db).resend_invitation(
            user["org_id"], invite_uuid, user["user_id"], creator_role=user.get("org_role"), background=background
        )
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/org/invitations", response_model=list[InvitationOut])
def list_invitations(
    user: dict = Depends(require_org_admin), db: Session = Depends(get_db)
):
    """Список приглашений организации"""
    return _svc(db).list_invitations(user["org_id"])


@router.delete("/org/invitations/{invite_id}", response_model=MessageResponse)
def revoke_invitation(
    invite_id: str,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Отозвать приглашение"""
    try:
        _svc(db).revoke_invitation(user["org_id"], invite_id)
        return MessageResponse(message="Приглашение отозвано")
    except ValueError as e:
        raise HTTPException(400, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  MEMBERS — сотрудники организации                                        ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.get("/org/members", response_model=list[MemberOut])
def list_members(
    member_status: Literal["active", "removed", "all"] = Query("active", alias="status"),
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Список сотрудников организации (по умолчанию — действующие; ``removed`` — бывшие, ``all`` — все)"""
    return _svc(db).list_org_members(user["org_id"], member_status)


@router.put("/org/members/{member_id}/role")
def update_member_role(
    member_id: str,
    role: str = Query(..., description="New role: admin or teacher"),
    user: dict = Depends(require_org_owner),
    db: Session = Depends(get_db),
):
    """Изменить роль сотрудника (только owner)"""
    try:
        return _svc(db).update_member_role(user["org_id"], member_id, role, actor_id=user["user_id"])
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/org/members/{member_id}", response_model=RemoveMemberOut)
def remove_member(
    member_id: str,
    user: dict = Depends(require_org_owner),
    db: Session = Depends(get_db),
):
    """Удалить сотрудника (только owner)"""
    try:
        return _svc(db).remove_member(user["org_id"], member_id, actor_id=user["user_id"])
    except ValueError as e:
        raise HTTPException(400, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  STUDENTS — ученики (без логина)                                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.post("/org/students", response_model=StudentResponseB, status_code=201)
def create_student(
    request: StudentCreateRequest,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Добавить ученика (O12: только owner/admin - зачисление запускает начисления, решает администратор)"""
    if not is_org_manager(user):
        raise OpsError(403, "STAFF_ROLE_REQUIRED", "Добавлять учеников может администратор центра")
    return _svc(db).create_student(user["org_id"], request, created_by=user["user_id"])


@router.get("/org/students")
def list_students(
    class_level: Optional[int] = None,
    group_id: Optional[str] = None,
    has_group: Optional[bool] = Query(None),
    student_status: Optional[str] = Query(None, alias="status"),
    exclude_status: Optional[str] = Query(None),
    has_primary_group: Optional[bool] = Query(None),
    search: Optional[str] = None,
    teacher_id: Optional[UUID] = Query(None, description="Ученики активных групп этого учителя (без повторов)"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_meta: bool = Query(False),
    user: dict = Depends(require_org_teacher),
    db: Session = Depends(get_db),
):
    """Список учеников организации.

    По умолчанию — массив (прежний контракт). С ``include_meta=true`` —
    ``{items, total, limit, offset}``, где ``total`` — точное число учеников
    в выборке (для постраничной навигации).
    """
    items, total = _svc(db).list_students_page(
        user["org_id"],
        class_level=class_level,
        group_id=group_id,
        has_group=has_group,
        status=student_status,
        exclude_status=exclude_status,
        search=search,
        limit=limit,
        offset=offset,
        has_primary_group=has_primary_group,
        actor_id=user["user_id"],
        is_org_admin=is_org_manager(user),
        teacher_id=str(teacher_id) if teacher_id else None,
    )
    if include_meta:
        return {"items": items, "total": total, "limit": limit, "offset": offset}
    return items


@router.get("/org/students/{student_id}", response_model=StudentResponseB)
def get_student(
    student_id: str,
    user: dict = Depends(require_org_teacher),
    db: Session = Depends(get_db),
):
    """Данные одного ученика"""
    try:
        return _svc(db).get_student(
            user["org_id"],
            student_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/org/students/{student_id}/profile")
def get_student_profile(
    student_id: str,
    user: dict = Depends(require_org_teacher),
    db: Session = Depends(get_db),
):
    """Полный профиль ученика (группа, история диагностик, результаты)"""
    try:
        return _svc(db).get_student_profile(
            user["org_id"],
            student_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:  # e.g. the display-id prefix could not be claimed under contention: try again
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


@router.get("/org/students/{student_id}/attendance")
def get_student_attendance_summary(
    student_id: str,
    month: Optional[str] = Query(None, description="Месяц YYYY-MM"),
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Месячная посещаемость ученика по всем группам, включая прошлые."""
    try:
        svc = _svc(db)
        from .lesson_substitutions import annotate_student_attendance  # LOGIC-B2: teacher of the lesson + notices of cancelled / moved lessons

        return annotate_student_attendance(svc, user["org_id"], student_id, svc.get_student_attendance_summary(user["org_id"], student_id, month=month))
    except ValueError as e:
        raise HTTPException(404 if isinstance(e, StudentNotFound) else 400, str(e))          # UZ-P0 С5: the class of the refusal, not its words


@router.put("/org/students/{student_id}", response_model=StudentResponseB)
def update_student(
    student_id: str,
    request: StudentUpdateRequest,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Обновить ученика"""
    try:
        return _svc(db).update_student(user["org_id"], student_id, request, actor_id=user["user_id"], actor_role=user.get("org_role"))
    except ArchiveError as e:  # the status goes through «В архив» / «Вернуть из архива» (422)
        raise HTTPException(e.http_status, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:  # e.g. the display-id prefix could not be claimed under contention: try again
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


@router.post("/org/students/{student_id}/archive", response_model=ArchiveStudentResponse)
def archive_student(
    student_id: str,
    request: Optional[ArchiveStudentRequest] = None,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Ученик ушёл из центра: в архив. Закрывает все членства, пишет журнал групп; ничего не удаляет."""
    try:
        return StudentArchiveService(db).archive(
            user["org_id"],
            student_id,
            actor_id=user["user_id"],
            actor_role=actor_role_for_audit(user),
            reason=request.reason if request else None,
            settle=request.settle if request else None, money=has_payments_access(user, db),
        )
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)
    except ArchiveError as e:
        raise HTTPException(e.http_status, e.detail)
    except PaymentError as e:  # LOGIC-A: a settlement refused (BALANCE_CHANGED, 403, 422)
        raise HTTPException(e.status_code, e.detail)


@router.post("/org/students/{student_id}/restore", response_model=RestoreStudentResponse)
def restore_student(
    student_id: str,
    request: Optional[RestoreStudentRequest] = None,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Вернуть из архива: статус и выбранные группы (заполненные или архивные идут в ``skipped``)."""
    try:
        return StudentArchiveService(db).restore(
            user["org_id"],
            student_id,
            actor_id=user["user_id"],
            actor_role=actor_role_for_audit(user),
            group_ids=request.group_ids if request else None,
        )
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)
    except ArchiveError as e:
        raise HTTPException(e.http_status, e.detail)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  DIAGNOSTICS — создание тестирований                                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.post(
    "/org/diagnostics", response_model=DiagnosticInviteResponse, status_code=201
)
def create_diagnostic(
    request: DiagnosticCreateRequest,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Создать диагностику для существующего ученика — возвращает код/QR.

    Ученику в архиве ссылку не выдаём: 409 (ArchiveConflict), пока его не вернут из архива."""
    try:
        return _svc(db).create_diagnostic_invite(
            user["org_id"], user["user_id"], request
        )
    except ArchiveError as e:
        raise HTTPException(e.http_status, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post(
    "/org/diagnostics/quick", response_model=DiagnosticInviteResponse, status_code=201
)
def create_quick_diagnostic(
    request: DiagnosticQuickRequest,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Быстро: создать ученика + диагностику за один запрос"""
    try:
        return _svc(db).create_quick_diagnostic(
            user["org_id"], user["user_id"], request
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/org/diagnostics")
def list_diagnostics(
    diagnostic_status: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    include_meta: bool = Query(False),
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Список диагностик организации с безопасной опциональной пагинацией."""
    items, total = _svc(db).list_diagnostic_invites(
        user["org_id"],
        status=diagnostic_status,
        limit=limit,
        offset=offset,
    )
    if include_meta:
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    # Preserve the original list contract for existing callers.
    return items


@router.get("/org/diagnostics/{diagnostic_id}")
def get_diagnostic(
    diagnostic_id: str,
    user: dict = Depends(require_org_teacher),
    db: Session = Depends(get_db),
):
    """One diagnostic report entry, scoped to the staff member's students."""
    try:
        return _svc(db).get_diagnostic_invite(
            user["org_id"],
            diagnostic_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.post("/org/diagnostics/{diagnostic_id}/acknowledge-report")
def acknowledge_diagnostic_report(
    diagnostic_id: str,
    user: dict = Depends(require_org_teacher),
    db: Session = Depends(get_db),
):
    """Mark an initial report as reviewed by the teacher of the current group."""
    try:
        return _svc(db).acknowledge_initial_diagnostic_report(
            user["org_id"],
            diagnostic_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  GROUPS — группы                                                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝


@router.post("/org/groups", response_model=GroupResponseB, status_code=201)
def create_group(
    request: GroupCreateRequest,
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Создать группу в рамках полномочий текущего сотрудника.

    Money-1 B2: ``price`` — цена группы «с самого начала» (первая цена); только владелец / администратор с доступом к деньгам, иначе 403 ``MONEY_RIGHT_REQUIRED`` и ничего не записано
    (LESSONS 99: поле, которое задаёт начисление, — деньги)."""
    if request.price is not None and not money_right:
        raise forbidden("MONEY_RIGHT_REQUIRED", "Цену группы задаёт владелец или администратор с доступом к деньгам")
    if request.lesson_type != "group" and not money_right and is_org_manager(user):          # ALGO-96: the kind of lessons sets the rate of the teacher - the same refusal as the change of it (``update_group``); a teacher keeps his own refusal in the service
        raise forbidden("MONEY_RIGHT_REQUIRED", "Тип занятий группы задаёт ставку преподавателя: его меняет владелец или администратор с доступом к деньгам")
    try:
        return _svc(db).create_group(
            user["org_id"],
            request,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
            actor_role=user["org_role"],
        )
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.get("/org/groups", response_model=list[GroupResponseB])
def list_groups(
    teacher_id: Optional[str] = None,
    class_level: Optional[int] = None,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Список групп организации (для денежных ролей — с ``price_current``, цена группы на сегодня)"""
    groups = _svc(db).list_groups(
        user["org_id"],
        teacher_id=teacher_id,
        class_level=class_level,
        actor_id=user["user_id"],
        is_org_admin=is_org_manager(user),
    )
    if groups and has_payments_access(user, db):
        # The money roles get ``price_current`` on every group.  The price is NOT a field of ``GroupResponse`` (the
        # group schema carries no money, a teacher's answer is that schema as it is): the answer is built here.
        from . import pricing  # lazy: money modules

        prices = pricing.current_group_prices(db, [g.id for g in groups])
        return JSONResponse(
            jsonable_encoder([{**g.model_dump(), "price_current": prices.get(UUID(g.id))} for g in groups])
        )
    return groups


@router.get("/org/groups/{group_id}")
def get_group(
    group_id: str,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Детали группы + список учеников (с последним θ/уровнем, если есть).

    Для денежных ролей — ещё ``price_current`` (цена группы на сегодня или null); остальным ключа нет."""
    try:
        detail = _svc(db).get_group_detail(
            user["org_id"],
            group_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
        if has_payments_access(user, db):
            from . import pricing  # lazy: money modules

            detail["price_current"] = pricing.current_group_prices(db, [group_id]).get(UUID(str(group_id)))
        return detail
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    except RuntimeError as e:  # e.g. the display-id prefix could not be claimed under contention: try again
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


@router.get("/org/groups/{group_id}/stats")
def get_group_stats(
    group_id: str,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Статистика по группе — диагностировано/среднее θ/распределение уровней."""
    try:
        return _svc(db).get_group_stats(
            user["org_id"],
            group_id,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))


@router.put("/org/groups/{group_id}", response_model=GroupResponseB)
def update_group(
    group_id: str,
    request: GroupUpdateRequest,
    user: dict = Depends(require_org_admin),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Обновить группу.  Тип занятий (``lesson_type``) задаёт ставку преподавателя — его меняет только владелец или администратор с правом на деньги (иначе 403 ``MONEY_RIGHT_REQUIRED``, ничего не записано)."""
    try:
        return _svc(db).update_group(
            user["org_id"],
            group_id,
            request,
            actor_id=user["user_id"],
            actor_role=user.get("org_role"),
            money_right=money_right,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@contextmanager
def _deadlock_as_before(db: Session):
    """``IssuedWatch(guard=...)`` of the adding with an opening balance: a deadlock inside the check is answered as ``_concurrent_edit_or_raise`` answers it (409 with the plain text), not as the coded error of the check."""
    try:
        yield
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)


def _concurrent_edit_or_raise(exc: OperationalError, db: Session) -> HTTPException:
    """A PostgreSQL deadlock with another edit of the same student is a 409 to repeat, never a 500."""
    if not is_deadlock(exc):
        raise exc
    db.rollback()
    return HTTPException(status.HTTP_409_CONFLICT, CONCURRENT_EDIT_MESSAGE)


def _check_fee_right(price_override: Optional[object], user: dict, db: Session) -> None:
    """An individual price is money: only a caller with the payments right may send it."""
    if price_override is not None:
        ensure_payments_access(user, db)


@router.get("/org/groups/{group_id}/pay-from-default")
def pay_from_default(
    group_id: str,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Money-1 B1: what the dialog «Добавить в группу» shows in the field «Оплата с»: ``default_pay_from`` (the first lesson of the group from today, else today), ``first_lesson``, ``today``.
    The sentence about it comes back with the answer of adding (``billing.text``).  Readable by every administrator (it is a date of the schedule); only a chosen value is money."""
    from . import billing_start

    group = db.query(Group).filter(Group.id == group_id, Group.org_id == user["org_id"]).first()
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Группа не найдена")
    accounting_start = billing_start.accounting_start_of(db, user["org_id"])
    info = billing_start.default_pay_from(db, group, accounting_start=accounting_start, moment=naive_utc(bc.utc_now()))
    return {**info, "text": billing_start.default_text(info, accounting_start), "day_reason": billing_start.default_reason(info, accounting_start)}


@router.post("/org/groups/{group_id}/students/bulk")
def bulk_add_students(
    group_id: str,
    request: BulkAddStudentsRequest,
    mode: Literal["transfer", "add"] = Query("transfer", description="transfer | add"),
    user: dict = Depends(require_org_admin),
    money_right: bool = Depends(money_rights_flag),
    dry_run: bool = Query(False, description="только показать, что перенесётся и что откажется (ничего не записывается)"),
    db: Session = Depends(get_db),
):
    """Массово добавить учеников в группу.

    Registered before /students/{student_id} — a generic path param would
    otherwise greedily match the literal "bulk" segment first.
    """
    _check_fee_right(request.price_override or request.pay_from, user, db)       # Money-1 B1: a chosen «Оплата с» is money
    try:
        return _svc(db).bulk_add_students(
            user["org_id"], group_id, request.student_ids,
            mode=mode, price_override=request.price_override, actor_id=user["user_id"],
            payments_detail=has_payments_access(user, db), money_right=money_right, dry_run=dry_run, pay_from=request.pay_from,
            from_group_id=request.from_group_id, sources={str(k): v for k, v in (request.sources or {}).items()},
        )
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:  # e.g. the display-id prefix could not be claimed under contention: try again
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


def _students_memberships(db: Session, org_id: str, student_id: str, group_id: str) -> list:
    """Д-2а 2.6: the participations of the student in this centre - the one in THIS group first: the check of the money handed out reads all of them from any one."""
    from src.models.auth import Group as GroupRow, StudentGroup

    try:
        sid, gid = UUID(str(student_id)), UUID(str(group_id))
    except ValueError:
        return []          # a code that is not a code: the adding itself answers it (404 / 400), as before the check existed
    rows = db.query(StudentGroup.id, StudentGroup.group_id).join(GroupRow, GroupRow.id == StudentGroup.group_id).filter(StudentGroup.student_id == sid, GroupRow.org_id == org_id).all()
    return [m for m, g in sorted(rows, key=lambda r: (r[1] != gid, str(r[0])))]


@router.post("/org/groups/{group_id}/students/{student_id}")
def add_student_to_group(
    group_id: str,
    student_id: str,
    request: Optional[AddStudentToGroupRequest] = None,
    mode: Literal["transfer", "add"] = Query("transfer", description="transfer | add"),
    user: dict = Depends(require_org_admin),
    money_right: bool = Depends(money_rights_flag),
    dry_run: bool = Query(False, description="только показать, что перенесётся (ничего не записывается)"),
    db: Session = Depends(get_db),
):
    """Добавить ученика в группу: перевести (по умолчанию) или добавить ещё одну группу."""
    price_override = request.price_override if request else None
    opening_balance = request.opening_balance if request else None
    pay_from = request.pay_from if request else None
    _check_fee_right(price_override or opening_balance or pay_from, user, db)       # Money-1 B1 (LESSONS 99): the field that changes the charge is money
    from . import pricing  # lazy: money modules (the refusal of a price that moves a closed month)
    try:
        add = lambda dry=dry_run: _svc(db).add_student_to_group(
            user["org_id"], group_id, student_id,
            mode=mode, price_override=price_override, actor_id=user["user_id"],
            payments_detail=has_payments_access(user, db), opening_balance=opening_balance, money_right=money_right, dry_run=dry, pay_from=pay_from,
            from_group_id=request.from_group_id if request else None,
            expected_carried=request.expected_carried if request else None,
            expected_as_of=request.expected_as_of if request else None, single=True,          # Д-2а 2.6: the SINGLE road - the only one that may cancel a leaving over money handed out (a bulk request and an import are refused ``LEAVE_UNDO_SINGLE_ONLY``)
        )
        from . import issued_check          # LEDGER-FREEZE Б1 / Д-2а 2.6: an opening balance of the past, the cancel of a leaving of today (the stay comes back WITH its debt) - inside the check of the money handed out

        mine = _students_memberships(db, user["org_id"], student_id, group_id)
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=has_payments_access(user, db), memberships=mine[:1], lock_groups=[group_id], actor_role=user.get("org_role"),
                                         confirm=request.confirmDebts if request else None, what="ученик добавлен с остатком на начало" if opening_balance else "уход ученика отменён", source={"kind": "add_student", "groupId": str(group_id)},
                                         guard=_deadlock_as_before,          # the answer of a deadlock is the one this road gave before the check (the plain text, 409)
                                         applies=lambda out: bool(opening_balance) or bool(isinstance(out, dict) and (out.get("leave_undo") or {}).get("undone")))          # an ordinary return of a student is a new service: no window (theory 7.1)
        if not mine or not watch.holds_money():
            return add()          # nobody of the student's participations holds money handed out: nothing to measure (ONE cheap query, no account is run)
        out, block = issued_check.run(db, watch, add, dry_run=dry_run)
        if isinstance(out, dict) and block is not None:
            out = {**out, "issued": block}
        return out
    except MembershipConflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except PaymentError as e:  # LOGIC-A: the opening balance refused (OPENING_RANGE, OPENING_NOT_ALLOWED)
        db.rollback()
        raise HTTPException(e.status_code, e.detail)
    except pricing.PriceError as e:  # T4: an individual price that would move a saved sheet of a closed month (409 PERIOD_CLOSED)
        db.rollback()
        raise HTTPException(e.status_code, e.detail)
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)
    except GroupArchivedForEnrolment as e:  # O4: an archived group takes nobody (409, coded)
        raise OpsError(409, "GROUP_ARCHIVED", str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:  # e.g. the display-id prefix could not be claimed under contention: try again
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


@router.delete(
    "/org/groups/{group_id}/students/{student_id}", response_model=MessageResponse
)
def remove_student_from_group(
    group_id: str,
    student_id: str,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Убрать ученика из группы (без расчётов: как ``POST …/leave`` с пустым ``settle``)"""
    try:
        from .leave_service import LeaveService  # lazy: pulls in the payments modules

        LeaveService(db).leave(user["org_id"], group_id, student_id, user["user_id"], actor_role_for_audit(user), None, money=has_payments_access(user, db))
        return MessageResponse(message="Ученик убран из группы")
    except OperationalError as e:
        raise _concurrent_edit_or_raise(e, db)
    except PaymentError as e:
        raise HTTPException(400 if e.status_code == 409 else e.status_code, e.detail)  # the old contract: 400 «не в этой группе»
    except ValueError as e:
        raise HTTPException(400, str(e))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║  BULK IMPORT — xlsx (owner/admin)                                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_IMPORT_BYTES = import_limits.MAX_IMPORT_BYTES  # 5 MB is plenty for a roster; main_v2 also refuses a larger Content-Length before the body is read


@router.get("/org/import/template")
def download_import_template(user: dict = Depends(require_org_admin)):
    """Скачать .xlsx-шаблон для массового импорта (Учителя/Группы/Ученики)."""
    data = import_service.build_template_xlsx()
    return Response(
        content=data,
        media_type=_XLSX_MIME,
        headers=xlsx_style.attachment_headers(import_service.template_file_name()),
    )


@router.get("/org/import/limits", response_model=ImportLimitsResponse)
def import_limits_info(user: dict = Depends(require_org_admin)):
    """Пределы импорта, которые окно называет ДО выбора файла (SPEC 62.6): строк данных на лист. Право — как у предпросмотра."""
    return ImportLimitsResponse(max_rows=import_limits.MAX_IMPORT_ROWS)


def _openings_open_to(user: dict, db: Session) -> bool:
    """R3c Г1: the state-of-the-launch half of «may put an opening balance» (the routes add the right to money); the opening columns of the file of students are read only then, otherwise the student is imported without it, with a warning."""
    from .logica_service import OpeningService, opening_allowed

    return opening_allowed(OpeningService(db).is_launch_closed(user["org_id"]), user["org_role"])


def _import_money_flags(user: dict, db: Session, has_right: bool) -> dict:
    """The two flags of the import of students, each question asked once: ``money`` (the columns of the opening balance are read) and ``opening_closed`` (the right is there, the launch is closed for this role); the route asks the right itself (the guard of the routes reads it there)."""
    open_now = has_right and _openings_open_to(user, db)
    return {"money": open_now, "opening_closed": has_right and not open_now}


@router.post("/org/import/preview", response_model=ImportPreviewResponseB)
async def import_preview(
    file: UploadFile = File(...),
    decisions: Optional[str] = Form(None),
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Разобрать и проверить файл (dry-run) — ничего не записывается."""
    data = await _read_import_upload(file)
    return await run_in_threadpool(_import_preview_work, user, data, db, _read_import_decisions(decisions))  # AUTH-GATE: the flags, the parse and the database work in the thread pool, not in the event loop


@router.post("/org/import/commit", response_model=ImportCommitResponseB)
async def import_commit(
    file: UploadFile = File(...),
    decisions: Optional[str] = Form(None),
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Записать данные из файла в базу: строки фиксируются по одной (каждая в своей транзакции) — оборванная запись оставляет записанные строки, повторная проверка файла видит их."""
    data = await _read_import_upload(file)
    return await run_in_threadpool(_import_commit_work, user, data, db, _read_import_decisions(decisions))


def _import_preview_work(user: dict, data: bytes, db: Session, decisions: Optional[ImportDecisions] = None):
    try:
        return import_ops.preview(user["org_id"], data, db, decisions=decisions, **_import_money_flags(user, db, has_payments_access(user, db)))
    except import_limits.ImportFileRejected as e:
        raise HTTPException(422, str(e))


def _import_commit_work(user: dict, data: bytes, db: Session, decisions: Optional[ImportDecisions] = None):
    try:
        return import_ops.commit(user["org_id"], user["user_id"], data, db, decisions=decisions, **_import_money_flags(user, db, has_payments_access(user, db)))
    except import_limits.ImportFileRejected as e:
        raise HTTPException(422, str(e))


def _read_import_decisions(raw: Optional[str]) -> Optional[ImportDecisions]:
    """The form field ``decisions`` (JSON next to the file, SPEC 20.1): ``None`` without it; a text that is not the contract is 422, never a silent default."""
    if raw is None or not raw.strip():
        return None
    try:
        return ImportDecisions.model_validate_json(raw)
    except ValueError:
        raise HTTPException(422, "Ответы на вопросы не удалось прочитать. Проверьте файл ещё раз")


async def _read_import_upload(file: UploadFile) -> bytes:
    if file is None:
        raise HTTPException(400, "Файл не передан.")
    data = await file.read(_MAX_IMPORT_BYTES + 1)  # never more than one byte past the limit into memory
    if not data:
        raise HTTPException(400, "Файл пустой.")
    if len(data) > _MAX_IMPORT_BYTES:
        raise HTTPException(413, "Файл слишком большой (макс. 5 МБ).")
    return data


# ═══════════════════════════════════════════════════════════════════
# SCHEDULE & ATTENDANCE ENDPOINTS
# ═══════════════════════════════════════════════════════════════════


@router.get("/org/teacher/dashboard/summary", response_model=TeacherDashboardSummaryResponseB)
def get_teacher_dashboard_summary(
    business_date: Optional[str] = Query(None, description="Дата сводки YYYY-MM-DD"),
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """One operational snapshot for an actual teacher's dashboard.

    Administrators and owners use their own dashboards.  Keeping this route
    teacher-scoped prevents a direct /teacher URL from silently showing an
    empty dashboard filtered by a manager's user id.
    """
    if user.get("org_role") != "teacher":
        raise HTTPException(403, "Учительский дашборд доступен только преподавателю")
    try:
        selected_date = (
            date.fromisoformat(business_date)
            if business_date
            else bc.business_today()
        )
    except ValueError as exc:
        raise HTTPException(400, "business_date должен иметь формат YYYY-MM-DD") from exc

    return _svc(db).get_teacher_dashboard_summary(
        user["org_id"],
        actor_id=user["user_id"],
        business_date=selected_date,
    )


@router.get("/org/schedule", response_model=list[ScheduleLessonResponseB])
def get_schedule(
    teacher_id: Optional[str] = None,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Получить расписание уроков организации (или конкретного преподавателя)."""
    # Teacher никогда не может подменить teacher_id параметром запроса.
    tid = teacher_id if is_org_manager(user) else user["user_id"]

    return _svc(db).get_schedule(user["org_id"], teacher_id=tid)


@router.get("/org/schedule/occurrences", response_model=list[ScheduleOccurrenceResponseB])
def get_schedule_occurrences(
    date_from: str = Query(..., description="Начало периода YYYY-MM-DD"),
    date_to: str = Query(..., description="Конец периода YYYY-MM-DD"),
    teacher_id: Optional[str] = None,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Конкретные уроки периода с учётом переносов и версий расписания."""
    try:
        start = datetime.strptime(date_from, "%Y-%m-%d").date()
        end = datetime.strptime(date_to, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(400, "date_from и date_to должны иметь формат YYYY-MM-DD") from exc
    tid = teacher_id if is_org_manager(user) else user["user_id"]
    try:
        svc = _svc(db)
        items = svc.get_schedule_occurrences(user["org_id"], date_from=start, date_to=end, teacher_id=tid)
        from .lesson_substitutions import annotate_occurrences  # LOGIC-B2: request mark + outcome of a cancelled / moved original

        return annotate_occurrences(svc, user, items)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/org/schedule/lessons", response_model=ScheduleLessonResponseB, status_code=201)
def create_lesson(
    request: CreateLessonRequestB,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Создать/добавить урок в расписание.  ``dryRun`` — проба: всё выполняется до последней строки и откатывается, ответ несёт блок ``newLessons`` (LEDGER-FREEZE В4)."""
    try:
        if request.dryRun:
            from . import money_effects as me

            with me.writes_rolled_back(db):
                out = _svc(db).create_lesson(user["org_id"], request, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
            return out.model_copy(update={"dryRun": True})
        create = lambda: _svc(db).create_lesson(user["org_id"], request, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
        watch = _schedule_watch(db, user, [request.groupId], "новый день расписания")
        return watch.around(create)() if watch is not None else create()
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post(
    "/org/schedule/occurrences",
    response_model=ScheduleOccurrenceCreatedB,
    status_code=201,
    responses=money_effects.probe_responses(ScheduleOccurrenceCreatedB),
)
def create_one_off_lesson(
    request: CreateOneOffLessonRequestB,
    response: Response,
    dry_run: bool = Query(False, description="1 — только последствия для денег (``issued``), ничего не записывать"),
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Создать разовое занятие только на выбранную календарную дату."""
    from . import issued_check          # MONEY-ISSUED Д-2б 2.7 / 2.9: a make-up LIFTS the deduction of the lesson it makes up for - over money already handed out it is a debt: the check, the probe, the confirmation

    try:
        create = lambda: _svc(db).create_one_off_lesson(user["org_id"], request, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
        if request.purpose != "makeup":          # an extra lesson is free for the students (no money of the family moves): no check, as before; Д-4 п.1: its probe writes NOTHING (200, ``issued: null``)
            if not dry_run:
                return create()
            with money_effects.writes_rolled_back(db):
                out = create()
            money_effects.answer_probe(response, dry_run)
            return {**out.model_dump(), "issued": None}
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money_right, groups=[request.groupId], actor_role=user.get("org_role"), confirm=request.confirmDebts,
                                         what=f"отработка за {request.madeUpDate.strftime('%d.%m') if request.madeUpDate else 'урок'} назначена на {request.lessonDate.strftime('%d.%m')}",
                                         source={"kind": "makeup", "groupId": str(request.groupId), "lessonId": request.madeUpLessonId, "lessonDate": request.madeUpDate.isoformat() if request.madeUpDate else None})
        out, block = issued_check.probe(db, watch, create, dry_run=dry_run)
        money_effects.answer_probe(response, dry_run)
        return {**out.model_dump(), "issued": block}
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.put("/org/schedule/lessons/{lesson_id}", response_model=ScheduleLessonResponseB)
def update_lesson(
    lesson_id: str,
    request: UpdateLessonRequest,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Deprecated: base rules are never rewritten in place.

    Keep this explicit HTTP boundary as well as the defensive service guard:
    a stale client cannot reinterpret past attendance by moving/removing a
    JSON schedule slot. The supported routes retain an audit trail.
    """
    # Wave D-B SV-02: the service-level guard named above (AuthService.update_lesson) is deleted; the docstring stays word for word - it is the OpenAPI description.
    del lesson_id, request, user, db
    raise HTTPException(
        status.HTTP_410_GONE,
        detail=(
            "Прямое редактирование расписания отключено. Перенесите один урок "
            "или измените постоянное расписание с будущей даты."
        ),
    )


@router.post("/org/schedule/lessons/{lesson_id}/reschedule", status_code=410, include_in_schema=False)
def reschedule_lesson_occurrence_gone(lesson_id: str, user: dict = Depends(require_org_member)):
    """P1.1: the move «только на сегодня» is gone - one move of one lesson for the administrator and for the teacher: POST /org/groups/{id}/lesson-move."""
    raise HTTPException(status.HTTP_410_GONE, "Перенос урока: используйте «Перенести урок» в листе урока")


@router.put("/org/schedule/lessons/{lesson_id}/recurrence", response_model=ScheduleLessonRevisedB)
def revise_recurring_lesson(
    lesson_id: str,
    request: ReviseRecurringLessonRequestB,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Изменить расписание будущих экземпляров урока с указанной даты (W1 S8: изменение применяется и к более поздним уже запланированным изменениям; смена дня / времени смотрит экзамены)."""
    try:
        return _svc(db).revise_recurring_lesson(
            user["org_id"],
            lesson_id,
            request,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.get("/org/schedule/lessons/{lesson_id}/recurrence/revisions", response_model=SeriesRevisionsOut)
def get_series_revisions(
    lesson_id: str,
    after: Optional[date] = Query(None, description="Только изменения после этой даты (по умолчанию — сегодня)"),
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Что уже запланировано у постоянного урока: изменения после даты и дата прекращения (диалог правки серии)."""
    try:
        return _svc(db).get_series_revisions(user["org_id"], lesson_id, after=after, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get(
    "/org/schedule/lessons/{lesson_id}/recurrence/end-impact",
    response_model=RecurringLessonEndImpactResponse,
)
def get_recurring_lesson_end_impact(
    lesson_id: str,
    effective_from: date = Query(...),
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Show all future exam consequences before ending a recurring schedule."""
    try:
        return _svc(db).get_recurring_lesson_end_impact(
            user["org_id"],
            lesson_id,
            effective_from=effective_from,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.post(
    "/org/schedule/lessons/{lesson_id}/recurrence/end",
    response_model=EndRecurringLessonResponseB,
)
def end_recurring_lesson(
    lesson_id: str,
    request: EndRecurringLessonRequest,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Stop future recurrences after an exam-safe, explicit confirmation."""
    try:
        stop = lambda: _svc(db).end_recurring_lesson(user["org_id"], lesson_id, request, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
        watch = _schedule_watch(db, user, _groups_of_slot(db, user["org_id"], lesson_id), f"остановка дня расписания с {request.effectiveFrom.strftime('%d.%m')}")
        return watch.around(stop)() if watch is not None else stop()
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.delete("/org/schedule/lessons/{lesson_id}")
def delete_lesson(
    lesson_id: str,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Deprecated: physical schedule deletion would orphan operational facts."""
    del lesson_id, user, db
    raise HTTPException(
        status.HTTP_410_GONE,
        "Физическое удаление уроков отключено. Отмените один экземпляр или прекратите регулярные занятия с даты.",
    )


@router.get("/org/attendance/open-actions", response_model=list[OpenAttendanceActionResponseB])
def get_open_attendance_actions(
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Started lessons that still need attendance or final closure.

    This intentionally returns only persisted ``in_progress`` lesson
    instances. A planned lesson is not an overdue attendance task until a
    teacher has explicitly begun it.
    """
    try:
        return _svc(db).get_open_attendance_actions(
            user["org_id"],
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))


@router.get("/org/groups/{group_id}/attendance", response_model=GroupAttendanceResponseB)
def get_group_attendance(
    group_id: str,
    month: Optional[str] = Query(None, description="Месяц YYYY-MM"),
    date_from: Optional[str] = Query(None, description="Начало периода YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="Конец периода YYYY-MM-DD"),
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Журнал посещаемости группы за месяц или указанный период."""
    try:
        svc = _svc(db)
        out = svc.get_group_attendance(
            user["org_id"],
            group_id,
            month=month,
            date_from=date_from,
            date_to=date_to,
            actor_id=user["user_id"],
            is_org_admin=is_org_manager(user),
            is_org_manager=is_org_manager(user),
            money_right=money_right,
        )
        if not is_org_manager(user):
            # LOGIC-B2: a substitute / a former teacher gets only the lessons that are his (see ``attendance_rules.restrict_journal``)
            from .attendance_rules import AttendanceRules

            group = db.query(Group).filter(Group.id == group_id, Group.org_id == user["org_id"]).first()
            if group is not None:
                out = AttendanceRules(svc).restrict_journal(group, out, user["user_id"])
        group = db.query(Group).filter(Group.id == group_id, Group.org_id == user["org_id"]).first()
        if group is not None:
            from .lesson_substitutions import annotate_journal  # LOGIC-B2

            out = annotate_journal(svc, user, group, out)
        return out
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/org/groups/{group_id}/attendance", response_model=SaveAttendanceOut)
def save_group_attendance(
    group_id: str,
    request: SaveAttendanceRequestB,
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Сохранить отметки посещаемости за урок/дату"""
    try:
        watch = _mark_watch(db, user, money_right, group_id, request)          # LEDGER-FREEZE Б1: a mark is a FACT - never refused; a debt it leaves over money already handed out is written as a line of the journal
        save = lambda: _svc(db).save_group_attendance(
            user["org_id"],
            group_id,
            request,
            marked_by=user["user_id"],
            is_org_admin=is_org_manager(user),
            is_org_manager=is_org_manager(user),
            money_right=money_right,
            owner=user.get("org_role") == "owner",
        )
        result = watch.around(save)() if watch is not None else save()
        out = {"ok": True, "saved": True, "version": result["version"], "examSync": result["examSync"], "warnings": result["warnings"]}
        if result.get("kind") == "unconfirmed":            # C13.2: a cancellation of the past lesson by a role without the right of money WAITS - the answer says so, in the words of the dialog
            from . import money_effects as me

            out["waiting"], out["consequence"] = True, me.waiting_consequence(manager=is_org_manager(user))
        if result.get("moneyEffects") is not None:         # Money-1 A3: only a correction of a held lesson has it
            out["moneyEffects"] = result["moneyEffects"]
        return out
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ExcusePauseRefused as e:  # LOGIC-A: an excuse on a day of the student's pause
        raise HTTPException(422, {"code": e.code, "message": str(e)})
    except ExcuseReasonRequired as e:  # UZ-С4: «excused» without a reason - 400 as before, with a code
        raise HTTPException(400, {"code": e.code, "message": str(e)})
    except ConcurrentEdit as e:  # LEDGER-FREEZE Г1-б: a deadlock INSIDE the check of the money handed out (``recalc_issued.deadlock_as_409``): the coded 409 on the road itself
        db.rollback()
        raise HTTPException(e.status_code, e.detail)
    except OperationalError as e:  # LEDGER-FREEZE Г1-б: the same deadlock on the branch with no check (nobody's mark changes, a cancellation: the plain ``save()``) was a 500
        if not is_deadlock(e):
            raise
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": ConcurrentEdit.code, "message": CONCURRENT_EDIT_MESSAGE})
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


def _groups_of_slot(db: Session, org_id: str, lesson_id: str) -> list:
    """The group that holds the weekly day ``lesson_id`` (the id of a day is its own: ``lesson-<hex>``)."""
    return [g for (g,) in db.query(Group.id).filter(Group.org_id == org_id, Group.schedule.contains([{"id": lesson_id}])).all()]


def _schedule_watch(db: Session, user: dict, group_ids, what: str) -> Optional["issued_check.IssuedWatch"]:
    """ALGO-102 p.2: a new weekly day / the stop of one can leave a debt over money already handed out.  It is a FACT (nobody is asked, no window): the check runs only when somebody of the group HOLDS money handed out
    (a refund / a transfer out) - then the line ``DEBT_AFTER_SCHEDULE`` is written; for the rest the road is the old one, untouched."""
    from . import issued_check

    if not group_ids or not issued_check.codes(group_ids):
        return None
    watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=has_payments_access(user, db), groups=group_ids, actor_role=user.get("org_role"), record_only=True, schedule_edit=True,
                                     what=what, source={"kind": "schedule", "groupId": str(list(group_ids)[0])})
    return watch if watch.holds_money() else None


def _mark_watch(db: Session, user: dict, money_right: bool, group_id: str, request) -> Optional["issued_check.IssuedWatch"]:
    """LEDGER-FREEZE Б1: the check of the money handed out for a MARK of attendance (any role that may mark): only the students whose mark CHANGES are watched (their memberships of the group) - the world of the rest does
    not move; a lesson that BECOMES held (the second request, «Завершить») is watched for every student of ``records`` (Д-2а 2.5); ``None`` when nobody's mark changes or the lesson is cancelled / moved (a cancellation is not a mark)."""
    from src.models.auth import GroupAttendance, StudentGroup
    from . import issued_check

    if getattr(request.status, "value", request.status) not in ("in_progress", "completed") or not request.records:
        return None
    if not issued_check.codes([group_id]):
        return None          # LEDGER-FREEZE Г1-а: a code of a group that is not a code has no memberships to watch: the mark itself answers (404 GROUP_NOT_FOUND), as for a stranger's group
    row = db.query(GroupAttendance.records, GroupAttendance.status).filter(GroupAttendance.group_id == group_id, GroupAttendance.lesson_date == request.lessonDate.isoformat(), GroupAttendance.lesson_id == request.lessonId).first()
    before = {str(k): v for k, v in ((row[0] if row else None) or {}).items()}
    after = {str(k): v for k, v in request.records.items()}
    changed = [sid for sid, mark in after.items() if before.get(sid) != mark]
    if getattr(request.status, "value", request.status) == "completed" and (row is None or row[1] != "completed"):
        changed = list(after)          # Д-2а 2.5: the usual road of a teacher is TWO requests - the marks, then «Завершить» with the same marks: the money moves with the second one, so the lesson that BECOMES held is watched for every student of ``records``
    if not changed:
        return None
    members = [m for (m,) in db.query(StudentGroup.id).filter(StudentGroup.group_id == group_id, StudentGroup.student_id.in_(changed)).all()]
    if not members:
        return None
    return issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money_right, memberships=members, actor_role=user.get("org_role"), record_only=True,
                                    what=f"отметка урока {request.lessonDate.strftime('%d.%m')}", source={"kind": "mark", "groupId": str(group_id), "lessonId": request.lessonId, "lessonDate": request.lessonDate.isoformat()},
                                    mark={"lessonId": request.lessonId, "lessonDate": request.lessonDate.isoformat(), "before": {sid: before.get(sid) for sid in changed}, "after": {sid: after[sid] for sid in changed}})


@router.post("/org/groups/{group_id}/attendance/start", response_model=StartAttendanceOut)
def start_group_attendance(
    group_id: str,
    request: StartAttendanceRequest,
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Explicitly begin a lesson before any attendance can be marked."""
    try:
        version = _svc(db).start_group_attendance(
            user["org_id"],
            group_id,
            request,
            started_by=user["user_id"],
            is_org_admin=is_org_manager(user),
        )
        return {"ok": True, "started": True, "version": version}
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/org/groups/{group_id}/attendance/reconcile", response_model=ReconcileOut)
def reconcile_missed_group_attendance(
    group_id: str,
    request: ReconcileRequestB,
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Open the journal for a past occurrence that was never started."""
    try:
        version = _svc(db).reconcile_missed_group_attendance(
            user["org_id"],
            group_id,
            request,
            reconciled_by=user["user_id"],
            is_org_admin=is_org_manager(user),
            money_right=money_right,
        )
        return {"ok": True, "reconciled": True, "version": version}
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/org/groups/{group_id}/attendance/reconcile/cancel", response_model=ReconcileCancelOut)
def cancel_missed_group_attendance(
    group_id: str,
    request: ReconcileMissedLessonRequest,
    dry_run: bool = Query(False, description="только последствия для денег («Урока не было»: перерасчёт ученикам, зарплата преподавателя); ничего не записывается и не отправляется"),
    user: dict = Depends(require_org_member),
    money_right: bool = Depends(money_rights_flag),
    db: Session = Depends(get_db),
):
    """Cancel a missed occurrence with a mandatory reason and audit trail.  ``?dry_run=true``: the same road with the same refusals (the closed month included), rolled back - the answer says what the
    cancellation does to money (``money_effects.run_with_effects``, like every action that moves it)."""
    manager = is_org_manager(user)
    svc = _svc(db)                                      # ONE service for both passes: the check of exam-service (``exam_preflight``) is remembered on it and asked once

    def cancel():
        return svc.cancel_missed_group_attendance(
            user["org_id"], group_id, request, cancelled_by=user["user_id"], is_org_admin=manager, is_org_manager=manager, money_right=money_right)

    try:
        if not dry_run and not manager:
            result = cancel()                           # a teacher cancels his own lesson as before: nothing about money is said to him
            waiting = result.get("kind") == "unconfirmed"
            return {"ok": True, "cancelled": True, "version": result["version"], "warnings": result["warnings"], "waiting": waiting, **({"consequence": me_waiting_text()} if waiting else {})}
        result, effects, added, consequence = _cancel_with_effects(db, user, group_id, cancel, owner=user.get("org_role") == "owner", money_right=money_right, dry_run=dry_run, action_month=request.lessonDate.strftime("%Y-%m"), manager=manager)
        out = {"ok": True, "cancelled": True, "version": result["version"], "warnings": result["warnings"], "dryRun": dry_run, "moneyEffects": effects, "consequence": consequence,
               "waiting": result.get("kind") == "unconfirmed"}          # C13.2: said in EVERY branch (the sentence of the consequence is the waiting one then)
        if added is not None:
            out["deductions"] = added                   # the money right only (a teacher / an administrator without it never read the sums of the students)
        return out
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.get("/org/groups/{group_id}/lessons/cancel-consequence")
def lesson_cancel_consequence(
    group_id: str,
    lesson_date: date = Query(..., alias="lessonDate"),
    lesson_id: str = Query(..., alias="lessonId"),
    user: dict = Depends(require_org_member),
    db: Session = Depends(get_db),
):
    """Money-1 Р-4 (R3 В3): what the cancellation of a lesson means for the students, in words («Ученикам зачтётся по N сум» / «На оплату не влияет») - the same sentence as the dialog of
    «Урока не было», for the lesson sheet and for the substitution desk.  The rights on the lesson are the ones of its cancellation; a refusal of the cancellation is the answer."""
    from . import money_effects as me
    from .lesson_substitutions import Substitutions
    from .ops_rules import not_found

    try:
        group = db.query(Group).filter(Group.id == UUID(str(group_id)), Group.org_id == user["org_id"]).first()
    except ValueError:
        group = None
    if group is None:
        raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
    manager = is_org_manager(user)
    subs = Substitutions(_svc(db))
    att = subs.lesson_rights_precheck(group, lesson_id, lesson_date, actor_id=user["user_id"], is_org_admin=manager)
    subs.assert_may_cancel(group, lesson_id, lesson_date, att, actor_id=user["user_id"], manager=manager)
    subs.exam_preflight(user["org_id"], group.id, lesson_id, lesson_date.isoformat(), "Предпросмотр последствий")          # SV-15: exam-service is asked BEFORE the group is locked, like on every road of the cancellation

    seen: dict = {}

    def cancel():
        seen["result"] = subs.cancel_lesson(user["org_id"], user["user_id"], group.id, lesson_id, lesson_date, reason="Предпросмотр последствий", by_manager=manager, allow_started=True,
                                            money_right=manager and has_payments_access(user, db))
        return seen["result"]

    text = me.lesson_cancel_consequence(db, user["org_id"], group.id, cancel, manager=manager, money_right=manager and has_payments_access(user, db))
    waiting = (seen.get("result") or {}).get("kind") == "unconfirmed"          # C13.3: the road itself says whether THIS cancellation would wait (the right of money, the setting of the centre) - the window is named and coloured by it
    return {"consequence": text, "waiting": waiting}


def me_waiting_text() -> str:
    from . import money_effects as me

    return me.WAITING_CONSEQUENCE_TEACHER          # only a teacher's cancellation is answered by this road (an administrator goes through ``_cancel_with_effects``)


def _cancel_with_effects(db: Session, user: dict, group_id: str, cancel, *, owner: bool, money_right: bool, dry_run: bool, action_month: str, manager: bool):
    """``(the answer of the cancellation, the money block, the recalculations or None, the consequence for the students in words)``: the cancellation runs once inside a transaction that is rolled back (the numbers; its refusals are the refusals
    of the real call, an exam-service call that writes - the release - is not made), then - unless ``dry_run`` - for real; the block of the first pass is what the answer says."""
    from . import money_effects as me
    from .models import StudentGroup

    org_id = user["org_id"]
    try:
        gid = UUID(str(group_id))
    except ValueError:
        return cancel(), me.unavailable(not dry_run), None, None            # the road itself answers «Группа не найдена»
    memberships = [mid for (mid,) in db.query(StudentGroup.id).filter(StudentGroup.group_id == gid).all()]
    seen: dict = {}

    def action():
        if not me.is_preview(db):
            return cancel()
        out, seen["added"] = me.measure_cancellation(db, org_id, gid, cancel)          # read for everybody: the words «зачтётся по N сум» are said to whoever cancels, the sums of the group only to the money right
        return out

    result, effects = me.run_with_effects(db, org_id, memberships, owner, action, dry_run=dry_run, action_month=action_month)
    added = seen.get("added")
    consequence = me.cancel_consequence_text(added, money_right=money_right) if added is not None else None
    if isinstance(result, dict) and result.get("kind") == "unconfirmed":
        consequence = me.waiting_consequence(manager=manager)                    # LESSON-RULES: the cancellation waits for the owner - the sentence says so (nothing is credited yet)
    if money_right and added is not None:
        effects = {**effects, "deductions": added, "text": "; ".join(x for x in (me.recalc_text(added, done=not dry_run), effects.get("text")) if x)}
    return result, effects, (added if money_right else None), consequence


# LOGIC-B: the new operations routes (lesson teacher, group archive, staff handover / restore).
router.include_router(ops_router)
router.include_router(days_off_router)  # PAY-F: «Выходной день центра»
router.include_router(lessons_start_router)  # ALGO-95: «Начало занятий группы»
router.include_router(pay_from_router)  # ALGO-101: «Исправить „Оплату с“»
router.include_router(centre_policy_router)  # LESSON-RULES С0: the rules of the lessons of a centre
router.include_router(closed_period_router)  # Money-1 A1: the closed month and its reopening
router.include_router(lesson_return_router)  # Money-1 A2 / A3: the return of a held lesson, the impact of a correction
