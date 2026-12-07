import logging
import re

from core.models import ExportableQueryModel
from django.core.exceptions import FieldDoesNotExist
from django.db.models import JSONField

logger = logging.getLogger(__name__)

FIELD_PATH_INVALID = "invalid"
FIELD_PATH_SECRET = "secret"
FIELD_PATH_UNAUTHORIZED = "unauthorized"

SECRET_KEY_HINTS = (
    "password", "passwd", "passphrase", "secret", "token", "api_key",
    "apikey", "private_key", "privatekey", "credential", "otp",
)

_JSON_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def is_secret_key(key):
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(hint in lowered for hint in SECRET_KEY_HINTS)


def _query_rights():
    from individual.apps import IndividualConfig
    from location.apps import LocationConfig
    from social_protection.apps import SocialProtectionConfig

    return {
        "individual.Individual": IndividualConfig.gql_individual_search_perms,
        "individual.Group": IndividualConfig.gql_group_search_perms,
        "social_protection.BenefitPlan": SocialProtectionConfig.gql_benefit_plan_search_perms,
        "social_protection.Beneficiary": SocialProtectionConfig.gql_beneficiary_search_perms,
        "location.Location": LocationConfig.gql_query_locations_perms,
    }


def has_model_query_right(user, model):
    rights = _query_rights().get(model._meta.label)
    return bool(rights) and user.has_perms(rights)


class FieldPathRefused(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _is_stored_key(field, rest):
    target = getattr(field, "target_field", None)
    return len(rest) == 1 and target is not None and rest[0] == target.name


def field_path_relations(model, path):
    segments = path.split("__") if isinstance(path, str) else []
    if not segments or any(not segment for segment in segments):
        raise FieldPathRefused(FIELD_PATH_INVALID)

    crossed = []
    current = model
    for index, segment in enumerate(segments):
        if is_secret_key(segment):
            raise FieldPathRefused(FIELD_PATH_SECRET)
        try:
            field = current._meta.get_field(segment)
        except FieldDoesNotExist:
            raise FieldPathRefused(FIELD_PATH_INVALID)
        is_last = index == len(segments) - 1

        if field.is_relation:
            if not (field.concrete and (field.many_to_one or field.one_to_one)):
                raise FieldPathRefused(FIELD_PATH_INVALID)
            if is_last or _is_stored_key(field, segments[index + 1:]):
                return crossed
            current = field.related_model
            crossed.append(current)
            continue

        if isinstance(field, JSONField):
            for key in segments[index + 1:]:
                if is_secret_key(key):
                    raise FieldPathRefused(FIELD_PATH_SECRET)
                if not _JSON_KEY.match(key):
                    raise FieldPathRefused(FIELD_PATH_INVALID)
            return crossed

        if not is_last:
            raise FieldPathRefused(FIELD_PATH_INVALID)
    return crossed


def field_path_refusal(user, model, path):
    try:
        crossed = field_path_relations(model, path)
    except FieldPathRefused as refused:
        return refused.reason
    for related_model in crossed:
        if not has_model_query_right(user, related_model):
            return FIELD_PATH_UNAUTHORIZED
    return None


def authorized_field_paths(user, model, paths):
    allowed = []
    for path in paths:
        refusal = field_path_refusal(user, model, path)
        if refusal is None:
            allowed.append(path)
        else:
            logger.warning(
                "%s: field path %r refused (%s) for user %s",
                model._meta.label, path, refusal, getattr(user, "id", None),
            )
    if paths and not allowed:
        raise PermissionError("None of the requested columns may be read")
    return allowed


_create_csv_export = ExportableQueryModel.create_csv_export


def create_csv_export(qs, values, user, column_names=None, patches=None, file_format="csv"):
    values = authorized_field_paths(user, qs.model, list(values))
    return _create_csv_export(
        qs, values, user, column_names=column_names or {}, patches=patches, file_format=file_format
    )


ExportableQueryModel.create_csv_export = staticmethod(create_csv_export)
