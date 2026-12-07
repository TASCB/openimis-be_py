from core.jwt_authentication import JWTAuthentication
from django.http import HttpResponse
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny

from opensearch_reports.apps import OpensearchReportsConfig


@api_view(["GET", "HEAD"])
@authentication_classes([JWTAuthentication])
@permission_classes([AllowAny])
def opensearch_auth_check(request):
    if not request.user.is_authenticated:
        return HttpResponse(status=401)
    rights = OpensearchReportsConfig.gql_opensearch_dashboard_search_perms
    if not rights or not request.user.has_perms(rights):
        return HttpResponse(status=403)
    return HttpResponse(status=200)
