from . import fission as sf
from django.conf import settings
from django.db.models import Q
from rest_framework import serializers
from .models import *
from .job_precision import AUTO, SELECTABLE, family_for
from . import stems, inference_quality
from .validators import is_valid_youtube
"""
This module defines Django serializers.
"""

LEGACY_SEPARATORS = {D3NET, XUMX}

class PickledObjectSerializerField(serializers.Field):
    """Serializer field for PickledObjectField"""
    def to_internal_value(self, data):
        return data

    def to_representation(self, obj):
        return obj

class ChoicesSerializerField(serializers.SerializerMethodField):
    """Read-only field with representation of a model field with choices."""
    def to_representation(self, value):
        method_name = 'get_{field_name}_display'.format(
            field_name=self.field_name)
        method = getattr(value, method_name)
        return method()

class YTLinkSerializer(serializers.Serializer):
    """Simple serializer for a valid YouTube video URL."""
    link = serializers.URLField(validators=[is_valid_youtube])

class YTSearchQuerySerializer(serializers.Serializer):
    """Simple serializer for a YouTube search query."""
    query = serializers.CharField()
    page_token = serializers.CharField(allow_blank=True, required=False)

class YTAudioDownloadTaskSerializer(serializers.ModelSerializer):
    """Serializer for YTAudioDownloadTask model"""
    status = ChoicesSerializerField()

    class Meta:
        model = YTAudioDownloadTask
        fields = ('id', 'celery_id', 'status', 'error')

class SourceFileSerializer(serializers.ModelSerializer):
    """Serializer for SourceFile model"""
    youtube_fetch_task = YTAudioDownloadTaskSerializer(many=False,
                                                       read_only=True)

    class Meta:
        model = SourceFile
        fields = ('id', 'file', 'is_youtube', 'youtube_link',
                  'youtube_fetch_task')

class RenderMixin(serializers.ModelSerializer):
    render = serializers.SerializerMethodField()

    def get_render(self, mix):
        from .render_api import summary
        return summary(mix.render) if hasattr(mix, 'render') else None


class LiteDynamicMixSerializer(RenderMixin):
    inference_precision = serializers.ChoiceField(choices=SELECTABLE, required=False)
    effective_precision = serializers.CharField(read_only=True)
    status = ChoicesSerializerField()
    separator_args = PickledObjectSerializerField(read_only=True)
    extra_info = serializers.ListField(source='get_extra_info', read_only=True)

    class Meta:
        model = DynamicMix
        fields = ('id', 'render', 'source_track', 'separator', 'separator_args', 'bitrate', 'inference_precision', 'effective_precision', 'extra_info',
                  'artist', 'title', 'vocals_url', 'other_url', 'piano_url', 'bass_url',
                  'drums_url', 'guitar_url', 'parts', 'stem_urls', 'status', 'error',
                  'date_created', 'date_finished')


class LiteStaticMixSerializer(RenderMixin):
    inference_precision = serializers.ChoiceField(choices=SELECTABLE, required=False)
    effective_precision = serializers.CharField(read_only=True)
    status = ChoicesSerializerField()
    separator_args = PickledObjectSerializerField(read_only=True)
    extra_info = serializers.ListField(source='get_extra_info', read_only=True)

    class Meta:
        model = StaticMix
        fields = ('id', 'render', 'source_track', 'separator', 'separator_args', 'bitrate', 'inference_precision', 'effective_precision', 'extra_info',
                  'artist', 'title', 'vocals', 'drums', 'bass', 'other', 'piano', 'guitar',
                  'parts', 'status', 'url', 'error', 'date_created', 'date_finished')


def validate_args(data):
    separator = data.setdefault('separator', SPLEETER)
    args = data['separator_args']
    data.setdefault('bitrate', OutputFormat.MP3_256.value)
    if family_for(separator):
        data.setdefault('inference_precision', AUTO)
    elif data.get('inference_precision', AUTO) != AUTO:
        raise serializers.ValidationError({'inference_precision': 'This model uses FP32.'})
    else:
        data['inference_precision'] = ''
    if separator in LEGACY_SEPARATORS:
        raise serializers.ValidationError({'separator': 'This separator is no longer available.'})
    if not isinstance(args, dict):
        raise serializers.ValidationError({'args': 'Expected a dictionary of model options.'})
    try:
        args = data['separator_args'] = inference_quality.validate(separator, args)
    except ValueError as exc:
        raise serializers.ValidationError({'args': str(exc)})
    if separator in sf.MODELS:
        capability = sf.capabilities().get(separator)
        if not capability:
            raise serializers.ValidationError({'separator': 'Enable the optional Stem Fission worker first.'})
        if data['inference_precision'] not in (AUTO, *capability['precisions']):
            raise serializers.ValidationError({'inference_precision': 'Unsupported Stem Fission precision.'})
        try:
            data['separator_args'] = sf.options(separator, args)
            sf.source_file(data['source_track'], separator, data['separator_args'])
        except ValueError as exc:
            raise serializers.ValidationError({'args': str(exc)})
        return
    if data['inference_precision'] == 'bf16':
        raise serializers.ValidationError({'inference_precision': 'BF16 is unavailable for this model.'})
    if separator == stems.DEFORMER:
        if not settings.DEFORMER_ENABLED:
            raise serializers.ValidationError({'args': 'Enable the optional DeFormer worker first.'})
        if args.get('lowmem') and not settings.DEFORMER_ZFTURBO:
            raise serializers.ValidationError({'args': 'ZFTurbo DeFormerLowMem is disabled on this server.'})
        if args.get('lowmem') and data['inference_precision'] == 'fp16':
            raise serializers.ValidationError({'inference_precision': 'LowMem requires FP32.'})


