from deduplication import schema as dedup_schema
from deduplication import services
from deduplication.gql_queries import DeduplicationSummaryGQLType, DeduplicationSummaryRowGQLType
from individual.models import Individual
from payroll.models import BenefitConsumption
from social_protection.models import Beneficiary

from .export_field_paths import field_path_refusal, field_path_relations

MASK = "********"
INDIVIDUAL_COLUMNS = ("first_name", "last_name", "dob")

_resolve_columns = services._resolve_columns


def resolve_columns(model, columns):
    fields, json_fields = _resolve_columns(model, columns)
    for column in fields:
        field_path_relations(model, column)
    for key in json_fields:
        field_path_relations(model, f"json_ext__{key}")
    return fields, json_fields


def _summary(user, model, aggregation, paths):
    masked = {column for column, path in paths.items() if field_path_refusal(user, model, path)}
    rows = []
    for row in aggregation:
        count = row.pop("id_count")
        ids = row.pop("ids")
        column_values = {column: MASK if column in masked else str(value) for column, value in row.items()}
        rows.append(DeduplicationSummaryRowGQLType(column_values=column_values, count=count, ids=ids))
    return DeduplicationSummaryGQLType(rows=rows)


def resolve_beneficiary_deduplication_summary(self, info, columns=None, benefit_plan_id=None, **kwargs):
    from social_protection.apps import SocialProtectionConfig

    dedup_schema.Query._check_permissions(info.context.user, SocialProtectionConfig.gql_beneficiary_search_perms)
    if not columns:
        return ["deduplication.validation.no_columns_provided"]

    columns = [f"individual__{column}" if column in INDIVIDUAL_COLUMNS else column for column in columns]
    db_columns, json_keys = resolve_columns(Beneficiary, columns)
    paths = {column: column for column in db_columns}
    paths.update({key: f"json_ext__{key}" for key in json_keys})
    aggregation = services.get_beneficiary_duplication_aggregation(columns=columns, benefit_plan_id=benefit_plan_id)
    return _summary(info.context.user, Beneficiary, aggregation, paths)


def resolve_benefit_deduplication_summary(self, info, columns=None, payment_cycle_id=None, **kwargs):
    from social_protection.apps import SocialProtectionConfig

    dedup_schema.Query._check_permissions(info.context.user, SocialProtectionConfig.gql_beneficiary_search_perms)
    if not columns:
        return ["deduplication.validation.no_columns_provided"]

    db_columns, json_keys = resolve_columns(Individual, columns)
    paths = {}
    for column in db_columns:
        path = f"individual__{column}" if column in INDIVIDUAL_COLUMNS else column
        paths[path] = path
    paths.update({key: f"individual__json_ext__{key}" for key in json_keys})
    for path in paths.values():
        field_path_relations(BenefitConsumption, path)
    aggregation = services.get_benefit_consumption_duplication_aggregation(
        columns=columns, payment_cycle_id=payment_cycle_id
    )
    return _summary(info.context.user, BenefitConsumption, aggregation, paths)


services._resolve_columns = resolve_columns
dedup_schema.Query.resolve_beneficiary_deduplication_summary = resolve_beneficiary_deduplication_summary
dedup_schema.Query.resolve_benefit_deduplication_summary = resolve_benefit_deduplication_summary
