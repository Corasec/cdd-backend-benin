from django.conf import settings
from django.core.files.storage import default_storage

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, parsers
from rest_framework.response import Response

from attachments.images import compress
from attachments.serializers import TaskFileSerializer
from attachments.utils import get_available_key
from rest_framework import serializers


class UploadIssueAttachmentAPIView(generics.GenericAPIView):
    serializer_class = TaskFileSerializer
    parser_classes = (parsers.FormParser, parsers.MultiPartParser)

    @extend_schema(
        responses={
            201: inline_serializer(
                "AttachmentUpdateStatusSerializer",
                fields={
                    "message": serializers.CharField(),
                    "fileUrl": serializers.CharField(),
                },
            )
        },
        description=f"Allowed file size less than or equal to {settings.MAX_UPLOAD_SIZE / (1024 * 1024) } MB",
    )
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # The mobile app 1.0.0 stores `fileUrl` without checking the status: a file
        # sent again (e.g. after a network failure) must get a valid url too.
        file = compress(data["file"])
        key = get_available_key(default_storage, file.name)
        saved_key = default_storage.save(key, file)
        return Response(
            {"message": "OK", "fileUrl": default_storage.url(saved_key)},
            status=201,
        )
