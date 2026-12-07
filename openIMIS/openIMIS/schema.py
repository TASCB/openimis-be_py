import graphene

from core.models import Language
from core.schema import OpenIMISMutation
from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext_lazy as _
from graphql_jwt.exceptions import JSONWebTokenError

from . import dedup_field_paths, export_field_paths  # noqa: F401
from .openimisapps import openimis_apps
from graphene_django.debug import DjangoDebug

import logging

logger = logging.getLogger(__name__)

all_apps = openimis_apps()
queries = []
mutations = []
bind_signals = []
for app in all_apps:
    try:
        # If we only __import__ the module, the schema is not loaded and .schema will fail. Adding an import to force
        # Python to load it would work but not from __init__.py because Django models are not loaded yet at that point.
        # Importing claim.schema still returns the claim module but it forces the loading of schema.
        # This code is executed on first access to the Graphene API
        schema = __import__(f"{app}.schema")
        if hasattr(schema.schema, "Query"):
            queries.append(schema.schema.Query)
            logger.debug(f"{app} queries loaded")
        if hasattr(schema.schema, "bind_signals"):
            bind_signals.append(schema.schema.bind_signals)
            logger.debug(f"{app} signals bound")
    except ModuleNotFoundError as exc:
        pass
        # The module doesn't have a schema.py, just skip
        #logger.debug(f"{app} has no schema module, skipping")
    except AttributeError as exc:
        logger.debug(f"{app} queries couldn't be loaded")
        raise  # This can be hiding actual compilation errors
    except Exception as exc:
        logger.debug(f"{app} exception", exc)

    try:
        schema_module = __import__(f"{app}.schema")
        if hasattr(schema_module.schema, "Mutation"):
            mutation = schema_module.schema.Mutation
            if mutation:
                mutations.append(mutation)
                logger.debug(f"{app} mutations loaded")
        else:
            logger.debug(f"{app} has a schema module but no Mutation class")
    except ModuleNotFoundError as exc:
        # The module doesn't have a schema.py, just skip
        logger.debug(f"{app} has no schema module (mutation), skipping")
    except AttributeError as exc:
        # The module doesn't have a Query or Mutation, just ignore
        logger.debug(f"{app} has a schema module and Mutation but failed nonetheless")

    for binder in bind_signals:
        binder()


class AuthenticationRequired(JSONWebTokenError):
    default_message = _("unauthenticated")


class AuthenticatedNodeField(graphene.relay.node.NodeField):
    def get_resolver(self, parent_resolver):
        resolve_node = super().get_resolver(parent_resolver)

        def resolve(root, info, **kwargs):
            user = getattr(getattr(info, "context", None), "user", None)
            if user is None or not user.is_authenticated:
                raise AuthenticationRequired()
            return resolve_node(root, info, **kwargs)

        return resolve


def node_field(*args, **kwargs):
    return AuthenticatedNodeField(graphene.relay.Node, *args, **kwargs)


class Query(*queries, graphene.ObjectType):
    node = node_field()


if settings.DEBUG:
    class Query(Query):
        debug = graphene.Field(DjangoDebug, name="_debug")


class Mutation(*mutations, graphene.ObjectType):
    pass


def authenticated_mutation(resolver):
    def resolve(root, info, **kwargs):
        user = getattr(getattr(info, "context", None), "user", None)
        if user is None or getattr(user, "is_anonymous", True) or not getattr(user, "id", None):
            raise AuthenticationRequired()
        return resolver(root, info, **kwargs)

    return resolve


for mutation_field in Mutation._meta.fields.values():
    if isinstance(mutation_field.type, type) and issubclass(mutation_field.type, OpenIMISMutation):
        mutation_field.resolver = authenticated_mutation(mutation_field.resolver)


class GQLUserLanguageMiddleware:
    def resolve(self, next_middleware, root, info, **kwargs):
        if info and info.context and info.context.user and hasattr(info.context.user, "language") \
                and info.context.user.language:
            lang = info.context.user.language
            if isinstance(lang, Language):
                translation.activate(lang.code)
            else:
                translation.activate(lang)
        return next_middleware(root, info, **kwargs)


# noinspection PyTypeChecker
schema = graphene.Schema(query=Query, mutation=Mutation if len(mutations) > 0 else None)