def check_duplicate(model, data, fields):
    filters = {key: data.get(key) for key in fields}
    # Older clients omitted optional parts. NULL and false both mean unselected.
    query = model.objects.all()
    if filters.get('inference_precision') == AUTO:
        # Keep legacy and recovered mixes discoverable as duplicates of an
        # implicit request. An explicit precision can create a new rendition.
        filters.pop('inference_precision')
        query = query.filter(inference_precision__in=('', AUTO))
    if model == StaticMix and 'selected_parts' not in fields:
        for part in ('guitar', 'piano'):
            if not filters[part]:
                filters.pop(part)
                query = query.filter(Q(**{part: False}) | Q(**{part + '__isnull': True}))
    if data['separator'] in (*BS_ROFORMER_FAMILY, SPLEETER, SPLEETER_PIANO) and not filters['separator_args']:
        filters.pop('separator_args')
        query = query.filter(Q(separator_args={}) | Q(separator_args={'random_shifts': 0}))
    if query.filter(**filters).exists():
        raise serializers.ValidationError('A mix with these options already exists or is queued.')
    return data


MIX_FIELDS = ('source_track', 'separator', 'separator_args', 'bitrate', 'inference_precision')


class FullDynamicMixSerializer(LiteDynamicMixSerializer):
    separator_args = PickledObjectSerializerField()

    def validate(self, data):
        validate_args(data)
        return check_duplicate(DynamicMix, data, MIX_FIELDS)

    class Meta(LiteDynamicMixSerializer.Meta):
        fields = LiteDynamicMixSerializer.Meta.fields + ('celery_id',)
        read_only_fields = ('celery_id', 'error', 'date_finished')
        validators = []  # Check after normalization.


class FullStaticMixSerializer(LiteStaticMixSerializer):
    separator_args = PickledObjectSerializerField()
    parts = serializers.ListField(child=serializers.CharField(), required=False)

    def validate(self, data):
        validate_args(data)
        if data['separator'] == sf.DEREVERB:
            raise serializers.ValidationError({'separator': 'Use a dynamic vocal processing result.'})
        available = stems.available(data['separator'], data['separator_args'])
        parts = data.pop('parts', None)
        if parts is None and data['separator'] != stems.DEFORMER:
            parts = [p for p in available if data.get(p)]
        try:
            selected = stems.selection(parts, available)
        except ValueError as exc:
            raise serializers.ValidationError({'checked': str(exc)})
        for part in stems.LEGACY:
            data[part] = part in selected
        if data['separator'] == stems.DEFORMER:
            data['selected_parts'] = ','.join(selected)
            return check_duplicate(StaticMix, data, MIX_FIELDS + ('selected_parts',))
        return check_duplicate(StaticMix, data, MIX_FIELDS + stems.LEGACY)

    class Meta(LiteStaticMixSerializer.Meta):
        fields = LiteStaticMixSerializer.Meta.fields + ('celery_id',)
        read_only_fields = ('celery_id', 'error', 'date_finished')
        extra_kwargs = {key: {'required': False} for key in stems.LEGACY}
        validators = []


class LiteSourceTrackSerializer(serializers.ModelSerializer):
    """Serializer for representing a SourceTrack along with its associated mixes. Minimal information."""
    static = LiteStaticMixSerializer(many=True, read_only=True)
    dynamic = LiteDynamicMixSerializer(many=True, read_only=True)
    fetch_task_status = serializers.CharField(
        source='source_file.youtube_fetch_task.get_status_display',
        read_only=True,
        default=None)
    fetch_task_error = serializers.CharField(
        source='source_file.youtube_fetch_task.error',
        read_only=True,
        default=None)
    fetch_task_date_finished = serializers.DateTimeField(
        source='source_file.youtube_fetch_task.date_finished',
        read_only=True,
        default=None)

    class Meta:
        model = SourceTrack
        fields = ('id', 'url', 'artist', 'title', 'static', 'dynamic',
                  'fetch_task_status', 'fetch_task_error', 'date_created',
                  'fetch_task_date_finished')

class FullSourceTrackSerializer(serializers.ModelSerializer):
    """Serializer for representing a SourceTrack along with its associated mixes."""
    static = FullStaticMixSerializer(many=True, read_only=True)
    dynamic = FullDynamicMixSerializer(many=True, read_only=True)
    is_youtube = serializers.BooleanField(source='source_file.is_youtube',
                                          read_only=True)
    youtube_link = serializers.CharField(source='source_file.youtube_link',
                                         read_only=True)
    fetch_task = serializers.CharField(
        source='source_file.youtube_fetch_task.id', read_only=True)
    fetch_task_status = serializers.CharField(
        source='source_file.youtube_fetch_task.get_status_display',
        read_only=True,
        default=None)
    fetch_task_error = serializers.CharField(
        source='source_file.youtube_fetch_task.error',
        read_only=True,
        default=None)
    fetch_task_date_finished = serializers.DateTimeField(
        source='source_file.youtube_fetch_task.date_finished',
        read_only=True,
        default=None)

    class Meta:
        model = SourceTrack
        fields = ('id', 'source_file', 'url', 'artist', 'title', 'static',
                  'dynamic', 'is_youtube', 'youtube_link', 'fetch_task',
                  'fetch_task_status', 'fetch_task_error', 'date_created',
                  'fetch_task_date_finished')

class YTSourceTrackSerializer(serializers.ModelSerializer):
    """Serializer for a SourceTrack derived from YouTube link."""
    youtube_link = serializers.URLField(write_only=True)
    artist = serializers.CharField(max_length=100)
    title = serializers.CharField(max_length=100)

    def create(self, validated_data):
        validated_data.pop('youtube_link', None)
        return super().create(validated_data)

    class Meta:
        model = SourceTrack
        fields = ['id', 'youtube_link', 'artist', 'title']
