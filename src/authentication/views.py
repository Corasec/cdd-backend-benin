from django.utils.crypto import constant_time_compare
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, parsers, permissions, renderers, status
from rest_framework.authentication import BasicAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication import activity
from authentication.models import AgentActivity, Facilitator
from authentication.serializers import (
    AppOpenedSerializer,
    CredentialSerializer,
    UserAuthSerializer,
)


class AuthenticateAPIView(APIView):
    throttle_classes = ()
    permission_classes = ()
    parser_classes = (
        parsers.FormParser,
        parsers.MultiPartParser,
        parsers.JSONParser,
    )
    renderer_classes = (renderers.JSONRenderer,)
    serializer_class = UserAuthSerializer

    def get_serializer_context(self):
        return {"request": self.request, "format": self.format_kwarg, "view": self}

    def get_serializer(self, *args, **kwargs):
        kwargs["context"] = self.get_serializer_context()
        return self.serializer_class(*args, **kwargs)

    @extend_schema(
        request=UserAuthSerializer,
        responses={200: CredentialSerializer},
    )
    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        credentials = {
            "no_sql_user": serializer.validated_data["no_sql_user"],
            "no_sql_pass": serializer.validated_data["no_sql_pass"],
            "no_sql_db_name": serializer.validated_data["no_sql_db_name"],
        }
        credential_serializer = CredentialSerializer(data=credentials)
        credential_serializer.is_valid(raise_exception=True)
        activity.record(
            serializer.validated_data["facilitator"],
            AgentActivity.LOGIN,
            app_version=request.headers.get("App-Version", ""),
        )
        return Response(credential_serializer.data, status=status.HTTP_200_OK)


class AgentAuthentication(BasicAuthentication):
    """The agent, from the user and password returned by the login."""

    def authenticate_credentials(self, userid, password, request=None):
        agent = Facilitator.objects.filter(no_sql_user=userid, active=True).first()
        if not agent or not constant_time_compare(password, agent.no_sql_pass):
            raise exceptions.AuthenticationFailed()
        return agent, None


class IsAgent(permissions.BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.user, Facilitator)


class AppOpenedAPIView(APIView):
    """Called when the app is opened, with the days when it was opened offline.

    The version 1.0.0 does not call it: opening it only contacts CouchDB.
    """

    authentication_classes = (AgentAuthentication,)
    permission_classes = (IsAgent,)
    parser_classes = (parsers.JSONParser,)
    renderer_classes = (renderers.JSONRenderer,)
    serializer_class = AppOpenedSerializer

    @extend_schema(request=AppOpenedSerializer, responses={204: None})
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        activity.record(
            request.user,
            AgentActivity.OPEN,
            days=serializer.validated_data.get("days"),
            app_version=request.headers.get("App-Version", ""),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
